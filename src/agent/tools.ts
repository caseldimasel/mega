import type Anthropic from "@anthropic-ai/sdk";
import { z } from "zod";
import { logger } from "../logger.js";
import { getProductByHandle, searchProducts } from "../catalog/shopify.js";
import { captureLead } from "../crm/index.js";
import { setConversationStatus } from "../db.js";
import { config } from "../config.js";
import { sendText } from "../whatsapp/client.js";

export interface ToolContext {
  waId: string;
  profileName: string | null;
}

export interface ToolOutcome {
  /** Texto que se devuelve al modelo como tool_result. */
  result: string;
  /** Si la conversación pasa a manos de un humano, el bucle se corta tras el turno. */
  handoff?: boolean;
}

const categorias = ["coche", "barco", "casa", "otro"] as const;

export const TOOLS: Anthropic.Tool[] = [
  {
    name: "buscar_catalogo",
    description:
      "Busca productos en la tienda online de Sidonia. Úsala SIEMPRE antes de hablar de precios, disponibilidad o características de cualquier producto. Devuelve como mucho 10 resultados con su precio, descripción y enlace.",
    input_schema: {
      type: "object",
      properties: {
        texto: {
          type: "string",
          description:
            "Qué busca el cliente, en sus palabras: marca, modelo, tipo de barco, zona de la casa… Ej: 'Audi A4 diesel' o 'apartamento Marbella'.",
        },
        categoria: {
          type: "string",
          enum: ["coche", "barco", "casa", "cualquiera"],
          description: "Tipo de producto. Usa 'cualquiera' si no está claro.",
        },
        precio_min: { type: "number", description: "Precio mínimo en euros." },
        precio_max: { type: "number", description: "Precio máximo en euros." },
        limite: {
          type: "number",
          description: "Cuántos resultados quieres (1-10). Por defecto 5.",
        },
      },
      required: [],
    },
  },
  {
    name: "ver_producto",
    description:
      "Devuelve la ficha completa de un producto concreto a partir de su 'handle', que aparece en los resultados de buscar_catalogo.",
    input_schema: {
      type: "object",
      properties: {
        handle: {
          type: "string",
          description: "Identificador del producto en la tienda.",
        },
      },
      required: ["handle"],
    },
  },
  {
    name: "guardar_lead",
    description:
      "Guarda o actualiza los datos del cliente en el dashboard de Sidonia. Llámala en cuanto tengas algo útil, aunque falten datos: es preferible un lead incompleto a ninguno. Puedes llamarla varias veces según vayas sabiendo más.",
    input_schema: {
      type: "object",
      properties: {
        intencion: {
          type: "string",
          enum: ["comprar", "vender", "informacion"],
          description: "Qué quiere el cliente.",
        },
        categoria: {
          type: "string",
          enum: [...categorias],
          description: "Sobre qué tipo de producto.",
        },
        nombre: { type: "string", description: "Nombre del cliente." },
        email: { type: "string", description: "Email, si lo ha dado." },
        presupuesto: {
          type: "string",
          description:
            "Presupuesto o precio que pide, tal cual lo ha dicho. Ej: 'hasta 15.000€'.",
        },
        ubicacion: {
          type: "string",
          description: "Ciudad o provincia del cliente.",
        },
        producto_interes: {
          type: "string",
          description:
            "Handle o título del producto del catálogo por el que pregunta, si aplica.",
        },
        articulo: {
          type: "object",
          description:
            "Ficha de lo que el cliente NOS VENDE. Rellena sólo lo que sepas.",
          properties: {
            marca: { type: "string" },
            modelo: { type: "string" },
            anio: { type: "number" },
            kilometros: { type: "number" },
            combustible: { type: "string" },
            eslora_metros: {
              type: "number",
              description: "Sólo para embarcaciones.",
            },
            metros_cuadrados: {
              type: "number",
              description: "Sólo para inmuebles.",
            },
            habitaciones: { type: "number" },
            estado: {
              type: "string",
              description: "Estado general descrito por el cliente.",
            },
            precio_deseado: { type: "string" },
            cargas_o_financiacion: {
              type: "string",
              description:
                "Si tiene financiación pendiente, cargas o embargos, según lo que cuente.",
            },
            tiene_fotos: { type: "boolean" },
          },
        },
        notas: {
          type: "string",
          description:
            "Resumen en una o dos frases de lo que el comercial necesita saber.",
        },
      },
      required: ["intencion"],
    },
  },
  {
    name: "pasar_a_humano",
    description:
      "Marca la conversación para que la siga un comercial de carne y hueso y deja de contestar automáticamente. Úsala en negociaciones de precio, ofertas, financiación, reservas, tasaciones en firme, temas legales, quejas o cuando el cliente pida hablar con una persona.",
    input_schema: {
      type: "object",
      properties: {
        motivo: {
          type: "string",
          enum: [
            "negociacion_precio",
            "financiacion",
            "reserva_o_pago",
            "tasacion",
            "legal_o_documentacion",
            "queja",
            "lo_pide_el_cliente",
            "fuera_de_alcance",
          ],
        },
        resumen: {
          type: "string",
          description:
            "Resumen para el comercial: quién es, qué quiere y en qué punto está la conversación.",
        },
        urgencia: { type: "string", enum: ["normal", "alta"] },
      },
      required: ["motivo", "resumen"],
    },
  },
];

