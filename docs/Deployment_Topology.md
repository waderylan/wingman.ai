# Deployment technical specification

Status: implemented and deployed to gen-lang-client-0023778155 (us-central1); the public website is https://web-50928469041.us-central1.run.app. Automated public checks pass (docs/EVALUATION.md, Cloud acceptance). Section 10's plan, replacement, restart, isolation and tunnel-recreation checks pass through infra/cloud/acceptance.py; a check whose A2A task is lost to a laptop restart is resent once (deployed; the resend has run in tests, not yet live). The owner's browser acceptance and billed cost remain open.

## 1. Authority and status

| Subject | Source of truth |
| --- | --- |
| Product scope and privacy limits | [Project brief](Agent_Coordination_Project_Brief.md) |
| Planning, A2A, permissions, approval and recovery contracts | [Technical specification](Agent_Coordination_Technical_Spec.md), sections 4–6 and 10–14 |
| Submission and grading | [Assignment handout](assignment/Assignment_4_Description.md), sections 2, 4, 5, 6 and 8; [source PDF](assignment/Assignment_4_Description.pdf) |
| Deployment decisions and operator workflow | This document |
| Verified platform facts and prices | Research: [Google Cloud](research/gcp-services.md), [tunnels](research/tunnels.md), [authentication](research/agent-auth.md), [Nextcloud](research/nextcloud.md), [providers](research/providers.md) |
| Executed checks, measured cost and limitations | [Evaluation](EVALUATION.md) |
| Working commands and capability mapping | [README](../README.md) |

Implement this topology without changing coordination semantics, canonical contracts, disclosure enforcement, exact owner approval or persisted record formats. Public website forwarding is the approved deployment change. Additional memory features, purchases, bookings and new inference providers remain outside this work.

| Item | Current state |
| --- | --- |
| Project | CS599 Capstone; permanent project ID gen-lang-client-0023778155 |
| Billing | Linked to Billing Account for Education; Cloud Run API enabled |
| Credit evidence | Owner-supplied console values on December 3, 2026: $28.56 available, any service on the billing account, expiration August 24, 2027. Recheck before provisioning; this is not an independently queried live balance |
| Cloud application | Two Cloud Run services are deployed: coordinator and web |
| Deployment code | infra/cloud/Dockerfile and deploy.sh cover the coordinator, Firestore, Tasks, Scheduler, secrets and the web service |
| Owner app | The web service serves React and forwards /api; login and the owner API run in the laptop representative service. Local mode serves all of it from that service |
| Scripts | up.ps1 and run.ps1 take -Mode Local or Cloud; seed.py takes --mode cloud |
| Open items | Owner browser acceptance and billed cost |

## 2. Decisions and tradeoffs

| Decision | Required choice | Tradeoff |
| --- | --- | --- |
| Project | All Google Cloud resources use gen-lang-client-0023778155 | No new project creation; service quotas still apply |
| Region | us-central1 for Run, Firestore, Tasks, Scheduler and Artifact Registry | One regional configuration; laptop-to-region latency remains |
| Cloud application | Two Run services: coordinator and web | Separate packaging keeps personal functionality out of the coordinator |
| Website | Small FastAPI/httpx server serves React and forwards only /api to the laptop | Uses existing packages and browser authentication; static-only hosting cannot perform forwarding |
| Personal execution | Hosted representatives, connected agents, account authentication and Nextcloud remain on the laptop | Retains SQLite/source tools; the full app requires the laptop awake and connected |
| Public URL | Generated HTTPS run.app URL for web | No custom domain, load balancer or certificate provisioning |
| Laptop connectivity | Five Cloudflare Quick Tunnels: owner API, hosted A2A, Dave A2A, Erin A2A, Rob A2A | No domain/account required; temporary URLs and no uptime guarantee require repair |
| Shared memory | Production Firestore Standard, Native mode, (default) database | Shared state survives Cloud Run replacement; emulator snapshots are not the production store |
| Personal memory | Persistent laptop directories and dedicated Nextcloud volume | Survives process/cloud redeployment; does not cover laptop/disk loss |
| Demo data | Fresh cloud demo accounts from the existing simulated pool; no existing groups migrated | Preserves development records and avoids replaying stale tasks/grants |
| Billing | Request-based, minimum instances zero, maximum instances one per service initially | Cold starts accepted; instance limits are not a hard spending cap |
| Evaluation | Repeated suites use the separate local test emulator; deployed checks exercise the actual cloud path | Controls group-history/read costs without claiming local tests establish cloud behavior |

The public website runs in Google Cloud; authentication and personal execution remain local. Serving only React files, pointing another computer at localhost, or placing account SQLite files in a Cloud Run container does not satisfy this design.

### Deployment flow

~~~mermaid
flowchart LR
    Browser["Browser on any computer"]
    subgraph Cloud["Google Cloud: CS599 Capstone"]
        Web["Cloud Run: web<br/>React and API forwarding"]
        Coord["Cloud Run: coordinator<br/>JSON API and planner"]
        Store[("Production Firestore<br/>Shared memory and outbox")]
        Tasks["Cloud Tasks"]
        Schedule["Cloud Scheduler<br/>Recovery every minute"]
        Secrets["Secret Manager"]
        Images["Artifact Registry"]
    end
    subgraph Laptop["Laptop: persistent simulated-user environment"]
        App["Owner API and sessions<br/>Hosted representative runtimes"]
        Hosted["Restricted hosted A2A adapters"]
        Dave["Dave: ADK process"]
        Erin["Erin: text-agent process"]
        Private[("Accounts and owner state<br/>SQLite and JSONL")]
        NC[("Nextcloud volume<br/>Calendars and notes")]
    end
    Browser -->|"HTTPS, cookie and CSRF"| Web
    Web -->|"Owner API tunnel<br/>Proxy credential plus owner session"| App
    App --> Private
    App --> NC
    App -->|"Owner-authenticated shared operations"| Coord
    App -->|"Separate Chat key over A2A"| Dave
    App -->|"Separate Chat key over A2A"| Erin
    Coord --> Store
    Coord -->|"Create work notification"| Tasks
    Tasks -->|"OIDC dispatch"| Coord
    Schedule -->|"OIDC sweep"| Coord
    Coord -->|"Hosted A2A tunnel"| Hosted
    Hosted --> App
    Coord -->|"ADK A2A tunnel"| Dave
    Coord -->|"Text A2A tunnel"| Erin
    Secrets -.-> Web
    Secrets -.-> Coord
    Images -.-> Web
    Images -.-> Coord
