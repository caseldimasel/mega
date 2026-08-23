"""Acceso a los anuncios publicados (coches, embarcaciones y propiedades).

Tres orígenes posibles, elegidos por configuración:

* **Shopify** — la tienda donde están publicados los anuncios. Es el modo de
  producción: el asistente enseña siempre lo que está realmente publicado.
* **API del dashboard** (`CATALOG_API_URL`) — si en algún momento el catálogo
  se sirve desde ahí en lugar de Shopify.
* **fichero JSON local** (`CATALOG_FILE`) — para desarrollo y pruebas.

En los tres casos el resultado se normaliza a `Anuncio`, así que el resto del
código no sabe de dónde vino.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

CATEGORIAS = ("coche", "barco", "propiedad")
# Un anuncio reservado no se ofrece como disponible en una búsqueda: prometer
# algo que ya tiene señal es la peor manera de empezar con un cliente. Sí sigue
# siendo consultable por referencia, para poder decir que está reservado.
NO_DISPONIBLES = {"vendido", "reservado", "retirado", "baja", "archived", "draft"}

# Etiquetas de Shopify con forma "clave:valor" (año:2022, km:28000, ubicacion:Madrid).
TAG_PAIR = re.compile(r"^\s*([\w áéíóúñÁÉÍÓÚÑ_-]+?)\s*[:=]\s*(.+?)\s*$")

# Líneas de especificación dentro de la descripción ("Kilómetros: 28.000").
# El valor se limita a 60 caracteres para no confundir una frase con un dato.
DESC_PAIR = re.compile(
    r"^\s*[-•*]?\s*([A-Za-zÁÉÍÓÚÑáéíóúñ][\w áéíóúñÁÉÍÓÚÑ./()-]{1,28}?)\s*[:：]\s*(\S.{0,59})\s*$"
)

# Claves de la descripción o de los metafields que alimentan campos propios.
CLAVES_UBICACION = ("ubicacion", "localidad", "ciudad", "provincia", "zona", "situacion")
CLAVES_ANIO = ("ano", "anio", "year", "matriculacion", "fabricacion")


@dataclass(frozen=True)
class Anuncio:
    ref: str
    category: str
    title: str
    price: float | None
    location: str = ""
    year: int | None = None
    status: str = "disponible"
    url: str = ""
    description: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def disponible(self) -> bool:
        return self.status not in NO_DISPONIBLES

    def as_prompt_line(self) -> str:
        """Una línea por anuncio, para la lista de resultados de búsqueda."""
        parts = [f"[{self.ref}] {self.title}"]
        if self.year:
            parts.append(str(self.year))
        if self.price is not None:
            parts.append(_euros(self.price))
        if self.location:
            parts.append(self.location)
        if self.status != "disponible":
            parts.append(self.status.upper())
        return " · ".join(parts)

    @property
    def linea_disponibilidad(self) -> str:
        """La respuesta a «¿sigue disponible?», que es la pregunta número uno.

        Va la primera de la ficha y en mayúsculas a propósito: tiene que ser
        imposible de pasar por alto, y la respuesta tiene que ser sí o no.
        """
        if self.disponible:
            return "DISPONIBILIDAD: SÍ — sigue disponible."
        motivo = {
            "vendido": "ya está VENDIDO",
            "reservado": "está RESERVADO (hay una señal); puede liberarse, lo confirma el equipo",
            "retirado": "ha sido RETIRADO de la venta",
            "baja": "ha sido RETIRADO de la venta",
            "archived": "ya no está a la venta",
            "draft": "todavía no está publicado",
        }.get(self.status, f"no está disponible ({self.status})")
        return f"DISPONIBILIDAD: NO — {motivo}."

    def as_prompt_detail(self) -> str:
        """Ficha completa de un anuncio, para responder preguntas concretas.

        Lo que no aparezca aquí es, para el asistente, un dato que no tiene.
        """
        lines = [
            self.linea_disponibilidad,
            "",
            f"Referencia: {self.ref}",
            f"Título: {self.title}",
            f"Tipo: {self.category}",
            f"Precio: {_euros(self.price) if self.price is not None else 'no publicado'}",
            f"Año: {self.year if self.year else 'no publicado'}",
            f"Ubicación: {self.location or 'no publicada'}",
        ]
        if self.url:
            lines.append(f"URL: {self.url}")
        for key, value in self.details.items():
            lines.append(f"{key}: {value}")
        if self.description:
            lines.append(f"\nDescripción publicada:\n{self.description}")
        lines.append(
            "\n(Cualquier dato que no aparezca arriba NO está confirmado: dilo y anótalo "
            "con `anotar_pregunta_pendiente`.)"
        )
        return "\n".join(lines)


def _euros(value: float) -> str:
    return f"{value:,.0f} €".replace(",", ".")


def _normalize(text: str) -> str:
    """Minúsculas y sin acentos, para que 'Citroen' encuentre 'Citroën'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        # Shopify devuelve los precios como cadena: "189000.00".
        value = value.replace(".", "").replace(",", ".") if value.count(".") > 1 else value
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    parsed = _to_float(value)
    return int(parsed) if parsed is not None else None