const buscarCatalogoInput = z.object({
  texto: z.string().optional(),
  categoria: z.enum(["coche", "barco", "casa", "cualquiera"]).optional(),
  precio_min: z.number().optional(),
  precio_max: z.number().optional(),
  limite: z.number().optional(),
});

const verProductoInput = z.object({ handle: z.string().min(1) });

const guardarLeadInput = z.object({
  intencion: z.enum(["comprar", "vender", "informacion"]),
  categoria: z.enum(categorias).optional(),
  nombre: z.string().optional(),
  email: z.string().optional(),
  presupuesto: z.string().optional(),
  ubicacion: z.string().optional(),
  producto_interes: z.string().optional(),
  articulo: z.record(z.unknown()).optional(),
  notas: z.string().optional(),
});

const pasarAHumanoInput = z.object({
  motivo: z.string(),
  resumen: z.string(),
  urgencia: z.enum(["normal", "alta"]).optional(),
});

export async function executeTool(
  name: string,
  input: unknown,
  ctx: ToolContext,
): Promise<ToolOutcome> {
  switch (name) {
    case "buscar_catalogo": {
      const args = buscarCatalogoInput.parse(input);
      const products = await searchProducts({
        texto: args.texto,
        categoria: args.categoria,
        precioMin: args.precio_min,
        precioMax: args.precio_max,
        limite: args.limite,
      });
      if (products.length === 0) {
        return {
          result:
            "Sin resultados. No afirmes que no tenemos nada: ofrece avisarle cuando entre algo así, o prueba una búsqueda más amplia.",
        };
      }
      return { result: JSON.stringify(products, null, 2) };
    }

    case "ver_producto": {
      const args = verProductoInput.parse(input);
      const product = await getProductByHandle(args.handle);
      return {
        result: product
          ? JSON.stringify(product, null, 2)
          : "No existe ningún producto con ese handle.",
      };
    }

    case "guardar_lead": {
      const args = guardarLeadInput.parse(input);
      const leadId = captureLead({
        waId: ctx.waId,
        intencion: args.intencion,
        categoria: args.categoria,
        nombre: args.nombre ?? ctx.profileName ?? undefined,
        email: args.email,
        presupuesto: args.presupuesto,
        ubicacion: args.ubicacion,
        productoInteres: args.producto_interes,
        articulo: args.articulo,
        notas: args.notas,
      });
      return {
        result: `Lead ${leadId} guardado. No se lo confirmes al cliente de forma explícita, sigue la conversación con naturalidad.`,
      };
    }

    case "pasar_a_humano": {
      const args = pasarAHumanoInput.parse(input);
      setConversationStatus(ctx.waId, "human", args.motivo);

      captureLead({
        waId: ctx.waId,
        intencion: "informacion",
        nombre: ctx.profileName ?? undefined,
        notas: `[ESCALADO: ${args.motivo}${args.urgencia === "alta" ? " · URGENTE" : ""}] ${args.resumen}`,
      });

      if (config.HANDOFF_NOTIFY_NUMBER) {
        void sendText(
          config.HANDOFF_NOTIFY_NUMBER,
          `🔔 Conversación para atender\n` +
            `Cliente: wa.me/${ctx.waId}${ctx.profileName ? ` (${ctx.profileName})` : ""}\n` +
            `Motivo: ${args.motivo}${args.urgencia === "alta" ? " · URGENTE" : ""}\n\n` +
            args.resumen,
        ).catch((error) => {
          logger.error({ error }, "No se pudo avisar del traspaso a humano");
        });
      }

      logger.info({ waId: ctx.waId, motivo: args.motivo }, "Conversación escalada");

      return {
        result:
          "Conversación marcada para un comercial. Despídete en una frase avisando de que un compañero le escribe enseguida, y no sigas gestionando el tema.",
        handoff: true,
      };
    }

    default:
      return { result: `Herramienta desconocida: ${name}` };
  }
}
