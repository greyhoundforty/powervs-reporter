#!/usr/bin/env bash
# deploy.sh — Build and deploy the PowerVS Explorer as a Code Engine application
# with the powervs-reports COS bucket mounted at /data.
#
# Prerequisites:
#   ibmcloud login --apikey $IBMCLOUD_API_KEY
#   ibmcloud plugin install code-engine container-registry cloud-object-storage
#
# Usage:
#   source .env && ./code-engine-app/deploy.sh
#
# Required env vars:
#   CE_PROJECT        Code Engine project name
#   ICR_NAMESPACE     IBM Container Registry namespace
#   COS_HMAC_KEY_ID   HMAC access key ID for the COS bucket
#   COS_HMAC_SECRET   HMAC secret access key for the COS bucket
#   COS_CRN           CRN of the COS service instance (for ibmcloud cos plugin)
#   IBMCLOUD_API_KEY  IBM Cloud API key (used for ICR registry secret)
#   REGION            IBM Cloud region (default: us-south)
set -euo pipefail

REGION="${REGION:-us-south}"
APP_NAME="powervs-explorer"
BUCKET="powervs-reports"
MOUNT_PATH="/data"
ICR_SERVER="us.icr.io"
REGISTRY_SECRET="powervs-explorer-icr"
COS_SECRET="powervs-explorer-cos-hmac"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="${SCRIPT_DIR}/.."

# Image tag: git short SHA, falling back to timestamp
IMAGE_TAG=$(git -C "${PROJECT_ROOT}" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M%S)
IMAGE_VERSIONED="${ICR_SERVER}/${ICR_NAMESPACE}/${APP_NAME}:${IMAGE_TAG}"
IMAGE_LATEST="${ICR_SERVER}/${ICR_NAMESPACE}/${APP_NAME}:latest"

# ── Validate required vars ────────────────────────────────────────────────────
for var in CE_PROJECT ICR_NAMESPACE COS_HMAC_KEY_ID COS_HMAC_SECRET COS_CRN IBMCLOUD_API_KEY; do
  if [[ -z "${!var:-}" ]]; then
    echo "ERROR: \$${var} is not set" >&2
    exit 1
  fi
done

echo "▶ Region:      ${REGION}"
echo "▶ CE project:  ${CE_PROJECT}"
echo "▶ Image:       ${IMAGE_VERSIONED}"
echo "▶ Bucket:      ${BUCKET} → mounted at ${MOUNT_PATH}"
echo

# ── Target region and CE project ─────────────────────────────────────────────
ibmcloud target -r "${REGION}" -g Default
ibmcloud ce project select --name "${CE_PROJECT}"

# ── Build and push image ──────────────────────────────────────────────────────
echo "🔨 Building image (tag: ${IMAGE_TAG})…"
ibmcloud cr login
docker build --platform linux/amd64 -t "${IMAGE_VERSIONED}" "${SCRIPT_DIR}"
docker tag "${IMAGE_VERSIONED}" "${IMAGE_LATEST}"
docker push "${IMAGE_VERSIONED}"
docker push "${IMAGE_LATEST}"
echo "✅ Image pushed: ${IMAGE_VERSIONED}"

# ── Create/update ICR registry secret ────────────────────────────────────────
echo "🔑 Creating/updating ICR registry secret '${REGISTRY_SECRET}'…"
if ibmcloud ce registry get --name "${REGISTRY_SECRET}" &>/dev/null; then
  ibmcloud ce registry update \
    --name "${REGISTRY_SECRET}" \
    --server "${ICR_SERVER}" \
    --username iamapikey \
    --password "${IBMCLOUD_API_KEY}"
else
  ibmcloud ce registry create \
    --name "${REGISTRY_SECRET}" \
    --server "${ICR_SERVER}" \
    --username iamapikey \
    --password "${IBMCLOUD_API_KEY}"
fi
echo "✅ Registry secret ready: ${REGISTRY_SECRET}"

