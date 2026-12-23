#!/usr/bin/env bash
# Set up and verify the complete GitHub Actions evaluation gate.
# Usage: ./scripts/setup_us5_ci_auth.sh
# Overrides: PROJECT_ID=... GITHUB_REPOSITORY=owner/repo ./scripts/setup_us5_ci_auth.sh
set -euo pipefail

if [[ "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: ./scripts/setup_us5_ci_auth.sh

Configures GCP APIs, the eval service account, GitHub Workload Identity Federation,
GitHub repository variables, the CI workflow, and a required eval check on main.
Runs live Vertex AI evals in GitHub Actions and waits for a passing result.
Installs gh with Homebrew if needed; browser sign-in may be required.
Requires GCP IAM/API administration and GitHub repository admin access.
Publishes the CI workflow and eval fixtures/metric together on main if needed.
Core agent source must already be pushed. Existing protections are retained.

Overrides: PROJECT_ID, GITHUB_REPOSITORY, EVAL_ADK_MODEL, EVAL_VERTEX_LOCATION.
Model inference can incur charges. Runtime services are not deployed.
EOF
  exit 0
fi
[[ $# -eq 0 ]] || { echo "Unknown arguments. Use --help." >&2; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PROJECT_ID="${PROJECT_ID:-first-gcp-project-348710}"
GITHUB_REPOSITORY="${GITHUB_REPOSITORY:-pbpranavk/FinTrace}"
POOL_ID="fintrace-github"
PROVIDER_ID="github"
SA_ID="fintrace-eval"

for tool in gcloud python3; do
  command -v "${tool}" >/dev/null || { echo "Missing required tool: ${tool}" >&2; exit 1; }
done
[[ "${GITHUB_REPOSITORY}" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || {
  echo "GITHUB_REPOSITORY must be owner/repo." >&2; exit 1;
}
trap 'echo "Setup failed. Earlier successful changes remain; fix the error and rerun." >&2' ERR

if ! command -v gh >/dev/null; then
  if command -v brew >/dev/null; then
    echo "Installing GitHub CLI with Homebrew..."
    brew install gh
  else
    echo "Install GitHub CLI from https://cli.github.com, then rerun this script." >&2
    exit 1
  fi
fi
if ! gh auth status --hostname github.com >/dev/null 2>&1; then
  gh auth login --hostname github.com --web --scopes repo,workflow
fi
export PROJECT_ID GITHUB_REPOSITORY
python3 "${SCRIPT_DIR}/setup_us5_evals.py" preflight

if [[ -z "$(gcloud auth list --filter=status:ACTIVE --format='value(account)')" ]]; then
  gcloud auth login
fi
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
[[ "${PROJECT_NUMBER}" =~ ^[0-9]+$ ]] || { echo "Could not resolve project number." >&2; exit 1; }
SA_EMAIL="${SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
POOL_NAME="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}"
PROVIDER_NAME="${POOL_NAME}/providers/${PROVIDER_ID}"
EXPECTED_CONDITION="assertion.repository == '${GITHUB_REPOSITORY}'"

echo "Configuring CI authentication: project=${PROJECT_ID}, repository=${GITHUB_REPOSITORY}"
gcloud services enable aiplatform.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com --project="${PROJECT_ID}" --quiet

EXISTING_SA="$(gcloud iam service-accounts list --project="${PROJECT_ID}" \
  --filter="email=${SA_EMAIL}" --format='value(email)')"
if [[ -z "${EXISTING_SA}" ]]; then
  gcloud iam service-accounts create "${SA_ID}" --project="${PROJECT_ID}" \
    --display-name="FinTrace CI Evaluations" --quiet
fi

EXISTING_POOL="$(gcloud iam workload-identity-pools list --project="${PROJECT_ID}" \
  --location=global --filter="name=${POOL_NAME}" --format='value(name)')"
if [[ -z "${EXISTING_POOL}" ]]; then
  gcloud iam workload-identity-pools create "${POOL_ID}" --project="${PROJECT_ID}" \
    --location=global --display-name="FinTrace GitHub Actions" --quiet
fi

EXISTING_PROVIDER="$(gcloud iam workload-identity-pools providers list \
  --project="${PROJECT_ID}" --location=global --workload-identity-pool="${POOL_ID}" \
  --filter="name=${PROVIDER_NAME}" --format='value(name)')"
if [[ -z "${EXISTING_PROVIDER}" ]]; then
  gcloud iam workload-identity-pools providers create-oidc "${PROVIDER_ID}" \
    --project="${PROJECT_ID}" --location=global --workload-identity-pool="${POOL_ID}" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
    --attribute-condition="${EXPECTED_CONDITION}" --quiet
fi

# Check an existing provider before granting access; never silently change its trust policy.
gcloud iam workload-identity-pools providers describe "${PROVIDER_ID}" \
  --project="${PROJECT_ID}" --location=global --workload-identity-pool="${POOL_ID}" \
  --format=json | python3 -c '
import json, sys
p = json.load(sys.stdin)
expected = sys.argv[1]
mapping = p.get("attributeMapping", {})
if (p.get("state") != "ACTIVE" or p.get("disabled", False)
    or p.get("oidc", {}).get("issuerUri") != "https://token.actions.githubusercontent.com"
    or p.get("oidc", {}).get("allowedAudiences")
    or p.get("attributeCondition") != expected
    or mapping.get("google.subject") != "assertion.sub"
    or mapping.get("attribute.repository") != "assertion.repository"):
    sys.exit("Existing provider differs from the expected active GitHub configuration. Review it before continuing.")
' "${EXPECTED_CONDITION}"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" --role=roles/aiplatform.user \
  --condition=None --quiet >/dev/null
gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --project="${PROJECT_ID}" --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/${POOL_NAME}/attribute.repository/${GITHUB_REPOSITORY}" \
  --condition=None --quiet >/dev/null

export PROVIDER_NAME SA_EMAIL
python3 "${SCRIPT_DIR}/setup_us5_evals.py" finish
