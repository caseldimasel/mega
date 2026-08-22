import Database from "better-sqlite3";
import { dirname, resolve } from "node:path";
import { mkdirSync } from "node:fs";
import { config } from "./config.js";

const dbPath = resolve(config.DB_PATH);
mkdirSync(dirname(dbPath), { recursive: true });

export const db = new Database(dbPath);
db.pragma("journal_mode = WAL");
db.pragma("foreign_keys = ON");

db.exec(`
CREATE TABLE IF NOT EXISTS conversations (
  wa_id            TEXT PRIMARY KEY,
  profile_name     TEXT,
  status           TEXT NOT NULL DEFAULT 'bot',   -- 'bot' | 'human'
  handoff_reason   TEXT,
  privacy_notice_sent INTEGER NOT NULL DEFAULT 0,
  last_inbound_at  INTEGER,
  created_at       INTEGER NOT NULL,
  updated_at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  wa_id         TEXT NOT NULL REFERENCES conversations(wa_id) ON DELETE CASCADE,
  role          TEXT NOT NULL,                    -- 'user' | 'assistant'
  content       TEXT NOT NULL,                    -- JSON: Anthropic ContentBlockParam[]
  preview       TEXT,                             -- texto plano, para el dashboard
  wa_message_id TEXT,
  created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_wa_id ON messages(wa_id, id);

-- WhatsApp reintenta los webhooks: sin esto contestaríamos dos veces.
CREATE TABLE IF NOT EXISTS processed_messages (
  wa_message_id TEXT PRIMARY KEY,
  created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  wa_id        TEXT NOT NULL,
  intencion    TEXT NOT NULL,                     -- 'comprar' | 'vender' | 'informacion'
  categoria    TEXT,                              -- 'coche' | 'barco' | 'casa' | 'otro'
  nombre       TEXT,
  email        TEXT,
  payload      TEXT NOT NULL,                     -- JSON con todo lo recogido
  crm_status   TEXT NOT NULL DEFAULT 'pendiente', -- 'pendiente' | 'enviado' | 'error'
  crm_external_id TEXT,
  crm_error    TEXT,
  crm_attempts INTEGER NOT NULL DEFAULT 0,
  created_at   INTEGER NOT NULL,
  updated_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_crm_status ON leads(crm_status);
CREATE INDEX IF NOT EXISTS idx_leads_wa_id ON leads(wa_id);
`);

export interface ConversationRow {
  wa_id: string;
  profile_name: string | null;
  status: "bot" | "human";
  handoff_reason: string | null;
  privacy_notice_sent: number;
  last_inbound_at: number | null;
  created_at: number;
  updated_at: number;
}

export interface MessageRow {
  id: number;
  wa_id: string;
  role: "user" | "assistant";
  content: string;
  preview: string | null;
  wa_message_id: string | null;
  created_at: number;
}

export interface LeadRow {
  id: number;
  wa_id: string;
  intencion: string;
  categoria: string | null;
  nombre: string | null;
  email: string | null;
  payload: string;
  crm_status: "pendiente" | "enviado" | "error";
  crm_external_id: string | null;
  crm_error: string | null;
  crm_attempts: number;
  created_at: number;
  updated_at: number;
}

const now = () => Date.now();

export function getConversation(waId: string): ConversationRow | undefined {
  return db
    .prepare<[string], ConversationRow>(
      "SELECT * FROM conversations WHERE wa_id = ?",
    )
    .get(waId);
}

export function upsertConversation(
  waId: string,
  profileName: string | null,
): ConversationRow {
  const ts = now();
  db.prepare(
    `INSERT INTO conversations (wa_id, profile_name, last_inbound_at, created_at, updated_at)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(wa_id) DO UPDATE SET
       profile_name    = COALESCE(excluded.profile_name, conversations.profile_name),
       last_inbound_at = excluded.last_inbound_at,
       updated_at      = excluded.updated_at`,
  ).run(waId, profileName, ts, ts, ts);
  return getConversation(waId)!;
}

