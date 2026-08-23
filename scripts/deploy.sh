#!/usr/bin/env bash
# Despliega el bot en Cloud Run, en la misma región que el dashboard.
#
#   ./scripts/deploy.sh
#
# Antes de la primera ejecución hay que crear los secretos: ver README.md.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-europe-southwest1}"
SERVICE="${SERVICE:-sidonia-whatsapp-bot}"

if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  echo "Falta PROJECT_ID. Usa: PROJECT_ID=tu-proyecto ./scripts/deploy.sh" >&2
  exit 1
fi

echo "Desplegando ${SERVICE} en ${PROJECT_ID}/${REGION}…"

gcloud run deploy "${SERVICE}" \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --source . \
  --allow-unauthenticated \
  --min-instances 1 \
  --max-instances 5 \
  --memory 512Mi \
  --timeout 120s \
  --set-env-vars "WHATSAPP_PHONE_NUMBER_ID=${WHATSAPP_PHONE_NUMBER_ID:?falta WHATSAPP_PHONE_NUMBER_ID}" \
  --set-env-vars "BUSINESS_NAME=${BUSINESS_NAME:-Sidonia}" \
  --set-env-vars "CONVERSATION_BACKEND=${CONVERSATION_BACKEND:-firestore}" \
  --set-env-vars "HANDOFF_NUMBERS=${HANDOFF_NUMBERS:-}" \
  --set-env-vars "SHOPIFY_SHOP=${SHOPIFY_SHOP:-}" \
  --set-env-vars "SHOPIFY_PUBLIC_DOMAIN=${SHOPIFY_PUBLIC_DOMAIN:-}" \
  --set-env-vars "LEADS_WEBHOOK_URL=${LEADS_WEBHOOK_URL:-}" \
  --set-env-vars "CATALOG_API_URL=${CATALOG_API_URL:-}" \
  --set-secrets "WHATSAPP_VERIFY_TOKEN=whatsapp-verify-token:latest" \
  --set-secrets "WHATSAPP_ACCESS_TOKEN=whatsapp-access-token:latest" \
  --set-secrets "WHATSAPP_APP_SECRET=whatsapp-app-secret:latest" \
  --set-secrets "ANTHROPIC_API_KEY=anthropic-api-key:latest" \
  --set-secrets "SHOPIFY_ACCESS_TOKEN=shopify-access-token:latest"

URL="$(gcloud run services describe "${SERVICE}" \
  --project "${PROJECT_ID}" --region "${REGION}" --format 'value(status.url)')"

echo
echo "Desplegado: ${URL}"
echo "URL de callback para Meta: ${URL}/webhook"
echo "Comprobación:  curl ${URL}/health"