~~~

Inference remains with the configured external providers. Tavily MCP is a client inside existing processes, not an additional deployed agent/server. Permitted private context can reach the representative's model provider; local storage does not mean all processing stays local.

## 3. Resources and configuration

### Google Cloud

| Resource | Name / settings |
| --- | --- |
| Coordinator | coordinator; 1 vCPU, 1 GiB; concurrency 40; min 0, max 1; HTTP timeout 600 seconds |
| Website | web; 1 vCPU, 512 MiB; concurrency 40; min 0, max 1; HTTP timeout 150 seconds |
| Shared store | (default), Firestore Native mode, Standard edition, us-central1 |
| Store indexes | Composite indexes declared in infra/cloud/firestore.indexes.json; deploy.sh creates missing ones through infra/cloud/indexes.py and stops until each is READY |
| Tasks queue | coordinator-dispatch; max 5 dispatches/second, 2 concurrent dispatches |
| Queue retries | Existing five transport attempts, min backoff 2 seconds, max backoff 60 seconds; preserve separate application/outbox limits |
| Task deadline | Explicit 605 seconds; does not extend a planner step |
| Scheduler | coordinator-outbox-recovery; * * * * *; America/Los_Angeles; POST /tasks/sweep |
| Registry | Docker repository coordinator in us-central1; separate coordinator/web images tagged with full Git commit |
| Runtime identities | coordinator-run, web-run and coordinator-tasks service accounts in this project |

Keep current planner timeouts, leases, claim generations and recovery thresholds. A queue retry cannot reset application budgets. Maximum instances can be exceeded transiently during revision/infrastructure operations; measure actual usage.

Enable Run, Firestore, Tasks, Scheduler, Artifact Registry, IAM, IAM Credentials, Secret Manager, Logging and Monitoring APIs; enable Billing Budget API for API/CLI budget management. Inspect existing named resources first. An incompatible database location/type or unexpected resource owner is a stop condition, not permission to recreate anything.

### Isolated laptop environment

Use dedicated cloud-demo ports/state so another worktree's local app remains undisturbed.

| Component | Loopback listener / storage |
| --- | --- |
| Owner API | 127.0.0.1:9220; canonical public origin is the web Run URL |
| Hosted A2A | 127.0.0.1:9120; /a2a/alice, /a2a/bob, /a2a/carol |
| Dave / Erin / Rob | 127.0.0.1:9124, 127.0.0.1:9125 and 127.0.0.1:9126 |
| Nextcloud | 127.0.0.1:8081; Compose project capstone-cloud-demo; dedicated nextcloud volume |
| Representative state | infra/local/cloud-state/ |
| Plug-in state | infra/local/cloud-agents/dave/, infra/local/cloud-agents/erin/ and infra/local/cloud-agents/rob/ (Rob connects through the sign-up screen; the seed does not create his account) |
| Generated configuration, verified PIDs, URLs and evidence | scratch/cloud-deployment/ |
| Existing development environment | Its state/, agents/, Nextcloud volume, emulator, ports and processes remain unchanged |

Add private state paths to .gitignore before provisioning. Use a separate Nextcloud-only Compose file with the existing pinned image and the dedicated project/port/volume. Its occ setup selects that Compose file/project and never starts Firestore containers. Recovery/redeployment does not recreate containers or volumes.

Use an ignored .env in the deployment checkout for operator secrets; cloud secrets use Secret Manager. Existing per-owner credential files retain their private local formats. Do not copy another worktree's .env or runtime state into images, commits, logs or public evidence.

### Settings

These target fields/flags require implementation where noted in section 7.

| Setting | Consumer / value |
| --- | --- |
| GCP_PROJECT_ID / GCP_REGION | Deployment; gen-lang-client-0023778155 / us-central1 |
| CLOUD_RUN_SERVICE / CLOUD_WEB_SERVICE | Deployment; coordinator / web |
| FIRESTORE_DATABASE | Coordinator; (default) |
| CLOUD_TASKS_QUEUE / TASK_QUEUE | Coordinator; coordinator-dispatch / cloud |
| TASKS_SERVICE_ACCOUNT | Coordinator; coordinator-tasks in this project |
| COORDINATOR_URL | Canonical coordinator Run URL; local clients and OIDC audience use it |
| PUBLIC_APP_URL | Canonical web Run URL; local app_url uses this origin |
| OWNER_API_URL | Web; current owner-API tunnel HTTPS origin |
| APP_PROXY_TOKEN | Same stable random credential in web Secret Manager binding and local .env |
| ENROLLMENT_TOKEN | Same stable credential in coordinator Secret Manager binding and local .env |
| MODEL_QUOTA_COORDINATOR_URL | Unset; the coordinator is the shared model quota authority, and the representative service and bundled test agents reserve provider requests at its URL with ENROLLMENT_TOKEN |
| NEXTCLOUD_URL | Cloud-mode laptop configuration; http://127.0.0.1:8081 |
| Local bind address | Explicit host and port, separate from public app_url |
| Model routes and endpoints | Existing role-specific configuration; no deployment-time provider/model change |
| Inspection | Off for unattended public availability; existing owner-scoped inspector enabled for controlled evidence only |
| FIRESTORE_EMULATOR_HOST | Unset for cloud bootstrap/runtime; local tests target 127.0.0.1:8086 |
| ALLOW_LOCAL_AGENT_URLS | Unset on deployed coordinator; existing public-HTTPS validation applies |

Do not change global gcloud project/account selection. Pass explicit project/region flags; worktrees share the operator's gcloud configuration.

