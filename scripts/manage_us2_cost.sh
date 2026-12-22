#!/usr/bin/env bash
# Cost-control helper for FinTrace US2 demo resources.
# Usage:
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh stop-db
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh start-db
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh trigger AAPL 10-K
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh teardown
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"

# Load unset variables from .env if present (explicit env vars take precedence).
if [[ -f "${ENV_FILE}" ]]; then
  while IFS='=' read -r key value || [[ -n "${key}" ]]; do
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ -z "${key}" || "${key}" == \#* || ! "${key}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && continue
    if [[ -z "${!key+x}" ]]; then
      value="${value%$'\r'}"
      value="${value#\"}"
      value="${value%\"}"
      value="${value#\'}"
      value="${value%\'}"
      export "${key}=${value}"
    fi
  done < "${ENV_FILE}"
fi

CMD="${1:-}"
PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT (or define it in .env)}"
LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SQL_INSTANCE="${CLOUD_SQL_INSTANCE:-fintrace-pg-demo}"
TOPIC="${PUBSUB_TOPIC:-fintrace-sec-ingestion}"
SUBSCRIPTION="${PUBSUB_SUBSCRIPTION:-fintrace-sec-ingestion-push}"
BUCKET="${GCS_RAW_BUCKET:-${PROJECT_ID}-fintrace-sec-raw}"
BQ_DATASET="${BQ_DATASET:-fintrace_sec}"

case "${CMD}" in
  stop-db)
    echo "Stopping Cloud SQL '${SQL_INSTANCE}' (drops compute billing to \$0/hr)..."
    gcloud sql instances patch "${SQL_INSTANCE}" \
      --activation-policy=NEVER \
      --project="${PROJECT_ID}" \
      --quiet
    ;;
  start-db)
    echo "Starting Cloud SQL '${SQL_INSTANCE}' for demo..."
    gcloud sql instances patch "${SQL_INSTANCE}" \
      --activation-policy=ALWAYS \
      --project="${PROJECT_ID}" \
      --quiet
    ;;
  trigger)
    TICKER="${2:-AAPL}"
    FORM="${3:-10-K}"
    PAYLOAD="{\"ticker\":\"${TICKER}\",\"form_types\":[\"${FORM}\"],\"limit\":1}"
    echo "Publishing ingestion message to ${TOPIC}: ${PAYLOAD}"
    gcloud pubsub topics publish "${TOPIC}" \
      --project="${PROJECT_ID}" \
      --message="${PAYLOAD}"
    ;;
  teardown)
    echo "Deleting FinTrace US2 demo resources in ${PROJECT_ID}..."
    gcloud pubsub subscriptions delete "${SUBSCRIPTION}" --project="${PROJECT_ID}" --quiet || true
    gcloud pubsub topics delete "${TOPIC}" --project="${PROJECT_ID}" --quiet || true
    gcloud run services delete fintrace-ingestion-worker --region="${LOCATION}" --project="${PROJECT_ID}" --quiet || true
    gcloud run services delete fintrace-tool-api --region="${LOCATION}" --project="${PROJECT_ID}" --quiet || true
    bq rm -r -f -d "${PROJECT_ID}:${BQ_DATASET}" || true
    gcloud storage rm -r "gs://${BUCKET}" --project="${PROJECT_ID}" || true
    gcloud sql instances delete "${SQL_INSTANCE}" --project="${PROJECT_ID}" --quiet || true
    echo "Teardown complete."
    ;;
  *)
    echo "Usage: $0 {stop-db|start-db|trigger [TICKER] [FORM]|teardown}"
    exit 1
    ;;
esac
