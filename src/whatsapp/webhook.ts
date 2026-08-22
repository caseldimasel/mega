import type Anthropic from "@anthropic-ai/sdk";
import type { FastifyInstance, FastifyRequest } from "fastify";
import { config } from "../config.js";
import { logger } from "../logger.js";
import { isValidSignature } from "./signature.js";
import { downloadMedia } from "./client.js";
import { handleInboundMessage, type InboundMessage } from "../pipeline.js";

const CLAUDE_IMAGE_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/gif",
  "image/webp",
]);

/** Claude admite imágenes de hasta ~5 MB ya codificadas en base64. */
const MAX_IMAGE_BYTES = 3_500_000;

interface WhatsAppWebhookBody {
  entry?: {
    changes?: {
      value?: {
        contacts?: { wa_id: string; profile?: { name?: string } }[];
        messages?: WhatsAppMessage[];
      };
    }[];
  }[];
}

interface WhatsAppMessage {
  id: string;
  from: string;
  type: string;
  text?: { body: string };
  image?: { id: string; caption?: string; mime_type?: string };
  document?: { id: string; filename?: string; caption?: string };
  audio?: { id: string; voice?: boolean };
  video?: { id: string; caption?: string };
  location?: { latitude: number; longitude: number; name?: string; address?: string };
  button?: { text: string };
  interactive?: {
    button_reply?: { title: string };
    list_reply?: { title: string; description?: string };
  };
}

declare module "fastify" {
  interface FastifyRequest {
    rawBody?: Buffer;
  }
}

export async function registerWhatsAppWebhook(app: FastifyInstance): Promise<void> {
  // La firma de Meta se calcula sobre los bytes exactos del cuerpo, así que hay
  // que quedarse con el buffer original antes de parsear el JSON.
  app.addContentTypeParser(
    "application/json",
    { parseAs: "buffer" },
    (request: FastifyRequest, body: Buffer, done) => {
      request.rawBody = body;
      try {
        done(null, body.length ? JSON.parse(body.toString("utf8")) : {});
      } catch (error) {
        done(error as Error, undefined);
      }
    },
  );

  // Alta del webhook en el panel de Meta.
  app.get<{
    Querystring: {
      "hub.mode"?: string;
      "hub.verify_token"?: string;
      "hub.challenge"?: string;
    };
  }>("/webhook/whatsapp", async (request, reply) => {
    const query = request.query;
    if (
      query["hub.mode"] === "subscribe" &&
      query["hub.verify_token"] === config.WHATSAPP_VERIFY_TOKEN
    ) {
      logger.info("Webhook verificado por Meta");
      return reply.type("text/plain").send(query["hub.challenge"] ?? "");
    }
    return reply.code(403).send("Token de verificación incorrecto");
  });

  app.post("/webhook/whatsapp", async (request, reply) => {
    if (
      !request.rawBody ||
      !isValidSignature(
        request.rawBody,
        request.headers["x-hub-signature-256"] as string | undefined,
      )
    ) {
      logger.warn("Webhook con firma inválida, descartado");
      return reply.code(401).send();
    }

    // Meta reintenta si tardamos: confirmamos ya y procesamos en segundo plano.
    void processWebhook(request.body as WhatsAppWebhookBody).catch((error) => {
      logger.error({ error }, "Fallo procesando el webhook");
    });

    return reply.code(200).send();
  });
}

async function processWebhook(body: WhatsAppWebhookBody): Promise<void> {
  for (const entry of body.entry ?? []) {
    for (const change of entry.changes ?? []) {
      const value = change.value;
      if (!value?.messages?.length) continue; // Son acuses de entrega o estados.

      const nameByWaId = new Map(
        (value.contacts ?? []).map((c) => [c.wa_id, c.profile?.name ?? null]),
      );

      for (const message of value.messages) {
        try {
          const inbound = await toInboundMessage(
            message,
            nameByWaId.get(message.from) ?? null,
          );
          if (inbound) await handleInboundMessage(inbound);
        } catch (error) {
          logger.error(
            { error, messageId: message.id },
            "Fallo al preparar el mensaje entrante",
          );
        }
      }
    }
  }
}

async function toInboundMessage(
  message: WhatsAppMessage,
  profileName: string | null,
): Promise<InboundMessage | null> {
  const content: Anthropic.ContentBlockParam[] = [];
  let preview = "";

  switch (message.type) {
    case "text":
      preview = message.text?.body ?? "";
      content.push({ type: "text", text: preview });
      break;

    case "image": {
      // Las fotos son media parte del negocio: quien vende su coche manda seis
      // fotos antes que una descripción.
      const caption = message.image?.caption ?? "";
      const image = message.image
        ? await downloadMedia(message.image.id).catch((error) => {
            logger.error({ error }, "No se pudo descargar la imagen");
            return null;
          })
        : null;

      if (
        image &&
        CLAUDE_IMAGE_TYPES.has(image.mimeType) &&
        image.data.length <= MAX_IMAGE_BYTES
      ) {
        content.push({
          type: "image",
          source: {
            type: "base64",
            media_type: image.mimeType as "image/jpeg",
            data: image.data.toString("base64"),
          },
        });
        preview = caption ? `[foto] ${caption}` : "[foto]";
      } else {
        preview = caption ? `[foto no legible] ${caption}` : "[foto no legible]";
        content.push({
          type: "text",
          text: "[El cliente ha enviado una foto que no se ha podido procesar. Pídele que la describa o que la reenvíe.]",
        });
      }

      if (caption) content.push({ type: "text", text: caption });
      break;
    }

    case "location": {
      const loc = message.location!;
      preview = `[ubicación] ${loc.name ?? ""} ${loc.address ?? ""}`.trim();
      content.push({
        type: "text",
        text: `[El cliente ha compartido su ubicación: ${loc.latitude}, ${loc.longitude}${loc.name ? ` — ${loc.name}` : ""}${loc.address ? ` (${loc.address})` : ""}]`,
      });
      break;
    }

    case "button":
    case "interactive": {
      preview =
        message.button?.text ??
        message.interactive?.button_reply?.title ??
        message.interactive?.list_reply?.title ??
        "";
      content.push({ type: "text", text: preview });
      break;
    }

    case "audio":
    case "video":
    case "document": {
      // Sin transcripción todavía: mejor decirlo que fingir que se ha entendido.
      const kind =
        message.type === "audio"
          ? "un audio"
          : message.type === "video"
            ? "un vídeo"
            : "un documento";
      preview = `[${message.type}]`;
      content.push({
        type: "text",
        text: `[El cliente ha enviado ${kind}, que todavía no puedes escuchar ni abrir. Discúlpate en una línea y pídele que te lo cuente por escrito, o pásalo a un compañero si es importante.]`,
      });
      break;
    }

    default:
      logger.debug({ type: message.type }, "Tipo de mensaje ignorado");
      return null;
  }

  if (content.length === 0) return null;

  return {
    waId: message.from,
    profileName,
    messageId: message.id,
    content,
    preview: preview.slice(0, 500),
  };
}