## 4. Authentication, forwarding and privacy

| Connection | Authentication / authority |
| --- | --- |
| Browser to web | HTTPS; local backend validates the signed owner session and CSRF |
| Web to owner API | TLS plus X-App-Proxy-Token; original cookie/CSRF preserved; no additional owner authority |
| Owner API to coordinator | Existing owner bearer credential, membership and exact-term checks |
| Coordinator to participant | Existing per-agent credential and enrolled endpoint validation |
| Connected owner Chat | Existing separate Chat key; never the owner token |
| Tasks/Scheduler to coordinator | OIDC with exact coordinator URL audience, verified email and expected caller |
| Enrollment / address refresh | Existing enrollment credential and HTTP endpoints |
| Personal sources | Each owner's Nextcloud credentials and private state boundary |

Both Run services allow infrastructure-level public invocation. The coordinator retains application bearer authentication and task OIDC validation. Requiring Google IAM authentication for every coordinator request would break the existing owner bearer flow; public infrastructure invocation does not authorize application operations.

The web proxy and Cloudflare can see decrypted API traffic in transit. Private chats, notes, calendar records and passwords can pass through those intermediaries. They remain absent from coordinator storage/prompts/logs; personal records remain on the laptop. This is a local-storage and application-isolation claim, not end-to-end confidentiality from infrastructure operators.

### Website implementation contract

