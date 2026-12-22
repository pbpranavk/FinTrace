#!/usr/bin/env bash
# Idempotent GCP bootstrap script for the FinTrace Earnings Research Agent.
# Usage:
#   GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/setup_gcp.sh
# Optional overrides:
#   GOOGLE_CLOUD_LOCATION=us-central1
#   MODEL_ARMOR_LOCATION=us-central1
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
ARMOR_LOCATION="${MODEL_ARMOR_LOCATION:-$LOCATION}"
PROMPT_TEMPLATE="fintrace-prompt-guard"
RESPONSE_TEMPLATE="fintrace-response-guard"
ARMOR_ENDPOINT="https://modelarmor.${ARMOR_LOCATION}.rep.googleapis.com/"

echo "Configuring gcloud project and ADC quota project: ${PROJECT_ID}"
gcloud config set project "${PROJECT_ID}"
gcloud auth application-default set-quota-project "${PROJECT_ID}"

echo "Enabling required APIs..."
gcloud services enable \
  aiplatform.googleapis.com \
  secretmanager.googleapis.com \
  modelarmor.googleapis.com \
  iam.googleapis.com \
  cloudresourcemanager.googleapis.com \
  serviceusage.googleapis.com \
  --project="${PROJECT_ID}"

create_template_if_missing() {
  local name="$1"
  shift
  if CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR="${ARMOR_ENDPOINT}" \
    gcloud model-armor templates describe "${name}" \
      --location="${ARMOR_LOCATION}" \
      --project="${PROJECT_ID}" >/dev/null 2>&1; then
    echo "Model Armor template '${name}' already exists in ${ARMOR_LOCATION}; skipping."
    return
  fi

  echo "Creating Model Armor template '${name}' in ${ARMOR_LOCATION}..."
  CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR="${ARMOR_ENDPOINT}" \
    gcloud model-armor templates create "${name}" \
      --location="${ARMOR_LOCATION}" \
      --project="${PROJECT_ID}" \
      "$@" \
      --quiet
}

create_template_if_missing "${PROMPT_TEMPLATE}" \
  --pi-and-jailbreak-filter-settings-enforcement=enabled \
  --pi-and-jailbreak-filter-settings-confidence-level=medium-and-above \
  --malicious-uri-filter-settings-enforcement=enabled \
  --rai-settings-filters=filterType=HATE_SPEECH,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=HARASSMENT,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=DANGEROUS,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=SEXUALLY_EXPLICIT,confidenceLevel=HIGH

create_template_if_missing "${RESPONSE_TEMPLATE}" \
  --malicious-uri-filter-settings-enforcement=enabled \
  --rai-settings-filters=filterType=HATE_SPEECH,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=HARASSMENT,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=DANGEROUS,confidenceLevel=HIGH \
  --rai-settings-filters=filterType=SEXUALLY_EXPLICIT,confidenceLevel=HIGH

echo "Done."
echo "Prompt template:   projects/${PROJECT_ID}/locations/${ARMOR_LOCATION}/templates/${PROMPT_TEMPLATE}"
echo "Response template: projects/${PROJECT_ID}/locations/${ARMOR_LOCATION}/templates/${RESPONSE_TEMPLATE}"
