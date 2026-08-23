from pathlib import Path

from app.knowledge import load_knowledge, unfilled_placeholders

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"


def test_carga_los_ficheros_de_conocimiento():
    texto = load_knowledge(KNOWLEDGE_DIR)
    assert "Sidonia" in texto
    assert 'fuente="01-sidonia.md"' in texto


def test_carpeta_inexistente_no_rompe(tmp_path):
    assert load_knowledge(tmp_path / "no-existe") == ""


def test_detecta_los_huecos_de_plantilla():
    # Las plantillas se entregan sin rellenar: el contador debe verlo, porque
    # /health lo usa para avisar de que el bot aún no sabe lo básico.
    assert unfilled_placeholders(load_knowledge(KNOWLEDGE_DIR)) > 0
    assert unfilled_placeholders("texto ya rellenado, sin huecos") == 0