| Area | Requirement |
| --- | --- |
| Implementation | web/server.py using already pinned FastAPI, Uvicorn and httpx; pins recorded in web/requirements.txt. No additional framework |
| Static routes | Serve built assets and SPA fallback for page routes. /api failures remain API responses, never index.html |
| Fixed upstream | OWNER_API_URL is one operator-configured HTTPS origin. No browser-supplied destinations or followed redirects. Initial deployment serves assets/health only and refuses every API request with 503 until public origin, upstream and proxy secret are configured |
| Request target | Forward /api and /api/* only, preserving query/body bytes and operation IDs. Reject traversal, authority-form and encoded path forms that escape the configured origin/prefix |
| Credentials | Forward Cookie, X-CSRF-Token and required content headers. Strip client-supplied proxy credentials; inject APP_PROXY_TOKEN. Do not relay arbitrary browser Authorization/infrastructure headers |
| Host and TLS | Validate incoming Host against PUBLIC_APP_URL; send that configured public Host to the local app. TLS/SNI verification still uses the real tunnel hostname |
| Response fidelity | Preserve status, content type, Set-Cookie and retry headers, including repeated Set-Cookie. Remove hop-by-hop headers and maintain encoding/length consistency while streaming |
| Cache | Private API responses use no-store; only versioned public assets receive long-lived caching |
| Bounds | Request body limit 1 MiB; upstream connect timeout 5 seconds, read timeout 120 seconds; preserve shorter existing application budgets |
| Failure | JSON 503 for unreachable laptop, 504 for upstream timeout. Never automatically replay mutations or claim rollback; retain existing receipt/same-operation retry |
| Logs | Metadata only; no bodies, private responses, cookies, user passwords, bearer credentials or proxy secrets; no secrets in URLs |
| Health | /health reports image revision and built-asset identity without personal data or requiring the laptop; deployment checks separately test owner-API reachability |

Cloud mode checks the proxy credential in constant time before all owner API handling, including sign-in, sign-up and operator health. A cookie alone must not grant direct access through the owner API tunnel. The proxy key supplements session/CSRF checks.

Separate public app_url from the loopback listening port in representative configuration and startup. Keep Secure, HttpOnly, SameSite=Strict cookies on the public HTTPS origin. Local mode retains current localhost behavior. Do not use wildcard CORS, browser-held owner bearer keys, weaker cookies or disabled CSRF as a deployment shortcut.

Current timeout facts and cookie behavior live in the [tunnel](research/tunnels.md) and [authentication](research/agent-auth.md) research files. Exercise long setup/search requests through the actual proxy. Raising the Run timeout does not raise the tunnel timeout; lost replies must recover through saved operation identity.

### Secrets and IAM

| Principal / component | Required access |
| --- | --- |
| Operator | Existing project owner or equivalent deployment permissions; explicit project on commands |
| coordinator-run | roles/datastore.user; roles/cloudtasks.enqueuer on its queue where supported; secretAccessor on planner-nebius-key, planner-nvidia-key, tavily-key, enrollment-token |
| coordinator-run on coordinator-tasks | roles/iam.serviceAccountUser for authenticated task creation |
| web-run | secretAccessor on app-proxy-token only; no Firestore, queue, enrollment, model or Nextcloud authority |
| coordinator-tasks | Application-recognized OIDC identity; service-scoped roles/run.invoker on coordinator for compatibility, although infrastructure invoker checking is disabled |
| Cloud Tasks service agent | Preserve roles/cloudtasks.serviceAgent; Service Account User on coordinator-tasks per documented HTTP-target setup |
| Cloud Scheduler service agent | Preserve roles/cloudscheduler.serviceAgent; the job uses coordinator-tasks, not this service-agent identity |
| Scheduler job creator | Permission to act as coordinator-tasks |
| Cloud Run service agent | Same-project registry image access; verify image pull rather than granting the application runtime broad registry/admin roles |
| Laptop runtimes | Existing application/source credentials only; no Google service-account key or Firestore credential |

Retain stable ENROLLMENT_TOKEN and APP_PROXY_TOKEN values across routine updates. Pin numeric secret versions in Run revisions. Add a secret version only when the value changes; redeployment does not rotate credentials or append versions blindly.

## 5. Persistent memory

Persistent memory is saved application/source records that code reloads. Models do not retain application state between calls. Deployment preserves the existing stores and authority boundaries.

### Authoritative stores

| Memory / state | Location | Durability requirement |
| --- | --- | --- |
| Accounts and password hashes | cloud-state/accounts.sqlite | Reopen existing account rows and session generations; no routine account recreation |
| Session signing key | cloud-state/session_secret | Stable across process/code changes; sign-out generation still invalidates old cookies |
| Rules and grants | Each owner's preferences.json, grants.json and journals | Preserve revisions, scope, pending updates, revocation and probing history |
| Private conversation | chat_transcript.jsonl, conversations.sqlite, chat_work.sqlite | Persist transcript and active task; transcript text alone does not establish a lasting rule |
| Group setup | Owner-local intake transcripts/drafts and group-to-chat links | Reload canonical draft, pending question and reviewed submission state |
| Private checks and answers | private_evidence.sqlite and existing owner-local records | Keep exact input bindings, saved note choices and completed checks; recheck current authority/freshness |
| Human interrupts | approvals.sqlite and confirmations.sqlite | Retain exact pending decision/confirmation; restart cannot invent approval |
| Writes and calendar commitments | Existing operation journals, commitments.sqlite | Reconcile authoritative outcomes before replay; no duplicate note/event/commitment |
| Search caches / attempts | Owner-local web_search.sqlite and existing journals | Keep completed evidence and unknown outcomes without resetting accounting |
| Hosted calendars and notes | Dedicated Nextcloud users and persistent Docker volume | Independent of representative processes and cloud revisions |
| Connected private state | cloud-agents directories, including agreed_plans.json and existing databases | Preserve actual disk-backed records; do not claim that every SDK session/Chat history is durable |
| Connected Chat transcript / receipt | Owner-local relay transcript and task-receipt records | Retain local conversation and known remote receipt; an unacknowledged remote send can still repeat |
| Shared group memory | Production Firestore | Requests, conversations, immutable proposals, decisions, strategies, evidence and outbox survive replacement/redeployment |
| Model traces | Coordinator attempts in Firestore; representative attempts on private disk | Private traces do not become shared memory or public evidence |
| Volatile execution | SDK in-memory task stores, clients, progress displays and process tasks | Reconstruct/retry from durable records; these are not the system of record |

The hosted private-chat prompt uses at most the last 12 transcript entries, plus active task/context. Group-setup extraction uses the last 8 owner/intake messages and the canonical draft. These limits are in owner_chat.py and intake.py. Facts outside the prompt slice are not guaranteed to be recalled from conversation alone; rules, notes and calendar records provide lasting context through existing tools and checks.

No embeddings, vector search, transcript summarization or larger prompt history is added. Connected agents retain their own actual memory guarantees.

### Recovery invariants

| Event | Required result |
| --- | --- |
| Website replacement / scale to zero | No authoritative loss: web has no memory/account database |
| Coordinator replacement / redeploy | Firestore retains authoritative records; Tasks/Scheduler recover eligible outbox work under existing fences |
| Representative restart | Same state roots, credentials, session key and source accounts reopen; uncertain writes reconcile |
| SDK task ID lost | Existing bounded redelivery applies; logical checks/journals retain their bindings. Task IDs are transport state, not a persistence guarantee |
| Tunnel address change | Update destinations only; retain owner identity, keys, grants, approvals and stable application payload identity |
| Laptop sleep/network loss | Shared cloud memory persists; personal execution/API is unavailable. Retry limits may require the existing explicit retry action |
| Laptop/disk loss | Outside the cloud persistence claim; local state and Nextcloud need a recoverable private backup |
| Rollback | Compatible code reopens unchanged persisted formats/stores; no reset or reseed overwrite |

Before local upgrades, stop only cloud-mode processes cleanly, close SQLite writers and take a consistent private backup of both state roots and the dedicated Nextcloud database/files. Stop the dedicated Nextcloud container or use its supported consistent backup procedure. Do not copy only a live SQLite main file while ignoring its WAL.

Protect backups as personal records and credentials. Keep them on owner-controlled storage and record matching configuration/state roots. Do not upload them to Git, public evidence or the coordinator. This short deployment does not claim automatic high availability or protection against hardware failure.

## 6. Cloud demo bootstrap

Start with zero cloud demo groups. Use the five existing fictional personas and existing coming-week calendar shifting. Do not migrate development groups, copy old grants/checkpoints, overwrite a Nextcloud user, or point a development credential directory at an empty cloud store.

| Step | Instruction |
| --- | --- |
| Isolation | Initialize dedicated state roots/Nextcloud volume. Refuse unexpected populated state; routine reruns verify and preserve matching identities |
| Hosted accounts | Reuse Provisioner.create and source adapters for Alice, Bob, Carol; retain simulated labeling |
| Connected accounts | Reuse connected provisioning and plug-in seed helpers for Dave/Erin with dedicated paths and separate Groups/Chat keys |
| Enrollment | POST /api/enrollments using enrollment credential; no direct Firestore access from bootstrap or representatives |
| Address refresh | PUT /api/enrollments/{owner_id}/agent with stable existing keys; verify through authenticated application behavior |
| Friendships | Use authenticated friend request/accept APIs with simulated owner credentials; reruns preserve existing accepted relationships |
| Personal sources | Seed only canonical fictional records through existing source helpers; retain recurrence/timezone shifting |
| Demo passwords | Unique operator-supplied values from ignored .env, not username-equals-password local defaults; no password output in status/logs |
| Rerun | Preserve sources, revisions, keys, grants and relationships; a credential mismatch is an error, not permission to take over a name |
| Groups | Owner creates groups and decisions in the browser; only separate authorized eval/guardrail execution creates scripted groups |

The fresh cloud-demo environment leaves the current local environment recoverable and intact. Production Firestore is the shared store; the cloud path never bypasses the current seed.py emulator guard by pretending production is an emulator.

## 7. Implementation instructions

Complete this work in the deployment worktree without changing canonical schemas, authorization semantics or persisted formats.

| Area | Existing source | Required change / completion condition |
| --- | --- | --- |
| Website runtime | web/ | Add server.py/requirements.txt and section 4 behavior, using existing pinned Python packages |
| Web image | infra/cloud/ | Add web.Dockerfile: Node 22 React build stage, minimal Python runtime, only server/pins/assets copied |
| Coordinator deployment | infra/cloud/deploy.sh | Explicit project flags, existing-resource compatibility checks, stable/pinned secrets, immutable image tags, limits/timeouts in section 3; the same explicit project for the gcloud calls in infra/cloud/indexes.py |
| Windows entry point | infra/cloud/ | Thin deploy.ps1 wrapper: Coordinator/Web/All targets and website-upstream refresh; one implementation owns provisioning logic |
| Task timeout | coordinator/app/tasks.py | Explicit dispatch_deadline 605 seconds; preserve admission, accounting, fences and step budgets |
| Public origin / local bind | representative/__main__.py, service.py, chat/host.py, config/ | Separate public URL from listening port and add cloud proxy-key checks; retain all owner/session/CSRF checks |
| Laptop startup | infra/local/run.ps1 | -Mode Cloud, Local default; cloud starts representatives and plug-ins at dedicated ports, without local coordinator/emulator |
| Cloud Nextcloud | infra/local/ | Nextcloud-only Compose file with dedicated project/volume/port; occ setup selects it |
| Cloud bootstrap | infra/local/seed.py | --mode cloud reuses source/provisioning helpers and authenticated enrollment/friendship APIs; local emulator behavior remains default |
| Tunnels / recovery | infra/local/tunnels.ps1, up.ps1 | Four cloud targets, isolated manifest/configs, real health/source checks and enrollment/web upstream repair |
| State exclusions | .gitignore and image ignore files | Ignore cloud-state/, cloud-agents/, secrets and generated runtime files before provisioning |
| Runtime evidence | Existing health/source identity paths and website build | Image revision/digest and role-specific packaged content identity; website includes built-asset identity |
| Documentation | README, main spec, this file, Evaluation | Current/target status explicit; working commands and capability map updated when implementation lands; execution results in Evaluation only |

The current deploy.sh changes global gcloud project selection and appends secret versions on every run. Correct both before using it from parallel worktrees. Changing GCP_PROJECT_ID in .env alone does not configure cloud-mode laptop startup.

Build Linux amd64 images from committed source. The coordinator image keeps its existing coordinator/schemas/domains/shared scope. The website image contains no representative state or personal runtime. Compare content hashes against the matching packaged source scope: a coordinator image need not have the full laptop checkout's digest. Do not add private files merely to force hash equality.

## 8. Redeployment and tunnel repair

### Operator interface

These cloud commands are planned implementation interfaces. Existing local commands without -Mode Cloud retain their local behavior.

| Action | Planned command | Required outcome |
| --- | --- | --- |
| Deploy both cloud services | powershell -NoProfile -File infra/cloud/deploy.ps1 -Target All | Check/provision resources, build immutable images, deploy both and verify |
| Coordinator code update | powershell -NoProfile -File infra/cloud/deploy.ps1 -Target Coordinator | New revision with unchanged service URL, database, credentials, queue and enrolled identities |
| Website code update | powershell -NoProfile -File infra/cloud/deploy.ps1 -Target Web | New image/revision preserving current local upstream, public origin and secret |
| Check / repair hybrid app | powershell -NoProfile -File infra/local/up.ps1 -Mode Cloud -IfNeeded | Repair failed/stale cloud-mode processes/config; preserve healthy tunnels/state |
| Explicit tunnel recreation | powershell -NoProfile -File infra/local/up.ps1 -Mode Cloud | Recreate cloud-mode tunnels, refresh cloud enrollments and web upstream, verify without resetting data |
| Website upstream only | powershell -NoProfile -File infra/cloud/deploy.ps1 -RefreshOwnerApi | Set current OWNER_API_URL with same image/pinned secrets; no build/push or coordinator redeploy |
| Cloud laptop status | powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Status | Identify this deployment's listeners, runtime revision, config and health |
| Stop cloud laptop execution | powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Stop | Stop only verified cloud-mode Python processes; retain state |
| Local development | Existing commands without cloud mode | Existing local emulator stack; no redirection to cloud data |

The existing up.ps1 remains the local-mode entry point. It does not work unchanged for cloud deployment: it forces emulator configuration, starts the local coordinator, assumes three tunnels and invokes emulator-bound seed.py.

### Cloud-mode up.ps1 algorithm

| Order | Operation | Required safety/correctness |
| --- | --- | --- |
| 1 | Load cloud config and inspect listeners/processes | Match executable, start identity, command/config path and dedicated port before stopping any process |
| 2 | Check dedicated Nextcloud and volume | If stopped/absent, report exact start command; ordinary recovery does not create/recreate containers |
| 3 | Check four connectors and real public responses | Hosted checks use known /a2a/owner Agent Cards; plug-ins return actual cards; owner /api/hello requires proxy key. Generic 404/403 is insufficient |
| 4 | Repair failed tunnels | Under -IfNeeded preserve healthy addresses; never stop another worktree's connector or trust PID number alone |
| 5 | Generate config and bootstrap/refresh accounts | Current URLs and stable keys; cloud enrollment HTTP APIs; no groups, raw-store edits or source overwrite |
| 6 | Start/restart stale cloud-mode Python services | Check source and config; healthy tunnels alone do not establish current application code |
| 7 | Refresh web upstream if changed | Reuse image; update OWNER_API_URL only; fail clearly if authenticated operator gcloud access is missing |
| 8 | Verify owner API, Agent Cards, enrollments and source | Failure is nonzero with stage/context; no successful-start marker on partial repair |
| 9 | Atomically save successful marker | scratch/cloud-deployment/; Los Angeles time, URLs and non-secret runtime identities |

A cloud -IfNeeded no-op requires healthy tunnels, matching local source/config, matching enrolled destinations and the current website upstream. Preserve signing key, owner/agent credentials, grants, decisions and operation identity. After the same repair approach fails twice, stop with the failed stage and retained state.

On first bootstrap, prepare plug-in records/keys before launching the plug-ins. Missing accounts or a stopped origin do not prove that a registered connector is broken: create the required local state, perform bootstrap/start, then run full public health checks. Do not repeatedly recreate healthy connectors because an application is not running yet. A successful marker requires the final authenticated health/card checks after all accounts are loaded.

### Redeployment rules

| Concern | Required behavior |
| --- | --- |
| Source | Clean committed checkout; full Git commit image tag and SOURCE_REVISION; Linux amd64 |
| React build | Build inside the web image, not from stale/ignored local dist |
| Resource updates | Check existing resource configuration and update idempotently; incompatible state fails without recreation |
| Secrets | Stable values and numeric version pins; create versions only for actual changes |
| Persistent data | No Firestore clear, owner re-key, personal reseed or Nextcloud recreation |
| Configuration | Explicit --project/--region; do not change shared gcloud defaults |
| Evidence | Capture prior revision/image digest; verify new revision, owner API, task targets and packaged identities |
| Change in tunnel URL | Configuration-only web revision using current image; no image rebuild |
| Failure | Preserve durable state and report exact failed operation; no success based solely on health/status |

## 9. Initial deployment runbook

| Phase | Instructions | Exit condition |
| --- | --- | --- |
| 1. Implement | Complete sections 4–8 and relevant tests/container checks | No proposed command or proxy boundary is presented as already implemented |
| 2. Preflight | Verify selected project, education billing, current credits/expiry, permissions, APIs, regional quotas and existing resource compatibility; reserve dedicated ports | Correct project/capacity; no unexpected resource takeover |
| 3. Prepare private state | Add ignore rules, populate deployment checkout .env securely, explicitly initialize dedicated Nextcloud/project/volume | Development state/processes/emulators unchanged |
| 4. Deploy coordinator | Check/create Firestore, identities, IAM, queue, registry and stable secrets; build/deploy coordinator; set actual service URL; create OIDC recovery job | Health verifies real Firestore and expected image/source; unauthorized owner/task calls refused |
| 5. Prepare website | Deploy web to obtain stable origin, initially with API-unavailable behavior; configure the same origin and proxy key locally | Website assets/health work; image contains no personal data |
| 6. Start laptop side | Create five tunnels, bootstrap fresh simulated accounts against cloud coordinator and dedicated Nextcloud, start hosted/connected representatives | Correct public cards, matching keys, five accounts and zero demo groups |
| 7. Complete forwarding | Set OWNER_API_URL to current owner tunnel; verify Host/cookie/CSRF behavior | Remote computer signs in without redirect to localhost |
| 8. Accept behavior | Execute section 10; give owner public URL and account-only browser demo steps | Inspected results and owner-run acceptance |
| 9. Observe costs | Record actual deployment window and section 11 evidence | Measured usage/charges and separate seven-day projection |

Project preflight is read-only. Run from PowerShell:

~~~powershell
$deployProject = 'gen-lang-client-0023778155'
$deployRegion = 'us-central1'
gcloud projects describe $deployProject --format='json(projectId,name,lifecycleState)'
gcloud billing projects describe $deployProject --format='json(projectId,billingEnabled,billingAccountName)'
gcloud run services list --project=$deployProject --region=$deployRegion --format='table(metadata.name,status.url)'
gcloud services list --enabled --project=$deployProject --format='value(config.name)'
~~~

Use the [Billing Credits screen](https://console.cloud.google.com/billing/credits) for remaining value, scope and expiry. An open billing account does not prove available voucher credit. Resource creation/deployment is separate implementation work, not an action performed by this document.

## 10. Verification and evidence

Use isolated simulated accounts for scripted checks; preserve current owner records. The owner's browser demo starts with accounts only. Local tests/fixtures do not establish deployed behavior.

| Check | Required execution and inspected result |
| --- | --- |
| Remote browser | On another computer, load website, sign in, reload and navigate directly to an app page; API requests remain under the public origin |
| API boundary | Verify cookie/CSRF behavior; wrong session, CSRF and proxy key refused; no private caching, localhost redirect or open proxy |
| Private writes | Save note/rule/calendar event through public URL and inspect authoritative local source/readback |
| A2A coordination | Real group with hosted, ADK and text participants; inspect authenticated protocol tasks, scoped results and production shared records |
| Exact owner approval | Change relevant input, reject old approval, reach Agreed only with every required current decision/freshness check; inspect consequential calendar commitment |
| Coordinator redeploy | Replace revision with pending durable work; same group/proposal/decision references, fenced completion and recovered Firestore outbox |
| Website redeploy | Preserve records/drafts/session and subsequent writes with no seed operation |
| Representative restart | Inspect same rules, transcript, setup draft, private answer and pending confirmation/approval, then continue |
| Nextcloud restart | Restart only dedicated container with same volume; inspect saved contents and conditional writes |
| Tunnel recreation | Run cloud up repair; current addresses, same keys/grants, working web upstream and safe pending-work retry |
| Duplicate effects | Interrupt write/decision, retain operation identity and inspect one authoritative note/event/commitment as applicable |
| Offline participant/laptop | Shared cloud state persists; required-member silence never approves; actual bounded stop/retry behavior appears |
| Private/shared isolation | Private canaries absent from inspected coordinator records/prompts/logs; separately verify proxy does not persist/log private bodies |
| Long requests | Exercise bounded setup/search and Chat through real tunnel; lost responses retain recoverable operation IDs |
| Volatile task stores | Observe lost SDK task ID behavior after restart; bounded logical recovery rather than claiming every in-memory task survives |

Backend checks use the separate test emulator on 127.0.0.1:8086 and [README commands](../README.md#tests-and-evaluation). Frontend tests/build apply when browser routing/packaging changes; plug-in checks use compatible environments when their paths change. Build/start both real containers locally when packaging changes. None of those local checks substitutes for cloud/owner acceptance.

Retain sanitized evidence under scratch/cloud-deployment/; record actual source identities, outcomes, failures and measured cost in Evaluation. Do not publish raw personal stores, credentials or entire private model traces.

## 11. Cost estimate and measurement

The deployment runs for less than a week before submission. Report actual observed duration and extrapolate recurring usage to seven days. Do not label a projection as a seven-day measurement.

Use an initial $20 project budget, retaining $8.56 below the supplied credit. Use an explicit deployment date range and actual-spend alerts at 50%, 80% and 100%. Exclude promotional credits from the spending calculation so voucher-funded usage remains visible; keep free-tier savings separate. Alerts do not enforce a hard cap and charges can arrive late.

### Provisional seven-day scenario

Prices/billing rules belong to [Google Cloud research](research/gcp-services.md). This is a workload estimate, not a guaranteed bill.

| Input | Assumption |
| --- | --- |
| Run resource allocation | Section 3; request-based billing |
| Active instance time | 28 hours per service across seven days, including background traffic and model waiting; this is not browser-open time |
| Accounts / groups | Five simulated accounts, five agreed groups, three members/group |
| Existing Home polling | Five-second interval/account: 604,800 coordinator requests/week |
| Records/Home/group | Example: group record, current proposal, six current-proposal evaluations and three decisions; actual rechecks/history may increase this |
| Free allowance | Firestore daily free reads included; Cloud Run monthly allowance not assumed available |
| Other activity | Small stores/images, API-sized traffic, metadata-only logs, no repeated cloud evaluation campaign |

| Component | Calculation / estimated week |
| --- | --- |
| Coordinator compute | 28 * 3,600 * (1 * 0.000024 + 1 * 0.0000025) = $2.6712 before Cloud Run free savings |
| Website compute | 28 * 3,600 * (1 * 0.000024 + 0.5 * 0.0000025) = $2.5452 before Cloud Run free savings |
| Firestore Home reads | Average three groups/account: 1 authentication read + 3 * 11 reads = 34 reads/Home; 20,563,200 reads/week. Subtract 350,000 daily-free reads across the week: about $6.06 at $0.03/100,000 reads |
| Remaining cloud usage | Provisional $1–3 for writes, storage, network, requests, images, secrets, logging, Tasks/Scheduler beyond applicable free usage |
| Scenario total | About $12.28–14.28 before any available Cloud Run monthly free savings |
| Group-history sensitivity | Ten similarly distributed agreed groups produce about $12.05 weekly Home-read cost alone |
| Continuous-activity sensitivity | Both Run services fully active for 168 hours cost about $31.30 compute before free savings, plus database/other costs; this exceeds the supplied balance before discounts |

The polling interval is in representative/service.py. Hosted and connected runtimes call coordinator.home; coordinator/app/views.py reads all saved groups and their current proposal/evaluation/decision records. Reads continue while representatives run, without a browser open. Unchanged records are not free reads. Browser polling, recovery sweeps, retries and acceptance execution add usage beyond the Home-only calculation.

Do not change polling semantics silently to force the estimate below budget. First measure existing behavior. If projected cost reaches $20, identify whether history, instance time, network or unexpected traffic drives it and propose the smallest appropriate change. Pausing cloud-mode laptop services makes the full app unavailable; record that uptime accurately.

### Measurement and extrapolation

| Stage | Evidence / method |
| --- | --- |
| Start | Los Angeles time, commit/image digests, allocations, account/group counts, initial credit screen and report filters |
| One-time work | Separate provisioning/bootstrap/build/image-push costs; do not multiply one-time setup by seven days |
| Background sample | Observe a stable interval with intended accounts/history running and no active browser/model session; record actual duration |
| Active sample | Record representative planning/browser sessions, retries/failures and incremental usage above the background sample |
| Usage | Cloud Run billable instance time/requests, Firestore operations, network/storage and task activity; do not sum overlapping HTTP durations as billed instance time |
| Estimated cost | Apply prices to observed quantities; monitoring counters are usage evidence, not the final bill |
| Seven-day projection | Project background usage across intended uptime, add active sessions above baseline, apply free allowances at daily/monthly scopes, add setup once |
| Reported charge | Billing Reports filtered to project/observed dates, grouped by service/SKU, promotions separate; reconcile delayed reporting |
| Credit check | Later Credits screen compared with starting value as an account-level cross-check, not sole per-service measurement |
| Final report | Sample duration, actual uptime, history/session assumptions, measured quantities, reported charges, unreported usage and projected range |

For background rate u per hour, project u times intended seven-day uptime hours, then add incremental active-session usage for the stated session count. Apply prices/free allowances to projected quantities. Do not multiply an already discounted one-day net bill by seven: monthly free allowances and setup work make that wrong.

Nebius/NVIDIA/Tavily usage is separate from Google Cloud infrastructure. Keep existing physical-attempt/token/tool accounting, including failed, retried and unknown outcomes. Google education credit does not pay those separately billed accounts; changing providers just to use the voucher is outside deployment.

A seven-day measured bill is not available from a shorter run. Reasonable estimates are permitted by assignment section 6; retain actual sample evidence and identify billing delays rather than inventing invoice values.

## 12. Grading alignment and submission gates

The checked-in Markdown and source PDF govern this mapping. The hybrid topology is justified under assignment section 4's alternative-topology provision. A public live URL is useful for this project's demo, but is not a grading requirement: runtime video and source inspection supply grading evidence.

| Rubric criterion | Weight | Deployment support | Evidence still required |
| --- | --- | --- | --- |
| Technical Implementation | 40% | Durable shared Firestore, persistent personal sources/checkpoints, real A2A across independent processes, browser approval | At least three advanced features operating end-to-end in the submitted video, backed by actual source/readbacks |
| Originality and Design | 20% | Deliberate shared/private separation and cloud/laptop responsibilities with explicit limits/tradeoffs | Presentation explains why this original topology fits the problem; it is not an Assignment 3 continuation or tutorial copy |
| Evaluation and Results | 15% | Repeatable cloud acceptance, retained failures, cost observation and seven-day projection | Quantitative custom-harness results with sample size/date, latency/outcomes/interventions, tokens per session, weekly infrastructure cost and real attack evidence |
| Presentation Clarity and Demo | 15% | Diagram, resource/authority tables, browser workflow and restart demonstration | 5–10 minute MP4; 10+ technical slides covering architecture, capabilities/limitations, safety, evaluation and future improvements |
| Safety, Ethics or Alignment | 10% | Authentication, CSRF, restricted proxy, local personal stores, scoped A2A, exact approvals and metadata-only logs | At least three prompt-injection attacks reach actual operating surfaces, with traces, outcomes and mitigations; code/architecture implements guardrails |

### Advanced-feature evidence

| Claim | Required runtime demonstration | Claim limit |
| --- | --- | --- |
| Long-term cross-session memory | Saved rules/notes/calendar context and pending state survive representative/source restart; group/decision memory survives coordinator replacement/redeploy; inspect records before/after | In-memory task stores and transient progress are not durable memory; local personal memory is not cloud-resident or hardware-failure tolerant |
| A2A collaboration | Actual authenticated A2A tasks between coordinator and independent hosted/ADK/text processes produce context-dependent shared work | Different personas inside one prompt or ordinary HTTP without A2A do not establish this feature |
| Human approval | Non-developer browser UI controls exact owner decision before agreement and consequential linked calendar commitment; stale/forged approval refused | Recommendation, Chat approval words or a status display alone are insufficient |
| Planning with self-correction, if claimed | Execute the existing strategy/feedback/change/verification acceptance contract in main-spec sections 11 and 15 | Preserve existing stronger project acceptance; counterproposal wording or schema correction alone does not establish the fourth feature |
| Hybrid cloud/local inference | Not claimed by this deployment | Laptop agent execution with external model calls is hybrid hosting, not intelligent routing between cloud and local inference |
| MCP / retrieval | Retain the existing optional Tavily behavior | Tool use alone does not add a claimed advanced feature; no new RAG requirement is introduced |

### Submission checks affected by deployment

| Handout requirement | Required action / artifact |
| --- | --- |
| Source and README Capability-to-Code Map | Identify implemented feature, guardrail, evaluation and deployment/persistence modules; update target instructions to actual working commands |
| Alternative deployment justification | Use this topology/authority diagram and tradeoffs in README and presentation; no OpenClaw/Hermes migration is required merely to fit a named path |
| Memory safe for topology | Inspect production Firestore and persistent local volumes; prove restart/redeploy behavior rather than relying on container RAM/files |
| At least three working advanced features | Use the three core claims above; implementation must run and appear in the video |
| At least three real injection attacks | Actual model/agent surfaces with retained traces, responses and mitigations; fixture-only or described attacks are insufficient |
| Demo video | 5–10 minutes, all claimed features trigger and at least one guardrail engages; scripted simulated owners are labeled and do not replace owner acceptance |
| Technical presentation | 10+ slides covering all five required topics with enough detail to reconstruct architecture |
| Evaluation cost | Report token consumption per session and deployment cost/week; separate observed window, estimates and extrapolation |
| Individual process log | Rylan Wade owns PROCESS_LOG.md; each team member supplies 200–300 words if applicable. Do not edit it as deployment automation |
| Attribution | Framework imports suffice; substantially adapted external implementation code needs the handout's source attribution and owner process-log treatment |

| Submission risk from the handout | Gate |
| --- | --- |
| Fewer than three real attacks | Evaluation score capped at 7.5/15; attack execution/traces remain mandatory |
| Fewer than ten slides or missing required topics | Presentation cap identified by the handout; verify the actual deck |
| Assignment 3 continuation | Originality/Design capped at 10/20 and flagged for review; retain the original application boundary |
| Missing individual process log | Ten percentage-point deduction from that student's capstone score |
| Prompt-only safety | Does not satisfy enforceable guardrail requirements |
| Missing/incomplete runtime evidence | A deployment design or live URL does not establish demonstrated features; video must show actual operation |

This spec aligns deployment work with grading; it does not mark evaluation, attacks, slides, video, owner acceptance or submission complete. Do not add unrelated features just to increase the feature count.

## 13. Rollback and end of deployment

| Situation | Action | Retained state |
| --- | --- | --- |
| Coordinator regression | Route to compatible verified revision, or deploy prior immutable image with validated current configuration; same service URL/task audience/caller | Firestore, exact decisions, queue/outbox and credentials |
| Web regression | Prior verified image with current owner-tunnel URL and pinned secrets; blind traffic rollback may restore a dead old upstream | Local sessions, personal memory and current tunnel addresses |
| Local runtime regression | Stop only cloud-mode processes, use compatible code and reopen the same state/Nextcloud volume; do not seed over populated state | Records, grants, checkpoints and source accounts |
| Tunnel repair failure | Retain failed stage and other healthy tunnels; correct cause then run cloud repair | Keys, grants, groups and durable pending work |
| Persistence mismatch | Stop and restore matching configuration/private backup after inspecting the cause | Avoids mixing old credentials with new store contents |
| End of demo/observation | Pause Scheduler and Tasks queue, stop cloud-mode processes/tunnels, verify no new planning/model work is admitted | Keep Firestore, local memory, images and evidence for submission |

Resource deletion requires separate explicit approval. Existing teardown.sh deletes workloads and is not the automatic end-of-week action. Retained storage/images/secrets can still incur small charges; include them in the estimate.

## 14. Implementation handoff

| Deliverable | Completion evidence |
| --- | --- |
| Implementation PR | Actual source/config changes mapped to sections 4–8; planned interfaces not described as already working |
| Deploy/redeploy | One command per operator action; idempotent reruns, explicit project selection, meaningful failure status |
| Cloud-mode up script | Demonstrated no-op, source-only restart, tunnel repair and web upstream refresh without development-stack interference |
| Persistent memory | Authoritative before/after records for coordinator, website, representative, Nextcloud and tunnel restart cases |
| Owner demo | Public URL works from another computer; owner creates groups and gives exact decisions in browser |
| Cost | Actual shorter deployment window plus separately labeled seven-day extrapolation |
| Documentation | README mapping/Evaluation reflect implemented code and measured evidence; this document specifies the deployment contract |

An implementing agent starts with section 7, follows section 9's gates, and records evidence under sections 10–12. Linked research supplies platform facts. Reopen a decision only for a changed requirement or demonstrated incompatibility, rather than repeating the full research.
