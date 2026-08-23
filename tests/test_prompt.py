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


def _vocabulario_de_los_esquemas():
    """Todo lo citable entre backticks: parámetros y valores de enum."""
    palabras = set()
    for tool in TOOLS:
        for nombre, prop in tool["input_schema"]["properties"].items():
            palabras.add(nombre)
            palabras.update(prop.get("enum", []))
    return palabras


def test_el_prompt_no_cita_herramientas_ni_parametros_inexistentes():
    # Un renombrado sin tocar el prompt es un fallo silencioso: el modelo
    # intentaría llamar a algo que no existe.
    citadas = {c for c in re.findall(r"`(\w+)`", _texto()) if "_" in c}
    inventadas = citadas - set(TOOL_NAMES) - _vocabulario_de_los_esquemas()
    assert not inventadas, f"El prompt cita cosas que no existen: {inventadas}"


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


def test_el_prompt_trata_la_disponibilidad_como_pregunta_prioritaria():
    texto = _texto()
    assert "¿Sigue disponible?" in texto
    assert "Nunca la respondas de memoria" in texto
    assert "incluir_no_disponibles" in texto


def test_el_prompt_ofrece_la_visita_sin_imponerla():
    # La visita es la respuesta preferida a lo que no está publicado, pero no
    # cuando el cliente sólo quiere un dato o está lejos.
    texto = _texto()
    assert "proponer una visita" in texto
    assert "no empujes la visita" in texto.lower()


def test_el_prompt_pide_aprovechar_toda_la_ficha():
    texto = _texto()
    assert "Léela entera antes de responder" in texto
    assert "Exprime la ficha" in texto


def test_salir_del_paso_no_significa_inventar():
    # El matiz importa: reconducir con lo que hay, sí; rellenar el hueco con
    # algo plausible, jamás.
    texto = _texto()
    assert "nunca rellenar el hueco con algo" in texto.lower()
    assert "Un «no lo sé» nunca se queda solo" in texto


def test_el_prompt_prohibe_mezclar_anuncios():
    assert "Nunca uses información de otro anuncio" in _texto()


def test_el_prompt_no_pide_el_telefono():
    assert "No pidas el teléfono" in _texto()


def test_el_hueco_de_conocimiento_se_rellena():
    montado = SYSTEM_PROMPT.format(business="Sidonia", knowledge="CONTENIDO DE PRUEBA")
    assert "CONTENIDO DE PRUEBA" in montado
    assert "{knowledge}" not in montado
    assert "{business}" not in montado
