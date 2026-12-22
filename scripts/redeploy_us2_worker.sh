#!/usr/bin/env bash
# Rebuild and update only the existing ingestion worker; retain its configuration.
# Usage: ./scripts/redeploy_us2_worker.sh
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
SERVICE="fintrace-ingestion-worker"
command -v gcloud >/dev/null || { echo "Install gcloud first." >&2; exit 1; }

# Fail before building if the worker has not been deployed yet.
gcloud run services describe "${SERVICE}" --project="${PROJECT_ID}" \
  --region="${LOCATION}" --format="value(status.url)" >/dev/null

BUILD_CONFIG="$(mktemp)"
trap 'rm -f "${BUILD_CONFIG}"' EXIT
# A unique tag ensures Cloud Run resolves a fresh image on every run.
IMAGE="${LOCATION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/fintrace-pipeline:worker-$(date -u +%Y%m%d%H%M%S)-${RANDOM}"
cat > "${BUILD_CONFIG}" <<YAML
steps:
  - name: gcr.io/cloud-builders/docker
    args: ["build", "-f", "Dockerfile.pipeline", "-t", "${IMAGE}", "."]
images: ["${IMAGE}"]
YAML

echo "Building worker image: ${IMAGE}"
gcloud builds submit "${REPO_ROOT}" --project="${PROJECT_ID}" \
  --region="${LOCATION}" --config="${BUILD_CONFIG}"

echo "Updating ${SERVICE} image (preserving existing service settings)..."
gcloud run services update "${SERVICE}" --project="${PROJECT_ID}" \
  --region="${LOCATION}" --image="${IMAGE}" --quiet

echo "Worker updated. Pub/Sub will retry pending messages automatically."
echo "Inspect logs: gcloud run services logs read ${SERVICE} --project=${PROJECT_ID} --region=${LOCATION} --limit=50"
