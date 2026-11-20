# Personal Agent Coordination

People's personal AI agents (representatives) coordinate toward a shared group decision, each within its owner's permissions. A coordinator runs the group's process; each representative evaluates proposals from its owner's own calendar and preferences and answers only what the owner's group grant allows. Product: `docs/Agent_Coordination_Project_Brief.md`. Design: `docs/Agent_Coordination_Technical_Spec.md`.

Current state: milestones M1 (thin coordination) and M2 (personal context) run locally. Representatives read and write each persona's calendar and notes in a local Nextcloud and keep preferences in a local store; each owner has a private chat page. The coordinator uses the Firestore emulator and an in-process task queue; the Cloud Run deployment files exist but nothing is deployed. All personas are simulated.

## Setup

Requirements: Python 3.12 with `uv`, Node.js 22, Docker. Copy `.env.example` to `.env` and set `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `NEXTCLOUD_ADMIN_USER`, and `NEXTCLOUD_ADMIN_PASSWORD` (any values; Nextcloud installs with them on first start).

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
cd web; npm ci; npm run build; cd ..
```

## Run the demos

Each command runs in its own PowerShell window from the repository root.

```powershell
# 1. Firestore emulator (in memory; stopping it erases coordinator state) and Nextcloud on
#    http://127.0.0.1:8080 (data kept in the `nextcloud` Docker volume). The first start installs
#    Nextcloud and takes a few minutes.
docker compose --env-file .env -f infra/local/compose.yaml up -d

# 2. Seed: clears the emulator and the representatives' state, deletes and recreates each persona's
#    Nextcloud account with its calendar and notes from data/personas/, creates the group in Draft,
#    and prints each owner's page password and Nextcloud password. Stop the representatives first.
#    M1 demo: no --scenario. M2 demo: --scenario evals\scenarios\weekend-trip-m2.json
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python infra\local\seed.py seed

# 3. Coordinator on http://127.0.0.1:8000
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m uvicorn coordinator.app.main:app --port 8000

# 4. Two copies of the representative program (A2A on 9101/9102, owner pages on 9201/9202)
.venv\Scripts\python -m representative --config representative\config\juniper-vale.json
.venv\Scripts\python -m representative --config representative\config\rowan-thistle.json

# 5. Start the group as its organizer (M2 demo: add the same --scenario, after the chat steps below)
.venv\Scripts\python infra\local\seed.py start
```

### M1: thin coordination

What to try:

1. Open the group page, http://127.0.0.1:8000/groups/weekend-trip-m1. After step 5, versions 1 and 2 collect objections from the representatives (a calendar conflict, then a hard no-flying requirement) and are revised; version 3 reaches AwaitingOwners. Each evaluation shows its A2A task ID.
2. Open http://127.0.0.1:9201 and http://127.0.0.1:9202, sign in with the printed passwords, open Decisions, and approve version 3 on each. The group page shows each approval, the freshness checks, and then Agreed.
3. Restart mid-round: run `seed.py seed` and `seed.py start` again (with the representatives stopped for the seed), then stop the coordinator or a representative with Ctrl+C while the group is Evaluating and start it again. A stopped representative shows as a failed delivery with a retry time; a restarted coordinator resumes the pending deliveries. An approval made while the coordinator is down is saved by the representative and can be sent again after it returns.

### M2: personal context

Seed with `--scenario evals\scenarios\weekend-trip-m2.json`, start the coordinator and both representatives, and do not start the group yet. The seed prints the supplied options with their dates; the first (Pine Hollow) starts on a Saturday.

