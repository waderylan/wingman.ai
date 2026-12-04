#!/usr/bin/env bash
# Deploys the coordinator and the public website to Cloud Run (docs/Deployment_Topology.md, sections 3, 4 and 8).
#   bash infra/cloud/deploy.sh coordinator | web | all
#   bash infra/cloud/deploy.sh refresh-owner-api https://<owner-api-tunnel>
# Reads .env, then .env.cloud (cloud values win). Every gcloud call names the project and region; the shared gcloud
# configuration is never changed. Existing resources are checked and updated in place; an incompatible one stops the
# script. Secrets keep their values and numeric versions unless a value changed. Images are built from the committed
# source and tagged with the full commit. Firestore data, owners, keys and the laptop's records are never touched.
# Writes scratch/cloud-deployment/deployment.json (addresses, images, revisions; no secrets).
set -euo pipefail
cd "$(dirname "$0")/../.."
TARGET="${1:?usage: deploy.sh coordinator|web|all|refresh-owner-api URL}"
load_env() {  # literal KEY=VALUE lines; Windows line endings and shell syntax in values are not interpreted
  local key value
  while IFS='=' read -r key value || [ -n "$key" ]; do
    [[ "$key" =~ ^[A-Z_][A-Z0-9_]*$ ]] && export "$key=${value%$'\r'}"
  done < "$1"
}
load_env .env
[ -f .env.cloud ] && load_env .env.cloud
PROJECT="${GCP_PROJECT_ID:?set GCP_PROJECT_ID in .env.cloud}"
REGION="${GCP_REGION:?set GCP_REGION in .env.cloud}"
COORDINATOR="${CLOUD_RUN_SERVICE:-coordinator}"
WEB="${CLOUD_WEB_SERVICE:-web}"
QUEUE="${CLOUD_TASKS_QUEUE:-coordinator-dispatch}"
RUN_SA="coordinator-run@${PROJECT}.iam.gserviceaccount.com"
WEB_SA="web-run@${PROJECT}.iam.gserviceaccount.com"
TASKS_SA="coordinator-tasks@${PROJECT}.iam.gserviceaccount.com"
REGISTRY="${REGION}-docker.pkg.dev/${PROJECT}/coordinator"
EVIDENCE=scratch/cloud-deployment
mkdir -p "$EVIDENCE"

gc() { gcloud "$@" --project="$PROJECT" --quiet; }
say() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }
PROJECT_NUMBER="$(gc projects describe "$PROJECT" --format='value(projectNumber)')"
COORDINATOR_URL="https://${COORDINATOR}-${PROJECT_NUMBER}.${REGION}.run.app"
WEB_URL="https://${WEB}-${PROJECT_NUMBER}.${REGION}.run.app"

record() {  # record KEY VALUE: merges one field into deployment.json
  python - "$EVIDENCE/deployment.json" "$1" "$2" <<'PY'
import json, sys, pathlib
path, key, value = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
data = json.loads(path.read_text()) if path.exists() else {}
data[key] = value
path.with_suffix(".tmp").write_text(json.dumps(data, indent=2))
path.with_suffix(".tmp").replace(path)
PY
}

