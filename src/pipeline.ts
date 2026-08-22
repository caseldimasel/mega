import type Anthropic from "@anthropic-ai/sdk";
import { config } from "./config.js";
import { logger } from "./logger.js";
import {
  appendMessage,
  claimInboundMessage,
  getConversation,
  markPrivacyNoticeSent,
  upsertConversation,
} from "./db.js";
import { markReadAndTyping, sendText } from "./whatsapp/client.js";
import { privacyNotice } from "./agent/prompt.js";
import { runAgent } from "./agent/index.js";

export interface InboundMessage {
  waId: string;
  profileName: string | null;
  messageId: string;
  content: Anthropic.ContentBlockParam[];
  preview: string;
}

interface PendingState {
  timer: NodeJS.Timeout | null;
  running: boolean;
  /** Llegó otro mensaje mientras contestábamos: hay que volver a pasar. */
  rerun: boolean;
}

const pending = new Map<string, PendingState>();

/**
 * Guarda el mensaje entrante y programa la respuesta. No contesta al momento a
 * propósito: la gente escribe "hola", "quería preguntar", "por el Audi" en tres
 * mensajes seguidos, y responder a cada uno queda fatal. Esperamos a que haya
 * unos segundos de silencio y contestamos una sola vez a todo.
 */
export async function handleInboundMessage(
  message: InboundMessage,
): Promise<void> {
  if (!claimInboundMessage(message.messageId)) {
    logger.debug({ messageId: message.messageId }, "Mensaje duplicado, ignorado");
    return;
  }

  const conversation = upsertConversation(message.waId, message.profileName);

  appendMessage({
    waId: message.waId,
    role: "user",
    content: message.content,
    preview: message.preview,
    waMessageId: message.messageId,
  });

  void markReadAndTyping(message.messageId);

  if (!conversation.privacy_notice_sent) {
    markPrivacyNoticeSent(message.waId);
    try {
      await sendText(message.waId, privacyNotice());
    } catch (error) {
      logger.error({ error, waId: message.waId }, "No se pudo enviar el aviso de privacidad");
    }
  }

  // Una conversación en manos de un comercial se sigue guardando, pero la IA
  // se calla: nada peor que el bot pisando a la persona que está negociando.
  if (conversation.status === "human") {
    logger.info({ waId: message.waId }, "Conversación en modo humano, no se responde");
    return;
  }

  scheduleReply(message.waId);
}

function scheduleReply(waId: string): void {
  const state = pending.get(waId) ?? { timer: null, running: false, rerun: false };
  pending.set(waId, state);

  if (state.running) {
    state.rerun = true;
    return;
  }

  if (state.timer) clearTimeout(state.timer);
  state.timer = setTimeout(() => {
    void flush(waId);
  }, config.DEBOUNCE_MS);
}

async function flush(waId: string): Promise<void> {
  const state = pending.get(waId);
  if (!state) return;

  state.timer = null;
  state.running = true;

  try {
    // Puede haber cambiado a modo humano mientras esperábamos el debounce.
    const conversation = getConversation(waId);
    if (conversation?.status === "human") return;

    const replies = await runAgent(waId);
    for (const reply of replies) {
      for (const chunk of splitForWhatsApp(reply)) {
        await sendText(waId, chunk);
        await sleep(600);
      }
    }
  } catch (error) {
    logger.error({ error, waId }, "Fallo al generar la respuesta");
    await notifyFailure(waId).catch(() => undefined);
  } finally {
    state.running = false;
    if (state.rerun) {
      state.rerun = false;
      scheduleReply(waId);
    } else {
      pending.delete(waId);
    }
  }
}

/**
 * Si el agente falla no dejamos al cliente en visto, pero tampoco marcamos la
 * conversación como humana: un error puntual de red no debe apagar el bot para
 * ese cliente para siempre. Avisamos al responsable y seguimos.
 */
async function notifyFailure(waId: string): Promise<void> {
  await sendText(
    waId,
    "Perdona, se me ha cruzado un cable 😅 Un compañero te contesta enseguida.",
  );
  if (config.HANDOFF_NOTIFY_NUMBER) {
    await sendText(
      config.HANDOFF_NOTIFY_NUMBER,
      `⚠️ Error atendiendo a wa.me/${waId}. Revisa los logs y contéstale a mano.`,
    );
  }
}

/**
 * WhatsApp corta a 4096 caracteres, pero además dos mensajes cortos se leen
 * mucho mejor que un ladrillo. Partimos por párrafos.
 */
export function splitForWhatsApp(text: string, maxChunks = 3): string[] {
  const trimmed = text.trim();
  if (!trimmed) return [];
  if (trimmed.length <= 700) return [trimmed];

  const paragraphs = trimmed.split(/\n{2,}/).filter((p) => p.trim());
  const chunks: string[] = [];

  for (const paragraph of paragraphs) {
    const last = chunks[chunks.length - 1];
    if (last && last.length + paragraph.length + 2 <= 700) {
      chunks[chunks.length - 1] = `${last}\n\n${paragraph}`;
    } else {
      chunks.push(paragraph.trim());
    }
  }

  // Si aun así salen demasiados trozos, el resto va junto en el último.
  if (chunks.length > maxChunks) {
    const head = chunks.slice(0, maxChunks - 1);
    head.push(chunks.slice(maxChunks - 1).join("\n\n"));
    return head.map((chunk) => chunk.slice(0, 4096));
  }

  return chunks.map((chunk) => chunk.slice(0, 4096));
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
