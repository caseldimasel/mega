"""Acceso al catálogo de productos (coches, barcos, casas).

Dos orígenes posibles, elegidos por configuración:

* `CATALOG_API_URL` → el dashboard expone el catálogo por HTTP. Es el modo
  recomendado en producción: el bot enseña siempre lo que hay publicado.
* fichero JSON local (`CATALOG_FILE`) → modo de arranque, útil para probar el
  bot antes de tocar el dashboard.

En ambos casos el resultado se normaliza a `Product`, así que el resto del
código no sabe de dónde vino.
"""

from __future__ import annotations

import json
import logging
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

CATEGORIES = ("coche", "barco", "casa")


@dataclass(frozen=True)
class Product:
    ref: str
    category: str  # "coche" | "barco" | "casa"
    title: str
    price: float | None
    location: str = ""
    year: int | None = None
    status: str = "disponible"
    url: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def as_prompt_line(self) -> str:
        """Representación compacta para meter en el contexto del modelo."""
        parts = [f"[{self.ref}] {self.title}"]
        if self.year:
            parts.append(str(self.year))
        if self.price is not None:
            parts.append(f"{self.price:,.0f} €".replace(",", "."))
        if self.location:
            parts.append(self.location)
        if self.status and self.status != "disponible":
            parts.append(self.status.upper())
        if self.url:
            parts.append(self.url)
        return " · ".join(parts)


def _normalize(text: str) -> str:
    """Minúsculas y sin acentos, para que 'Citroen' encuentre 'Citroën'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    parsed = _to_float(value)
    return int(parsed) if parsed is not None else None


def _guess_category(raw: dict[str, Any]) -> str:
    candidate = _normalize(str(raw.get("category") or raw.get("tipo") or raw.get("type") or ""))
    for category in CATEGORIES:
        if category in candidate:
            return category
    # Sinónimos habituales según cómo lo tenga nombrado el dashboard.
    synonyms = {
        "coche": ("vehiculo", "car", "auto", "turismo", "moto"),
        "barco": ("boat", "embarcacion", "nautica", "yate", "velero"),
        "casa": ("inmueble", "vivienda", "piso", "house", "property", "chalet"),
    }
    for category, words in synonyms.items():
        if any(word in candidate for word in words):
            return category
    return candidate or "otro"


def parse_product(raw: dict[str, Any]) -> Product:
    """Normaliza un registro del catálogo, sea cual sea su nomenclatura.

    Acepta claves en español o inglés porque aún no está fijado el esquema que
    expondrá el dashboard; cuando lo esté, se puede simplificar.
    """
    known = {
        "ref", "id", "reference", "referencia",
        "category", "tipo", "type",
        "title", "titulo", "nombre", "name",
        "price", "precio",
        "location", "ubicacion", "localidad", "ciudad",
        "year", "anio", "año", "ano",
        "status", "estado",
        "url", "link", "enlace",
    }
    return Product(
        ref=str(raw.get("ref") or raw.get("id") or raw.get("reference") or raw.get("referencia") or ""),
        category=_guess_category(raw),
        title=str(
            raw.get("title") or raw.get("titulo") or raw.get("nombre") or raw.get("name") or ""
        ).strip(),
        price=_to_float(raw.get("price") if raw.get("price") is not None else raw.get("precio")),
        location=str(
            raw.get("location") or raw.get("ubicacion") or raw.get("localidad") or raw.get("ciudad") or ""
        ).strip(),
        year=_to_int(
            raw.get("year")
            if raw.get("year") is not None
            else raw.get("anio") or raw.get("año") or raw.get("ano")
        ),
        status=str(raw.get("status") or raw.get("estado") or "disponible").strip().lower(),
        url=str(raw.get("url") or raw.get("link") or raw.get("enlace") or "").strip(),
        details={k: v for k, v in raw.items() if k not in known and v not in (None, "")},
    )


def search(
    products: list[Product],
    category: str | None = None,
    query: str = "",
    max_price: float | None = None,
    limit: int = 8,
) -> list[Product]:
    """Filtro sencillo por categoría, texto y precio máximo.

    Deliberadamente no es un buscador semántico: el modelo ya interpreta lo que
    pide el cliente y llama a esta función con los filtros adecuados.
    """
    results = [p for p in products if p.status not in {"vendido", "retirado", "baja"}]

    if category:
        wanted = _guess_category({"category": category})
        results = [p for p in results if p.category == wanted]

    if max_price is not None:
        results = [p for p in results if p.price is None or p.price <= max_price]

    for term in (t for t in _normalize(query).split() if len(t) > 2):
        results = [p for p in results if term in _normalize(_searchable_text(p))]

    # Sin precio al final: normalmente son fichas incompletas.
    results.sort(key=lambda p: (p.price is None, p.price or 0))
    return results[:limit]


def _searchable_text(product: Product) -> str:
    extra = " ".join(str(v) for v in product.details.values())
    return f"{product.ref} {product.title} {product.location} {product.year or ''} {extra}"


class CatalogService:
    """Carga el catálogo y lo cachea unos minutos.

    La caché evita golpear el dashboard en cada mensaje: el inventario cambia
    a ritmo de días, no de segundos.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.AsyncClient(timeout=10.0)
        self._cache: list[Product] = []
        self._fetched_at: float = 0.0

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_all(self) -> list[Product]:
        age = time.monotonic() - self._fetched_at
        if self._cache and age < self._settings.catalog_ttl_seconds:
            return self._cache

        try:
            raw = await self._load()
        except Exception as exc:  # noqa: BLE001 - un fallo de catálogo no debe tumbar el bot
            log.exception("No se pudo cargar el catálogo: %s", exc)
            # Mejor servir datos algo viejos que no responder.
            return self._cache

        self._cache = [parse_product(item) for item in raw]
        self._fetched_at = time.monotonic()
        log.info("Catálogo cargado: %d productos", len(self._cache))
        return self._cache

    async def search(self, **kwargs: Any) -> list[Product]:
        return search(await self.get_all(), **kwargs)

    async def summary(self) -> str:
        """Recuento por categoría, para dar contexto al modelo sin volcar todo."""
        products = await self.get_all()
        if not products:
            return "El catálogo no está disponible en este momento."
        counts: dict[str, int] = {}
        for product in products:
            if product.status in {"vendido", "retirado", "baja"}:
                continue
            counts[product.category] = counts.get(product.category, 0) + 1
        if not counts:
            return "Ahora mismo no hay unidades publicadas."
        return "Disponible ahora: " + ", ".join(
            f"{count} {category}{'s' if count != 1 else ''}"
            for category, count in sorted(counts.items())
        )

    async def _load(self) -> list[dict[str, Any]]:
        if self._settings.catalog_api_url:
            headers = {}
            if self._settings.catalog_api_token:
                headers["Authorization"] = f"Bearer {self._settings.catalog_api_token}"
            response = await self._client.get(self._settings.catalog_api_url, headers=headers)
            response.raise_for_status()
            return _unwrap(response.json())

        path = Path(self._settings.catalog_file)
        if not path.exists():
            log.warning("No hay catálogo en %s y CATALOG_API_URL está vacía", path)
            return []
        return _unwrap(json.loads(path.read_text(encoding="utf-8")))


def _unwrap(payload: Any) -> list[dict[str, Any]]:
    """Acepta tanto una lista como `{"items": [...]}` / `{"data": [...]}`."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("items", "data", "products", "productos", "results"):
            if isinstance(payload.get(key), list):
                return [item for item in payload[key] if isinstance(item, dict)]
    log.warning("Formato de catálogo no reconocido: %s", type(payload).__name__)
    return []