def _guess_category(*candidates: Any) -> str:
    synonyms = {
        "coche": ("coche", "vehiculo", "car", "auto", "turismo", "moto", "clasico"),
        "barco": ("barco", "boat", "embarcacion", "nautica", "yate", "velero", "yacht"),
        "propiedad": (
            "propiedad", "casa", "inmueble", "vivienda", "piso", "house", "property",
            "chalet", "villa", "atico", "finca", "real estate",
        ),
    }
    for candidate in candidates:
        text = _normalize(str(candidate or ""))
        if not text:
            continue
        for categoria, words in synonyms.items():
            if any(word in text for word in words):
                return categoria
    return "otro"


def _sin_stock(variant: dict[str, Any]) -> bool:
    """True sólo si la tienda lleva inventario y la unidad está agotada."""
    if not variant.get("inventory_management"):
        return False
    cantidad = _to_int(variant.get("inventory_quantity"))
    return cantidad is not None and cantidad <= 0


def _specs_from_description(description: str) -> dict[str, str]:
    """Saca los datos con forma «Clave: valor» de la descripción del anuncio.

    Muchas fichas llevan la hoja de características en el cuerpo del texto en
    vez de en etiquetas o metafields. El modelo lee la descripción entera de
    todos modos, pero extraerlos también como datos hace que no se le pasen y
    que sirvan para rellenar año y ubicación.
    """
    specs: dict[str, str] = {}
    for line in description.split("\n"):
        match = DESC_PAIR.match(line)
        if not match:
            continue
        clave = _normalize(match.group(1)).strip().replace(" ", "_")
        valor = match.group(2).strip()
        # Una frase que acaba en punto rara vez es un dato de ficha.
        if clave and valor and not valor.endswith("."):
            specs.setdefault(clave, valor)
    return specs


def _pop_first(details: dict[str, Any], claves: tuple[str, ...]) -> Any:
    """Extrae el primer valor presente de una lista de claves equivalentes."""
    for clave in claves:
        for key in list(details):
            if _normalize(key).replace(" ", "_") == clave:
                return details.pop(key)
    return None


def _strip_html(raw: str, limit: int = 3500) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", raw or "", flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


# --------------------------------------------------------------------------
# Normalización desde cada origen
# --------------------------------------------------------------------------

_KNOWN_KEYS = {
    "ref", "id", "reference", "referencia",
    "category", "tipo", "type",
    "title", "titulo", "nombre", "name",
    "price", "precio",
    "location", "ubicacion", "localidad", "ciudad",
    "year", "anio", "año", "ano",
    "status", "estado",
    "url", "link", "enlace",
    "description", "descripcion",
}


def parse_generic(raw: dict[str, Any]) -> Anuncio:
    """Normaliza un registro de la API del dashboard o del JSON local.

    Acepta claves en español o inglés porque el esquema del dashboard aún no
    está fijado; cuando lo esté, se puede simplificar.
    """
    return Anuncio(
        ref=str(
            raw.get("ref") or raw.get("id") or raw.get("reference") or raw.get("referencia") or ""
        ),
        category=_guess_category(raw.get("category"), raw.get("tipo"), raw.get("type")),
        title=str(
            raw.get("title") or raw.get("titulo") or raw.get("nombre") or raw.get("name") or ""
        ).strip(),
        price=_to_float(raw.get("price") if raw.get("price") is not None else raw.get("precio")),
        location=str(
            raw.get("location") or raw.get("ubicacion") or raw.get("localidad")
            or raw.get("ciudad") or ""
        ).strip(),
        year=_to_int(
            raw.get("year")
            if raw.get("year") is not None
            else raw.get("anio") or raw.get("año") or raw.get("ano")
        ),
        status=str(raw.get("status") or raw.get("estado") or "disponible").strip().lower(),
        url=str(raw.get("url") or raw.get("link") or raw.get("enlace") or "").strip(),
        description=str(raw.get("description") or raw.get("descripcion") or "").strip(),
        details={k: v for k, v in raw.items() if k not in _KNOWN_KEYS and v not in (None, "", [])},
    )


