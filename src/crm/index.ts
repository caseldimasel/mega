import { config } from "../config.js";
import { logger } from "../logger.js";
import {
  getLeadById,
  getUnsyncedLeads,
  insertLead,
  markLeadFailed,
  markLeadSynced,
  type LeadRow,
} from "../db.js";

export interface LeadInput {
  waId: string;
  intencion: "comprar" | "vender" | "informacion";
  categoria?: "coche" | "barco" | "casa" | "otro";
  nombre?: string;
  email?: string;
  presupuesto?: string;
  ubicacion?: string;
  /** Ficha del vehículo/inmueble que el cliente quiere vender. */
  articulo?: Record<string, unknown>;
  /** Producto de la web por el que pregunta. */
  productoInteres?: string;
  notas?: string;
}

/**
 * Payload que se envía al dashboard. Es un contrato estable y plano a
 * propósito: si el dashboard espera otros nombres de campo, se mapea aquí y en
 * ningún otro sitio.
 */
function toCrmPayload(lead: LeadRow) {
  const payload = JSON.parse(lead.payload) as Record<string, unknown>;
  return {
    origen: "whatsapp",
    lead_id: lead.id,
    telefono: lead.wa_id,
    nombre: lead.nombre,
    email: lead.email,
    intencion: lead.intencion,
    categoria: lead.categoria,
    creado_en: new Date(lead.created_at).toISOString(),
    ...payload,
  };
}

/** Guarda el lead en local y lanza el envío al dashboard sin bloquear la respuesta. */
export function captureLead(input: LeadInput): number {
  const { waId, intencion, categoria, nombre, email, ...rest } = input;

  const id = insertLead({
    waId,
    intencion,
    categoria,
    nombre,
    email,
    payload: rest,
  });

  // El cliente no debe esperar a que el CRM conteste. Si falla, el reintento
  // periódico lo recoge.
  void pushLead(id).catch((error) => {
    logger.error({ error, leadId: id }, "Fallo al enviar el lead al dashboard");
  });

  return id;
}

async function pushLead(leadId: number): Promise<void> {
  const lead = getLeadById(leadId);
  if (!lead) return;
  await sendToCrm(lead);
}

async function sendToCrm(lead: LeadRow): Promise<void> {
  if (!config.CRM_WEBHOOK_URL) {
    // Modo PULL: el dashboard lee de /api/leads. El lead ya está guardado, así
    // que lo damos por bueno en lugar de acumular reintentos eternos.
    markLeadSynced(lead.id);
    return;
  }

  try {
    const response = await fetch(config.CRM_WEBHOOK_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(config.CRM_AUTH_HEADER
          ? { Authorization: config.CRM_AUTH_HEADER }
          : {}),
      },
      body: JSON.stringify(toCrmPayload(lead)),
      signal: AbortSignal.timeout(10_000),
    });

    if (!response.ok) {
      const text = await response.text().catch(() => "");
      markLeadFailed(lead.id, `HTTP ${response.status}: ${text}`);
      return;
    }

    const body = (await response.json().catch(() => ({}))) as {
      id?: string | number;
    };
    markLeadSynced(lead.id, body.id !== undefined ? String(body.id) : undefined);
    logger.info({ leadId: lead.id }, "Lead enviado al dashboard");
  } catch (error) {
    markLeadFailed(lead.id, error instanceof Error ? error.message : String(error));
  }
}

/**
 * Reintenta los leads que no llegaron al dashboard. Se detiene a los 10
 * intentos por lead (ver `getUnsyncedLeads`) para no machacar un endpoint caído.
 */
export function startCrmRetryLoop(intervalMs = 60_000): NodeJS.Timeout {
  const timer = setInterval(() => {
    const pending = getUnsyncedLeads(20);
    for (const lead of pending) {
      void sendToCrm(lead);
    }
  }, intervalMs);
  timer.unref();
  return timer;
}
