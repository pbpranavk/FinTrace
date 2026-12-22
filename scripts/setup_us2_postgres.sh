#!/usr/bin/env bash
# Provision the demo Cloud SQL database, store credentials, and apply pgvector DDL.
# Requires gcloud, cloud-sql-proxy v2, psql, Python 3, and application-default login.
set -euo pipefail
# Never expose passwords if invoked with bash -x.
set +x
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"
if [[ -f "${ENV_FILE}" ]]; then
  while IFS='=' read -r key value || [[ -n "${key}" ]]; do
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ -z "${key}" || "${key}" == \#* || ! "${key}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && continue
    if [[ -z "${!key+x}" ]]; then
      value="${value%$'\r'}"
      value="${value#\"}"; value="${value%\"}"
      value="${value#\'}"; value="${value%\'}"
      export "${key}=${value}"
    fi
  done < "${ENV_FILE}"
fi
for tool in gcloud cloud-sql-proxy psql python3; do
  command -v "${tool}" >/dev/null || { echo "Missing ${tool}. See docs/us2_data_pipeline.md." >&2; exit 1; }
done
PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT in .env}"
LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
INSTANCE="${CLOUD_SQL_INSTANCE:-fintrace-pg-demo}"
export PG_DATABASE="${PG_DATABASE:-fintrace}" PG_USER="${PG_USER:-fintrace}"
export PG_PASSWORD_SECRET="${PG_PASSWORD_SECRET:-fintrace-pg-password}"
# Validate the secret ID before using it with gcloud.
[[ "${PG_PASSWORD_SECRET}" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "PG_PASSWORD_SECRET must be a secret ID, not a version or resource path." >&2; exit 1; }
gcloud auth application-default print-access-token >/dev/null

echo "This provisions a billable demo Cloud SQL instance if absent. Existing passwords are never reset."
gcloud services enable sqladmin.googleapis.com secretmanager.googleapis.com aiplatform.googleapis.com --project="${PROJECT_ID}"
TEMP_DIR="$(mktemp -d /tmp/ftpg.XXXXXX)"
PROXY_PID=""
cleanup() {
  if [[ -n "${PROXY_PID}" ]]; then kill "${PROXY_PID}" 2>/dev/null || true; wait "${PROXY_PID}" 2>/dev/null || true; fi
  rm -rf "${TEMP_DIR}"
}
trap cleanup EXIT
if gcloud secrets describe "${PG_PASSWORD_SECRET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  # A failed read must stop setup rather than generate a replacement password.
  PG_PASSWORD="$(gcloud secrets versions access latest --secret="${PG_PASSWORD_SECRET}" --project="${PROJECT_ID}")"
else
  if [[ -z "${PG_PASSWORD:-}" ]]; then
    if gcloud sql instances describe "${INSTANCE}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
      echo "Existing instance: enter the existing password for ${PG_USER} (it will not be reset)."
      read -r -s -p 'Database password: ' PG_PASSWORD
      echo
    else
      PG_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    fi
  fi
fi
[[ -n "${PG_PASSWORD}" ]] || { echo "Empty database password; stopping." >&2; exit 1; }
export PG_PASSWORD
ENABLE_CLOUD_SQL=true bash "${SCRIPT_DIR}/setup_us2_gcp.sh"
export CLOUD_SQL_INSTANCE_CONNECTION_NAME
CLOUD_SQL_INSTANCE_CONNECTION_NAME="$(gcloud sql instances describe "${INSTANCE}" --project="${PROJECT_ID}" --format='value(connectionName)')"
[[ -n "${CLOUD_SQL_INSTANCE_CONNECTION_NAME}" ]] || exit 1

# A private Unix socket avoids a publicly bound listener and local port conflicts.
cloud-sql-proxy --unix-socket="${TEMP_DIR}" "${CLOUD_SQL_INSTANCE_CONNECTION_NAME}" >"${TEMP_DIR}/proxy.log" 2>&1 &
PROXY_PID=$!
SOCKET_DIR="${TEMP_DIR}/${CLOUD_SQL_INSTANCE_CONNECTION_NAME}"
for ((attempt=0; attempt<60; attempt++)); do
  [[ -S "${SOCKET_DIR}/.s.PGSQL.5432" ]] && break
  if ! kill -0 "${PROXY_PID}" 2>/dev/null; then cat "${TEMP_DIR}/proxy.log" >&2; exit 1; fi
  sleep 1
done
[[ -S "${SOCKET_DIR}/.s.PGSQL.5432" ]] || { cat "${TEMP_DIR}/proxy.log" >&2; exit 1; }
PGPASSWORD="${PG_PASSWORD}" PGCONNECT_TIMEOUT=15 psql -X --host="${SOCKET_DIR}" \
  --username="${PG_USER}" --dbname="${PG_DATABASE}" --no-password \
  --set=ON_ERROR_STOP=1 --single-transaction --file="${REPO_ROOT}/sql/pgvector_schema.sql"

# Publish the credential only after proving it works. Never write it to .env.
if ! gcloud secrets describe "${PG_PASSWORD_SECRET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  printf '%s' "${PG_PASSWORD}" >"${TEMP_DIR}/password"
  gcloud secrets create "${PG_PASSWORD_SECRET}" --replication-policy=automatic \
    --data-file="${TEMP_DIR}/password" --project="${PROJECT_ID}"
fi
for sa in fintrace-ingestor fintrace-tool-api; do
  gcloud secrets add-iam-policy-binding "${PG_PASSWORD_SECRET}" --project="${PROJECT_ID}" \
    --member="serviceAccount:${sa}@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done
python3 - "${ENV_FILE}" <<'PY'
import os
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
updates = {key: os.environ[key] for key in (
    'CLOUD_SQL_INSTANCE_CONNECTION_NAME', 'PG_PASSWORD_SECRET', 'PG_DATABASE', 'PG_USER'
)}
lines = path.read_text().splitlines() if path.exists() else []
result = []
for line in lines:
    key = line.split('=', 1)[0].strip()
    if key in updates:
        continue
    result.append(line)
result.extend(f'{key}={value}' for key, value in updates.items())
path.write_text('\n'.join(result) + '\n')
PY
unset PG_PASSWORD
echo "PostgreSQL schema ready; non-secret connection settings saved to .env."
echo "Next: ./scripts/deploy_us2_cloud_run.sh"
echo "Then: ./scripts/manage_us2_cost.sh trigger AAPL 10-K"
