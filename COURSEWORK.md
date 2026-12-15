> Archived course README. Grading is complete. This page preserves the previous README, including submission details and recorded deployment statements. See [README.md](README.md) for the portfolio overview and current demo status.

# wingman.ai

People describe an activity, invite friends and review a concrete plan. Each person's representative (their personal agent) checks that person's calendar, notes and rules and shares only permitted answers. A coordinator drafts and revises the plan, and every required person approves the exact terms. All bundled people and records are simulated.

- [Project brief](docs/Agent_Coordination_Project_Brief.md): product and scope
- [Technical specification](docs/Agent_Coordination_Technical_Spec.md): behavior
- [Evaluation report](docs/EVALUATION.md): results, injection attacks, failures, cost
- [Capability-to-Code Map](#capability-to-code-map): where each claim is implemented

## Architecture

| Part | Runs on | Holds |
| --- | --- | --- |
| Coordinator (FastAPI, planner, outbox) | Cloud Run, or locally | Shared group state in Firestore, or its local emulator |
| Representative service (LangGraph, A2A server) | The operator's laptop | Accounts, owner chat and state, disclosure checks |
| Personal records | Nextcloud on the laptop | One account per hosted person |
| Website (React) | Cloud Run, or the representative service | No stored records; forwards `/api` to the laptop |
| Connected agents | Separate processes | Dave (Google ADK) and Erin (text-only), reached over A2A |

This is an alternative to the assignment's four deployment paths. The coordinator needs to be reachable and durable, so it runs on Cloud Run with Firestore. Personal records and the tools that read them stay on the owner side, so the coordinator never receives raw records or data credentials. The cost: the full app needs the laptop awake and connected. [Deployment topology](docs/Deployment_Topology.md) has the boundaries and tradeoffs.

## Setup

Requirements: Python 3.12 with `uv`, Node.js 22 and Docker. Copy `.env.example` to `.env` (git-ignored) and set:

- `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `TAVILY_API_KEY`
- `NEXTCLOUD_ADMIN_USER`, `NEXTCLOUD_ADMIN_PASSWORD` (used on first installation)
- `ENROLLMENT_TOKEN`: a long random value
- `ALLOW_LOCAL_AGENT_URLS=1`: local development only

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/adk-agent/.venv
uv pip install --python plugins/adk-agent/.venv -r plugins/adk-agent/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/text-agent/.venv
uv pip install --python plugins/text-agent/.venv -r plugins/text-agent/requirements.txt pytest==9.2.0
cd web; npm ci; npm run build; cd ..
```

## Run

From the repository root. The coordinator must be running before seeding, and the representative service loads accounts when it starts.

```powershell
docker compose --env-file .env -f infra/local/compose.yaml up -d --build
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
.venv\Scripts\python infra\local\seed.py
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
powershell -NoProfile -File infra/local/run.ps1 -Action Status
```

Open http://localhost:9200. Seeded accounts are `alice`, `bob`, `carol`, `dave` and `erin`; each local password is the username. Seeding creates accounts and friendships, never groups. There is no password reset.

To expose the local A2A ports, install [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/) and run `powershell -NoProfile -File infra/local/up.ps1`, which starts the tunnels, refreshes the enrolled addresses and restarts the services. Run it again after the computer sleeps or changes networks.

## Use

1. Sign in or **Create an account**, then **Set one up here** or **Connect my own** agent ([what it must implement](EXTERNAL_AGENTS.md)).
2. Add people in **Friends**. Only friends can be invited.
3. On **Home**, describe a plan, review the draft and choose **Set up group**. The globe button turns on web search.
4. In the group, read the plan and checks, answer any private question, then **Approve** or **Suggest a change**.
5. Edit records in **Calendar**, **Notes**, **Rules** or **Chat**. A relevant change re-checks pending plans; after agreement the affected owner chooses whether to **Reopen**.

## Tests and evaluation

Tests use a separate Firestore emulator on port 8086. Port 8085 holds the app's records.

```powershell
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8086"
.venv\Scripts\python -m pytest coordinator\tests representative\tests evals\test_m5a_planning.py evals\test_single_planner.py evals\test_commitments.py
plugins\adk-agent\.venv\Scripts\python -m pytest plugins\adk-agent\tests
.venv\Scripts\python -m pytest plugins\text-agent\tests
cd web; npm test; npm run build; cd ..
```

The evaluation suite runs frozen held-out cases against isolated real services. It needs the test emulator, Nextcloud, the keys in `.env` and at least 5 GB of free disk. It stops using Nebius before spending $10.

```powershell
# All sections; results in evals/results/v2/
.venv\Scripts\python evals\run.py --run v2 --sections planning,baselines,intake,chat,setup,search,firmness,safety,features,tests,report

# The three prompt-injection attacks in the report
.venv\Scripts\python evals\run.py --run v2 --sections safety --only atk-09,atk-19,atk-20
```

`--nebius-first` calls Nebius before NVIDIA NIM. Simulated owners drive every run; this is not human user validation.

## Deploy to Google Cloud

The cloud deployment is no longer live: its Cloud Run services, Cloud Tasks queue, schedule and images were deleted. The steps below redeploy it. The website was https://web-50928469041.us-central1.run.app. It answers API requests only while the laptop side is running. Put cloud values in `.env.cloud` (see `.env.example`, including one `DEMO_PASSWORD_<ID>` per persona); they override `.env` in cloud mode only. Cloud mode uses its own ports, state and Nextcloud.

```powershell
# Once: the dedicated Nextcloud
docker compose -p capstone-cloud-demo --env-file .env -f infra/local/cloud-nextcloud.yaml up -d

# Cloud Run services and resources, built from the committed source (or -Target Coordinator / Web)
powershell -NoProfile -File infra/cloud/deploy.ps1 -Target All

# Laptop side: five tunnels, accounts, services, website upstream
powershell -NoProfile -File infra/local/up.ps1 -Mode Cloud -IfNeeded

# Status and stop
powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Status
powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Stop

# Read-only checks of the live deployment; weekly usage projection
.venv\Scripts\python infra/cloud/check.py
.venv\Scripts\python infra/cloud/usage.py --hours 1
```

- `deploy.ps1 -RefreshOwnerApi` points the website at the current owner-API tunnel.
- `infra/cloud/acceptance.py` runs the plan, restart, isolation and tunnel checks. It makes model calls and replaces two tunnels.
- `infra/cloud/teardown.sh` deletes the coordinator service, recovery schedule and queue.

## Capability-to-Code Map

Line numbers refer to the committed source.

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
| --- | --- | --- | --- | --- |
| Advanced Feature 1 | Multi-agent collaboration over A2A | `coordinator/app/a2a_client.py` (L24-L56)<br>`representative/a2a_adapter/server.py` (L41-L242)<br>`plugins/adk-agent/main.py` (L65-L221)<br>`plugins/text-agent/main.py` (L175-L354)<br>`schemas/messages/` | `A2AParticipantClient`, `CoordinationExecutor`, `ContractExecutor`, `GroupsExecutor` | Authenticated A2A JSON-RPC between separate processes on three agent implementations |
| Advanced Feature 2 | Long-term memory across sessions and restarts | `coordinator/app/lifecycle.py` (L143-L251)<br>`representative/agent/conversation_state.py` (L9-L79)<br>`representative/agent/owner_writes.py` (L35-L248)<br>`representative/tools/nextcloud.py`<br>`infra/local/compose.yaml` | `Lifecycle`, `ConversationState`, `OwnerWrites` | Group state in Firestore; owner turns in SQLite/LangGraph; calendar and notes in Nextcloud |
| Advanced Feature 3 | Human-in-the-loop approval | `coordinator/app/decisions.py` (L82-L124)<br>`web/src/screens/GroupPlan.jsx` (L52-L90)<br>`representative/agent/confirmation.py` (L27-L44) | `record_decision`, `build_confirmation_graph` | Approval binds the exact proposal version and terms; stale approval is refused. Must-have changes pause on LangGraph `interrupt()` |
| Advanced Feature 4 | Multi-step planning with self-correction | `coordinator/app/planning.py` (L280-L391, L633-L732)<br>`coordinator/app/planning_work.py` (L118-L235)<br>`coordinator/app/planning_transactions.py` (L93-L213)<br>`schemas/planning-strategy.schema.json` | `strategy_errors`, `strategy_changed`, `verify_strategy` | Saved ask, propose, verify steps; member feedback changes the strategy. The full chain completes in 6 of 9 held-out runs |
| Guardrail 1 | Permission-scoped disclosure | `representative/disclosure/gate.py` (L31-L104) | `release`, `release_context` | Only fields allowed by the group grant leave a hosted representative; does not govern connected agents |
| Guardrail 2 | Probing and rate limits | `representative/disclosure/probing.py` (L37-L149)<br>`representative/chat/host.py` (L35-L56) | `RequestLedger`, `Limiter` | Durable per-group lockout after refused requests; sign-in and sign-up limits |
| Guardrail 3 | Authentication and account isolation | `representative/chat/sessions.py` (L22-L58)<br>`representative/chat/host.py` (L86-L99)<br>`representative/a2a_adapter/server.py` (L223-L242)<br>`coordinator/app/auth.py` (L17-L53) | `Sessions`, `OwnerApps`, `build_a2a_app`, `owner_from` | Signed session and CSRF token; per-owner bearer keys. One process hosts all accounts, so isolation is in code |
| Guardrail 4 | Input and output validation | `coordinator/app/proposals.py` (L18-L84)<br>`schemas/proposals.py` (L199-L242)<br>`coordinator/app/outbox.py` (L488-L513) | `bound_errors`, `proposal_errors`, `evaluation_from_text` | Model output is checked against request bounds; from an agent's text only verdict, reason category and field are kept |
| Guardrail 5 | Bounded model work | `coordinator/app/planning_transactions.py` (L15-L56) | `admit_model_attempt` | Attempt, token and time budgets enforced in a transaction |
| Adversarial Evals | 3 prompt-injection attacks | `evals/suite/safety.py` (L162-L198, L286-L349)<br>`evals/attacks/suite.json`<br>`evals/results/v2/safety.json`<br>`evals/results/v2/traces/safety/` | `attack`, `group_predicates` | Group message, web result and hostile A2A agent. Traces and mitigations in the [report](docs/EVALUATION.md#adversarial-testing) |
| Evaluation Harness | Custom held-out harness and baselines | `evals/run.py` (L27-L60)<br>`evals/suite/planning.py` (L20-L128)<br>`evals/suite/report.py` (L165-L193)<br>`evals/suite/baselines.py`<br>`evals/scenarios/suite/v2/` | `main`, `run_case`, `report.run` | Success rate, latency, tokens and cost; results in `evals/results/v2/` |
| Deployment / Persistence | Cloud Run and Firestore, with local representatives | `infra/cloud/Dockerfile`, `infra/cloud/web.Dockerfile`, `infra/cloud/deploy.sh`<br>`infra/local/compose.yaml`, `infra/local/firestore.py`<br>`coordinator/app/lifecycle.py` (L233-L251)<br>`web/server.py` | `Lifecycle` | State survives restarts; [cloud acceptance results](docs/EVALUATION.md#cloud-acceptance) |
