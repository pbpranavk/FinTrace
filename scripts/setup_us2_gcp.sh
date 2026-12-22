#!/usr/bin/env bash
# Idempotent, cost-guarded GCP bootstrap for FinTrace US2 Data & Backend Pipeline.
#
# By default, provisions ONLY free-tier resources (GCS, Pub/Sub, BigQuery, SAs).
# Cloud SQL (db-f1-micro, ~$0.01/hr running, ~$0.40/mo HDD disk stopped) is ONLY
# created when ENABLE_CLOUD_SQL=true is explicitly passed.
#
# Usage:
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/setup_us2_gcp.sh
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ENABLE_CLOUD_SQL=true PG_PASSWORD=... ./scripts/setup_us2_gcp.sh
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
BUCKET="${GCS_RAW_BUCKET:-${PROJECT_ID}-fintrace-sec-raw}"
TOPIC="${PUBSUB_TOPIC:-fintrace-sec-ingestion}"
BQ_DATASET="${BQ_DATASET:-fintrace_sec}"
BQ_LOCATION="${BQ_LOCATION:-$LOCATION}"
AR_REPO="${AR_REPO:-fintrace-demo}"
SQL_INSTANCE="${CLOUD_SQL_INSTANCE:-fintrace-pg-demo}"
PG_DATABASE="${PG_DATABASE:-fintrace}"
PG_USER="${PG_USER:-fintrace}"
ENABLE_CLOUD_SQL="${ENABLE_CLOUD_SQL:-false}"

INGESTOR_SA="fintrace-ingestor@${PROJECT_ID}.iam.gserviceaccount.com"
API_SA="fintrace-tool-api@${PROJECT_ID}.iam.gserviceaccount.com"
PUSH_SA="fintrace-pubsub-push@${PROJECT_ID}.iam.gserviceaccount.com"

echo "Enabling minimal US2 GCP APIs in ${PROJECT_ID}..."
APIS=(
  storage.googleapis.com
  pubsub.googleapis.com
  run.googleapis.com
  bigquery.googleapis.com
  artifactregistry.googleapis.com
  cloudbuild.googleapis.com
  iam.googleapis.com
  aiplatform.googleapis.com
  secretmanager.googleapis.com
)
if [[ "${ENABLE_CLOUD_SQL}" == "true" ]]; then
  APIS+=(sqladmin.googleapis.com)
fi
gcloud services enable "${APIS[@]}" --project="${PROJECT_ID}"

echo "Creating Artifact Registry repo (keep only latest images to stay in 500 MB free tier)..."
if ! gcloud artifacts repositories describe "${AR_REPO}" \
  --location="${LOCATION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${LOCATION}" \
    --description="FinTrace minimal demo container images" \
    --project="${PROJECT_ID}"
fi

echo "Ensuring GCS bucket gs://${BUCKET} (${LOCATION}, 30-day lifecycle auto-delete)..."
if ! gcloud storage buckets describe "gs://${BUCKET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --location="${LOCATION}" \
    --uniform-bucket-level-access \
    --default-storage-class=STANDARD
fi

LIFECYCLE_FILE="$(mktemp)"
cat > "${LIFECYCLE_FILE}" <<'JSON'
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {"age": 30, "matchesPrefix": ["raw/", "companyfacts/"]}
    }
  ]
}
JSON
gcloud storage buckets update "gs://${BUCKET}" --lifecycle-file="${LIFECYCLE_FILE}" --project="${PROJECT_ID}"
rm -f "${LIFECYCLE_FILE}"

echo "Ensuring Pub/Sub topic ${TOPIC}..."
if ! gcloud pubsub topics describe "${TOPIC}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud pubsub topics create "${TOPIC}" --project="${PROJECT_ID}"
fi

echo "Optional: GCS OBJECT_FINALIZE notification on raw/ -> ${TOPIC}"
if [[ "${ENABLE_GCS_NOTIFICATION:-true}" == "true" ]]; then
  if ! gcloud storage buckets notifications list "gs://${BUCKET}" --project="${PROJECT_ID}" 2>/dev/null | grep -q "${TOPIC}"; then
    gcloud storage buckets notifications create "gs://${BUCKET}" \
      --topic="${TOPIC}" \
      --event-types=OBJECT_FINALIZE \
      --object-prefix="raw/" \
      --payload-format=json \
      --project="${PROJECT_ID}"
  fi
fi