export function setConversationStatus(
  waId: string,
  status: "bot" | "human",
  reason?: string,
): void {
  db.prepare(
    "UPDATE conversations SET status = ?, handoff_reason = ?, updated_at = ? WHERE wa_id = ?",
  ).run(status, reason ?? null, now(), waId);
}

export function markPrivacyNoticeSent(waId: string): void {
  db.prepare(
    "UPDATE conversations SET privacy_notice_sent = 1, updated_at = ? WHERE wa_id = ?",
  ).run(now(), waId);
}

/**
 * Devuelve `true` sólo la primera vez que se ve un `wa_message_id`.
 * Meta reintenta la entrega de los webhooks hasta que responde 200, y a veces
 * incluso después; sin este candado el cliente recibiría respuestas duplicadas.
 */
export function claimInboundMessage(waMessageId: string): boolean {
  const result = db
    .prepare(
      "INSERT OR IGNORE INTO processed_messages (wa_message_id, created_at) VALUES (?, ?)",
    )
    .run(waMessageId, now());
  return result.changes === 1;
}

export function appendMessage(params: {
  waId: string;
  role: "user" | "assistant";
  content: unknown;
  preview?: string | null;
  waMessageId?: string | null;
}): void {
  db.prepare(
    `INSERT INTO messages (wa_id, role, content, preview, wa_message_id, created_at)
     VALUES (?, ?, ?, ?, ?, ?)`,
  ).run(
    params.waId,
    params.role,
    JSON.stringify(params.content),
    params.preview ?? null,
    params.waMessageId ?? null,
    now(),
  );
}

/** Historial reciente, en orden cronológico, para reconstruir el contexto. */
export function getRecentMessages(waId: string, limit = 40): MessageRow[] {
  const rows = db
    .prepare<[string, number], MessageRow>(
      "SELECT * FROM messages WHERE wa_id = ? ORDER BY id DESC LIMIT ?",
    )
    .all(waId, limit);
  return rows.reverse();
}

export function insertLead(params: {
  waId: string;
  intencion: string;
  categoria?: string | null;
  nombre?: string | null;
  email?: string | null;
  payload: unknown;
}): number {
  const ts = now();
  const result = db
    .prepare(
      `INSERT INTO leads (wa_id, intencion, categoria, nombre, email, payload, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
    )
    .run(
      params.waId,
      params.intencion,
      params.categoria ?? null,
      params.nombre ?? null,
      params.email ?? null,
      JSON.stringify(params.payload),
      ts,
      ts,
    );
  return Number(result.lastInsertRowid);
}

export function markLeadSynced(id: number, externalId?: string): void {
  db.prepare(
    "UPDATE leads SET crm_status = 'enviado', crm_external_id = ?, crm_error = NULL, updated_at = ? WHERE id = ?",
  ).run(externalId ?? null, now(), id);
}

export function markLeadFailed(id: number, error: string): void {
  db.prepare(
    `UPDATE leads
     SET crm_status = 'error', crm_error = ?, crm_attempts = crm_attempts + 1, updated_at = ?
     WHERE id = ?`,
  ).run(error.slice(0, 500), now(), id);
}

export function getLeadById(id: number): LeadRow | undefined {
  return db
    .prepare<[number], LeadRow>("SELECT * FROM leads WHERE id = ?")
    .get(id);
}

/** Leads que aún no han llegado al dashboard, para reintentarlos. */
export function getUnsyncedLeads(limit = 20): LeadRow[] {
  return db
    .prepare<[number, number], LeadRow>(
      `SELECT * FROM leads
       WHERE crm_status != 'enviado' AND crm_attempts < ?
       ORDER BY id ASC LIMIT ?`,
    )
    .all(10, limit);
}

export function listLeads(limit: number, offset: number): LeadRow[] {
  return db
    .prepare<[number, number], LeadRow>(
      "SELECT * FROM leads ORDER BY id DESC LIMIT ? OFFSET ?",
    )
    .all(limit, offset);
}

export function listConversations(limit: number, offset: number): ConversationRow[] {
  return db
    .prepare<[number, number], ConversationRow>(
      "SELECT * FROM conversations ORDER BY last_inbound_at DESC LIMIT ? OFFSET ?",
    )
    .all(limit, offset);
}