def parse_shopify(product: dict[str, Any], public_domain: str = "") -> Anuncio:
    """Normaliza un producto de la Admin API de Shopify.

    Convención de etiquetas: las que tengan forma `clave:valor` se convierten en
    datos de la ficha (`año:2022`, `km:28000`, `ubicacion:Madrid`, `eslora:18 m`).
    Las etiquetas sueltas se guardan juntas como `etiquetas`.
    """
    variants = product.get("variants") or [{}]
    variant = variants[0] if variants else {}

    tags_raw = product.get("tags") or ""
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if isinstance(tags_raw, str) else list(tags_raw)

    details: dict[str, Any] = {}
    sueltas: list[str] = []
    for tag in tags:
        match = TAG_PAIR.match(tag)
        if match:
            details[match.group(1).strip().lower()] = match.group(2).strip()
        else:
            sueltas.append(tag)
    if sueltas:
        details["etiquetas"] = ", ".join(sueltas)

    if product.get("vendor"):
        details.setdefault("marca", product["vendor"])

    # Metafields, si se han traído: suelen ser donde vive la hoja de
    # características cuando la tienda está bien montada.
    for metafield in product.get("metafields") or []:
        clave = str(metafield.get("key") or "").strip()
        valor = metafield.get("value")
        if clave and valor not in (None, "", []):
            details.setdefault(clave.replace("_", " ").strip().lower(), valor)

    description = _strip_html(product.get("body_html", ""))
    for clave, valor in _specs_from_description(description).items():
        details.setdefault(clave.replace("_", " "), valor)

    # Opciones reales del producto (color, acabado…). Shopify mete siempre una
    # opción "Title" con valor "Default Title" cuando no hay variantes reales.
    for option in product.get("options") or []:
        nombre = str(option.get("name") or "").strip()
        valores = [v for v in (option.get("values") or []) if v and v != "Default Title"]
        if nombre and nombre.lower() != "title" and valores:
            details.setdefault(nombre.lower(), ", ".join(str(v) for v in valores))

    if len(variants) > 1:
        details.setdefault(
            "variantes",
            ", ".join(
                f"{v.get('title', '?')} ({_euros(_to_float(v.get('price')) or 0)})"
                for v in variants
            ),
        )

    imagenes = product.get("images") or []
    if imagenes:
        details.setdefault("fotos publicadas", len(imagenes))

    handle = product.get("handle", "")
    url = f"https://{public_domain}/products/{handle}" if public_domain and handle else ""

    # De esto depende la respuesta a «¿sigue disponible?», así que se miran
    # todas las señales, en orden de intención: una etiqueta puesta a mano manda
    # sobre el estado del producto, y el estado sobre el stock.
    status = str(product.get("status") or "active").lower()
    etiquetas_norm = _normalize(tags_raw if isinstance(tags_raw, str) else " ".join(tags))

    if "vendido" in etiquetas_norm or "sold" in etiquetas_norm:
        status = "vendido"
    elif "reservado" in etiquetas_norm or "reserved" in etiquetas_norm:
        status = "reservado"
    elif status in {"archived", "draft"}:
        pass  # ya es un estado no disponible; se conserva tal cual
    elif _sin_stock(variant):
        # Sólo si la tienda lleva inventario: con inventory_management vacío,
        # la cantidad no significa nada.
        status = "vendido"
    else:
        status = "disponible"

    # Año y ubicación tienen campo propio, así que salen de `details` mirando
    # todas las formas en que puede venir la clave (etiqueta, metafield o línea
    # de la descripción).
    ubicacion = _pop_first(details, CLAVES_UBICACION)
    anio = _pop_first(details, CLAVES_ANIO)

    return Anuncio(
        ref=str(variant.get("sku") or handle or product.get("id") or "").strip(),
        category=_guess_category(product.get("product_type"), tags_raw, product.get("title")),
        title=str(product.get("title") or "").strip(),
        price=_to_float(variant.get("price")),
        location=str(ubicacion or "").strip(),
        year=_to_int(anio),
        status=status,
        url=url,
        description=description,
        details=details,
    )


