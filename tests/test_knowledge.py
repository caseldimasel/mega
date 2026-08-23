from pathlib import Path

from app.knowledge import load_knowledge, unfilled_placeholders

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"


def test_carga_los_ficheros_de_conocimiento():
    texto = load_knowledge(KNOWLEDGE_DIR)
    assert "Sidonia" in texto
    assert 'fuente="01-sidonia.md"' in texto


def test_carpeta_inexistente_no_rompe(tmp_path):
    assert load_knowledge(tmp_path / "no-existe") == ""


def test_la_comision_esta_como_rango_no_como_cifra_unica():
    # Coches y barcos: 6-10 %. Si alguien lo sustituye por una cifra única, el
    # asistente empezaría a cerrar porcentajes que no puede comprometer.
    texto = load_knowledge(KNOWLEDGE_DIR)
    assert "6 %" in texto and "10 %" in texto
    assert "Nunca un porcentaje cerrado" in texto


def test_la_comision_de_propiedades_esta_marcada_como_orientativa():
    # El 3 % de propiedades no es una tarifa acordada: si pierde la marca de
    # orientativo, el bot lo comunicaría como cerrado.
    texto = load_knowledge(KNOWLEDGE_DIR)
    assert "3 %" in texto
    assert "orientativo" in texto


def test_la_financiacion_esta_cerrada_con_su_excepcion():
    # "No hay financiación" a secas perdería la puerta abierta de los coches
    # modernos; "se puede valorar" a secas sonaría a que sí la hay.
    # Sin colapsar espacios, un simple reflow del Markdown rompería el test.
    texto = " ".join(load_knowledge(KNOWLEDGE_DIR).lower().split())
    assert "no ofrecemos financiación" in texto
    assert "más moderno" in texto
    assert "no es un sí" in texto


def test_detecta_los_huecos_de_plantilla():
    # Las plantillas se entregan sin rellenar: el contador debe verlo, porque
    # /health lo usa para avisar de que el bot aún no sabe lo básico.
    assert unfilled_placeholders(load_knowledge(KNOWLEDGE_DIR)) > 0
    assert unfilled_placeholders("texto ya rellenado, sin huecos") == 0
