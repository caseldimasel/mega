import "dotenv/config";
import { z } from "zod";

const optionalString = z
  .string()
  .trim()
  .optional()
  .transform((value) => (value === "" ? undefined : value));

const schema = z.object({
  PORT: z.coerce.number().int().positive().default(3000),
  HOST: z.string().default("0.0.0.0"),
  NODE_ENV: z
    .enum(["development", "production", "test"])
    .default("development"),

  WHATSAPP_VERIFY_TOKEN: z.string().min(1),
  WHATSAPP_APP_SECRET: z.string().min(1),
  WHATSAPP_TOKEN: z.string().min(1),
  WHATSAPP_PHONE_NUMBER_ID: z.string().min(1),
  WHATSAPP_GRAPH_VERSION: z.string().default("v21.0"),

  ANTHROPIC_API_KEY: optionalString,
  CLAUDE_MODEL: z.string().default("claude-opus-5"),
  CLAUDE_EFFORT: z
    .enum(["low", "medium", "high", "xhigh", "max"])
    .default("low"),

  SHOPIFY_SHOP: optionalString,
  SHOPIFY_ADMIN_TOKEN: optionalString,
  SHOPIFY_API_VERSION: z.string().default("2025-01"),
  SHOPIFY_STOREFRONT_URL: optionalString,

  CRM_WEBHOOK_URL: optionalString.pipe(z.string().url().optional()),
  CRM_AUTH_HEADER: optionalString,
  API_TOKEN: optionalString,

  DB_PATH: z.string().default("./data/sidonia.db"),
  DEBOUNCE_MS: z.coerce.number().int().min(0).default(6000),
  BUSINESS_NAME: z.string().default("Sidonia"),
  HANDOFF_NOTIFY_NUMBER: optionalString,
  PRIVACY_URL: optionalString,
  MAX_AGENT_ITERATIONS: z.coerce.number().int().min(1).max(20).default(8),
});

const parsed = schema.safeParse(process.env);

if (!parsed.success) {
  const detail = parsed.error.issues
    .map((issue) => `  · ${issue.path.join(".")}: ${issue.message}`)
    .join("\n");
  throw new Error(
    `Configuración inválida. Revisa tu .env (usa .env.example como plantilla):\n${detail}`,
  );
}

export const config = parsed.data;

/** El catálogo sólo se consulta si Shopify está configurado por completo. */
export const shopifyEnabled = Boolean(
  config.SHOPIFY_SHOP && config.SHOPIFY_ADMIN_TOKEN,
);