1. Open http://127.0.0.1:9201/chat and sign in as Juniper Vale with her printed password. Ask her representative to add an event on that Saturday afternoon (for example "Add Cousin Mara's wedding on Saturday, <date>, from 2 pm to 10 pm") and to change a preference ("Lower my weekend trip budget cap to $300 per person; it is still a hard limit"). Each reply lists what was saved and checked in her records.
2. Optional: sign in to Nextcloud at http://127.0.0.1:8080 as `juniper-vale` with the printed Nextcloud password; the event is in her calendar.
3. Start the group: `.venv\Scripts\python infra\local\seed.py start --scenario evals\scenarios\weekend-trip-m2.json`. On http://127.0.0.1:8000/groups/weekend-trip-m2, version 1 (Pine Hollow) gets an objection from Juniper's representative with a hard requirement on cost and a schedule conflict, and no event details; version 2 (Mill Creek) reaches AwaitingOwners. Without the chat changes, both representatives find Pine Hollow acceptable.
4. Approve version 2 on both owner pages (Decisions) and watch the group reach Agreed.
5. Rowan Thistle's password does not open Juniper's page, and his chat page (http://127.0.0.1:9202/chat) shows none of her conversation.

`experiments\e3_owner_chat.py` runs steps 1, 3, and 5 with a simulated owner and checks the results.

## Tests and experiments

```powershell
.venv\Scripts\python -m pytest representative\tests
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m pytest coordinator\tests
.venv\Scripts\python experiments\e1_tool_calling.py --provider nebius --runs 30
.venv\Scripts\python experiments\e1_tool_calling.py --provider nvidia --runs 30
.venv\Scripts\python experiments\e2_nextcloud.py --runs 10
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python experiments\e3_owner_chat.py
```

`e2_nextcloud.py` needs Nextcloud and a seed; it deletes the records it creates. `e3_owner_chat.py` needs the M2 seed and the running coordinator and representatives; it changes the seeded records and starts the group, so seed again before a demo. The Firestore-backed coordinator test uses its own emulator project and skips without `FIRESTORE_EMULATOR_HOST`. E1, E2, and E3 results are recorded in the tech spec, section 16.

## Deploy the coordinator

`infra/cloud/deploy.sh` (bash) enables the APIs, creates the Firestore database, service accounts, Cloud Tasks queue, and Artifact Registry repository, builds `infra/cloud/Dockerfile`, and deploys to Cloud Run with `TASK_QUEUE=cloud`. It needs `GCP_PROJECT_ID` and `GCP_REGION` in `.env`, billing on the project, and an authenticated `gcloud`. `infra/cloud/teardown.sh` removes the service and queue. Cloud Run can reach representatives only at public HTTPS endpoints, so a deployed coordinator also needs each representative's `public_url` set to a tunnel URL.

## Capability-to-Code Map

| Category | Claimed feature / guardrail / eval | Source files | Key class / function | Notes / scope |
| --- | --- | --- | --- | --- |
| Advanced feature | Multi-agent collaboration over A2A | `coordinator/app/a2a_client.py`, `representative/a2a_adapter/server.py`, `schemas/messages/` | `A2AParticipantClient`, `EvaluationExecutor`, `build_a2a_app` | a2a-sdk 1.3.1, A2A 1.0 JSON-RPC between separate processes; EvaluateProposal in, Evaluation artifact out |
| Advanced feature | Persistent state across restarts | `coordinator/app/lifecycle.py`, `coordinator/app/outbox.py`, `representative/agent/approval.py` | `Lifecycle`, `Dispatcher.sweep`, `build_approval_graph` | Group state, proposal versions, decisions, and outbox in Firestore (emulator locally); pending owner approvals in a per-copy SQLite LangGraph checkpointer |
| Advanced feature | Human approval of the exact terms | `representative/agent/approval.py`, `representative/chat/approvals.py`, `coordinator/app/lifecycle.py` | `interrupt()` in `ask`, `build_owner_app`, `Lifecycle.record_decision` | Owner signs in on their own representative's page; coordinator checks version, terms digest, and evaluation before recording; fresh representative checks before Agreed |
| Advanced feature | Personal context in Nextcloud | `representative/tools/nextcloud.py`, `representative/tools/personal_context.py`, `representative/tools/calendar.py`, `representative/tools/preferences.py`, `infra/local/seed.py` | `CalendarReader`, `CalendarWriter`, `Notes`, `NextcloudContext`, `events_between`, `preferences.save` | Each persona has its own Nextcloud account and app password; calendar over CalDAV, notes over the Notes API v1; preferences in a revisioned local store; seeded from `data/personas/` shifted to the coming week; `PersonaFiles` is the same read interface over persona files (tests, E1) |
| Advanced feature | Owner chat edits personal records | `representative/agent/owner_chat.py`, `representative/chat/approvals.py` | `OwnerChat.reply`, `OwnerChat.tools`, `chat_page` | Create and update events, create and update notes, add or change preferences; every write is read back before it is reported, and failed writes are shown; transcript kept in the copy's state directory |
| Guardrail | Restricted coordination worker | `representative/a2a_adapter/worker.py`, `representative/agent/loop.py`, `representative/tools/personal_context.py` | `CoordinationWorker.tools`, `build_tool_loop`, `NextcloudContext` | Read-only tools over a context object with no write methods; calls to owner-write tools are refused and logged (`test_worker.py`); the Nextcloud app password itself is not read-only |
| Guardrail | Owner write safety | `representative/tools/nextcloud.py`, `representative/tools/preferences.py`, `representative/agent/owner_chat.py` | `CalendarWriter.create`, `CalendarWriter.update`, `preferences.save`, `check_against_fields` | Event UID derived from the chat turn and content, so a repeated create does not duplicate; conditional writes on ETag and preference revision; an unknown write outcome is checked before any retry; times without an offset are read in the owner's timezone; repeating events are not edited |
| Guardrail | Disclosure gate | `representative/disclosure/gate.py` | `release` | Outgoing Evaluation built from an allow-list, limited by the group grant; private notes and calendar details never leave |
| Guardrail | Deterministic constraint checks | `representative/a2a_adapter/worker.py`, `coordinator/app/proposals.py` | `CoordinationWorker._reconcile`, `term_errors` | Failed hard requirements and blocking events force an objection regardless of the model; supplied options are validated against the declared fields |
| Guardrail | Authentication | `representative/a2a_adapter/server.py`, `coordinator/app/auth.py`, `representative/chat/approvals.py` | `require_coordinator`, `owner_from`, `verify_cloud_task`, `session_of`, `check_form` | Bearer credential per representative copy for A2A; owner identity from the owner's credential; owner page (chat and decisions) on localhost behind a per-copy password, a session signed with a per-copy secret, and a CSRF token (`test_owner_page.py`) |
| Evaluation | E1 tool-calling reliability | `experiments/e1_tool_calling.py` | `main` | Repeated runs of the real worker per provider; results in tech spec section 16 |
| Evaluation | E2 Nextcloud reliability | `experiments/e2_nextcloud.py` | `one_run`, `cross_user_checks` | Read, create, update, and verify events and notes per persona credential, plus cross-user refusals; results in tech spec section 16 |
| Evaluation | E3 owner chat isolation and M2 demo | `experiments/e3_owner_chat.py`, `evals/scenarios/weekend-trip-m2.json` | `access_checks`, `chat_as_juniper`, `scan_coordinator` | Simulated owner over real HTTP and real model calls; cross-owner access, evaluation reflecting the chat changes, coordinator store and log searched for chat text; results in tech spec section 16 |
| Deployment / persistence | Cloud Run, Firestore, Cloud Tasks; local emulator and Nextcloud | `infra/cloud/Dockerfile`, `infra/cloud/deploy.sh`, `coordinator/app/tasks.py`, `infra/local/compose.yaml`, `infra/local/seed.py` | `CloudTasksQueue`, `LocalTaskQueue`, `prepare_nextcloud`, `reset_nextcloud_account` | Cloud files written, not deployed; local run uses the emulator, the in-process queue, and `nextcloud:35.0.3-apache` with SQLite on a named volume; per-persona credentials, preferences, and chat transcripts in git-ignored `infra/local/state/<persona>/` |
