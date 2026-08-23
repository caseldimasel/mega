"""Configuración del servicio, leída del entorno.

En Cloud Run los secretos (tokens, API keys) se inyectan como variables de
entorno desde Secret Manager. Ver README.md → Despliegue.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "si", "sí"}


@dataclass(frozen=True)
class Settings:
    # --- WhatsApp Cloud API (Meta) ---
    wa_verify_token: str = field(default_factory=lambda: _env("WHATSAPP_VERIFY_TOKEN"))
    wa_access_token: str = field(default_factory=lambda: _env("WHATSAPP_ACCESS_TOKEN"))
    wa_phone_number_id: str = field(default_factory=lambda: _env("WHATSAPP_PHONE_NUMBER_ID"))
    wa_app_secret: str = field(default_factory=lambda: _env("WHATSAPP_APP_SECRET"))
    wa_graph_version: str = field(default_factory=lambda: _env("WHATSAPP_GRAPH_VERSION", "v21.0"))

    # --- Claude ---
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    model: str = field(default_factory=lambda: _env("CLAUDE_MODEL", "claude-opus-5"))
    max_tokens: int = field(default_factory=lambda: _env_int("CLAUDE_MAX_TOKENS", 2048))
    # low mantiene la respuesta rápida, que en WhatsApp importa. Sube a medium
    # o high si notáis respuestas poco finas en conversaciones complicadas.
    effort: str = field(default_factory=lambda: _env("CLAUDE_EFFORT", "low"))

    # --- Catálogo ---
    # Prioridad: Shopify → CATALOG_API_URL → fichero JSON local.
    shopify_shop: str = field(default_factory=lambda: _env("SHOPIFY_SHOP"))
    shopify_access_token: str = field(default_factory=lambda: _env("SHOPIFY_ACCESS_TOKEN"))
    shopify_api_version: str = field(
        default_factory=lambda: _env("SHOPIFY_API_VERSION", "2024-10")
    )
    shopify_public_domain: str = field(default_factory=lambda: _env("SHOPIFY_PUBLIC_DOMAIN"))
    # Los metafields van en una llamada por producto, así que se activan sólo si
    # ahí es donde tenéis la hoja de características.
    shopify_fetch_metafields: bool = field(
        default_factory=lambda: _env_bool("SHOPIFY_FETCH_METAFIELDS")
    )
    catalog_api_url: str = field(default_factory=lambda: _env("CATALOG_API_URL"))
    catalog_api_token: str = field(default_factory=lambda: _env("CATALOG_API_TOKEN"))
    catalog_file: str = field(default_factory=lambda: _env("CATALOG_FILE", "data/catalog.json"))
    catalog_ttl_seconds: int = field(default_factory=lambda: _env_int("CATALOG_TTL_SECONDS", 300))

    # --- Conversaciones ---
    # Cloud Run puede levantar varias instancias: con memoria, cada instancia
    # tiene su propio historial. Para producción, usar Firestore.
    conversation_backend: str = field(
        default_factory=lambda: _env("CONVERSATION_BACKEND", "memory")
    )
    firestore_collection: str = field(
        default_factory=lambda: _env("FIRESTORE_COLLECTION", "sidonia_wa_conversations")
    )
    # Ventana de servicio de WhatsApp: 24h. No tiene sentido recordar más.
    conversation_ttl_seconds: int = field(
        default_factory=lambda: _env_int("CONVERSATION_TTL_SECONDS", 24 * 3600)
    )
    max_history_turns: int = field(default_factory=lambda: _env_int("MAX_HISTORY_TURNS", 20))

    # --- Aviso a personas ---
    # Números (formato internacional sin '+', p.ej. 34600111222) que reciben
    # aviso cuando el bot escala una conversación.
    handoff_numbers: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            n.strip() for n in _env("HANDOFF_NUMBERS").split(",") if n.strip()
        )
    )
    handoff_template: str = field(default_factory=lambda: _env("HANDOFF_TEMPLATE_NAME"))
    # Minutos que el bot se calla tras escalar, para no pisar al humano.
    handoff_mute_minutes: int = field(default_factory=lambda: _env_int("HANDOFF_MUTE_MINUTES", 60))

    # --- Leads y tareas ---
    # Endpoint opcional del dashboard al que se envían leads, visitas, ofertas
    # y preguntas pendientes. Si está vacío, sólo se avisa por WhatsApp y log.
    leads_webhook_url: str = field(default_factory=lambda: _env("LEADS_WEBHOOK_URL"))
    leads_webhook_token: str = field(default_factory=lambda: _env("LEADS_WEBHOOK_TOKEN"))

    # --- Operación ---
    business_name: str = field(default_factory=lambda: _env("BUSINESS_NAME", "Sidonia"))
    dry_run: bool = field(default_factory=lambda: _env_bool("DRY_RUN"))
    log_level: str = field(default_factory=lambda: _env("LOG_LEVEL", "INFO"))

    def missing_required(self) -> list[str]:
        """Variables sin las que el servicio no puede funcionar en producción."""
        required = {
            "WHATSAPP_VERIFY_TOKEN": self.wa_verify_token,
            "WHATSAPP_ACCESS_TOKEN": self.wa_access_token,
            "WHATSAPP_PHONE_NUMBER_ID": self.wa_phone_number_id,
            "WHATSAPP_APP_SECRET": self.wa_app_secret,
            "ANTHROPIC_API_KEY": self.anthropic_api_key,
        }
        return sorted(name for name, value in required.items() if not value)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
