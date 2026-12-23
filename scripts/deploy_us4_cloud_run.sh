#!/usr/bin/env bash
# Build React + FastAPI/ADK in one private Cloud Run service, reusing US3 IAM/config.
# By default updates fintrace-agent; set AGENT_SERVICE to use a separate service.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DEPLOY_UI=true
exec bash "${SCRIPT_DIR}/deploy_us3_cloud_run.sh"