# ── Create/update COS HMAC secret ────────────────────────────────────────────
# Note: --format is only valid on create, not update.
echo "🔑 Creating/updating COS HMAC secret '${COS_SECRET}'…"
if ibmcloud ce secret get --name "${COS_SECRET}" &>/dev/null; then
  ibmcloud ce secret update \
    --name "${COS_SECRET}" \
    --access-key-id "${COS_HMAC_KEY_ID}" \
    --secret-access-key "${COS_HMAC_SECRET}"
else
  ibmcloud ce secret create \
    --name "${COS_SECRET}" \
    --format hmac \
    --access-key-id "${COS_HMAC_KEY_ID}" \
    --secret-access-key "${COS_HMAC_SECRET}"
fi
echo "✅ COS HMAC secret ready: ${COS_SECRET}"

# ── Deploy or update the application ─────────────────────────────────────────
# --mount-secret is only valid on create; the mount persists across updates.
BASE_FLAGS=(
  --image            "${IMAGE_VERSIONED}"
  --registry-secret  "${REGISTRY_SECRET}"
  --min-scale        1
  --max-scale        3
  --cpu              0.25
  --memory           0.5G
  --port             8080
)

if ibmcloud ce application get --name "${APP_NAME}" &>/dev/null; then
  echo "🔄 Updating existing application '${APP_NAME}'…"
  ibmcloud ce application update --name "${APP_NAME}" "${BASE_FLAGS[@]}"
else
  echo "🚀 Creating application '${APP_NAME}'…"
  ibmcloud ce application create --name "${APP_NAME}" "${BASE_FLAGS[@]}" \
    --mount-secret "${MOUNT_PATH}=${COS_SECRET}"
fi

# ── Seed static files into the bucket ────────────────────────────────────────
# Dynamic files (powervs-data.json, datacenter-report.*) are uploaded by the reporter job.
echo "📤 Uploading static files to bucket '${BUCKET}'…"
ibmcloud cos config crn --crn "${COS_CRN}" --force

STATIC_FILES=(
  "index.html:text/html"
  "error.html:text/html"
  "explorer.html:text/html"
)

for entry in "${STATIC_FILES[@]}"; do
  filename="${entry%%:*}"
  content_type="${entry##*:}"
  src="${PROJECT_ROOT}/${filename}"
  if [[ -f "${src}" ]]; then
    ibmcloud cos upload \
      --bucket "${BUCKET}" \
      --key "${filename}" \
      --file "${src}" \
      --content-type "${content_type}" \
      --region "${REGION}"
    echo "  ✅ ${filename}"
  else
    echo "  ⚠️  ${src} not found, skipping"
  fi
done

# ── Create/update cron trigger for the reporter job ──────────────────────────
JOB_NAME="powervs-datacenter-reporter"
CRON_NAME="powervs-reporter-daily"

if ibmcloud ce job get --name "${JOB_NAME}" &>/dev/null; then
  if ibmcloud ce subscription cron get --name "${CRON_NAME}" &>/dev/null; then
    echo "🕐 Cron subscription '${CRON_NAME}' already exists, skipping"
  else
    echo "🕐 Creating cron subscription '${CRON_NAME}' (1 AM EST daily)…"
    ibmcloud ce subscription cron create \
      --name "${CRON_NAME}" \
      --destination "${JOB_NAME}" \
      --destination-type job \
      --schedule "0 1 * * *" \
      --time-zone "America/New_York"
    echo "✅ Cron subscription created"
  fi
else
  echo "⚠️  Job '${JOB_NAME}' not found in project — skipping cron setup."
  echo "   Deploy the reporter job first, then re-run this script."
fi

# ── Print public URL ──────────────────────────────────────────────────────────
echo
URL=$(ibmcloud ce application get --name "${APP_NAME}" --output json \
      | python3 -c "import sys,json; print(json.load(sys.stdin)['status']['url'])" 2>/dev/null || true)

if [[ -n "${URL}" ]]; then
  echo "🌐 Application URL: ${URL}"
  echo "   Explorer:        ${URL}/explorer.html"
  echo "   JSON data:       ${URL}/powervs-data.json"
else
  ibmcloud ce application get --name "${APP_NAME}"
fi

echo
echo "🎉 Deploy complete. Image tag: ${IMAGE_TAG}"
