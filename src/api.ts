import { timingSafeEqual } from "node:crypto";
import type { FastifyInstance } from "fastify";
import { config } from "./config.js";
import { logger } from "./logger.js";
import {
  appendMessage,
  getConversation,
  getRecentMessages,
  listConversations,
  listLeads,
  setConversationStatus,
} from "./db.js";
import { sendText } from "./whatsapp/client.js";

function tokenMatches(received: string): boolean {
  const expected = config.API_TOKEN!;
  const a = Buffer.from(received);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * API de lectura y control para el dashboard. Cubre el modo PULL (el dashboard
 * consulta cuando quiere) y el control manual de las conversaciones, para que
 * un comercial pueda intervenir sin tocar el móvil.
 */
export async function registerApi(app: FastifyInstance): Promise<void> {
  app.addHook("onRequest", async (request, reply) => {
    if (!request.url.startsWith("/api/")) return;

    if (!config.API_TOKEN) {
      return reply
        .code(503)
        .send({ error: "API_TOKEN no configurado: la API está deshabilitada" });
    }

    const header = request.headers.authorization ?? "";
    const received = header.startsWith("Bearer ") ? header.slice(7) : "";
    if (!received || !tokenMatches(received)) {
      return reply.code(401).send({ error: "No autorizado" });
    }
  });

  app.get<{ Querystring: { limit?: string; offset?: string } }>(
    "/api/leads",
    async (request) => {
      const limit = Math.min(Number(request.query.limit ?? 50) || 50, 200);
      const offset = Number(request.query.offset ?? 0) || 0;
      return listLeads(limit, offset).map((lead) => ({
        ...lead,
        payload: JSON.parse(lead.payload) as unknown,
        created_at: new Date(lead.created_at).toISOString(),
        updated_at: new Date(lead.updated_at).toISOString(),
      }));
    },
  );

  app.get<{ Querystring: { limit?: string; offset?: string } }>(
    "/api/conversations",
    async (request) => {
      const limit = Math.min(Number(request.query.limit ?? 50) || 50, 200);
      const offset = Number(request.query.offset ?? 0) || 0;
      return listConversations(limit, offset);
    },
  );

  app.get<{ Params: { waId: string }; Querystring: { limit?: string } }>(
    "/api/conversations/:waId/messages",
    async (request, reply) => {
      const conversation = getConversation(request.params.waId);
      if (!conversation) return reply.code(404).send({ error: "No existe" });

      const limit = Math.min(Number(request.query.limit ?? 100) || 100, 500);
      return getRecentMessages(request.params.waId, limit).map((row) => ({
        id: row.id,
        role: row.role,
        texto: row.preview,
        created_at: new Date(row.created_at).toISOString(),
      }));
    },
  );

  // Devolver una conversación al bot, o quitársela.
  app.post<{ Params: { waId: string }; Body: { status?: string } }>(
    "/api/conversations/:waId/status",
    async (request, reply) => {
      const status = request.body?.status;
      if (status !== "bot" && status !== "human") {
        return reply.code(400).send({ error: "status debe ser 'bot' o 'human'" });
      }
      if (!getConversation(request.params.waId)) {
        return reply.code(404).send({ error: "No existe" });
      }
      setConversationStatus(request.params.waId, status);
      logger.info({ waId: request.params.waId, status }, "Estado cambiado desde el dashboard");
      return { ok: true, status };
    },
  );

  // Permite al comercial contestar desde el dashboard por el mismo número.
  app.post<{ Params: { waId: string }; Body: { text?: string } }>(
    "/api/conversations/:waId/send",
    async (request, reply) => {
      const text = request.body?.text?.trim();
      if (!text) return reply.code(400).send({ error: "Falta 'text'" });

      await sendText(request.params.waId, text);
      appendMessage({
        waId: request.params.waId,
        role: "assistant",
        content: [{ type: "text", text }],
        preview: text,
      });
      return { ok: true };
    },
  );
}
