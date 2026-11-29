#!/usr/bin/env bash
# Removes the Cloud Run service, recovery schedule and Cloud Tasks queue. Leaves Firestore data, service accounts,
# and images in place; delete those by hand if wanted.
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; source .env; set +a
: "${GCP_PROJECT_ID:?}" "${GCP_REGION:?}"
if gcloud scheduler jobs describe "${CLOUD_RUN_SERVICE:-coordinator}-outbox-recovery" --location="$GCP_REGION" --project="$GCP_PROJECT_ID" >/dev/null 2>&1; then
  gcloud scheduler jobs delete "${CLOUD_RUN_SERVICE:-coordinator}-outbox-recovery" --location="$GCP_REGION" --project="$GCP_PROJECT_ID" --quiet
fi
gcloud run services delete "${CLOUD_RUN_SERVICE:-coordinator}" --region="$GCP_REGION" --project="$GCP_PROJECT_ID" --quiet
gcloud tasks queues delete "${CLOUD_TASKS_QUEUE:-coordinator-dispatch}" --location="$GCP_REGION" --project="$GCP_PROJECT_ID" --quiet