ensure_secret() {  # ensure_secret NAME VALUE ACCESSOR: prints the enabled numeric version that holds VALUE
  local name="$1" value="$2" accessor="$3" latest="" current=""
  [ -n "$value" ] || fail "the value for secret $name is empty"
  gc secrets describe "$name" >/dev/null 2>&1 || gc secrets create "$name" --replication-policy=automatic >/dev/null
  latest="$(gc secrets versions list "$name" --filter='state=ENABLED' --sort-by='~createTime' --limit=1 --format='value(name)')"
  [ -n "$latest" ] && current="$(gc secrets versions access "${latest##*/}" --secret="$name")"
  if [ -z "$latest" ] || [ "$current" != "$value" ]; then
    printf '%s' "$value" | gc secrets versions add "$name" --data-file=- >/dev/null
    latest="$(gc secrets versions list "$name" --filter='state=ENABLED' --sort-by='~createTime' --limit=1 --format='value(name)')"
  fi
  gc secrets add-iam-policy-binding "$name" --member="serviceAccount:$accessor" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  echo "${latest##*/}"
}

ensure_account() {
  gc iam service-accounts describe "$1@${PROJECT}.iam.gserviceaccount.com" >/dev/null 2>&1 \
    || gc iam service-accounts create "$1" --display-name="$2" >/dev/null
}

require_clean_source() {
  git diff --quiet HEAD -- "$@" || fail "uncommitted changes in $*; images are built from committed source"
  [ -z "$(git ls-files --others --exclude-standard -- "$@")" ] || fail "untracked files in $*"
}

build_image() {  # build_image NAME DOCKERFILE: prints IMAGE@DIGEST; an existing tag for this commit is reused
  local name="$1" dockerfile="$2" revision image
  revision="$(git rev-parse HEAD)"
  image="${REGISTRY}/${name}:${revision}"
  if ! gc artifacts docker images describe "$image" >/dev/null 2>&1; then
    local context; context="$(mktemp -d)"
    git archive HEAD | tar -x -C "$context"  # committed files only; ignored runtime state never enters an image
    docker build --platform linux/amd64 -f "$context/$dockerfile" --build-arg "SOURCE_REVISION=$revision" \
      -t "$image" "$context" >&2
    rm -rf "$context"
    docker push "$image" >&2
  fi
  echo "${image%:*}@$(gc artifacts docker images describe "$image" --format='value(image_summary.digest)')"
}

common_resources() {
  say "Enabling APIs"
  gc services enable run.googleapis.com firestore.googleapis.com cloudtasks.googleapis.com cloudscheduler.googleapis.com \
    artifactregistry.googleapis.com iam.googleapis.com iamcredentials.googleapis.com secretmanager.googleapis.com \
    logging.googleapis.com monitoring.googleapis.com billingbudgets.googleapis.com >/dev/null
  gc artifacts repositories describe coordinator --location="$REGION" >/dev/null 2>&1 \
    || gc artifacts repositories create coordinator --repository-format=docker --location="$REGION" >/dev/null
  gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet >/dev/null 2>&1
}

deploy_coordinator() {
  require_clean_source coordinator schemas domains shared infra/cloud
  : "${NEBIUS_API_KEY:?}" "${NVIDIA_API_KEY:?}" "${TAVILY_API_KEY:?}" "${ENROLLMENT_TOKEN:?set ENROLLMENT_TOKEN in .env.cloud}"
  say "Checking Firestore (default)"
  local database
  if database="$(gc firestore databases describe --database='(default)' --format='value(locationId,type)' 2>/dev/null)"; then
    [ "$database" = "$(printf '%s\t%s' "$REGION" FIRESTORE_NATIVE)" ] || fail "Firestore (default) is '$database', not $REGION native"
  else
    gc firestore databases create --database='(default)' --location="$REGION" --type=firestore-native >/dev/null
  fi
  python infra/cloud/indexes.py --project="$PROJECT"

  say "Service accounts and IAM"
  ensure_account coordinator-run "Coordinator runtime"
  ensure_account coordinator-tasks "Coordinator Cloud Tasks and Scheduler caller"
  gc projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$RUN_SA" --role=roles/datastore.user \
    --condition=None >/dev/null
  gc iam service-accounts add-iam-policy-binding "$TASKS_SA" --member="serviceAccount:$RUN_SA" \
    --role=roles/iam.serviceAccountUser >/dev/null
  gc iam service-accounts add-iam-policy-binding "$TASKS_SA" \
    --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-cloudtasks.iam.gserviceaccount.com" \
    --role=roles/iam.serviceAccountUser >/dev/null

  say "Tasks queue $QUEUE"
  local limits=(--max-dispatches-per-second=5 --max-concurrent-dispatches=2 --max-attempts=5 --min-backoff=2s
                --max-backoff=60s --max-doublings=4)
  if gc tasks queues describe "$QUEUE" --location="$REGION" >/dev/null 2>&1; then
    gc tasks queues update "$QUEUE" --location="$REGION" "${limits[@]}" >/dev/null
  else
    gc tasks queues create "$QUEUE" --location="$REGION" "${limits[@]}" >/dev/null
  fi
  gc tasks queues add-iam-policy-binding "$QUEUE" --location="$REGION" --member="serviceAccount:$RUN_SA" \
    --role=roles/cloudtasks.enqueuer >/dev/null

  say "Secrets"
  local nebius nvidia tavily enrollment
  nebius="$(ensure_secret planner-nebius-key "$NEBIUS_API_KEY" "$RUN_SA")"
  nvidia="$(ensure_secret planner-nvidia-key "$NVIDIA_API_KEY" "$RUN_SA")"
  tavily="$(ensure_secret tavily-key "$TAVILY_API_KEY" "$RUN_SA")"
  enrollment="$(ensure_secret enrollment-token "$ENROLLMENT_TOKEN" "$RUN_SA")"

  say "Building coordinator image"
  local image previous
  image="$(build_image coordinator infra/cloud/Dockerfile)"
  previous="$(gc run services describe "$COORDINATOR" --region="$REGION" --format='value(status.latestReadyRevisionName)' 2>/dev/null || true)"
  record coordinator_previous_revision "$previous"
  say "Deploying $COORDINATOR ($image)"
  local env="^|^TASK_QUEUE=cloud|GCP_PROJECT_ID=${PROJECT}|GCP_REGION=${REGION}|FIRESTORE_DATABASE=(default)"
  env="${env}|CLOUD_TASKS_QUEUE=${QUEUE}|TASKS_SERVICE_ACCOUNT=${TASKS_SA}|COORDINATOR_URL=${COORDINATOR_URL}"
  env="${env}|NEBIUS_BASE_URL=${NEBIUS_BASE_URL}|NVIDIA_BASE_URL=${NVIDIA_BASE_URL}"
  [ -n "${COORDINATOR_MODELS:-}" ] && env="${env}|COORDINATOR_MODELS=${COORDINATOR_MODELS}"
  gc run deploy "$COORDINATOR" --image="$image" --region="$REGION" --service-account="$RUN_SA" --no-invoker-iam-check \
    --cpu=1 --memory=1Gi --concurrency=40 --min-instances=0 --max-instances=1 --timeout=600 \
    --set-env-vars="$env" \
    --set-secrets="NEBIUS_API_KEY=planner-nebius-key:${nebius},NVIDIA_API_KEY=planner-nvidia-key:${nvidia},TAVILY_API_KEY=tavily-key:${tavily},ENROLLMENT_TOKEN=enrollment-token:${enrollment}" \
    >/dev/null
  gc run services describe "$COORDINATOR" --region="$REGION" --format='value(metadata.annotations."run.googleapis.com/urls")' | grep -q "$COORDINATOR_URL" \
    || fail "$COORDINATOR_URL is not one of the service's addresses"
  gc run services add-iam-policy-binding "$COORDINATOR" --region="$REGION" --member="serviceAccount:$TASKS_SA" \
    --role=roles/run.invoker >/dev/null

  say "Recovery schedule"
  local job="${COORDINATOR}-outbox-recovery" verb=create headers=--headers
  gc scheduler jobs describe "$job" --location="$REGION" >/dev/null 2>&1 && verb=update headers=--update-headers
  gc scheduler jobs "$verb" http "$job" --location="$REGION" --schedule='* * * * *' --time-zone=America/Los_Angeles \
    --uri="$COORDINATOR_URL/tasks/sweep" --http-method=POST --message-body='{}' "$headers=Content-Type=application/json" \
    --oidc-service-account-email="$TASKS_SA" --oidc-token-audience="$COORDINATOR_URL" >/dev/null

  verify_coordinator "$image"
  record coordinator_url "$COORDINATOR_URL"
  record coordinator_image "$image"
  record coordinator_revision "$(gc run services describe "$COORDINATOR" --region="$REGION" --format='value(status.latestReadyRevisionName)')"
}

packaged_source_sha() {  # the source identity of the committed coordinator scope, as the image computes it
  local tree; tree="$(mktemp -d)"
  git archive HEAD coordinator/app schemas domains shared | tar -x -C "$tree"
  (cd "$tree" && python -c "from schemas.runtime import source_identity; print(source_identity()['source_sha256'])")
  rm -rf "$tree"
}

verify_coordinator() {
  say "Verifying $COORDINATOR_URL"
  local health expected status
  health="$(curl -sS --max-time 90 "$COORDINATOR_URL/health")"
  expected="$(packaged_source_sha)"
  python - "$health" "$expected" "$(git rev-parse HEAD)" "$PROJECT" <<'PY' || fail "coordinator health does not match"
import json, sys
health, expected, revision, project = json.loads(sys.argv[1]), *sys.argv[2:]
runtime = health["runtime"]
assert health["status"] == "ready" and health["project"] == project, health
assert runtime["revision"] == revision, (runtime["revision"], revision)
assert runtime["source_sha256"] == expected, (runtime["source_sha256"], expected)
print("health: ready; revision", revision[:12], "; packaged source", expected[:12])
PY
  local enrollment='{"owner_id":"probe","name":"Probe","simulated":true,"owner_token_hash":"'"$(printf '0%.0s' {1..64})"'","a2a_url":"https://example.com","coordinator_token":"probe-probe-probe-probe"}'
  for check in "POST /tasks/sweep {}" 'POST /tasks/dispatch {"op_id":"probe"}' "GET /api/friends {}" "POST /api/enrollments $enrollment"; do
    set -- $check
    for credential in "" "Authorization: Bearer forged-credential"; do
      status="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 30 -X "$1" -H 'Content-Type: application/json' \
        ${credential:+-H "$credential"} $([ "$1" = POST ] && printf -- '-d %s' "$3") "$COORDINATOR_URL$2")"
      [ "$status" = 401 ] || fail "$1 $2 answered $status with ${credential:-no credential}"
    done
    say "$1 $2 refuses missing and forged credentials (401)"
  done
}

deploy_web() {
  require_clean_source web/server.py web/requirements.txt web/src web/index.html web/package.json web/package-lock.json \
    web/vite.config.js infra/cloud
  : "${APP_PROXY_TOKEN:?set APP_PROXY_TOKEN in .env.cloud}"
  ensure_account web-run "Website runtime"
  local token image previous upstream
  token="$(ensure_secret app-proxy-token "$APP_PROXY_TOKEN" "$WEB_SA")"
  say "Building web image"
  image="$(build_image web infra/cloud/web.Dockerfile)"
  previous="$(gc run services describe "$WEB" --region="$REGION" --format='value(status.latestReadyRevisionName)' 2>/dev/null || true)"
  record web_previous_revision "$previous"
  upstream="${OWNER_API_URL:-$(current_upstream)}"
  say "Deploying $WEB ($image), owner API ${upstream:-not set}"
  gc run deploy "$WEB" --image="$image" --region="$REGION" --service-account="$WEB_SA" --no-invoker-iam-check \
    --cpu=1 --memory=512Mi --concurrency=40 --min-instances=0 --max-instances=1 --timeout=150 \
    --set-env-vars="^|^PUBLIC_APP_URL=${WEB_URL}|OWNER_API_URL=${upstream}" \
    --set-secrets="APP_PROXY_TOKEN=app-proxy-token:${token}" >/dev/null
  gc run services describe "$WEB" --region="$REGION" --format='value(metadata.annotations."run.googleapis.com/urls")' | grep -q "$WEB_URL" \
    || fail "$WEB_URL is not one of the service's addresses"
  verify_web "$image"
  record web_url "$WEB_URL"
  record web_image "$image"
}

current_upstream() {  # empty before the first web deploy
  { gc run services describe "$WEB" --region="$REGION" --format=json 2>/dev/null || echo '{}'; } | python -c "
import json, sys
try: env = json.load(sys.stdin)['spec']['template']['spec']['containers'][0].get('env', [])
except Exception: env = []
print(next((e.get('value', '') for e in env if e['name'] == 'OWNER_API_URL'), ''))"
}

verify_web() {
  say "Verifying $WEB_URL"
  local health
  health="$(curl -sS --max-time 90 "$WEB_URL/health")"
  python - "$health" "$(git rev-parse HEAD)" <<'PY' || fail "website health does not match"
import json, sys
health, revision = json.loads(sys.argv[1]), sys.argv[2]
assert health["status"] == "ready" and health["revision"] == revision, health
print("health: ready; revision", revision[:12], "; assets", health["assets_sha256"][:12], "; owner API", health["owner_api"])
PY
  curl -sS --max-time 30 "$WEB_URL/groups/example" | grep -q '<div id="root">' || fail "page routes do not serve the app"
  record web_revision "$(gc run services describe "$WEB" --region="$REGION" --format='value(status.latestReadyRevisionName)')"
}

refresh_owner_api() {
  local url="${1:?usage: deploy.sh refresh-owner-api https://<owner-api-tunnel>}"
  [[ "$url" =~ ^https://[a-z0-9.-]+$ ]] || fail "the owner API address must be an https origin"
  if [ "$(current_upstream)" = "$url" ]; then say "Website already forwards to $url"; return; fi
  say "Pointing $WEB at $url (same image and secrets)"
  gc run services update "$WEB" --region="$REGION" --update-env-vars="OWNER_API_URL=${url}" >/dev/null
  [ "$(current_upstream)" = "$url" ] || fail "the website's owner API address did not change"
  local health; health="$(curl -sS --max-time 90 "$WEB_URL/health")"
  case "$health" in *'"owner_api":"configured"'*) say "Website forwards to the owner API" ;; *) fail "website health: $health" ;; esac
  record web_revision "$(gc run services describe "$WEB" --region="$REGION" --format='value(status.latestReadyRevisionName)')"
}

case "$TARGET" in
  coordinator) common_resources; deploy_coordinator ;;
  web) common_resources; deploy_web ;;
  all) common_resources; deploy_coordinator; deploy_web ;;
  refresh-owner-api) refresh_owner_api "${2:-}" ;;
  *) fail "unknown target $TARGET" ;;
esac
record project "$PROJECT"
record region "$REGION"
say "Done. Coordinator: $COORDINATOR_URL  Website: $WEB_URL"
