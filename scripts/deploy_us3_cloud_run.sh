#!/usr/bin/env bash
# Deploy the US3 ADK agent against an existing US2 Cloud Run tool API.
# Usage: GOOGLE_CLOUD_PROJECT=my-project ./scripts/deploy_us3_cloud_run.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"

# Read data, never execute .env as shell code. Explicit exports take precedence.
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

for tool in gcloud python3; do
  command -v "${tool}" >/dev/null || { echo "Missing required tool: ${tool}" >&2; exit 1; }
done
export GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT in .env or environment}"
export GOOGLE_CLOUD_LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
PROJECT_ID="${GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION}"
SERVICE="${AGENT_SERVICE:-fintrace-agent}"
TOOL_SERVICE="${TOOL_API_SERVICE:-fintrace-tool-api}"
TOOL_REGION="${TOOL_API_REGION:-${REGION}}"
AR_REPO="${AR_REPO:-fintrace-demo}"
AGENT_SA="fintrace-agent@${PROJECT_ID}.iam.gserviceaccount.com"
RELEASE=us3
if [[ "${DEPLOY_UI:-false}" == "true" ]]; then RELEASE=us4; fi
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/fintrace-agent:${RELEASE}-$(date -u +%Y%m%d%H%M%S)-${RANDOM}"

# Fail before building if the required backend is absent. Use its canonical token audience.
export TOOL_API_BASE_URL
TOOL_API_BASE_URL="$(gcloud run services describe "${TOOL_SERVICE}" \
  --project="${PROJECT_ID}" --region="${TOOL_REGION}" --format='value(status.url)')"
[[ -n "${TOOL_API_BASE_URL}" ]] || { echo "Tool API has no deployed URL." >&2; exit 1; }

umask 077
DEPLOY_TMP="$(mktemp -d)"
trap 'rm -rf "${DEPLOY_TMP}"' EXIT
export DEPLOY_TMP REPO_ROOT
export DEPLOY_UI="${DEPLOY_UI:-false}"
python3 - <<'PY'
import json
import os
import shutil
from pathlib import Path

root = Path(os.environ["REPO_ROOT"])
tmp = Path(os.environ["DEPLOY_TMP"])
# Upload only agent source and explicitly approved build files, never the workspace.
source = tmp / "source"
source.mkdir()
for name in ("README.md", "pyproject.toml"):
    shutil.copy2(root / name, source / name)
shutil.copy2(root / ("Dockerfile.ui" if os.environ["DEPLOY_UI"] == "true" else "Dockerfile"), source / "Dockerfile")
if os.environ["DEPLOY_UI"] == "true":
    for name in ("package.json", "package-lock.json", "index.html", "tsconfig.json", "vite.config.ts"):
        target = source / "frontend" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / "frontend" / name, target)
    for file in (root / "frontend" / "src").rglob("*"):
        relative = file.relative_to(root)
        if (file.is_file() and not file.is_symlink() and file.suffix in {".tsx", ".ts", ".css", ".svg"}
                and not any(part.startswith(".") for part in relative.parts)):
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
for file in (root / "earnings_research_agent").rglob("*"):
    relative = file.relative_to(root)
    if (file.is_file() and not file.is_symlink() and file.suffix in {".py", ".json"}
            and not any(part.startswith(".") or part == "__pycache__" for part in relative.parts)):
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, target)
env = {
    "GOOGLE_CLOUD_PROJECT": os.environ["GOOGLE_CLOUD_PROJECT"],
    "GOOGLE_CLOUD_LOCATION": os.environ.get("VERTEX_AI_LOCATION", "global"),
    "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
    "APP_ENV": "production",
    "CLOUD_TRACE_ENABLED": os.environ.get("CLOUD_TRACE_ENABLED", "true"),
    "MODEL_ARMOR_LOCATION": os.environ.get("MODEL_ARMOR_LOCATION", os.environ["GOOGLE_CLOUD_LOCATION"]),
    "ADK_MODEL": os.environ.get("ADK_MODEL", "gemini-3.5-flash"),
    "APP_NAME": os.environ.get("APP_NAME", "earnings_research_agent"),
    "TOOL_API_BASE_URL": os.environ["TOOL_API_BASE_URL"],
    "TOOL_API_AUTH_MODE": "google",
    "TOOL_API_AUDIENCE": os.environ["TOOL_API_BASE_URL"],
}
for key in ("RUN_TOKEN_BUDGET", "MAX_OUTPUT_TOKENS", "MAX_MODEL_CALLS", "LOG_LEVEL", "USE_SECRET_MANAGER", "SECRET_MANAGER_PRELOAD_IDS",
            "MODEL_ARMOR_ENABLED", "MODEL_ARMOR_LOCATION", "MODEL_ARMOR_PROMPT_TEMPLATE",
            "MODEL_ARMOR_RESPONSE_TEMPLATE", "MODEL_ARMOR_FAIL_CLOSED"):
    if os.environ.get(key):
        env[key] = os.environ[key]
if env.get("MODEL_ARMOR_ENABLED", "").lower() in {"true", "1", "yes", "on"}:
    if not (env.get("MODEL_ARMOR_PROMPT_TEMPLATE") or env.get("MODEL_ARMOR_RESPONSE_TEMPLATE")):
        raise SystemExit("Model Armor enabled but no templates configured. Run setup_gcp.sh first.")
