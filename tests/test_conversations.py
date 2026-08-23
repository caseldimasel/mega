import time

from app.conversations import Conversation


def _turnos(n):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(n)]


def test_no_recorta_si_cabe():
    conversacion = Conversation(phone="34600", messages=_turnos(4))
    conversacion.trim(max_turns=10)
    assert len(conversacion.messages) == 4


def test_recorta_por_el_principio():
    conversacion = Conversation(phone="34600", messages=_turnos(20))
    conversacion.trim(max_turns=6)
    assert len(conversacion.messages) <= 6
    assert conversacion.messages[0]["role"] == "user"


def test_el_corte_nunca_deja_un_tool_result_huerfano():
    # Un tool_use del asistente y su tool_result deben viajar juntos: cortar
    # entre ambos hace que la API devuelva un 400.
    mensajes = [
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
        {"role": "assistant", "content": "respuesta"},
    ]
    conversacion = Conversation(phone="34600", messages=mensajes)
    conversacion.trim(max_turns=2)

    primero = conversacion.messages[0] if conversacion.messages else None
    if primero is not None:
        contenido = primero["content"]
        es_tool_result = isinstance(contenido, list) and any(
            b.get("type") == "tool_result" for b in contenido
        )
        assert not es_tool_result


def test_silencio_tras_escalar():
    conversacion = Conversation(phone="34600", muted_until=time.time() + 60)
    assert conversacion.is_muted()

    conversacion.muted_until = time.time() - 1
    assert not conversacion.is_muted()


def test_ida_y_vuelta_a_dict():
    original = Conversation(
        phone="34600", messages=_turnos(3), muted_until=123.0, seen_message_ids=["a", "b"]
    )
    copia = Conversation.from_dict(original.to_dict())
    assert copia.phone == original.phone
    assert copia.messages == original.messages
    assert copia.muted_until == original.muted_until
