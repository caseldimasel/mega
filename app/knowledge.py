"""Base de conocimiento: los ficheros Markdown de `knowledge/`.

Todo lo que el bot puede afirmar sobre Sidonia sale de aquí. Es texto plano a
propósito: cualquiera del equipo puede editarlo sin tocar código, y un cambio
sólo requiere volver a desplegar (o reiniciar, si se monta como volumen).
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"

# Marcadores que quedan en las plantillas sin rellenar. Si aparecen, el bot
# debe tratar esa información como desconocida en vez de leerla en voz alta.
PLACEHOLDER = "<<"


def load_knowledge(directory: Path | None = None) -> str:
    """Concatena los .md de la carpeta, en orden alfabético."""
    directory = directory or KNOWLEDGE_DIR
    if not directory.exists():
        log.warning("No existe la carpeta de conocimiento: %s", directory)
        return ""

    sections: list[str] = []
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8").strip()
        if text:
            sections.append(f"<documento fuente=\"{path.name}\">\n{text}\n</documento>")

    if not sections:
        log.warning("La carpeta de conocimiento está vacía: %s", directory)
    return "\n\n".join(sections)


def unfilled_placeholders(knowledge: str) -> int:
    """Cuántos huecos de plantilla quedan sin rellenar (para /health)."""
    return knowledge.count(PLACEHOLDER)