if os.environ.get("TOOL_API_KEY") and not os.environ.get("TOOL_API_KEY_SECRET"):
    raise SystemExit("Set TOOL_API_KEY_SECRET to an existing Secret Manager secret; do not deploy a plaintext key.")
if os.environ["DEPLOY_UI"] == "true" and os.environ.get("UI_ALLOWED_ORIGINS"):
    env["UI_ALLOWED_ORIGINS"] = os.environ["UI_ALLOWED_ORIGINS"]
(tmp / "env.json").write_text(json.dumps(env))
PY

echo "Enabling APIs and configuring agent identity..."
APIS=(cloudtrace.googleapis.com run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com aiplatform.googleapis.com)
if [[ -n "${TOOL_API_KEY_SECRET:-}${SECRET_MANAGER_PRELOAD_IDS:-}" ]]; then
  APIS+=(secretmanager.googleapis.com)
fi
if [[ "${MODEL_ARMOR_ENABLED:-false}" =~ ^(true|TRUE|1|yes|on)$ ]]; then
  APIS+=(modelarmor.googleapis.com)
fi
gcloud services enable "${APIS[@]}" --project="${PROJECT_ID}"
if ! gcloud artifacts repositories describe "${AR_REPO}" --project="${PROJECT_ID}" \
  --location="${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" --project="${PROJECT_ID}" \
    --location="${REGION}" --repository-format=docker
fi
if ! gcloud iam service-accounts describe "${AGENT_SA}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create fintrace-agent --project="${PROJECT_ID}" --display-name="FinTrace ADK Agent"
fi
gcloud projects add-iam-policy-binding "${PROJECT_ID}" --member="serviceAccount:${AGENT_SA}" \
  --role=roles/aiplatform.user --condition=None --quiet >/dev/null
gcloud projects add-iam-policy-binding "${PROJECT_ID}" --member="serviceAccount:${AGENT_SA}" \
  --role=roles/cloudtrace.agent --condition=None --quiet >/dev/null
gcloud run services add-iam-policy-binding "${TOOL_SERVICE}" --project="${PROJECT_ID}" \
  --region="${TOOL_REGION}" --member="serviceAccount:${AGENT_SA}" --role=roles/run.invoker >/dev/null
if [[ "${MODEL_ARMOR_ENABLED:-false}" =~ ^(true|TRUE|1|yes|on)$ ]]; then
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" --member="serviceAccount:${AGENT_SA}" \
    --role=roles/modelarmor.user --condition=None --quiet >/dev/null
fi

# Grant access only to explicit secret IDs; never grant project-wide secret access.
EXTRA_FLAGS=(--quiet)
while IFS= read -r secret; do
  secret="${secret//[[:space:]]/}"
  [[ -z "${secret}" ]] && continue
  [[ "${secret}" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "Invalid secret ID" >&2; exit 1; }
  gcloud secrets add-iam-policy-binding "${secret}" --project="${PROJECT_ID}" \
    --member="serviceAccount:${AGENT_SA}" --role=roles/secretmanager.secretAccessor >/dev/null
done < <(printf '%s\n' "${SECRET_MANAGER_PRELOAD_IDS:-}" "${TOOL_API_KEY_SECRET:-}" | tr ',' '\n')
if [[ -n "${TOOL_API_KEY_SECRET:-}" ]]; then
  EXTRA_FLAGS+=(--set-secrets="TOOL_API_KEY=${TOOL_API_KEY_SECRET}:latest")
fi

echo "Building agent image: ${IMAGE}"
gcloud builds submit "${DEPLOY_TMP}/source" --project="${PROJECT_ID}" \
  --region="${REGION}" --tag="${IMAGE}"

COMMAND_FLAGS=(--command=adk --args='^|^web|--host|0.0.0.0|--port|8080|--allow_origins|http://localhost:8080|.')
if [[ "${DEPLOY_UI}" == "true" ]]; then
  COMMAND_FLAGS=(--command=uvicorn --args='earnings_research_agent.ui_server:create_ui_app,--factory,--host,0.0.0.0,--port,8080')
fi
AUTH_FLAG=--no-allow-unauthenticated
if [[ "${DEPLOY_UI}" == "true" && "${ALLOW_PUBLIC_AGENT:-false}" == "true" ]]; then
  AUTH_FLAG=--allow-unauthenticated
fi
echo "Deploying service ${SERVICE}..."
gcloud run deploy "${SERVICE}" --project="${PROJECT_ID}" --region="${REGION}" \
  --image="${IMAGE}" --service-account="${AGENT_SA}" --port=8080 \
  "${COMMAND_FLAGS[@]}" \
  --min-instances=0 --max-instances=1 --cpu=1 --memory=1Gi \
  --concurrency=1 --timeout=300 "${AUTH_FLAG}" \
  --env-vars-file="${DEPLOY_TMP}/env.json" "${EXTRA_FLAGS[@]}"

gcloud run services describe "${SERVICE}" --project="${PROJECT_ID}" --region="${REGION}" \
  --format='yaml(status.url,status.conditions,status.latestReadyRevisionName,status.traffic)'
echo "To open the private research UI (requires Cloud Run Invoker permission):"
echo "gcloud run services proxy ${SERVICE} --project=${PROJECT_ID} --region=${REGION} --port=8080"
echo "Then open http://localhost:8080 and run a research request."
echo "Research sessions are ephemeral in this demo deployment."
