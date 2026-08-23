"""Historial de conversación por número de teléfono.

La Messages API no tiene estado: hay que reenviar el historial en cada turno.
Dos backends:

* `memory` — un dict en el proceso. Vale para pruebas y para una única
  instancia. Cloud Run puede escalar a varias y entonces cada una tendría un
  historial distinto, así que no es apto para producción con tráfico.
* `firestore` — persistente y compartido entre instancias.

También guarda el "silencio" tras escalar a un humano, para que el bot no se
meta en medio de una conversación que ya lleva una persona.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import Settings

log = logging.getLogger(__name__)


@dataclass
class Conversation:
    phone: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)
    muted_until: float = 0.0
    seen_message_ids: list[str] = field(default_factory=list)
    # Variables del cliente (tipo_cliente, activo, ubicación, precio, lead_score…).
    # Sobreviven al recorte del historial: es lo que evita repetir preguntas
    # cuando la conversación se alarga.
    ficha: dict[str, Any] = field(default_factory=dict)

    def is_muted(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.muted_until

    def trim(self, max_turns: int) -> None:
        """Conserva los últimos turnos, sin partir pares tool_use/tool_result.

        Cortar entre un `tool_use` y su `tool_result` produce un 400 de la API,
        así que el corte se mueve hacia atrás hasta un mensaje de usuario que no
        sea una respuesta de herramienta.
        """
        if len(self.messages) <= max_turns:
            return
        cut = len(self.messages) - max_turns
        while cut < len(self.messages) and not _is_plain_user_message(self.messages[cut]):
            cut += 1
        if cut < len(self.messages):
            self.messages = self.messages[cut:]
        else:
            self.messages = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "phone": self.phone,
            "messages": self.messages,
            "updated_at": self.updated_at,
            "muted_until": self.muted_until,
            "seen_message_ids": self.seen_message_ids[-50:],
            "ficha": self.ficha,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Conversation":
        return cls(
            phone=data.get("phone", ""),
            messages=data.get("messages", []) or [],
            updated_at=data.get("updated_at", time.time()),
            muted_until=data.get("muted_until", 0.0),
            seen_message_ids=data.get("seen_message_ids", []) or [],
            ficha=data.get("ficha", {}) or {},
        )


def _is_plain_user_message(message: dict[str, Any]) -> bool:
    """True si es un mensaje de usuario normal (no un bloque de tool_result)."""
    if message.get("role") != "user":
        return False
    content = message.get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return not any(
            isinstance(block, dict) and block.get("type") == "tool_result" for block in content
        )
    return False


class ConversationStore(Protocol):
    async def get(self, phone: str) -> Conversation: ...
    async def save(self, conversation: Conversation) -> None: ...


class MemoryStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._data: dict[str, Conversation] = {}

    async def get(self, phone: str) -> Conversation:
        conversation = self._data.get(phone)
        if conversation is None:
            return Conversation(phone=phone)
        if time.time() - conversation.updated_at > self._settings.conversation_ttl_seconds:
            # El hilo caduca, pero la ficha no: que el cliente tiene un Roma en
            # Madrid sigue siendo cierto la semana que viene.
            conversation = Conversation(
                phone=phone, muted_until=conversation.muted_until, ficha=conversation.ficha
            )
            self._data[phone] = conversation
        return conversation

    async def save(self, conversation: Conversation) -> None:
        conversation.updated_at = time.time()
        conversation.trim(self._settings.max_history_turns)
        self._data[conversation.phone] = conversation


class FirestoreStore:
    def __init__(self, settings: Settings) -> None:
        from google.cloud import firestore  # import perezoso: sólo si se usa

        self._settings = settings
        self._collection = firestore.AsyncClient().collection(settings.firestore_collection)

    async def get(self, phone: str) -> Conversation:
        snapshot = await self._collection.document(phone).get()
        if not snapshot.exists:
            return Conversation(phone=phone)
        conversation = Conversation.from_dict(snapshot.to_dict() or {})
        conversation.phone = phone
        if time.time() - conversation.updated_at > self._settings.conversation_ttl_seconds:
            return Conversation(
                phone=phone, muted_until=conversation.muted_until, ficha=conversation.ficha
            )
        return conversation

    async def save(self, conversation: Conversation) -> None:
        conversation.updated_at = time.time()
        conversation.trim(self._settings.max_history_turns)
        await self._collection.document(conversation.phone).set(conversation.to_dict())


def build_store(settings: Settings) -> ConversationStore:
    if settings.conversation_backend == "firestore":
        try:
            return FirestoreStore(settings)
        except Exception as exc:  # noqa: BLE001
            log.exception("Firestore no disponible, se usa memoria: %s", exc)
    return MemoryStore(settings)
