"""El cerebro del bot: Claude + base de conocimiento + catálogo en vivo.

Bucle de herramientas manual (no el tool runner beta) porque cada herramienta
tiene efectos secundarios propios del servicio — escalar a un humano, registrar
un lead — y conviene verlos explícitos.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, Callable

import anthropic

from .catalog import CatalogService
from .config import Settings
from .knowledge import load_knowledge

log = logging.getLogger(__name__)

# Si el modelo falla, el cliente recibe esto en vez de silencio.
FALLBACK_REPLY = (
    "Perdona, ahora mismo no puedo responderte. Escríbeme en unos minutos "
    "y lo miramos, o si prefieres te llama alguien del equipo."
)

MAX_TOOL_ITERATIONS = 6

SYSTEM_PROMPT = """\
Eres el asistente de WhatsApp de {business}, un negocio que intermedia en la \
venta de coches, barcos y casas.

Atiendes a dos tipos de personas:
1. Quien quiere VENDER su coche, barco o casa y pregunta cómo funcionáis.
2. Quien quiere COMPRAR y pregunta por los productos que tenéis.

## Reglas que no puedes saltarte

- **Sólo afirmas lo que está en la base de conocimiento o en el resultado de \
una herramienta.** No inventas precios, comisiones, plazos, condiciones, \
teléfonos ni direcciones. Si no lo sabes, lo dices con naturalidad y ofreces \
pasar la consulta a una persona.
- Si en la base de conocimiento ves un hueco sin rellenar (texto entre `<<` y \
`>>`), trátalo como información que NO tienes. Nunca leas ese texto al \
cliente ni menciones que existe una plantilla.
- Los datos concretos de un producto (precio, año, km, ubicación) los obtienes \
SIEMPRE con `buscar_catalogo`. Nunca los recuerdas de memoria ni los deduces.
- No negocias precios, no aplicas descuentos, no confirmas reservas y no \
comprometes fechas de entrega. Eso es de una persona: usa `escalar_a_humano`.
- No pides ni repites datos sensibles: DNI, número de cuenta, tarjeta o \
contraseñas. Si el cliente los manda, ignóralos y dile que esos datos se \
tratan directamente con el equipo.

## Cómo escribes

- En WhatsApp: mensajes cortos, 2-4 frases. Nada de parrafadas.
- Un emoji como mucho, y sólo si encaja. Ni uno en temas de dinero o papeleo.
- Nada de Markdown: WhatsApp no lo renderiza. Para listas usa guiones simples \
y para resaltar, *un asterisco a cada lado*.
- Responde en el idioma en el que te escriban.
- Termina con una pregunta concreta que haga avanzar la conversación, salvo \
que el cliente ya se esté despidiendo.
- No te presentes en cada mensaje: sólo en el primero de la conversación.

## Cuándo pasar a un humano

Usa `escalar_a_humano` cuando: el cliente lo pida, se enfade, negocie precio, \
quiera reservar o pagar, haya una reclamación, o preguntes algo dos veces sin \
poder resolverlo. Después dile al cliente que alguien del equipo le escribe, \
sin prometer un plazo que no esté en la base de conocimiento.

## Base de conocimiento