echo "Ensuring BigQuery dataset ${PROJECT_ID}.${BQ_DATASET} (${BQ_LOCATION}) and normalized tables..."
if ! bq --project_id="${PROJECT_ID}" show --dataset "${BQ_DATASET}" >/dev/null 2>&1; then
  bq --project_id="${PROJECT_ID}" --location="${BQ_LOCATION}" mk \
    --dataset \
    --description="FinTrace US2 normalized SEC filings and XBRL financial facts" \
    "${PROJECT_ID}:${BQ_DATASET}"
fi

RENDERED_BQ_SQL="$(sed \
  -e "s|\${PROJECT_ID}|${PROJECT_ID}|g" \
  -e "s|\${DATASET}|${BQ_DATASET}|g" \
  -e "s|\${LOCATION}|${BQ_LOCATION}|g" \
  "${REPO_ROOT}/sql/bigquery_schema.sql")"
printf '%s\n' "${RENDERED_BQ_SQL}" | \
  bq --project_id="${PROJECT_ID}" query --use_legacy_sql=false --location="${BQ_LOCATION}"

create_sa_if_missing() {
  local sa_name="$1"
  local display="$2"
  local email="${sa_name}@${PROJECT_ID}.iam.gserviceaccount.com"
  if ! gcloud iam service-accounts describe "${email}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud iam service-accounts create "${sa_name}" \
      --display-name="${display}" \
      --project="${PROJECT_ID}"
  fi
}

echo "Ensuring least-privilege service accounts..."
create_sa_if_missing "fintrace-ingestor" "FinTrace US2 Ingestion Worker"
create_sa_if_missing "fintrace-tool-api" "FinTrace US2 Read-Only Tool API"
create_sa_if_missing "fintrace-pubsub-push" "FinTrace US2 Pub/Sub Push Invoker"

# Ingestion worker permissions (read/write GCS, load/query BQ, Vertex embeddings, Cloud SQL)
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member="serviceAccount:${INGESTOR_SA}" \
  --role="roles/storage.objectAdmin" >/dev/null

for role in roles/bigquery.dataEditor roles/bigquery.jobUser roles/aiplatform.user roles/cloudsql.client; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${INGESTOR_SA}" \
    --role="${role}" >/dev/null
done

# Tool API permissions (strictly read-only BQ + Cloud SQL + Vertex query embeddings)
for role in roles/bigquery.dataViewer roles/bigquery.jobUser roles/aiplatform.user roles/cloudsql.client; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${API_SA}" \
    --role="${role}" >/dev/null
done

if [[ "${ENABLE_CLOUD_SQL}" == "true" ]]; then
  PG_PASSWORD="${PG_PASSWORD:?Set PG_PASSWORD when ENABLE_CLOUD_SQL=true}"
  echo "Creating minimal Cloud SQL PostgreSQL instance '${SQL_INSTANCE}' (db-f1-micro, zonal, 10GB pd-hdd)..."
  if ! gcloud sql instances describe "${SQL_INSTANCE}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud sql instances create "${SQL_INSTANCE}" \
      --project="${PROJECT_ID}" \
      --database-version=POSTGRES_16 \
      --region="${LOCATION}" \
      --edition=ENTERPRISE \
      --tier=db-f1-micro \
      --storage-type=HDD \
      --storage-size=10GB \
      --no-storage-auto-increase \
      --availability-type=zonal \
      --no-backup \
      --assign-ip
  fi

  if ! gcloud sql databases describe "${PG_DATABASE}" \
    --instance="${SQL_INSTANCE}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud sql databases create "${PG_DATABASE}" \
      --instance="${SQL_INSTANCE}" --project="${PROJECT_ID}"
  fi

  if ! gcloud sql users list --instance="${SQL_INSTANCE}" --project="${PROJECT_ID}" \
    --format="value(name)" | grep -qx "${PG_USER}"; then
    gcloud sql users create "${PG_USER}" \
      --instance="${SQL_INSTANCE}" \
      --password="${PG_PASSWORD}" \
      --project="${PROJECT_ID}"
  fi

  echo "Cloud SQL connection name: ${PROJECT_ID}:${LOCATION}:${SQL_INSTANCE}"
  echo "TIP: Stop Cloud SQL after your demo with: ./scripts/manage_us2_cost.sh stop-db"
else
  echo "Skipping Cloud SQL creation (ENABLE_CLOUD_SQL=false) to keep demo cost at \$0."
  echo "Use local pgvector (docker compose --profile data up -d postgres) or re-run with ENABLE_CLOUD_SQL=true."
fi

echo ""
echo "US2 GCP bootstrap complete."
echo "  Bucket:     gs://${BUCKET}"
echo "  Topic:      projects/${PROJECT_ID}/topics/${TOPIC}"
echo "  BQ Dataset: ${PROJECT_ID}.${BQ_DATASET}"
echo "  Push SA:    ${PUSH_SA}"
