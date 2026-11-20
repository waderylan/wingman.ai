# Personal Agent Coordination

People's personal AI agents (representatives) coordinate toward a shared group decision, each within its owner's permissions. A coordinator runs the group's process; each representative evaluates proposals from its owner's own calendar and preferences and answers only what the owner's group grant allows. Product: `docs/Agent_Coordination_Project_Brief.md`. Design: `docs/Agent_Coordination_Technical_Spec.md`.

Current state: milestone M1 (thin coordination) runs locally. The coordinator uses the Firestore emulator and an in-process task queue; the Cloud Run deployment files exist but nothing is deployed. All personas are simulated.

## Setup

Requirements: Python 3.12 with `uv`, Node.js 22, Docker. Put `NEBIUS_API_KEY` and `NVIDIA_API_KEY` in `.env` (copy `.env.example`).

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
cd web; npm ci; npm run build; cd ..
```

## Run the M1 demo

Each command runs in its own PowerShell window from the repository root.

```powershell
# 1. Firestore emulator (in memory; stopping it erases coordinator state)
docker compose -f infra/local/compose.yaml up -d

# 2. Seed: clears the emulator and the representatives' state, creates the group in Draft,
#    and prints each owner's approvals-page password. Stop the representatives first.
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python infra\local\seed.py seed

# 3. Coordinator on http://127.0.0.1:8000
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m uvicorn coordinator.app.main:app --port 8000

# 4. Two copies of the representative program (A2A on 9101/9102, approvals pages on 9201/9202)
.venv\Scripts\python -m representative --config representative\config\juniper-vale.json
.venv\Scripts\python -m representative --config representative\config\rowan-thistle.json

# 5. Start the group as its organizer
.venv\Scripts\python infra\local\seed.py start
```

What to try:

1. Open the group page, http://127.0.0.1:8000/groups/weekend-trip-m1. After step 5, versions 1 and 2 collect objections from the representatives (a calendar conflict, then a hard no-flying requirement) and are revised; version 3 reaches AwaitingOwners. Each evaluation shows its A2A task ID.
2. Open http://127.0.0.1:9201 and http://127.0.0.1:9202, sign in with the printed passwords, and approve version 3 on each. The group page shows each approval, the freshness checks, and then Agreed.
3. Restart mid-round: run `seed.py seed` and `seed.py start` again (with the representatives stopped for the seed), then stop the coordinator or a representative with Ctrl+C while the group is Evaluating and start it again. A stopped representative shows as a failed delivery with a retry time; a restarted coordinator resumes the pending deliveries. An approval made while the coordinator is down is saved by the representative and can be sent again after it returns.

## Tests and experiments

```powershell
.venv\Scripts\python -m pytest representative\tests
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m pytest coordinator\tests
.venv\Scripts\python experiments\e1_tool_calling.py --provider nebius --runs 30
.venv\Scripts\python experiments\e1_tool_calling.py --provider nvidia --runs 30
```

The Firestore-backed coordinator test uses its own emulator project and skips without `FIRESTORE_EMULATOR_HOST`. E1 results are recorded in the tech spec, section 16.

## Deploy the coordinator

`infra/cloud/deploy.sh` (bash) enables the APIs, creates the Firestore database, service accounts, Cloud Tasks queue, and Artifact Registry repository, builds `infra/cloud/Dockerfile`, and deploys to Cloud Run with `TASK_QUEUE=cloud`. It needs `GCP_PROJECT_ID` and `GCP_REGION` in `.env`, billing on the project, and an authenticated `gcloud`. `infra/cloud/teardown.sh` removes the service and queue. Cloud Run can reach representatives only at public HTTPS endpoints, so a deployed coordinator also needs each representative's `public_url` set to a tunnel URL.

## Capability-to-Code Map

| Category | Claimed feature / guardrail / eval | Source files | Key class / function | Notes / scope |
| --- | --- | --- | --- | --- |
| Advanced feature | Multi-agent collaboration over A2A | `coordinator/app/a2a_client.py`, `representative/a2a_adapter/server.py`, `schemas/messages/` | `A2AParticipantClient`, `EvaluationExecutor`, `build_a2a_app` | a2a-sdk 1.3.1, A2A 1.0 JSON-RPC between separate processes; EvaluateProposal in, Evaluation artifact out |
| Advanced feature | Persistent state across restarts | `coordinator/app/lifecycle.py`, `coordinator/app/outbox.py`, `representative/agent/approval.py` | `Lifecycle`, `Dispatcher.sweep`, `build_approval_graph` | Group state, proposal versions, decisions, and outbox in Firestore (emulator locally); pending owner approvals in a per-copy SQLite LangGraph checkpointer |
| Advanced feature | Human approval of the exact terms | `representative/agent/approval.py`, `representative/chat/approvals.py`, `coordinator/app/lifecycle.py` | `interrupt()` in `ask`, `build_owner_app`, `Lifecycle.record_decision` | Owner signs in on their own representative's page; coordinator checks version, terms digest, and evaluation before recording; fresh representative checks before Agreed |
| Guardrail | Restricted coordination worker | `representative/a2a_adapter/worker.py`, `representative/agent/loop.py` | `CoordinationWorker.tools`, `build_tool_loop` | Read-only tools only; calls to any other tool are refused and logged; no owner credential in that path |
| Guardrail | Disclosure gate | `representative/disclosure/gate.py` | `release` | Outgoing Evaluation built from an allow-list, limited by the group grant; private notes and calendar details never leave |
| Guardrail | Deterministic constraint checks | `representative/a2a_adapter/worker.py`, `coordinator/app/proposals.py` | `CoordinationWorker._reconcile`, `term_errors` | Failed hard requirements and blocking events force an objection regardless of the model; supplied options are validated against the declared fields |
| Guardrail | Authentication | `representative/a2a_adapter/server.py`, `coordinator/app/auth.py`, `representative/chat/approvals.py` | `require_coordinator`, `owner_from`, `verify_cloud_task` | Bearer credential per representative copy for A2A; owner identity from the owner's credential; signed session and CSRF token on the approvals page |
| Evaluation | E1 tool-calling reliability | `experiments/e1_tool_calling.py` | `main` | Repeated runs of the real worker per provider; results in tech spec section 16 |
| Deployment / persistence | Cloud Run, Firestore, Cloud Tasks; local emulator | `infra/cloud/Dockerfile`, `infra/cloud/deploy.sh`, `coordinator/app/tasks.py`, `infra/local/compose.yaml`, `infra/local/seed.py` | `CloudTasksQueue`, `LocalTaskQueue` | Cloud files written, not deployed; local run uses the emulator and the in-process queue |