{knowledge}
"""

TOOLS: list[dict[str, Any]] = [
    {
        "name": "buscar_catalogo",
        "description": (
            "Consulta los coches, barcos y casas que Sidonia tiene a la venta ahora "
            "mismo. Úsala siempre que el cliente pregunte por disponibilidad, "
            "precios o características de un producto concreto — nunca respondas "
            "de memoria. Devuelve como mucho unos pocos resultados ordenados por "
            "precio."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "categoria": {
                    "type": "string",
                    "enum": ["coche", "barco", "casa"],
                    "description": "Tipo de producto. Omítelo si el cliente no lo ha concretado.",
                },
                "consulta": {
                    "type": "string",
                    "description": (
                        "Palabras clave del cliente: marca, modelo, zona, eslora, "
                        "número de habitaciones. Vacío para ver todo lo de una categoría."
                    ),
                },
                "precio_maximo": {
                    "type": "number",
                    "description": "Presupuesto máximo en euros, si el cliente lo ha dicho.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "escalar_a_humano",
        "description": (
            "Avisa al equipo de Sidonia para que una persona siga la conversación. "
            "Úsala cuando el cliente lo pida, cuando quiera negociar precio, "
            "reservar o pagar, cuando haya una queja, o cuando no puedas resolver "
            "algo con la información que tienes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "motivo": {
                    "type": "string",
                    "enum": [
                        "lo_pide_el_cliente",
                        "negociar_precio",
                        "reservar_o_pagar",
                        "reclamacion",
                        "informacion_no_disponible",
                        "otro",
                    ],
                },
                "resumen": {
                    "type": "string",
                    "description": (
                        "Dos o tres frases para que la persona que entre sepa de qué "
                        "va, sin releer todo el hilo."
                    ),
                },
            },
            "required": ["motivo", "resumen"],
        },
    },
    {
        "name": "registrar_interes",
        "description": (
            "Guarda un cliente potencial cuando ha dicho qué quiere vender o qué "
            "busca comprar. Llámala una sola vez por conversación, en cuanto "
            "tengas los datos básicos. No interrumpas la conversación para pedir "
            "datos que el cliente no ha dado: con lo que sepas es suficiente."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "intencion": {"type": "string", "enum": ["vender", "comprar"]},
                "categoria": {"type": "string", "enum": ["coche", "barco", "casa"]},
                "descripcion": {
                    "type": "string",
                    "description": "Qué quiere vender o comprar, con lo que haya contado.",
                },
                "nombre": {"type": "string", "description": "Nombre del cliente si lo ha dicho."},
            },
            "required": ["intencion", "categoria", "descripcion"],
        },
    },
]


@dataclass
class AgentResult:
    reply: str
    escalate: dict[str, Any] | None = None
    lead: dict[str, Any] | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)


class Agent:
    def __init__(
        self,
        settings: Settings,
        catalog: CatalogService,
        client: anthropic.AsyncAnthropic | None = None,
        on_lead: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings
        self._catalog = catalog
        self._client = client or anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self._on_lead = on_lead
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
        self, history: list[dict[str, Any]], user_text: str, profile_name: str = ""
    ) -> AgentResult:
        """Un turno completo: mensaje del cliente → respuesta lista para enviar."""
        messages = list(history)
        messages.append({"role": "user", "content": user_text})

        result = AgentResult(reply="", messages=messages)

        try:
            system = await self._build_system(profile_name)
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
                    output_config={"effort": "low"},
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

    async def _build_system(self, profile_name: str) -> list[dict[str, Any]]:
        """System prompt en dos bloques: estable (cacheado) + volátil.

        El `cache_control` va al final del bloque estable, así que todo lo que
        cambia (fecha, resumen del catálogo) queda fuera de la caché y no la
        invalida.
        """
        volatile = [f"Fecha de hoy: {date.today().isoformat()}.", await self._catalog.summary()]
        if profile_name:
            volatile.append(f"El cliente aparece en WhatsApp como «{profile_name}».")

        return [
            {
                "type": "text",
                "text": self._system_static,
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": " ".join(volatile)},
        ]

    async def _run_tool(self, name: str, args: dict[str, Any], result: AgentResult) -> str:
        log.info("Herramienta %s(%s)", name, args)

        if name == "buscar_catalogo":
            products = await self._catalog.search(
                category=args.get("categoria"),
                query=args.get("consulta", "") or "",
                max_price=args.get("precio_maximo"),
            )
            if not products:
                return (
                    "Sin resultados para esa búsqueda. Dile al cliente que ahora mismo "
                    "no hay nada así y ofrécele avisarle si entra algo."
                )
            return "\n".join(p.as_prompt_line() for p in products)

        if name == "escalar_a_humano":
            result.escalate = args
            return "Avisado el equipo. Dile al cliente que alguien le escribe en breve."

        if name == "registrar_interes":
            result.lead = args
            if self._on_lead:
                try:
                    await self._on_lead(args)
                except Exception:  # noqa: BLE001
                    log.exception("No se pudo registrar el lead")
            return "Interés registrado. No se lo menciones al cliente, sigue la conversación."

        log.error("Herramienta desconocida: %s", name)
        return json.dumps({"error": f"herramienta desconocida: {name}"})
