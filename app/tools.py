"""Definiciones de las herramientas que puede usar el asistente.

Separadas del bucle de conversación porque el orden y el contenido de esta
lista forman parte del prefijo cacheado del prompt: hay que poder revisarlas
sin abrir `agent.py`, y hay que ser consciente de que reordenarlas invalida la
caché.
"""

from __future__ import annotations

from typing import Any

CATEGORIAS = ["coche", "barco", "propiedad"]
PRIORIDADES = ["baja", "media", "alta", "muy_alta"]

TOOLS: list[dict[str, Any]] = [
    {
        "name": "buscar_anuncios",
        "description": (
            "Busca entre los anuncios publicados por Sidonia (coches, embarcaciones "
            "y propiedades). Úsala cuando el cliente pregunte qué hay disponible o "
            "describa lo que busca sin señalar un anuncio concreto. Devuelve una "
            "lista resumida; para responder sobre UN anuncio en detalle, usa después "
            "`ver_anuncio` con su referencia."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "categoria": {
                    "type": "string",
                    "enum": CATEGORIAS,
                    "description": "Omítelo si el cliente no ha concretado el tipo de activo.",
                },
                "consulta": {
                    "type": "string",
                    "description": (
                        "Palabras del cliente: marca, modelo, astillero, zona, "
                        "eslora, habitaciones. Vacío para ver toda una categoría."
                    ),
                },
                "precio_maximo": {
                    "type": "number",
                    "description": "Presupuesto máximo en euros, si lo ha mencionado.",
                },
                "incluir_no_disponibles": {
                    "type": "boolean",
                    "description": (
                        "Ponlo a true cuando el cliente pregunte por un activo "
                        "concreto que puede estar ya vendido ('¿sigue disponible el "
                        "Defender?'): así lo encuentras aunque no esté a la venta y "
                        "puedes decirle que no. Déjalo en false cuando esté mirando "
                        "opciones."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "ver_anuncio",
        "description": (
            "Devuelve la ficha completa de UN anuncio concreto, empezando por si "
            "sigue disponible o no. Es tu única fuente válida para hablar de "
            "disponibilidad, precio, año, kilometraje, eslora, superficie, "
            "equipamiento, estado o ubicación de ese activo. Consúltala siempre "
            "antes de dar cualquier dato: no respondas de memoria ni reutilices los "
            "datos de otro anuncio, aunque sean unidades parecidas. Encuentra "
            "también los anuncios ya vendidos, para poder decir que lo están."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "referencia": {
                    "type": "string",
                    "description": "Referencia del anuncio, tal y como aparece en `buscar_anuncios`.",
                }
            },
            "required": ["referencia"],
        },
    },
    {
        "name": "actualizar_ficha",
        "description": (
            "Guarda lo que vas sabiendo del cliente y de su operación. Llámala en "
            "cuanto tengas un dato nuevo, aunque sea parcial: mantiene el contexto "
            "entre mensajes, evita repetir preguntas y es lo que recibe el equipo "
            "cuando revisa el lead. Envía sólo los campos que conozcas; los que "
            "omitas conservan su valor anterior."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tipo_cliente": {"type": "string", "enum": ["comprador", "vendedor", "otro"]},
                "intencion": {
                    "type": "string",
                    "description": (
                        "Qué quiere, en pocas palabras: 'comprar el GT3 anunciado', "
                        "'vender su Ferrari Roma', 'organizar una visita'."
                    ),
                },
                "categoria": {"type": "string", "enum": CATEGORIAS},
                "anuncio_ref": {
                    "type": "string",
                    "description": "Referencia del anuncio que le interesa, si es comprador.",
                },
                "activo": {
                    "type": "string",
                    "description": (
                        "Descripción del activo del que se habla: 'Porsche 992 GT3 "
                        "Touring 2022', 'Sunseeker Predator 60 2018', 'villa en Marbella'."
                    ),
                },
                "ubicacion": {"type": "string", "description": "Dónde está el activo o el cliente."},
                "anio": {"type": "integer"},
                "kilometraje": {"type": "integer"},
                "eslora": {"type": "string", "description": "Eslora de la embarcación, con unidad."},
                "superficie": {"type": "string", "description": "Superficie de la propiedad, con unidad."},
                "habitaciones": {"type": "integer"},
                "precio_estimado": {
                    "type": "number",
                    "description": "En euros. Lo que espera obtener el vendedor, o el presupuesto del comprador.",
                },
                "nombre": {"type": "string"},
                "email": {"type": "string"},
                "plazo": {
                    "type": "string",
                    "description": "Cuándo quiere cerrar: 'esta semana', 'sin prisa', 'antes de verano'.",
                },
                "lead_score": {
                    "type": "string",
                    "enum": PRIORIDADES,
                    "description": "Prioridad del lead según las señales de intención.",
                },
                "notas": {
                    "type": "string",
                    "description": "Cualquier detalle relevante que no encaje en los campos anteriores.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "anotar_pregunta_pendiente",
        "description": (
            "Registra una pregunta del cliente que no puedes responder con la "
            "información publicada y que hay que consultar al propietario o al "
            "equipo. Llámala SIEMPRE que digas al cliente que se lo vas a "
            "confirmar: si no, esa promesa se pierde y nadie le contesta. Una "
            "llamada por pregunta."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "anuncio_ref": {
                    "type": "string",
                    "description": "Referencia del anuncio al que se refiere, si aplica.",
                },
                "pregunta": {
                    "type": "string",
                    "description": (
                        "La consulta redactada para quien la va a resolver, no para "
                        "el cliente. Ej.: 'Preguntar al propietario si el embrague "
                        "del Ferrari Roma REF-12 se cambió y cuándo.'"
                    ),
                },
            },
            "required": ["pregunta"],
        },
    },
    {
        "name": "solicitar_visita",
        "description": (
            "Traslada al equipo una petición de visita, con el día y la franja "
            "horaria que ha propuesto el cliente. Llámala sólo cuando tengas al "
            "menos el día. NO confirma la visita: después de llamarla, dile al "
            "cliente que consultamos disponibilidad con el propietario y le "
            "confirmamos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "anuncio_ref": {"type": "string", "description": "Anuncio que quiere visitar."},
                "fecha_propuesta": {
                    "type": "string",
                    "description": "Tal y como lo ha dicho el cliente: 'mañana', 'el sábado 12', '2026-09-03'.",
                },
                "hora_propuesta": {
                    "type": "string",
                    "description": "Franja horaria aproximada: 'por la tarde', 'sobre las 17:00'.",
                },
            },
            "required": ["anuncio_ref", "fecha_propuesta"],
        },
    },
    {
        "name": "registrar_oferta",
        "description": (
            "Registra una oferta económica del cliente sobre un anuncio y avisa al "
            "equipo. Nunca aceptes ni rechaces la oferta tú: limítate a recogerla y "
            "decir que se traslada al propietario."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "anuncio_ref": {"type": "string"},
                "importe": {"type": "number", "description": "Importe ofrecido, en euros."},
                "listo_para_cerrar": {
                    "type": "boolean",
                    "description": "True si ha dicho que puede cerrar de inmediato o transferir ya.",
                },
                "condiciones": {
                    "type": "string",
                    "description": "Condiciones que pone: entrega de otro vehículo, financiación, plazos…",
                },
            },
            "required": ["anuncio_ref", "importe"],
        },
    },
    {
        "name": "escalar_a_humano",
        "description": (
            "Avisa al equipo para que una persona tome la conversación. Después de "
            "llamarla dejarás de responder a este cliente durante un rato, así que "
            "despídete dejando claro que alguien le escribe."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "motivo": {
                    "type": "string",
                    "enum": [
                        "reservar_o_pagar",
                        "negociacion",
                        "datos_bancarios",
                        "contrato",
                        "reclamacion_o_conflicto",
                        "cuestion_legal_o_fiscal",
                        "financiacion_concreta",
                        "lo_pide_el_cliente",
                        "muy_alta_intencion",
                        "otro",
                    ],
                },
                "resumen": {
                    "type": "string",
                    "description": (
                        "Dos o tres frases para que quien entre sepa de qué va sin "
                        "releer todo el hilo."
                    ),
                },
            },
            "required": ["motivo", "resumen"],
        },
    },
]

TOOL_NAMES = [tool["name"] for tool in TOOLS]
