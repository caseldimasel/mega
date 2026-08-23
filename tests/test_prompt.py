"""Comprobaciones sobre el prompt maestro y las herramientas.

No verifican cómo responde el modelo — eso requiere llamar a la API — sino que
las reglas críticas siguen estando y que las herramientas que el prompt nombra
existen de verdad. Un renombrado de herramienta sin tocar el prompt es un fallo
silencioso: el modelo intentaría llamar a algo que no existe.
"""

import re

from app.prompt import SYSTEM_PROMPT
from app.tools import TOOL_NAMES, TOOLS


def _texto():
    return SYSTEM_PROMPT.format(business="Sidonia", knowledge="")


def _valores_de_enum():
    """Los enum de los esquemas también se citan entre backticks en el prompt."""
    valores = set()
    for tool in TOOLS:
        for prop in tool["input_schema"]["properties"].values():
            valores.update(prop.get("enum", []))
    return valores


def test_las_herramientas_que_nombra_el_prompt_existen():
    citadas = {c for c in re.findall(r"`(\w+)`", _texto()) if "_" in c}
    inventadas = citadas - set(TOOL_NAMES) - _valores_de_enum()
    assert not inventadas, f"El prompt cita herramientas inexistentes: {inventadas}"


def test_todas_las_herramientas_estan_documentadas_en_el_prompt():
    # Una herramienta que el prompt no menciona nunca se usará.
    texto = _texto()
    sin_mencionar = [n for n in TOOL_NAMES if f"`{n}`" not in texto]
    assert not sin_mencionar, f"Herramientas que el prompt no explica: {sin_mencionar}"


def test_toda_herramienta_tiene_descripcion_y_esquema():
    for tool in TOOLS:
        assert tool["description"].strip()
        assert tool["input_schema"]["type"] == "object"
        for campo in tool["input_schema"].get("required", []):
            assert campo in tool["input_schema"]["properties"]


def test_los_nombres_de_herramienta_no_se_repiten():
    assert len(TOOL_NAMES) == len(set(TOOL_NAMES))


def test_el_prompt_prohibe_cerrar_un_porcentaje_de_comision():
    # El bot puede dar el rango, pero comprometer un porcentaje concreto es un
    # compromiso comercial que no le corresponde.
    texto = _texto()
    assert "nunca un porcentaje cerrado" in texto.lower()
    assert "Nunca inventes tramos" in texto
    assert "orientativo" in texto


def test_el_prompt_mantiene_las_condiciones_del_modelo():
    texto = _texto()
    assert "60 días de exclusividad" in texto
    assert "se firma un contrato" in texto


def test_el_prompt_prohibe_confirmar_visitas_y_reservas():
    texto = _texto()
    assert "Nunca confirmes una visita" in texto
    assert "no facilites datos bancarios" in texto.lower()
    assert "Nunca aceptes ni rechaces una oferta" in texto


def test_el_prompt_prohibe_mezclar_anuncios():
    assert "Nunca uses información de otro anuncio" in _texto()


def test_el_prompt_no_pide_el_telefono():
    assert "No pidas el teléfono" in _texto()


def test_el_hueco_de_conocimiento_se_rellena():
    montado = SYSTEM_PROMPT.format(business="Sidonia", knowledge="CONTENIDO DE PRUEBA")
    assert "CONTENIDO DE PRUEBA" in montado
    assert "{knowledge}" not in montado
    assert "{business}" not in montado
