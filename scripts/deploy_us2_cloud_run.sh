#!/usr/bin/env bash
# Builds ONE slim image and deploys BOTH scale-to-zero Cloud Run services:
#   - fintrace-ingestion-worker (private, Pub/Sub push OIDC)
#   - fintrace-tool-api         (read-only endpoints only)
# Also wires the Pub/Sub push subscription -> /pubsub/ingest.
#
# Usage:
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/deploy_us2_cloud_run.sh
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

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT (or define it in .env)}"
LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
AR_REPO="${AR_REPO:-fintrace-demo}"
IMAGE="${LOCATION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/fintrace-pipeline:latest"

BUCKET="${GCS_RAW_BUCKET:-${PROJECT_ID}-fintrace-sec-raw}"
TOPIC="${PUBSUB_TOPIC:-fintrace-sec-ingestion}"
SUBSCRIPTION="${PUBSUB_SUBSCRIPTION:-fintrace-sec-ingestion-push}"
BQ_DATASET="${BQ_DATASET:-fintrace_sec}"
BQ_LOCATION="${BQ_LOCATION:-$LOCATION}"
SQL_INSTANCE_CONN="${CLOUD_SQL_INSTANCE_CONNECTION_NAME:-}"
PG_DATABASE="${PG_DATABASE:-fintrace}"
PG_USER="${PG_USER:-fintrace}"
PG_PASSWORD_SECRET="${PG_PASSWORD_SECRET:-}"
SEC_USER_AGENT="${SEC_USER_AGENT:-FinTraceDemo/0.1 (demo@fintrace.local)}"
EMBEDDINGS_ENABLED="${EMBEDDINGS_ENABLED:-true}"
MAX_CHUNKS="${MAX_CHUNKS_PER_FILING:-100}"

INGESTOR_SA="fintrace-ingestor@${PROJECT_ID}.iam.gserviceaccount.com"
API_SA="fintrace-tool-api@${PROJECT_ID}.iam.gserviceaccount.com"
PUSH_SA="fintrace-pubsub-push@${PROJECT_ID}.iam.gserviceaccount.com"

echo "Building single shared container image: ${IMAGE}"
gcloud builds submit \
  --project="${PROJECT_ID}" \
  --region="${LOCATION}" \
  --config=/dev/stdin . <<YAML
steps:
  - name: gcr.io/cloud-builders/docker
    args: ["build", "-f", "Dockerfile.pipeline", "-t", "${IMAGE}", "."]
images: ["${IMAGE}"]
YAML

COMMON_ENV="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${LOCATION},GCS_RAW_BUCKET=${BUCKET},BQ_DATASET=${BQ_DATASET},BQ_LOCATION=${BQ_LOCATION},PG_DATABASE=${PG_DATABASE},PG_USER=${PG_USER},SEC_USER_AGENT=${SEC_USER_AGENT},EMBEDDINGS_ENABLED=${EMBEDDINGS_ENABLED},MAX_CHUNKS_PER_FILING=${MAX_CHUNKS}"
EXTRA_FLAGS=()
if [[ -n "${SQL_INSTANCE_CONN}" ]]; then
  COMMON_ENV="${COMMON_ENV},CLOUD_SQL_INSTANCE_CONNECTION_NAME=${SQL_INSTANCE_CONN}"
  EXTRA_FLAGS+=(--add-cloudsql-instances="${SQL_INSTANCE_CONN}")
fi
if [[ -n "${PG_PASSWORD_SECRET}" ]]; then
  EXTRA_FLAGS+=(--set-secrets="PG_PASSWORD=${PG_PASSWORD_SECRET}:latest")
fi

echo "Deploying fintrace-ingestion-worker (min=0, max=1, 512Mi, private)..."
gcloud run deploy fintrace-ingestion-worker \
  --project="${PROJECT_ID}" \
  --region="${LOCATION}" \
  --image="${IMAGE}" \
  --service-account="${INGESTOR_SA}" \
  --min-instances=0 \
  --max-instances=1 \
  --cpu=1 \
  --memory=512Mi \
  --cpu-throttling \
  --no-allow-unauthenticated \
  --set-env-vars="${COMMON_ENV}" \
  --command="sh" \
  --args="-c,uvicorn fintrace_pipeline.worker_app:create_worker_app --factory --host 0.0.0.0 --port \${PORT:-8080}" \
  "${EXTRA_FLAGS[@]}" \
  --quiet

WORKER_URL="$(gcloud run services describe fintrace-ingestion-worker \
  --project="${PROJECT_ID}" --region="${LOCATION}" --format="value(status.url)")"

echo "Granting Pub/Sub push SA invoker permission on fintrace-ingestion-worker..."
gcloud run services add-iam-policy-binding fintrace-ingestion-worker \
  --project="${PROJECT_ID}" \
  --region="${LOCATION}" \
  --member="serviceAccount:${PUSH_SA}" \
  --role="roles/run.invoker" >/dev/null

echo "Ensuring Pub/Sub push subscription '${SUBSCRIPTION}' -> ${WORKER_URL}/pubsub/ingest..."
if gcloud pubsub subscriptions describe "${SUBSCRIPTION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud pubsub subscriptions update "${SUBSCRIPTION}" \
    --project="${PROJECT_ID}" \
    --push-endpoint="${WORKER_URL}/pubsub/ingest" \
    --push-auth-service-account="${PUSH_SA}" \
    --ack-deadline=120 \
    --min-retry-delay=10s \
    --max-retry-delay=300s
else
  gcloud pubsub subscriptions create "${SUBSCRIPTION}" \
    --project="${PROJECT_ID}" \
    --topic="${TOPIC}" \
    --push-endpoint="${WORKER_URL}/pubsub/ingest" \
    --push-auth-service-account="${PUSH_SA}" \
    --ack-deadline=120 \
    --min-retry-delay=10s \
    --max-retry-delay=300s
fi

echo "Deploying fintrace-tool-api (min=0, max=1, 512Mi, strictly read-only)..."
AUTH_FLAG="--no-allow-unauthenticated"
if [[ "${ALLOW_PUBLIC_TOOL_API:-false}" == "true" ]]; then
  AUTH_FLAG="--allow-unauthenticated"
fi

gcloud run deploy fintrace-tool-api \
  --project="${PROJECT_ID}" \
  --region="${LOCATION}" \
  --image="${IMAGE}" \
  --service-account="${API_SA}" \
  --min-instances=0 \
  --max-instances=1 \
  --cpu=1 \
  --memory=512Mi \
  --cpu-throttling \
  "${AUTH_FLAG}" \
  --set-env-vars="${COMMON_ENV}" \
  "${EXTRA_FLAGS[@]}" \
  --quiet

TOOL_API_URL="$(gcloud run services describe fintrace-tool-api \
  --project="${PROJECT_ID}" --region="${LOCATION}" --format="value(status.url)")"

echo ""
echo "Deployment complete!"
echo "  Ingestion Worker: ${WORKER_URL} (private, Pub/Sub push)"
echo "  Read-Only API:    ${TOOL_API_URL}"
echo ""
echo "Set TOOL_API_BASE_URL=${TOOL_API_URL} in your agent .env."
