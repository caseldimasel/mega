#!/usr/bin/env python3
"""Comprueba que todo está listo ANTES de desplegar.

Valida de verdad contra cada servicio — no se limita a mirar si las variables
existen — y enseña lo que el asistente vería. Un despliegue que falla en
producción se depura leyendo logs de Cloud Run; esto se depura en diez
segundos.

    python scripts/preflight.py                 # comprueba todo
    python scripts/preflight.py --anuncio REF-12  # además, vuelca esa ficha

Salida distinta de cero si hay algo que impediría funcionar.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, FALLA, AVISO, INFO = "  ✅", "  ❌", "  ⚠️ ", "  ·"

_fallos: list[str] = []
_avisos: list[str] = []


def titulo(texto: str) -> None:
    print(f"\n{texto}\n{'─' * len(texto)}")


def ok(texto: str) -> None:
    print(f"{OK} {texto}")


def falla(texto: str) -> None:
    print(f"{FALLA} {texto}")
    _fallos.append(texto)


def aviso(texto: str) -> None:
    print(f"{AVISO} {texto}")
    _avisos.append(texto)


def info(texto: str) -> None:
    print(f"{INFO} {texto}")


def cargar_env() -> None:
    """Lee un .env si existe, sin depender de python-dotenv."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        clave, _, valor = line.partition("=")
        os.environ.setdefault(clave.strip(), valor.strip().strip("'\""))
    info(f"Cargado {env}")


# ---------------------------------------------------------------------------


def comprobar_config(settings) -> None:
    titulo("1. Configuración")

    faltan = settings.missing_required()
    if faltan:
        falla(f"Faltan variables obligatorias: {', '.join(faltan)}")
    else:
        ok("Todas las variables obligatorias están definidas")

    if settings.dry_run:
        aviso("DRY_RUN=true — no se enviará ningún mensaje real a WhatsApp")

    if not settings.handoff_numbers:
        aviso("HANDOFF_NUMBERS vacío: nadie recibirá los avisos de leads y visitas")
    else:
        malos = [n for n in settings.handoff_numbers if not n.isdigit()]
        for numero in malos:
            falla(f"HANDOFF_NUMBERS: «{numero}» debe ser sólo dígitos, sin '+' ni espacios")
        if not malos:
            ok(f"Avisos al equipo a: {', '.join(settings.handoff_numbers)}")

    if settings.conversation_backend == "memory":
        aviso(
            "CONVERSATION_BACKEND=memory: vale para probar, pero en Cloud Run con "
            "varias instancias el asistente parecerá desmemoriado. Usa firestore."
        )
    else:
        ok(f"Historial en {settings.conversation_backend}")

    if not settings.leads_webhook_url:
        info("LEADS_WEBHOOK_URL sin definir: los leads irán sólo por WhatsApp y al log")


def comprobar_conocimiento(settings) -> None:
    from app.knowledge import KNOWLEDGE_DIR, load_knowledge, unfilled_placeholders

    titulo("2. Base de conocimiento")

    texto = load_knowledge()
    if not texto:
        falla(f"No se ha cargado nada de {KNOWLEDGE_DIR}")
        return

    ficheros = sorted(KNOWLEDGE_DIR.glob("*.md"))
    ok(f"{len(ficheros)} ficheros, {len(texto):,} caracteres".replace(",", "."))

    huecos = unfilled_placeholders(texto)
    if huecos:
        aviso(f"{huecos} huecos «<<…>>» sin rellenar — el asistente dirá que no lo sabe")
        for fichero in ficheros:
            n = fichero.read_text(encoding="utf-8").count("<<")
            if n:
                info(f"{fichero.name}: {n}")
    else:
        ok("Sin huecos pendientes")


