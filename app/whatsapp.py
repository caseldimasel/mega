"""Cliente de la WhatsApp Cloud API (Meta) y parseo de webhooks.

Docs: https://developers.facebook.com/docs/whatsapp/cloud-api
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Any, Iterator

import httpx

from .config import Settings

log = logging.getLogger(__name__)

# Límite duro de la API para un mensaje de texto.
MAX_TEXT_LEN = 4096


@dataclass(frozen=True)
class InboundMessage:
    """Un mensaje entrante ya normalizado."""

    message_id: str
    from_number: str  # formato internacional sin '+', p.ej. "34600111222"
    profile_name: str
    kind: str  # "text" | "interactive" | "audio" | "image" | ...
    text: str  # vacío para tipos que no traen texto utilizable


def verify_signature(app_secret: str, raw_body: bytes, header: str | None) -> bool:
    """Valida la cabecera X-Hub-Signature-256 que envía Meta.

    Sin esto, cualquiera que conozca la URL puede inyectar mensajes falsos.
    """
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256=") :])


def parse_inbound(payload: dict[str, Any]) -> Iterator[InboundMessage]:
    """Extrae los mensajes de usuario de un webhook.

    Un webhook puede traer varias entries/changes, y también eventos que no son
    mensajes (statuses de entrega, por ejemplo), que aquí se ignoran.
    """
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            value = change.get("value") or {}
            contacts = {
                c.get("wa_id"): (c.get("profile") or {}).get("name", "")
                for c in value.get("contacts", []) or []
            }
            for msg in value.get("messages", []) or []:
                kind = msg.get("type", "")
                from_number = msg.get("from", "")
                yield InboundMessage(
                    message_id=msg.get("id", ""),
                    from_number=from_number,
                    profile_name=contacts.get(from_number, ""),
                    kind=kind,
                    text=_extract_text(msg, kind),
                )


def _extract_text(msg: dict[str, Any], kind: str) -> str:
    if kind == "text":
        return (msg.get("text") or {}).get("body", "").strip()
    if kind == "interactive":
        interactive = msg.get("interactive") or {}
        for key in ("button_reply", "list_reply"):
            if key in interactive:
                return (interactive[key] or {}).get("title", "").strip()
    if kind == "button":
        return (msg.get("button") or {}).get("text", "").strip()
    return ""


def split_message(text: str, limit: int = MAX_TEXT_LEN) -> list[str]:
    """Parte un texto largo respetando párrafos, para no superar el límite."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []

    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        # Un solo párrafo más largo que el límite: corte duro.
        while len(paragraph) > limit:
            chunks.append(paragraph[:limit])
            paragraph = paragraph[limit:]
        current = paragraph
    if current:
        chunks.append(current)
    return chunks


class WhatsAppClient:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.AsyncClient(timeout=20.0)
        self._base = (
            f"https://graph.facebook.com/{settings.wa_graph_version}"
            f"/{settings.wa_phone_number_id}"
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send_text(self, to: str, body: str) -> None:
        """Envía un texto, troceándolo si excede el límite de WhatsApp."""
        for chunk in split_message(body):
            await self._post(
                {
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": to,
                    "type": "text",
                    "text": {"preview_url": True, "body": chunk},
                }
            )

    async def mark_read(self, message_id: str, typing: bool = True) -> None:
        """Marca como leído y, opcionalmente, muestra 'escribiendo…'.

        Es cosmético: si falla, no debe romper la respuesta.
        """
        payload: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
        }
        if typing:
            payload["typing_indicator"] = {"type": "text"}
        try:
            await self._post(payload)
        except httpx.HTTPError as exc:
            log.warning("No se pudo marcar como leído %s: %s", message_id, exc)

    async def send_template(self, to: str, name: str, language: str = "es") -> None:
        """Envía una plantilla aprobada.

        Necesario para escribir a alguien fuera de la ventana de 24h (por
        ejemplo, avisar a un comercial que no ha escrito al bot hoy).
        """
        await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "template",
                "template": {"name": name, "language": {"code": language}},
            }
        )

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._settings.dry_run:
            log.info("[DRY_RUN] POST %s/messages %s", self._base, payload)
            return {"dry_run": True}

        response = await self._client.post(
            f"{self._base}/messages",
            json=payload,
            headers={"Authorization": f"Bearer {self._settings.wa_access_token}"},
        )
        if response.status_code >= 400:
            # El cuerpo de error de Meta explica el motivo real (token caducado,
            # fuera de ventana de 24h, número no registrado...). Merece log.
            log.error("Error de la Cloud API (%s): %s", response.status_code, response.text)
            response.raise_for_status()
        return response.json()
