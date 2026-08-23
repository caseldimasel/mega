"""Servicio HTTP: webhook de WhatsApp → Claude → respuesta.

Meta reintenta el webhook si no recibe un 200 rápido, así que el endpoint
contesta al instante y hace el trabajo en segundo plano. Si respondiéramos
después de llamar al modelo, un turno lento provocaría reintentos y el cliente
recibiría la misma respuesta varias veces.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Request, Response

from .agent import Agent, AgentResult
from .catalog import CatalogService
from .config import get_settings
from .conversations import ConversationStore, build_store
from .knowledge import unfilled_placeholders
from .leads import LeadSink, build_events
from .whatsapp import InboundMessage, WhatsAppClient, parse_inbound, verify_signature

log = logging.getLogger(__name__)

# Un mensaje que no es texto (audio, foto, ubicación) recibe esto y ahí queda:
# el bot no transcribe ni interpreta adjuntos.
UNSUPPORTED_REPLY = (
    "De momento sólo puedo leer mensajes de texto. Si me lo cuentas escrito te "
    "ayudo enseguida, y si lo prefieres te contacta alguien del equipo."
)


class Services:
    """Objetos de larga vida, creados una vez por instancia de Cloud Run."""

    whatsapp: WhatsAppClient
    catalog: CatalogService
    agent: Agent
    store: ConversationStore
    leads: LeadSink
    # Evita procesar dos veces el mismo mensaje cuando Meta reintenta.
    seen: dict[str, float]
    locks: dict[str, asyncio.Lock]


services = Services()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    missing = settings.missing_required()
    if missing:
        # No abortamos: así /health sigue respondiendo y se ve qué falta.
        log.error("Faltan variables de entorno obligatorias: %s", ", ".join(missing))

    services.whatsapp = WhatsAppClient(settings)
    services.catalog = CatalogService(settings)
    services.agent = Agent(settings, services.catalog)
    services.store = build_store(settings)
    services.leads = LeadSink(settings)
    services.seen = {}
    services.locks = {}

    huecos = unfilled_placeholders(services.agent.knowledge)
    if huecos:
        log.warning(
            "La base de conocimiento tiene %d huecos sin rellenar. El asistente dirá "
            "que lo confirma el equipo hasta que los completéis.",
            huecos,
        )

    yield

    await services.whatsapp.aclose()
    await services.catalog.aclose()
    await services.leads.aclose()


app = FastAPI(title="Sidonia — Asistente comercial de WhatsApp", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "config_faltante": settings.missing_required(),
        "huecos_sin_rellenar": unfilled_placeholders(services.agent.knowledge),
        "catalogo": services.catalog.source,
        "anuncios": len(await services.catalog.get_all()),
        "modelo": settings.model,
        "dry_run": settings.dry_run,
    }


@app.get("/webhook")
async def verify(request: Request) -> Response:
    """Verificación del webhook: Meta la llama una vez al configurarlo."""
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == (
        get_settings().wa_verify_token
    ):
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    log.warning("Verificación de webhook rechazada")
    return Response(status_code=403, content="forbidden")


@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks) -> Response:
    settings = get_settings()
    raw = await request.body()

    if not verify_signature(
        settings.wa_app_secret, raw, request.headers.get("x-hub-signature-256")
    ):
        log.warning("Firma del webhook inválida — petición descartada")
        return Response(status_code=403, content="invalid signature")

    try:
        payload = await request.json()
    except ValueError:
        log.warning("Webhook con cuerpo no-JSON")
        return Response(status_code=200, content="ok")

    for message in parse_inbound(payload):
        if _already_seen(message.message_id):
            log.info("Mensaje repetido %s ignorado", message.message_id)
            continue
        background.add_task(handle_message, message)

    # 200 inmediato: el trabajo real va en background.
    return Response(status_code=200, content="ok")


def _already_seen(message_id: str, ttl: float = 3600.0) -> bool:
    """Deduplica por id de mensaje, con limpieza perezosa de los caducados."""
    if not message_id:
        return False
    now = time.time()
    if len(services.seen) > 1000:
        services.seen = {k: v for k, v in services.seen.items() if now - v < ttl}
    if message_id in services.seen and now - services.seen[message_id] < ttl:
        return True
    services.seen[message_id] = now
    return False


async def handle_message(message: InboundMessage) -> None:
    """Procesa un mensaje entrante. Nunca debe lanzar: corre en background."""
    try:
        await _handle_message(message)
    except Exception:  # noqa: BLE001
        log.exception("Fallo procesando el mensaje %s", message.message_id)


async def _handle_message(message: InboundMessage) -> None:
    settings = get_settings()

    # Un lock por número: si alguien manda tres mensajes seguidos, se procesan
    # en orden y comparten historial en lugar de pisarse.
    if len(services.locks) > 5000:
        services.locks = {k: v for k, v in services.locks.items() if v.locked()}
    lock = services.locks.setdefault(message.from_number, asyncio.Lock())

    async with lock:
        conversation = await services.store.get(message.from_number)

        if conversation.is_muted():
            log.info("%s está atendido por una persona — el bot calla", message.from_number)
            return

        await services.whatsapp.mark_read(message.message_id)

        if message.kind not in {"text", "interactive", "button"} or not message.text:
            await services.whatsapp.send_text(message.from_number, UNSUPPORTED_REPLY)
            return

        result = await services.agent.respond(
            history=conversation.messages,
            user_text=message.text,
            ficha=conversation.ficha,
            profile_name=message.profile_name,
        )

        conversation.messages = result.messages
        conversation.ficha = result.ficha
        # Sólo un escalado silencia al bot. Una visita o una pregunta pendiente
        # las gestiona el equipo en paralelo, y mientras tanto el asistente
        # puede seguir resolviendo dudas.
        if result.escalate:
            conversation.muted_until = time.time() + settings.handoff_mute_minutes * 60
        await services.store.save(conversation)

        await services.whatsapp.send_text(message.from_number, result.reply)

        if result.needs_team:
            await _notify_team(message, result)


async def _notify_team(message: InboundMessage, result: AgentResult) -> None:
    """Avisa al equipo por WhatsApp y registra el evento en el dashboard."""
    settings = get_settings()

    events = build_events(
        phone=message.from_number,
        profile_name=message.profile_name,
        ficha=result.ficha,
        escalate=result.escalate,
        visita=result.visita,
        oferta=result.oferta,
        pendientes=result.pendientes,
    )

    for event in events:
        await services.leads.push(event)

        if not settings.handoff_numbers:
            log.warning("Evento %s sin HANDOFF_NUMBERS configurado", event.kind)
            continue

        body = f"{event.title}\n\n{event.body}"
        for number in settings.handoff_numbers:
            try:
                await services.whatsapp.send_text(number, body)
            except Exception:  # noqa: BLE001
                # Fuera de la ventana de 24 h sólo entran plantillas aprobadas.
                log.exception("No se pudo avisar a %s por texto libre", number)
                if settings.handoff_template:
                    try:
                        await services.whatsapp.send_template(number, settings.handoff_template)
                    except Exception:  # noqa: BLE001
                        log.exception("Tampoco se pudo enviar la plantilla a %s", number)
