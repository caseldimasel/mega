import { config } from "../config.js";
import { logger } from "../logger.js";

const GRAPH = `https://graph.facebook.com/${config.WHATSAPP_GRAPH_VERSION}`;

/**
 * Fuera de la ventana de 24h desde el último mensaje del cliente, la Cloud API
 * rechaza el texto libre: sólo admite plantillas aprobadas. Lo comprobamos
 * antes de gastar la llamada.
 */
export const SERVICE_WINDOW_MS = 24 * 60 * 60 * 1000;

async function graphRequest(
  path: string,
  init: RequestInit,
): Promise<Record<string, unknown>> {
  const response = await fetch(`${GRAPH}/${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${config.WHATSAPP_TOKEN}`,
      ...(init.headers ?? {}),
    },
  });

  const body = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;

  if (!response.ok) {
    throw new Error(
      `WhatsApp API ${response.status}: ${JSON.stringify(body).slice(0, 400)}`,
    );
  }
  return body;
}

/** Envía un mensaje de texto. WhatsApp corta a 4096 caracteres. */
export async function sendText(to: string, text: string): Promise<void> {
  const body = text.trim().slice(0, 4096);
  if (!body) return;

  await graphRequest(`${config.WHATSAPP_PHONE_NUMBER_ID}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      messaging_product: "whatsapp",
      recipient_type: "individual",
      to,
      type: "text",
      text: { preview_url: true, body },
    }),
  });
}

/**
 * Marca como leído y muestra "escribiendo…". El indicador caduca solo a los
 * 25 segundos o cuando enviamos la respuesta, así que no hay que apagarlo.
 */
export async function markReadAndTyping(messageId: string): Promise<void> {
  try {
    await graphRequest(`${config.WHATSAPP_PHONE_NUMBER_ID}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messaging_product: "whatsapp",
        status: "read",
        message_id: messageId,
        typing_indicator: { type: "text" },
      }),
    });
  } catch (error) {
    // Cosmético: si falla, la conversación sigue funcionando igual.
    logger.debug({ error }, "No se pudo marcar como leído");
  }
}

/** Descarga un adjunto (foto del coche, documentación…) en dos pasos. */
export async function downloadMedia(
  mediaId: string,
): Promise<{ data: Buffer; mimeType: string }> {
  const meta = (await graphRequest(mediaId, { method: "GET" })) as {
    url?: string;
    mime_type?: string;
  };
  if (!meta.url) throw new Error(`El media ${mediaId} no devolvió URL`);

  const response = await fetch(meta.url, {
    headers: { Authorization: `Bearer ${config.WHATSAPP_TOKEN}` },
  });
  if (!response.ok) {
    throw new Error(`Descarga de media ${mediaId} falló: ${response.status}`);
  }

  return {
    data: Buffer.from(await response.arrayBuffer()),
    mimeType: meta.mime_type ?? "application/octet-stream",
  };
}
