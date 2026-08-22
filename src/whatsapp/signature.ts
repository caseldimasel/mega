import { createHmac, timingSafeEqual } from "node:crypto";
import { config } from "../config.js";

/**
 * Verifica la cabecera `X-Hub-Signature-256` que Meta añade a cada webhook.
 * Sin esto cualquiera que averigüe la URL podría inyectar conversaciones
 * falsas y hacernos gastar llamadas a la API.
 *
 * La firma se calcula sobre el cuerpo EXACTO recibido, así que hay que usar el
 * buffer crudo y no el JSON reserializado.
 */
export function isValidSignature(rawBody: Buffer, header?: string): boolean {
  if (!header?.startsWith("sha256=")) return false;

  const expected = createHmac("sha256", config.WHATSAPP_APP_SECRET)
    .update(rawBody)
    .digest();

  let received: Buffer;
  try {
    received = Buffer.from(header.slice("sha256=".length), "hex");
  } catch {
    return false;
  }

  if (received.length !== expected.length) return false;
  return timingSafeEqual(received, expected);
}
