import pino from "pino";
import { config } from "./config.js";

export const logger = pino({
  level: config.NODE_ENV === "production" ? "info" : "debug",
  // Nunca dejes que un token acabe en los logs.
  redact: {
    paths: [
      "req.headers.authorization",
      "req.headers['x-hub-signature-256']",
      "token",
      "*.token",
    ],
    censor: "[oculto]",
  },
});
