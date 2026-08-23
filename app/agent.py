"""El cerebro del bot: Claude + prompt maestro + catálogo en vivo.

Bucle de herramientas manual (no el tool runner beta) porque casi todas las
herramientas tienen efectos secundarios propios del servicio — avisar al
equipo, crear una tarea, actualizar la ficha del lead — y conviene verlos
explícitos en un sitio.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import anthropic

from .catalog import CatalogService
from .config import Settings
from .knowledge import load_knowledge
from .prompt import SYSTEM_PROMPT
from .tools import TOOLS

log = logging.getLogger(__name__)

# Si el modelo falla, el cliente recibe esto en vez de silencio.
FALLBACK_REPLY = (
    "Perdona, ahora mismo no puedo responderte. Escríbeme en unos minutos y lo "
    "vemos, o si lo prefieres te contacta alguien del equipo."
)

MAX_TOOL_ITERATIONS = 8

# Campos de la ficha del lead. El modelo envía sólo los que conoce.
FICHA_FIELDS = (
    "tipo_cliente", "intencion", "categoria", "anuncio_ref", "activo", "ubicacion",
    "anio", "kilometraje", "eslora", "superficie", "habitaciones", "precio_estimado",
    "nombre", "email", "plazo", "lead_score", "notas",
)


@dataclass
class AgentResult:
    """Todo lo que sale de un turno: la respuesta y lo que hay que hacer con ella."""

    reply: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    ficha: dict[str, Any] = field(default_factory=dict)
    escalate: dict[str, Any] | None = None
    visita: dict[str, Any] | None = None
    oferta: dict[str, Any] | None = None
    pendientes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def needs_team(self) -> bool:
        return bool(self.escalate or self.visita or self.oferta or self.pendientes)


class Agent:
    def __init__(
        self,
        settings: Settings,
        catalog: CatalogService,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._client = client or anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        # El conocimiento se lee una vez al arrancar: es lo que hace que el
        # prefijo del prompt sea idéntico en cada petición y la caché funcione.
        self._knowledge = load_knowledge()
        self._system_static = SYSTEM_PROMPT.format(
            business=settings.business_name, knowledge=self._knowledge
        )

    @property
    def knowledge(self) -> str:
        return self._knowledge

    async def respond(
        self,
        history: list[dict[str, Any]],
        user_text: str,
        ficha: dict[str, Any] | None = None,
        profile_name: str = "",
    ) -> AgentResult:
        """Un turno completo: mensaje del cliente → respuesta lista para enviar."""
        messages = list(history)
        messages.append({"role": "user", "content": user_text})

        result = AgentResult(reply="", messages=messages, ficha=dict(ficha or {}))

        try:
            system = await self._build_system(result.ficha, profile_name)
        except Exception:  # noqa: BLE001
            log.exception("Fallo montando el system prompt")
            system = [{"type": "text", "text": self._system_static}]

        for _ in range(MAX_TOOL_ITERATIONS):
            try:
                response = await self._client.messages.create(
                    model=self._settings.model,
                    max_tokens=self._settings.max_tokens,
                    system=system,
                    messages=messages,
                    tools=TOOLS,
                    thinking={"type": "adaptive"},
                    output_config={"effort": self._settings.effort},
                )
            except anthropic.APIStatusError as exc:
                log.error("Error de la API de Claude (%s): %s", exc.status_code, exc.message)
                result.reply = FALLBACK_REPLY
                return result
            except anthropic.APIConnectionError:
                log.exception("Sin conexión con la API de Claude")
                result.reply = FALLBACK_REPLY
                return result

            # A dict, no objetos del SDK: el historial se persiste (Firestore) y
            # tiene que ser serializable. Los bloques de pensamiento se devuelven
            # tal cual, como pide la API al continuar con el mismo modelo.
            messages.append(
                {
                    "role": "assistant",
                    "content": [
                        block.model_dump(mode="json", exclude_none=True)
                        for block in response.content
                    ],
                }
            )

            if response.stop_reason == "refusal":
                log.warning("Turno rechazado por el clasificador de seguridad")
                result.reply = FALLBACK_REPLY
                return result

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                result.reply = "\n\n".join(
                    b.text.strip() for b in response.content if b.type == "text" and b.text.strip()
                )
                break

            tool_results = []
            for block in tool_uses:
                content = await self._run_tool(block.name, dict(block.input), result)
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": content}
                )
            messages.append({"role": "user", "content": tool_results})
        else:
            log.warning("Se agotaron las iteraciones de herramientas sin respuesta final")

        if not result.reply:
            result.reply = FALLBACK_REPLY
        return result

    async def _build_system(
        self, ficha: dict[str, Any], profile_name: str
    ) -> list[dict[str, Any]]:
        """System prompt en dos bloques: estable (cacheado) + volátil.

        El `cache_control` cierra el bloque estable, así que la fecha, el
        resumen del catálogo y la ficha del cliente quedan fuera de la caché y
        no la invalidan al cambiar.
        """
        volatile = [f"Fecha de hoy: {date.today().isoformat()}.", await self._catalog.summary()]
        if profile_name:
            volatile.append(f"El cliente aparece en WhatsApp como «{profile_name}».")

        if ficha:
            conocido = "\n".join(f"- {k}: {v}" for k, v in ficha.items() if v not in (None, ""))
            volatile.append(
                "Lo que ya sabes de este cliente (NO se lo vuelvas a preguntar):\n" + conocido
            )
        else:
            volatile.append("Aún no sabes nada de este cliente.")

        return [
            {
                "type": "text",
                "text": self._system_static,
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": "\n\n".join(volatile)},
        ]

    async def _run_tool(self, name: str, args: dict[str, Any], result: AgentResult) -> str:
        log.info("Herramienta %s(%s)", name, args)

        if name == "buscar_anuncios":
            anuncios = await self._catalog.search(
                category=args.get("categoria"),
                query=args.get("consulta", "") or "",
                max_price=args.get("precio_maximo"),
                include_unavailable=bool(args.get("incluir_no_disponibles")),
            )
            if not anuncios:
                return (
                    "Sin resultados. No hay ningún anuncio publicado que encaje. Ofrécele "
                    "tomar nota de lo que busca para avisarle cuando entre algo así."
                )
            return "\n".join(a.as_prompt_line() for a in anuncios)

        if name == "ver_anuncio":
            anuncio = await self._catalog.get(args.get("referencia", ""))
            if anuncio is None:
                return (
                    "No existe ningún anuncio con esa referencia. Comprueba la referencia "
                    "con `buscar_anuncios` antes de dar ningún dato al cliente."
                )
            return anuncio.as_prompt_detail()

        if name == "actualizar_ficha":
            nuevos = {k: v for k, v in args.items() if k in FICHA_FIELDS and v not in (None, "")}
            result.ficha.update(nuevos)
            return f"Ficha actualizada: {', '.join(nuevos) or 'sin cambios'}."

        if name == "anotar_pregunta_pendiente":
            result.pendientes.append(args)
            return (
                "Pregunta anotada para que el equipo la consulte. Confírmale al cliente "
                "que se lo preguntamos al propietario, sin dar un plazo concreto."
            )

        if name == "solicitar_visita":
            result.visita = args
            return (
                "Petición de visita trasladada al equipo. Recuerda: la visita NO está "
                "confirmada; dile que consultamos disponibilidad con el propietario."
            )

        if name == "registrar_oferta":
            result.oferta = args
            result.ficha.setdefault("lead_score", "muy_alta")
            return (
                "Oferta registrada y equipo avisado. Dile que la trasladamos al "
                "propietario. No la aceptes ni la rechaces."
            )

        if name == "escalar_a_humano":
            result.escalate = args
            return "Equipo avisado. Despídete dejando claro que alguien le escribe en breve."

        log.error("Herramienta desconocida: %s", name)
        return json.dumps({"error": f"herramienta desconocida: {name}"})