async def comprobar_whatsapp(settings) -> None:
    import httpx

    titulo("3. WhatsApp Cloud API (Meta)")

    if not (settings.wa_access_token and settings.wa_phone_number_id):
        # Ya está contado como fallo en el bloque de configuración; repetirlo
        # aquí sólo ensucia el resumen.
        info("Omitido: faltan las credenciales de Meta")
        return

    url = (
        f"https://graph.facebook.com/{settings.wa_graph_version}"
        f"/{settings.wa_phone_number_id}"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.get(
                url,
                params={"fields": "display_phone_number,verified_name,quality_rating"},
                headers={"Authorization": f"Bearer {settings.wa_access_token}"},
            )
        except httpx.HTTPError as exc:
            falla(f"No se pudo conectar con Meta: {exc}")
            return

    if response.status_code == 200:
        datos = response.json()
        ok(f"Número: {datos.get('display_phone_number', '?')} ({datos.get('verified_name', '?')})")
        calidad = datos.get("quality_rating")
        if calidad and calidad.upper() not in {"GREEN", "UNKNOWN"}:
            aviso(f"Calidad del número: {calidad} — Meta puede limitar los envíos")
        return

    error = (response.json() or {}).get("error", {}) if response.text else {}
    mensaje = error.get("message", response.text[:200])
    falla(f"Meta responde {response.status_code}: {mensaje}")
    if response.status_code == 401 or "expired" in mensaje.lower():
        info(
            "Suele ser el token temporal de 24 h. Hace falta el de usuario de "
            "sistema (Business Settings → Usuarios de sistema)."
        )


async def comprobar_catalogo(settings, ref: str | None) -> None:
    from app.catalog import CatalogService

    titulo("4. Catálogo")

    catalogo = CatalogService(settings)
    try:
        anuncios = await catalogo.get_all()

        if not anuncios:
            falla(f"El catálogo ({catalogo.source}) no ha devuelto ningún anuncio")
            if catalogo.source == "shopify":
                info("Revisa SHOPIFY_ACCESS_TOKEN y que la app tenga el scope read_products")
            return

        disponibles = [a for a in anuncios if a.disponible]
        ok(f"Origen: {catalogo.source} — {len(anuncios)} anuncios, {len(disponibles)} disponibles")

        por_categoria: dict[str, int] = {}
        for anuncio in disponibles:
            por_categoria[anuncio.category] = por_categoria.get(anuncio.category, 0) + 1
        info("Por categoría: " + ", ".join(f"{k}: {v}" for k, v in sorted(por_categoria.items())))

        if por_categoria.get("otro"):
            aviso(
                f"{por_categoria['otro']} anuncios sin categoría reconocida. Revisa el "
                "product_type en Shopify (Coches / Embarcaciones / Propiedades)."
            )

        # Lo importante: cuánta información real tiene el asistente para responder.
        _calidad_de_los_datos(disponibles)

        if ref:
            titulo(f"   Ficha de «{ref}», tal y como la ve el asistente")
            anuncio = await catalogo.get(ref)
            if anuncio is None:
                falla(f"No se ha encontrado ningún anuncio con la referencia «{ref}»")
            else:
                print(anuncio.as_prompt_detail())
    finally:
        await catalogo.aclose()


def _calidad_de_los_datos(anuncios) -> None:
    total = len(anuncios)
    sin_precio = sum(1 for a in anuncios if a.price is None)
    sin_anio = sum(1 for a in anuncios if not a.year)
    sin_ubicacion = sum(1 for a in anuncios if not a.location)
    sin_url = sum(1 for a in anuncios if not a.url)
    sin_datos = sum(1 for a in anuncios if not a.details and len(a.description) < 120)
    medias = sum(len(a.details) for a in anuncios) / total if total else 0

    info(f"Datos por anuncio (media): {medias:.1f} características + descripción")

    for etiqueta, cuantos, consejo in (
        ("precio", sin_precio, "revisa el precio de la variante en Shopify"),
        ("año", sin_anio, "añade la etiqueta «año:2022» o una línea «Año: 2022» en la descripción"),
        ("ubicación", sin_ubicacion, "añade la etiqueta «ubicacion:Madrid»"),
        ("URL", sin_url, "define SHOPIFY_PUBLIC_DOMAIN"),
    ):
        if cuantos:
            proporcion = cuantos / total
            texto = f"{cuantos}/{total} anuncios sin {etiqueta} — {consejo}"
            aviso(texto) if proporcion > 0.25 else info(texto)

    if sin_datos:
        aviso(
            f"{sin_datos}/{total} anuncios casi sin información: el asistente no podrá "
            "responder mucho más que el precio. Son los que conviene completar primero."
        )


async def comprobar_claude(settings) -> None:
    import anthropic

    titulo("5. Claude (Anthropic)")

    if not settings.anthropic_api_key:
        info("Omitido: falta ANTHROPIC_API_KEY")
        return

    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    try:
        response = await client.messages.create(
            model=settings.model,
            max_tokens=64,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": "Responde únicamente: OK"}],
        )
        usados = response.usage.input_tokens + response.usage.output_tokens
        ok(f"Modelo {settings.model} responde correctamente ({usados} tokens)")
    except anthropic.AuthenticationError:
        falla("La API key no es válida")
    except anthropic.PermissionDeniedError:
        falla("La API key no tiene permisos, o falta saldo en la cuenta")
    except anthropic.NotFoundError:
        falla(f"El modelo «{settings.model}» no existe o no está disponible para esta cuenta")
    except anthropic.APIStatusError as exc:
        falla(f"Anthropic responde {exc.status_code}: {exc.message}")
    except anthropic.APIConnectionError as exc:
        falla(f"No se pudo conectar con Anthropic: {exc}")
    finally:
        await client.close()


def comprobar_prompt(settings) -> None:
    from app.knowledge import load_knowledge
    from app.prompt import SYSTEM_PROMPT
    from app.tools import TOOLS

    titulo("6. Prompt y herramientas")

    texto = SYSTEM_PROMPT.format(business=settings.business_name, knowledge=load_knowledge())
    # ~4 caracteres por token es suficiente para saber el orden de magnitud.
    tokens = len(texto) // 4
    ok(f"Prompt maestro: {len(texto):,} caracteres (~{tokens:,} tokens)".replace(",", "."))
    ok(f"{len(TOOLS)} herramientas: {', '.join(t['name'] for t in TOOLS)}")

    if tokens > 20000:
        aviso("El prompt es muy largo; encarece cada mensaje pese a la caché")


# ---------------------------------------------------------------------------


async def main() -> int:
    parser = argparse.ArgumentParser(description="Comprobaciones previas al despliegue")
    parser.add_argument(
        "--anuncio",
        metavar="REF",
        help="Vuelca la ficha completa de un anuncio, tal y como la ve el asistente",
    )
    args = parser.parse_args()

    print("Comprobaciones previas — Sidonia WhatsApp")
    cargar_env()

    from app.config import get_settings

    settings = get_settings()

    comprobar_config(settings)
    comprobar_conocimiento(settings)
    await comprobar_whatsapp(settings)
    await comprobar_catalogo(settings, args.anuncio)
    await comprobar_claude(settings)
    comprobar_prompt(settings)

    titulo("Resumen")
    if _fallos:
        print(f"{FALLA} {len(_fallos)} problema(s) que impiden funcionar:")
        for fallo in _fallos:
            print(f"      - {fallo}")
    if _avisos:
        print(f"{AVISO} {len(_avisos)} aviso(s) — funciona, pero conviene revisarlos")
    if not _fallos and not _avisos:
        print(f"{OK} Todo listo. Puedes desplegar con ./scripts/deploy.sh")
    elif not _fallos:
        print(f"{OK} Nada impide desplegar.")

    return 1 if _fallos else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
