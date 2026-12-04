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

gcloud services enable run.googleapis.com firestore.googleapis.com cloudtasks.googleapis.com cloudscheduler.googleapis.com \
  artifactregistry.googleapis.com iamcredentials.googleapis.com secretmanager.googleapis.com
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 \
  || gcloud firestore databases create --database="(default)" --location="$GCP_REGION" --type=firestore-native
python infra/cloud/indexes.py
gcloud iam service-accounts describe "$RUN_SA" >/dev/null 2>&1 \
  || gcloud iam service-accounts create coordinator-run --display-name="Coordinator runtime"
gcloud iam service-accounts describe "$TASKS_SA" >/dev/null 2>&1 \
  || gcloud iam service-accounts create coordinator-tasks --display-name="Coordinator Cloud Tasks caller"
gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" --member="serviceAccount:$RUN_SA" --role=roles/datastore.user --condition=None
gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" --member="serviceAccount:$RUN_SA" --role=roles/cloudtasks.enqueuer --condition=None
gcloud iam service-accounts add-iam-policy-binding "$TASKS_SA" --member="serviceAccount:$RUN_SA" --role=roles/iam.serviceAccountUser

: "${NEBIUS_API_KEY:?set NEBIUS_API_KEY in .env for the planner}" "${NVIDIA_API_KEY:?set NVIDIA_API_KEY in .env for the fallback}" "${TAVILY_API_KEY:?set TAVILY_API_KEY in .env for public search}" "${ENROLLMENT_TOKEN:?set ENROLLMENT_TOKEN in .env for sign-up enrollment}"
gcloud secrets describe planner-nebius-key >/dev/null 2>&1 \
  || gcloud secrets create planner-nebius-key --replication-policy=automatic
printf '%s' "$NEBIUS_API_KEY" | gcloud secrets versions add planner-nebius-key --data-file=-
gcloud secrets add-iam-policy-binding planner-nebius-key --member="serviceAccount:$RUN_SA" \
  --role=roles/secretmanager.secretAccessor >/dev/null
gcloud secrets describe planner-nvidia-key >/dev/null 2>&1 \
  || gcloud secrets create planner-nvidia-key --replication-policy=automatic
printf '%s' "$NVIDIA_API_KEY" | gcloud secrets versions add planner-nvidia-key --data-file=-
gcloud secrets add-iam-policy-binding planner-nvidia-key --member="serviceAccount:$RUN_SA" \
  --role=roles/secretmanager.secretAccessor >/dev/null

gcloud secrets describe tavily-key >/dev/null 2>&1 \
  || gcloud secrets create tavily-key --replication-policy=automatic
printf '%s' "$TAVILY_API_KEY" | gcloud secrets versions add tavily-key --data-file=-
gcloud secrets add-iam-policy-binding tavily-key --member="serviceAccount:$RUN_SA" \
  --role=roles/secretmanager.secretAccessor >/dev/null

gcloud secrets describe enrollment-token >/dev/null 2>&1 \
  || gcloud secrets create enrollment-token --replication-policy=automatic
printf '%s' "$ENROLLMENT_TOKEN" | gcloud secrets versions add enrollment-token --data-file=-
gcloud secrets add-iam-policy-binding enrollment-token --member="serviceAccount:$RUN_SA" \
  --role=roles/secretmanager.secretAccessor >/dev/null

gcloud tasks queues describe "$QUEUE" --location="$GCP_REGION" >/dev/null 2>&1 \
  || gcloud tasks queues create "$QUEUE" --location="$GCP_REGION" \
       --max-attempts=5 --min-backoff=2s --max-backoff=60s --max-doublings=4

gcloud artifacts repositories describe coordinator --location="$GCP_REGION" >/dev/null 2>&1 \
  || gcloud artifacts repositories create coordinator --repository-format=docker --location="$GCP_REGION"
gcloud auth configure-docker "${GCP_REGION}-docker.pkg.dev" --quiet
docker build -f infra/cloud/Dockerfile --build-arg "SOURCE_REVISION=$(git rev-parse HEAD)" -t "$IMAGE" .
docker push "$IMAGE"

ENV_VARS="^|^TASK_QUEUE=cloud|GCP_PROJECT_ID=${GCP_PROJECT_ID}|GCP_REGION=${GCP_REGION}|CLOUD_TASKS_QUEUE=${QUEUE}|TASKS_SERVICE_ACCOUNT=${TASKS_SA}"
ENV_VARS="${ENV_VARS}|NEBIUS_BASE_URL=${NEBIUS_BASE_URL}|NVIDIA_BASE_URL=${NVIDIA_BASE_URL}|COORDINATOR_MODELS=${COORDINATOR_MODELS:-nvidia/Nemotron-3.5-Super-VL,nvidia/nemotron-3.5-super-vl-120b-a12b}"
gcloud run deploy "$SERVICE" --image="$IMAGE" --region="$GCP_REGION" --service-account="$RUN_SA" \
  --no-invoker-iam-check --timeout=600 --set-env-vars="$ENV_VARS" \
  --set-secrets="NEBIUS_API_KEY=planner-nebius-key:latest,NVIDIA_API_KEY=planner-nvidia-key:latest,TAVILY_API_KEY=tavily-key:latest,ENROLLMENT_TOKEN=enrollment-token:latest"
URL="$(gcloud run services describe "$SERVICE" --region="$GCP_REGION" --format='value(status.url)')"
gcloud run services update "$SERVICE" --region="$GCP_REGION" --update-env-vars="COORDINATOR_URL=${URL}"

SCHEDULER_JOB="${SERVICE}-outbox-recovery"
if gcloud scheduler jobs describe "$SCHEDULER_JOB" --location="$GCP_REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "$SCHEDULER_JOB" --location="$GCP_REGION" --schedule='* * * * *' \
    --uri="$URL/tasks/sweep" --http-method=POST --message-body='{}' \
    --oidc-service-account-email="$TASKS_SA" --oidc-token-audience="$URL"
else
  gcloud scheduler jobs create http "$SCHEDULER_JOB" --location="$GCP_REGION" --schedule='* * * * *' \
    --uri="$URL/tasks/sweep" --http-method=POST --message-body='{}' \
    --oidc-service-account-email="$TASKS_SA" --oidc-token-audience="$URL"
fi
echo "Coordinator: $URL"
