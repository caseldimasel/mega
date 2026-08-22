import Fastify from "fastify";
import { config, shopifyEnabled } from "./config.js";
import { logger } from "./logger.js";
import { registerWhatsAppWebhook } from "./whatsapp/webhook.js";
import { registerApi } from "./api.js";
import { startCrmRetryLoop } from "./crm/index.js";

const app = Fastify({ loggerInstance: logger, trustProxy: true });

app.get("/health", async () => ({
  ok: true,
  shopify: shopifyEnabled ? "conectado" : "sin configurar",
  dashboard: config.CRM_WEBHOOK_URL ? "push" : "pull",
}));

await registerWhatsAppWebhook(app);
await registerApi(app);

startCrmRetryLoop();

const shutdown = async (signal: string) => {
  logger.info({ signal }, "Apagando");
  await app.close();
  process.exit(0);
};
process.on("SIGTERM", () => void shutdown("SIGTERM"));
process.on("SIGINT", () => void shutdown("SIGINT"));

try {
  await app.listen({ port: config.PORT, host: config.HOST });
  logger.info(
    {
      webhook: `/webhook/whatsapp`,
      shopify: shopifyEnabled,
      dashboard: config.CRM_WEBHOOK_URL ? "push" : "pull",
    },
    `${config.BUSINESS_NAME} · agente de WhatsApp en marcha`,
  );
} catch (error) {
  logger.error({ error }, "No se pudo arrancar el servidor");
  process.exit(1);
}