# --------------------------------------------------------------------------
# Búsqueda
# --------------------------------------------------------------------------


def search(
    anuncios: list[Anuncio],
    category: str | None = None,
    query: str = "",
    max_price: float | None = None,
    include_unavailable: bool = False,
    limit: int = 8,
) -> list[Anuncio]:
    """Filtro por categoría, texto y precio máximo.

    Deliberadamente no es un buscador semántico: el modelo ya interpreta lo que
    pide el cliente y llama con los filtros adecuados.

    `include_unavailable` sirve para «¿sigue disponible el Defender?»: ahí hay
    que encontrarlo aunque esté vendido, para poder decir que no.
    """
    results = list(anuncios) if include_unavailable else [a for a in anuncios if a.disponible]

    if category:
        wanted = _guess_category(category)
        results = [a for a in results if a.category == wanted]

    if max_price is not None:
        results = [a for a in results if a.price is None or a.price <= max_price]

    for term in (t for t in _normalize(query).split() if len(t) > 2):
        results = [a for a in results if term in _normalize(_searchable(a))]

    # Sin precio al final: normalmente son fichas incompletas.
    results.sort(key=lambda a: (a.price is None, a.price or 0))
    return results[:limit]


def _searchable(anuncio: Anuncio) -> str:
    extra = " ".join(str(v) for v in anuncio.details.values())
    return " ".join(
        [anuncio.ref, anuncio.title, anuncio.location, str(anuncio.year or ""), extra,
         anuncio.description[:400]]
    )


# --------------------------------------------------------------------------
# Servicio
# --------------------------------------------------------------------------


