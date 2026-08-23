from app.leads import build_events

FICHA = {
    "tipo_cliente": "comprador",
    "activo": "Porsche 992 GT3 Touring 2022",
    "ubicacion": "Barcelona",
    "precio_estimado": 220000,
    "lead_score": "muy_alta",
    "nombre": "Pablo",
}


def _events(**kwargs):
    base = dict(
        phone="34600111222",
        profile_name="Pablo",
        ficha=FICHA,
        escalate=None,
        visita=None,
        oferta=None,
        pendientes=[],
    )
    base.update(kwargs)
    return build_events(**base)


def test_sin_nada_que_avisar_no_hay_eventos():
    assert _events() == []


def test_la_oferta_se_avisa_la_primera():
    # Si en un mismo turno hay oferta y pregunta pendiente, lo que tiene que
    # ver el equipo arriba del todo es el dinero.
    eventos = _events(
        oferta={"anuncio_ref": "REF-12", "importe": 180000, "listo_para_cerrar": True},
        pendientes=[{"pregunta": "¿Se cambió el embrague?"}],
    )
    assert eventos[0].kind == "oferta"
    assert "180.000 €" in eventos[0].body
    assert "LISTO PARA CERRAR" in eventos[0].title


def test_la_visita_deja_claro_que_no_esta_confirmada():
    (evento,) = _events(
        visita={"anuncio_ref": "REF-12", "fecha_propuesta": "mañana", "hora_propuesta": "17:00"}
    )
    assert evento.kind == "visita"
    assert "Sin confirmar" in evento.body
    assert "mañana" in evento.body


def test_cada_pregunta_pendiente_genera_su_aviso():
    eventos = _events(
        pendientes=[
            {"anuncio_ref": "REF-12", "pregunta": "¿Se cambió el embrague?"},
            {"anuncio_ref": "REF-12", "pregunta": "¿Neumáticos originales?"},
        ]
    )
    assert [e.kind for e in eventos] == ["pregunta", "pregunta"]
    assert "embrague" in eventos[0].body


def test_el_escalado_avisa_de_que_el_bot_se_calla():
    (evento,) = _events(escalate={"motivo": "reservar_o_pagar", "resumen": "Quiere reservarlo."})
    assert "dejado de responder" in evento.body
    assert "reservar_o_pagar" in evento.title


def test_todo_aviso_lleva_ficha_y_enlace_al_chat():
    (evento,) = _events(escalate={"motivo": "otro", "resumen": "x"})
    assert "Pablo" in evento.body
    assert "+34600111222" in evento.body
    assert "220.000 €" in evento.body
    assert "https://wa.me/34600111222" in evento.body
    assert "muy_alta" in evento.body


def test_el_payload_del_webhook_lleva_tipo_telefono_y_ficha():
    (evento,) = _events(oferta={"anuncio_ref": "REF-12", "importe": 180000})
    assert evento.payload["tipo"] == "oferta"
    assert evento.payload["telefono"] == "34600111222"
    assert evento.payload["ficha"]["activo"] == FICHA["activo"]
    assert evento.payload["importe"] == 180000
