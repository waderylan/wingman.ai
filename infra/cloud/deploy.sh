#!/usr/bin/env bash
# Deploys the coordinator to Cloud Run with Firestore and a Cloud Tasks queue.
# Reads GCP_PROJECT_ID, GCP_REGION, CLOUD_RUN_SERVICE, CLOUD_TASKS_QUEUE from .env.
# Requires: gcloud authenticated with Owner or equivalent on the project, billing enabled, Docker.
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; source .env; set +a
: "${GCP_PROJECT_ID:?set GCP_PROJECT_ID in .env}" "${GCP_REGION:?set GCP_REGION in .env}"
SERVICE="${CLOUD_RUN_SERVICE:-coordinator}"
QUEUE="${CLOUD_TASKS_QUEUE:-coordinator-dispatch}"
RUN_SA="coordinator-run@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
TASKS_SA="coordinator-tasks@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
IMAGE="${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT_ID}/coordinator/coordinator:$(git rev-parse --short HEAD)"
gcloud config set project "$GCP_PROJECT_ID"

gcloud services enable run.googleapis.com firestore.googleapis.com cloudtasks.googleapis.com \
  artifactregistry.googleapis.com iamcredentials.googleapis.com
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 \
  || gcloud firestore databases create --database="(default)" --location="$GCP_REGION" --type=firestore-native
gcloud iam service-accounts describe "$RUN_SA" >/dev/null 2>&1 \
  || gcloud iam service-accounts create coordinator-run --display-name="Coordinator runtime"
gcloud iam service-accounts describe "$TASKS_SA" >/dev/null 2>&1 \
  || gcloud iam service-accounts create coordinator-tasks --display-name="Coordinator Cloud Tasks caller"
gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" --member="serviceAccount:$RUN_SA" --role=roles/datastore.user --condition=None
gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" --member="serviceAccount:$RUN_SA" --role=roles/cloudtasks.enqueuer --condition=None
gcloud iam service-accounts add-iam-policy-binding "$TASKS_SA" --member="serviceAccount:$RUN_SA" --role=roles/iam.serviceAccountUser

gcloud tasks queues describe "$QUEUE" --location="$GCP_REGION" >/dev/null 2>&1 \
  || gcloud tasks queues create "$QUEUE" --location="$GCP_REGION" \
       --max-attempts=5 --min-backoff=2s --max-backoff=60s --max-doublings=4

gcloud artifacts repositories describe coordinator --location="$GCP_REGION" >/dev/null 2>&1 \
  || gcloud artifacts repositories create coordinator --repository-format=docker --location="$GCP_REGION"
gcloud auth configure-docker "${GCP_REGION}-docker.pkg.dev" --quiet
docker build -f infra/cloud/Dockerfile -t "$IMAGE" .
docker push "$IMAGE"

ENV_VARS="TASK_QUEUE=cloud,GCP_PROJECT_ID=${GCP_PROJECT_ID},GCP_REGION=${GCP_REGION},CLOUD_TASKS_QUEUE=${QUEUE},TASKS_SERVICE_ACCOUNT=${TASKS_SA}"
gcloud run deploy "$SERVICE" --image="$IMAGE" --region="$GCP_REGION" --service-account="$RUN_SA" \
  --no-invoker-iam-check --set-env-vars="$ENV_VARS"
URL="$(gcloud run services describe "$SERVICE" --region="$GCP_REGION" --format='value(status.url)')"
gcloud run services update "$SERVICE" --region="$GCP_REGION" --update-env-vars="COORDINATOR_URL=${URL}"
echo "Coordinator: $URL"