class CatalogService:
    """Carga los anuncios y los cachea unos minutos.

    La caché evita golpear Shopify en cada mensaje: el inventario cambia a ritmo
    de días, no de segundos.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.AsyncClient(timeout=15.0)
        self._cache: list[Anuncio] = []
        self._fetched_at: float = 0.0

    async def aclose(self) -> None:
        await self._client.aclose()

    @property
    def source(self) -> str:
        if self._settings.shopify_shop:
            return "shopify"
        if self._settings.catalog_api_url:
            return "api"
        return "fichero"

    async def get_all(self) -> list[Anuncio]:
        age = time.monotonic() - self._fetched_at
        if self._cache and age < self._settings.catalog_ttl_seconds:
            return self._cache

        try:
            anuncios = await self._load()
        except Exception as exc:  # noqa: BLE001 - un fallo de catálogo no debe tumbar el bot
            log.exception("No se pudo cargar el catálogo (%s): %s", self.source, exc)
            # Mejor servir datos algo viejos que no responder.
            return self._cache

        self._cache = anuncios
        self._fetched_at = time.monotonic()
        log.info("Catálogo cargado desde %s: %d anuncios", self.source, len(anuncios))
        return self._cache

    async def get(self, ref: str) -> Anuncio | None:
        """Busca un anuncio por referencia exacta, y si no, por coincidencia laxa."""
        ref = (ref or "").strip()
        if not ref:
            return None
        anuncios = await self.get_all()
        objetivo = _normalize(ref)
        for anuncio in anuncios:
            if _normalize(anuncio.ref) == objetivo:
                return anuncio
        # El modelo puede pasar el título en lugar de la referencia.
        for anuncio in anuncios:
            if objetivo and objetivo in _normalize(f"{anuncio.ref} {anuncio.title}"):
                return anuncio
        return None

    async def search(self, **kwargs: Any) -> list[Anuncio]:
        return search(await self.get_all(), **kwargs)

    async def summary(self) -> str:
        """Recuento por categoría, para dar contexto al modelo sin volcar todo."""
        anuncios = await self.get_all()
        if not anuncios:
            return (
                "El catálogo no está disponible en este momento: no afirmes que no "
                "tenemos nada, ofrece consultarlo con el equipo."
            )
        counts: dict[str, int] = {}
        for anuncio in anuncios:
            if anuncio.disponible:
                counts[anuncio.category] = counts.get(anuncio.category, 0) + 1
        if not counts:
            return "Ahora mismo no hay ningún anuncio publicado disponible."
        plural = {"coche": "coches", "barco": "barcos", "propiedad": "propiedades"}
        return "Publicado ahora mismo: " + ", ".join(
            f"{c} {plural.get(cat, cat) if c != 1 else cat}" for cat, c in sorted(counts.items())
        )

    # -- orígenes ----------------------------------------------------------

    async def _load(self) -> list[Anuncio]:
        if self._settings.shopify_shop:
            return await self._load_shopify()
        if self._settings.catalog_api_url:
            return [parse_generic(item) for item in await self._load_api()]
        return [parse_generic(item) for item in self._load_file()]

    async def _load_shopify(self) -> list[Anuncio]:
        settings = self._settings
        # Sin filtro de estado a propósito: los archivados y borradores hacen
        # falta para poder decir «no, ese ya se vendió» en lugar de «no
        # encuentro ese anuncio», que es lo que oiría el cliente si sólo
        # trajéramos los activos.
        url = (
            f"https://{settings.shopify_shop}/admin/api/{settings.shopify_api_version}"
            f"/products.json?limit=250"
        )
        headers = {"X-Shopify-Access-Token": settings.shopify_access_token}
        dominio = settings.shopify_public_domain or settings.shopify_shop

        anuncios: list[Anuncio] = []
        for _ in range(10):  # hasta 2.500 productos; de sobra
            response = await self._client.get(url, headers=headers)
            response.raise_for_status()
            productos = (response.json() or {}).get("products", [])
            if settings.shopify_fetch_metafields:
                await self._attach_metafields(productos, headers)
            anuncios.extend(parse_shopify(p, dominio) for p in productos)

            next_url = _shopify_next_page(response.headers.get("link", ""))
            if not next_url:
                break
            url = next_url
        return anuncios

    async def _attach_metafields(
        self, productos: list[dict[str, Any]], headers: dict[str, str]
    ) -> None:
        """Añade los metafields a cada producto, en tandas para no saturar.

        Shopify limita a 2 peticiones por segundo en REST, así que se piden de
        ocho en ocho. Un fallo aquí no invalida el catálogo: el anuncio se queda
        sin esos datos y el asistente dirá que no los tiene.
        """
        settings = self._settings
        base = f"https://{settings.shopify_shop}/admin/api/{settings.shopify_api_version}"

        async def fetch(producto: dict[str, Any]) -> None:
            product_id = producto.get("id")
            if not product_id:
                return
            try:
                response = await self._client.get(
                    f"{base}/products/{product_id}/metafields.json", headers=headers
                )
                response.raise_for_status()
                producto["metafields"] = (response.json() or {}).get("metafields", [])
            except Exception:  # noqa: BLE001
                log.warning("Sin metafields para el producto %s", product_id)

        for i in range(0, len(productos), 8):
            await asyncio.gather(*(fetch(p) for p in productos[i : i + 8]))

    async def _load_api(self) -> list[dict[str, Any]]:
        headers = {}
        if self._settings.catalog_api_token:
            headers["Authorization"] = f"Bearer {self._settings.catalog_api_token}"
        response = await self._client.get(self._settings.catalog_api_url, headers=headers)
        response.raise_for_status()
        return _unwrap(response.json())

    def _load_file(self) -> list[dict[str, Any]]:
        path = Path(self._settings.catalog_file)
        if not path.exists():
            log.warning("No hay catálogo en %s y no hay ni Shopify ni CATALOG_API_URL", path)
            return []
        return _unwrap(json.loads(path.read_text(encoding="utf-8")))


def _shopify_next_page(link_header: str) -> str:
    """Extrae la URL de la siguiente página del header Link de Shopify."""
    for part in link_header.split(","):
        if 'rel="next"' in part:
            match = re.search(r"<([^>]+)>", part)
            if match:
                return match.group(1)
    return ""


def _unwrap(payload: Any) -> list[dict[str, Any]]:
    """Acepta tanto una lista como `{"items": [...]}` / `{"data": [...]}`."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("items", "data", "products", "productos", "anuncios", "results"):
            if isinstance(payload.get(key), list):
                return [item for item in payload[key] if isinstance(item, dict)]
    log.warning("Formato de catálogo no reconocido: %s", type(payload).__name__)
    return []
