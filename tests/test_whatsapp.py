import hashlib
import hmac

from app.whatsapp import parse_inbound, split_message, verify_signature

SECRET = "supersecreto"


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_firma_valida():
    body = b'{"hola":"mundo"}'
    assert verify_signature(SECRET, body, _sign(body))


def test_firma_invalida_si_cambia_el_cuerpo():
    firma = _sign(b'{"hola":"mundo"}')
    assert not verify_signature(SECRET, b'{"hola":"otro"}', firma)


def test_firma_ausente_o_mal_formada():
    assert not verify_signature(SECRET, b"x", None)
    assert not verify_signature(SECRET, b"x", "deadbeef")


def _webhook(messages, contacts=None):
    return {
        "entry": [
            {
                "changes": [
                    {"value": {"messages": messages, "contacts": contacts or []}}
                ]
            }
        ]
    }


def test_parseo_de_texto():
    payload = _webhook(
        [{"id": "wamid.1", "from": "34600111222", "type": "text", "text": {"body": " Hola "}}],
        [{"wa_id": "34600111222", "profile": {"name": "Pablo"}}],
    )
    (msg,) = list(parse_inbound(payload))
    assert msg.message_id == "wamid.1"
    assert msg.from_number == "34600111222"
    assert msg.profile_name == "Pablo"
    assert msg.text == "Hola"


def test_parseo_de_boton_interactivo():
    payload = _webhook(
        [
            {
                "id": "wamid.2",
                "from": "34600111222",
                "type": "interactive",
                "interactive": {"button_reply": {"id": "vender", "title": "Quiero vender"}},
            }
        ]
    )
    (msg,) = list(parse_inbound(payload))
    assert msg.text == "Quiero vender"


def test_los_statuses_de_entrega_no_son_mensajes():
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"status": "delivered"}]}}]}]}
    assert list(parse_inbound(payload)) == []


def test_audio_llega_sin_texto():
    payload = _webhook([{"id": "wamid.3", "from": "34600111222", "type": "audio", "audio": {}}])
    (msg,) = list(parse_inbound(payload))
    assert msg.kind == "audio"
    assert msg.text == ""


def test_troceo_respeta_el_limite_y_no_pierde_contenido():
    parrafos = ["x" * 100 for _ in range(60)]
    texto = "\n\n".join(parrafos)
    trozos = split_message(texto, limit=500)
    assert all(len(t) <= 500 for t in trozos)
    assert "".join(t.replace("\n\n", "") for t in trozos) == "x" * 6000


def test_troceo_de_un_parrafo_gigante():
    trozos = split_message("y" * 1200, limit=500)
    assert [len(t) for t in trozos] == [500, 500, 200]


def test_texto_corto_no_se_trocea():
    assert split_message("Hola") == ["Hola"]
    assert split_message("   ") == []
