"""Salida de los eventos comerciales: leads, visitas, ofertas y preguntas.

Cada evento va a dos sitios:

* **WhatsApp del equipo** — el aviso inmediato, para que alguien reaccione.
* **Webhook del dashboard** (opcional) — para que quede registrado y no viva
  sólo en un chat. Si `LEADS_WEBHOOK_URL` no está configurada, se omite.

Un fallo aquí nunca debe impedir que el cliente reciba su respuesta, así que
todo va envuelto en try/except y se registra en el log.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

PRIORIDAD_EMOJI = {"muy_alta": "🔴", "alta": "🟠", "media": "🟡", "baja": "⚪"}


@dataclass
class TeamEvent:
    """Un aviso al equipo, ya montado y listo para enviar."""

    kind: str  # "escalado" | "visita" | "oferta" | "pregunta"
    title: str
    body: str
    payload: dict[str, Any]


def build_events(
    phone: str,
    profile_name: str,
    ficha: dict[str, Any],
    escalate: dict[str, Any] | None,
    visita: dict[str, Any] | None,
    oferta: dict[str, Any] | None,
    pendientes: list[dict[str, Any]],
) -> list[TeamEvent]:
    """Convierte el resultado de un turno en los avisos que hay que mandar."""
    cliente = _bloque_cliente(phone, profile_name, ficha)
    eventos: list[TeamEvent] = []

    if oferta:
        importe = oferta.get("importe")
        cierra = " · LISTO PARA CERRAR" if oferta.get("listo_para_cerrar") else ""
        eventos.append(
            TeamEvent(
                kind="oferta",
                title=f"💰 OFERTA sobre {oferta.get('anuncio_ref', '—')}{cierra}",
                body="\n".join(
                    [
                        f"Importe ofrecido: {_euros(importe)}",
                        f"Condiciones: {oferta.get('condiciones') or '—'}",
                        cliente,
                    ]
                ),
                payload={"tipo": "oferta", "telefono": phone, "ficha": ficha, **oferta},
            )
        )

    if visita:
        eventos.append(
            TeamEvent(
                kind="visita",
                title=f"📅 VISITA solicitada — {visita.get('anuncio_ref', '—')}",
                body="\n".join(
                    [
                        f"Día propuesto: {visita.get('fecha_propuesta') or '—'}",
                        f"Hora propuesta: {visita.get('hora_propuesta') or 'sin concretar'}",
                        "Sin confirmar: hay que coordinar con el propietario.",
                        cliente,
                    ]
                ),
                payload={"tipo": "visita", "telefono": phone, "ficha": ficha, **visita},
            )
        )

    if escalate:
        eventos.append(
            TeamEvent(
                kind="escalado",
                title=f"🔔 ATENCIÓN HUMANA — {escalate.get('motivo', 'otro')}",
                body="\n".join(
                    [
                        escalate.get("resumen", "—"),
                        "El bot ha dejado de responder a este cliente.",
                        cliente,
                    ]
                ),
                payload={"tipo": "escalado", "telefono": phone, "ficha": ficha, **escalate},
            )
        )

    for pendiente in pendientes:
        eventos.append(
            TeamEvent(
                kind="pregunta",
                title=f"❓ CONSULTAR AL PROPIETARIO — {pendiente.get('anuncio_ref', '—')}",
                body="\n".join(
                    [
                        pendiente.get("pregunta", "—"),
                        "El cliente espera respuesta.",
                        cliente,
                    ]
                ),
                payload={"tipo": "pregunta", "telefono": phone, "ficha": ficha, **pendiente},
            )
        )

    return eventos


def _bloque_cliente(phone: str, profile_name: str, ficha: dict[str, Any]) -> str:
    marca = PRIORIDAD_EMOJI.get(str(ficha.get("lead_score", "")), "")
    lineas = [
        "—",
        f"Cliente: {profile_name or ficha.get('nombre') or '—'} (+{phone})",
    ]
    for campo, etiqueta in (
        ("tipo_cliente", "Tipo"),
        ("activo", "Activo"),
        ("ubicacion", "Ubicación"),
        ("precio_estimado", "Precio"),
        ("plazo", "Plazo"),
        ("email", "Email"),
        ("notas", "Notas"),
    ):
        valor = ficha.get(campo)
        if valor not in (None, ""):
            valor = _euros(valor) if campo == "precio_estimado" else valor
            lineas.append(f"{etiqueta}: {valor}")
    if ficha.get("lead_score"):
        lineas.append(f"Prioridad: {marca} {ficha['lead_score']}")
    lineas.append(f"Abrir chat: https://wa.me/{phone}")
    return "\n".join(lineas)


def _euros(value: Any) -> str:
    try:
        return f"{float(value):,.0f} €".replace(",", ".")
    except (TypeError, ValueError):
        return str(value or "—")


class LeadSink:
    """Envía los eventos al dashboard, si hay webhook configurado."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.AsyncClient(timeout=10.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def push(self, event: TeamEvent) -> None:
        if not self._settings.leads_webhook_url:
            log.info("[lead:%s] %s | %s", event.kind, event.title, event.payload)
            return
        headers = {}
        if self._settings.leads_webhook_token:
            headers["Authorization"] = f"Bearer {self._settings.leads_webhook_token}"
        try:
            response = await self._client.post(
                self._settings.leads_webhook_url, json=event.payload, headers=headers
            )
            response.raise_for_status()
        except Exception:  # noqa: BLE001 - nunca debe romper la respuesta al cliente
            log.exception("No se pudo enviar el evento %s al dashboard", event.kind)
