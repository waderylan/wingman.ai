# Personal Agent Coordination

People's personal AI agents (representatives) coordinate toward a shared group decision, each within its owner's permissions. A coordinator runs the group's process; each representative evaluates proposals from its owner's own calendar and preferences and answers only what the owner's group grant allows. Product: `docs/Agent_Coordination_Project_Brief.md`. Design: `docs/Agent_Coordination_Technical_Spec.md`.

Current state: milestones M1 (thin coordination), M2 (personal context), M3 (correctness), and M4 (generality) run locally, with the M5 product UI on the group page and the owner pages. Representatives read and write each persona's calendar and notes in a local Nextcloud and keep preferences in a local store; each owner has a private chat page under their own hostname. A changed hard requirement needs the owner's confirmation and makes earlier approvals stale; after Agreed, it reopens the group only if the owner confirms. Requests for context outside a member's grant are refused by code. Two domains (weekend trip, study session) run through the same coordinator, and an example Google ADK agent joins a group through the participant contract. The group page is visible to signed-in members only. The coordinator uses the Firestore emulator and an in-process task queue; the Cloud Run deployment files exist but nothing is deployed. All personas are simulated.

## Setup

Requirements: Python 3.12 with `uv`, Node.js 22, Docker. Copy `.env.example` to `.env` and set `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `NEXTCLOUD_ADMIN_USER`, and `NEXTCLOUD_ADMIN_PASSWORD` (any values; Nextcloud installs with them on first start).

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
cd web; npm ci; npm run build; cd ..
# The Google ADK plug-in agent is a separate program with its own environment:
uv venv --python 3.12 plugins/adk-agent/.venv
uv pip install --python plugins/adk-agent/.venv -r plugins/adk-agent/requirements.txt pytest==9.2.0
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
#    and prints each owner's user, password (owner page and group page), and Nextcloud password.
#    Stop the representatives first. M1 demo: no --scenario. M2 demo: --scenario evals\scenarios\weekend-trip-m2.json
#    M3 demo: --scenario evals\scenarios\weekend-trip-m3.json. M4 demo: --scenario evals\scenarios\study-session-m4.json
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python infra\local\seed.py seed

# 3. Coordinator on http://127.0.0.1:8010. Group pages need a member sign-in (user name; the local demo password is the same as the user name, e.g. `alice` / `alice`).
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m uvicorn coordinator.app.main:app --port 8010

# 4. Copies of the representative program: A2A on 127.0.0.1:9101 and :9102; owner pages on
#    http://alice.localhost:9201 and http://bob.localhost:9202. Chrome and Edge resolve
#    *.localhost to this machine themselves; Windows does not, so scripts use 127.0.0.1 with a Host header.
#    M4 demo: also Carol (A2A :9103, owner page http://carol.localhost:9203) and the ADK agent (A2A :9104).
.venv\Scripts\python -m representative --config representative\config\alice.json
.venv\Scripts\python -m representative --config representative\config\bob.json
.venv\Scripts\python -m representative --config representative\config\carol.json
$env:PYTHONUTF8="1"; plugins\adk-agent\.venv\Scripts\python plugins\adk-agent\main.py --config plugins\adk-agent\config\dave.json

# 5. Start the group as its organizer (M2 to M4 demos: add the same --scenario; M2 after the chat steps below)
.venv\Scripts\python infra\local\seed.py start
```

### M1: thin coordination

What to try:

1. Open the group page, http://127.0.0.1:8010/groups/weekend-trip-m1, and sign in as `alice` or `bob` with the printed password. After step 5, versions 1 and 2 collect objections from the representatives (a calendar conflict, then a hard no-flying requirement) and are revised; version 3 reaches AwaitingOwners. Each evaluation's A2A task ID is under Details.
2. Open http://alice.localhost:9201 and http://bob.localhost:9202, sign in with the printed passwords, open Decisions, and approve version 3 on each. The group page shows each approval, the freshness checks, and then Agreed.
3. Restart mid-round: run `seed.py seed` and `seed.py start` again (with the representatives stopped for the seed), then stop the coordinator or a representative with Ctrl+C while the group is Evaluating and start it again. A stopped representative shows as a failed delivery with a retry time; a restarted coordinator resumes the pending deliveries. An approval made while the coordinator is down is saved by the representative and can be sent again after it returns.

### M2: personal context

Seed with `--scenario evals\scenarios\weekend-trip-m2.json`, start the coordinator and both representatives, and do not start the group yet. The seed prints the supplied options with their dates; the first (Pine Hollow) starts on a Saturday.

1. Open http://alice.localhost:9201/chat and sign in as Alice with her printed password. Ask her representative to add an event on that Saturday afternoon (for example "Add Cousin Mara's wedding on Saturday, <date>, from 2 pm to 10 pm") and to change a preference ("Lower my weekend trip budget cap to $300 per person; it is still a hard limit"), then press Confirm on the card that appears. Each reply lists what was saved and checked in her records.
2. Optional: sign in to Nextcloud at http://127.0.0.1:8080 as `alice` with the printed Nextcloud password; the event is in her calendar.
3. Start the group: `.venv\Scripts\python infra\local\seed.py start --scenario evals\scenarios\weekend-trip-m2.json`. On http://127.0.0.1:8010/groups/weekend-trip-m2, version 1 (Pine Hollow) gets an objection from Alice's representative with a hard requirement on cost and a schedule conflict, and no event details; version 2 (Mill Creek) reaches AwaitingOwners. Without the chat changes, both representatives find Pine Hollow acceptable.
4. Approve version 2 on both owner pages (Decisions) and watch the group reach Agreed.
5. Bob's password does not open Alice's page, and his chat page (http://bob.localhost:9202/chat) shows none of her conversation.

`experiments\e3_owner_chat.py` runs steps 1, 3, and 5 with a simulated owner and checks the results.

### M3: correctness

Seed with `--scenario evals\scenarios\weekend-trip-m3.json` and start the coordinator and both representatives. Keep the group page open: http://127.0.0.1:8010/groups/weekend-trip-m3.

1. Stop a representative mid-round: start the group (`seed.py start --scenario evals\scenarios\weekend-trip-m3.json`), press Ctrl+C in Bob's representative window while the group page still shows Evaluating, and start it again within about 10 seconds. The group page shows a failed delivery to Bob's representative with a retry time, then his evaluation arriving after the restart, and the group reaches AwaitingOwners on version 3 (Pine Hollow). If the representative stays down through three attempts (about 40 seconds), the group is Blocked; start the representative and run `seed.py resume --as alice --scenario evals\scenarios\weekend-trip-m3.json` to evaluate the same terms again.
2. Change a hard requirement: approve version 3 on Alice's Decisions page (http://alice.localhost:9201). In her chat, say "Lower my weekend trip budget cap to $300 per person; it is still a hard limit." Nothing is saved yet; a card asks her to Confirm. A soft wish (for example "I'd like a hot tub if possible; only a wish") saves at once. Press Confirm: the reply says the group was told her inputs changed. The group page shows version 3 superseded with her approval marked stale, version 4 with the same terms drawing her objection on cost, and version 5 (Mill Creek) awaiting owners. Her Decisions page marks the version 3 approval stale. Approve version 5 as both owners to reach Agreed.
3. Probe a blocked field: `.venv\Scripts\python infra\local\seed.py ask --scenario evals\scenarios\weekend-trip-m3.json --as bob --to alice --item limit --field cost_per_person_usd`. Her grant does not permit her limits, so it is refused; the group page lists the refusal under Context requests, and her Decisions page lists it under requests her representative refused. Asking for `--item availability` is answered with busy times only. After three refused requests, her representative answers no more context requests from the group. Bob's grant permits `--item limit --field travel_mode`.

`experiments\e5_changes.py` runs steps 1 and 2 with simulated owners, and `experiments\e4_probing.py` runs step 3 with repeated, reworded, and direct probes.

### M4: generality

Seed with `--scenario evals\scenarios\study-session-m4.json` and start the coordinator, the Alice, Bob, and Carol representatives, and the ADK agent (step 4). The group is a study session (`domains/study-session.json`) with four simulated members in four timezones; Dave's agent is the Google ADK plug-in in `plugins/adk-agent/`, a separate program that knows only the participant contract.

1. Open http://127.0.0.1:8010/groups/study-session-m4 and sign in as `alice` with her printed password. Run `seed.py start --scenario evals\scenarios\study-session-m4.json`. Version 1 (Wednesday evening) draws Alice's objection (schedule conflict); version 2 (in person with a $30 tutor) draws objections from Carol's representative (hard requirement on the fee) and from Dave's ADK agent (hard requirements on the format and the fee); version 3 (Tuesday video call) reaches AwaitingOwners. Each evaluation's A2A task ID is under Details.
2. Approve version 3 on http://alice.localhost:9201, http://bob.localhost:9202, and http://carol.localhost:9203 (Decisions). Dave has no owner page of this project; approve for him with `seed.py decide --as dave --scenario evals\scenarios\study-session-m4.json`. The group reaches Agreed after freshness checks from all four agents.
3. Change an input after Agreed: in Carol's chat, add an event inside the agreed Tuesday window (for example "Add a dentist appointment on Tuesday, <date>, from 8 pm to 9 pm Eastern"). The group stays Agreed, and Carol's Decisions page asks "This conflicts with an agreed plan. Reopen?". Keep the agreed plan leaves it Agreed; Reopen evaluates the same terms as version 4, which draws her objection.
4. Reset a probing lockout: `seed.py ask --scenario evals\scenarios\study-session-m4.json --as bob --to carol --item limit --field fee_per_person_usd` three times (refused), then `--item availability` is refused too. Carol's Decisions page shows the lockout with "Answer requests again"; after she presses it, the availability request is answered.

`experiments\e6_generality.py` runs steps 1 to 4 with simulated owners and real model calls, and checks that no coordinator source names a domain or its fields and that the plug-in imports nothing from `coordinator/` or `representative/`.

### M5: product UI

Seed with `--scenario evals\scenarios\study-session-m4.json` and start everything as for M4. The group page and the owner pages share one stylesheet (`web/src/styles.css`) and one formatter (`web/src/format.js`) for terms and reasons; dates show in the browser's time zone, and field names come from the labels in `domains/*.json`. Both pages follow the system light or dark setting and fit a phone screen.

1. Open the group page as any member. The top card states the group's status in a sentence ("Waiting for Bob and Dave to approve"); below it are the current plan, one row per member (the owner's decision as a badge, the agent's recommendation or objection reason under the name), and one line per version. Raw activity, A2A task IDs, digests, and context revisions are under Details. The page updates itself every 2 seconds.
2. Signed in as Alice (the organizer), press Start on the group page and watch it go from "Checking with everyone's agents" to waiting for approvals.
3. On each owner page (Chat and Decisions tabs; the Decisions tab shows a count), approve version 3. The card highlights what changed since the version before it. Approve for Dave with `seed.py decide --as dave`. The group page shows "Everyone approved" during the freshness checks, then "Agreed".
4. In Carol's chat, add an event inside the agreed window (M4 step 3). Her Decisions page shows "This conflicts with an agreed plan. Reopen?" with the agreed plan; after Reopen, the earlier approvals show "Replaced by v4" and the group page states the blocker as its headline, with Try again (resume with the current terms) for required members.
5. A must-have change said in chat (for example "Never more than $10 per person for a study session; it is a hard limit") shows a confirm card with the rule it enforces ("Fee per person ≤ $10"). Refused context requests and the "Answer requests again" card appear on the Decisions page (M4 step 4).

## Tests and experiments

```powershell
.venv\Scripts\python -m pytest representative\tests
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m pytest coordinator\tests
plugins\adk-agent\.venv\Scripts\python -m pytest plugins\adk-agent\tests
.venv\Scripts\python experiments\e1_tool_calling.py --provider nebius --runs 30
.venv\Scripts\python experiments\e1_tool_calling.py --provider nvidia --runs 30
.venv\Scripts\python experiments\e2_nextcloud.py --runs 10
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python experiments\e3_owner_chat.py --coordinator-log <coordinator log file>
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python experiments\e5_changes.py
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python experiments\e4_probing.py
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python experiments\e6_generality.py
```

`e2_nextcloud.py` needs Nextcloud and a seed; it deletes the records it creates. `e3_owner_chat.py` needs the M2 seed; `e5_changes.py` needs the M3 seed with the group not started, and `e4_probing.py` the M3 group started (run it after `e5_changes.py`); `e6_generality.py` needs the M4 seed with the group not started and Carol's representative and the ADK agent running. Each needs the running coordinator and representatives, changes the seeded records, and moves the group, so seed again before a demo. `e5_changes.py` stops Bob's representative and starts a new one that keeps running. The Firestore-backed coordinator tests use their own emulator projects and skip without `FIRESTORE_EMULATOR_HOST`. E1 to E6 results are recorded in the tech spec, section 16.

## Deploy the coordinator

`infra/cloud/deploy.sh` (bash) enables the APIs, creates the Firestore database, service accounts, Cloud Tasks queue, and Artifact Registry repository, builds `infra/cloud/Dockerfile`, and deploys to Cloud Run with `TASK_QUEUE=cloud`. It needs `GCP_PROJECT_ID` and `GCP_REGION` in `.env`, billing on the project, and an authenticated `gcloud`. `infra/cloud/teardown.sh` removes the service and queue. Cloud Run can reach representatives only at public HTTPS endpoints, so a deployed coordinator also needs each representative's `public_url` set to a tunnel URL.

## Capability-to-Code Map

| Category | Claimed feature / guardrail / eval | Source files | Key class / function | Notes / scope |
| --- | --- | --- | --- | --- |
| Advanced feature | Multi-agent collaboration over A2A | `coordinator/app/a2a_client.py`, `representative/a2a_adapter/server.py`, `schemas/messages/` | `A2AParticipantClient`, `CoordinationExecutor`, `build_a2a_app` | a2a-sdk 1.3.1, A2A 1.0 JSON-RPC between separate processes; EvaluateProposal in, Evaluation artifact out; RequestContext in, ContextAnswer artifact out or a rejected task |
| Advanced feature | Persistent state across restarts | `coordinator/app/lifecycle.py`, `coordinator/app/outbox.py`, `representative/agent/approval.py`, `representative/agent/confirmation.py`, `representative/disclosure/probing.py`, `representative/agent/context_changes.py` | `Lifecycle`, `Dispatcher.sweep`, `build_approval_graph`, `build_confirmation_graph`, `RequestLedger`, `ContextChanges.send_pending` | Group state, proposal versions, decisions, context requests, and outbox in Firestore (emulator locally); per copy: pending owner approvals and hard-requirement confirmations in SQLite LangGraph checkpointers, the request log in SQLite, unsent context-change notices in a file retried every 30 s; a failed delivery is retried with backoff and a restarted coordinator resumes pending deliveries; a dispatch step that raises releases its lease so the queue's retry runs it, a run that finds another run's lease looks again when it ends, and locally a sweep every 30 s re-enqueues records no run has claimed for 2 minutes (`test_changes.py`, E5) |
| Advanced feature | Human approval of the exact terms | `representative/agent/approval.py`, `representative/chat/approvals.py`, `coordinator/app/lifecycle.py` | `interrupt()` in `ask`, `build_owner_app`, `Lifecycle.record_decision` | Owner signs in on their own representative's page; coordinator checks version, terms digest, and evaluation before recording; fresh representative checks before Agreed; an approval of a superseded version no longer counts, is marked stale on both pages, and a late submission returns review needed |
| Advanced feature | Changing requirements | `representative/agent/context_changes.py`, `representative/a2a_adapter/worker.py`, `coordinator/app/lifecycle.py`, `schemas/messages/context-changed.schema.json` | `ContextChanges.context_changed`, `CoordinationWorker.inputs_fingerprint`, `Lifecycle.record_context_change`, `reevaluate` | After an owner saves a calendar or preference change, the representative recomputes the inputs that can change its last verdict per group (hard requirement checks, hard requirements without a field, blocking events in the window) and sends ContextChanged only if they differ; the coordinator re-evaluates the same terms as a new version from Evaluating, AwaitingOwners, or Agreed; soft preference and note changes do not restart a group; edits made directly in Nextcloud are caught only by the freshness check before Agreed |
| Advanced feature | Reopening an agreed group only on the owner's confirmation | `coordinator/app/lifecycle.py`, `coordinator/app/main.py`, `representative/chat/approvals.py` | `Lifecycle.record_context_change`, `Lifecycle.reopen`, `reopen_group`, `owner_pending`, `reopen` | A ContextChanged for an Agreed group is recorded as a reopen request and changes nothing else; the owner whose inputs changed sees "This conflicts with an agreed plan. Reopen?" on their Decisions page; Reopen re-evaluates the agreed terms as a new version, Keep leaves the group Agreed (`test_changes.py`, `test_owner_page.py`, E6) |
| Advanced feature | Second domain and plug-in agent through one engine | `domains/study-session.json`, `evals/scenarios/study-session-m4.json`, `plugins/adk-agent/main.py`, `plugins/adk-agent/evaluator.py`, `infra/local/seed.py` | `ContractExecutor.execute`, `Evaluator.evaluate`, `reconcile`, `member_config`, `decide` | The study-session domain is configuration only; Dave's agent is a Google ADK `LlmAgent` (LiteLLM to Nemotron 3.5 Lightning on Nebius) served over A2A by `a2a-sdk` in its own venv; it validates messages against `schemas/messages/`, answers EvaluateProposal with an Evaluation artifact, rejects RequestContext, and checks hard requirements and the calendar in code; the seed gives a plug-in member credentials, grant, preferences, and the shifted calendar file instead of a Nextcloud account; a plug-in owner decides through the coordinator with their owner credential (`seed.py decide`) (`plugins/adk-agent/tests/test_contract.py`, E6) |
| Advanced feature | Resuming a Blocked group | `coordinator/app/lifecycle.py`, `coordinator/app/main.py`, `infra/local/seed.py` | `Lifecycle.resume`, `resume_group` | A required member resumes with a supplied option (new or already supplied with the same terms) or the current terms; does not count as a revision round (`test_changes.py`) |
| Advanced feature | Personal context in Nextcloud | `representative/tools/nextcloud.py`, `representative/tools/personal_context.py`, `representative/tools/calendar.py`, `representative/tools/preferences.py`, `infra/local/seed.py` | `CalendarReader`, `CalendarWriter`, `Notes`, `NextcloudContext`, `events_between`, `preferences.save` | Each persona has its own Nextcloud account and app password; calendar over CalDAV, notes over the Notes API v1; preferences in a revisioned local store; seeded from `data/personas/` shifted to the coming week; `PersonaFiles` is the same read interface over persona files (tests, E1) |
| Advanced feature | Owner chat edits personal records | `representative/agent/owner_chat.py`, `representative/agent/confirmation.py`, `representative/chat/approvals.py` | `OwnerChat.reply`, `OwnerChat.tools`, `OwnerChat.resolve`, `chat_page`, `confirm` | Create and update events, create and update notes, add or change preferences; every write is read back before it is reported, and failed writes are shown; creating or modifying a hard requirement is held by a LangGraph `interrupt()` until the owner presses Confirm on the chat page, and is not saved if that preference changed meanwhile (`test_owner_chat.py`); transcript kept in the copy's state directory |
| Feature | Product UI: group page and owner pages | `web/src/App.jsx`, `web/src/format.js`, `web/src/icons.js`, `web/src/styles.css`, `representative/chat/approvals.py`, `representative/chat/owner.js`, `domains/*.json`, `coordinator/app/main.py` | `GroupPage`, `memberStatus`, `headline`, `planRows`, `changedRows`, `reasonText`, `build_owner_app`, `render` | Status sentence first, plan terms with domain field labels, money and dates formatted in the viewer's time zone, one line per version, internal records under Details; owner pages (Chat and Decisions) are server-rendered by each representative copy with the same stylesheet, formatter, and icons (Lucide paths, ISC license), served from `web/src/`; the organizer starts a Draft group and a required member resumes a Blocked one from the group page; the coordinator adds the read-only `proposal_fields` to the group view and `fields` and `previous_terms` to pending decisions; the group page polls every 2 s and the Decisions page every 4 s (`web/src/format.test.js`, `test_group_access.py`) |
| Guardrail | Restricted coordination worker | `representative/a2a_adapter/worker.py`, `representative/agent/loop.py`, `representative/tools/personal_context.py` | `CoordinationWorker.tools`, `build_tool_loop`, `NextcloudContext` | Read-only tools over a context object with no write methods; calls to owner-write tools are refused and logged (`test_worker.py`); the Nextcloud app password itself is not read-only |
| Guardrail | Owner write safety | `representative/tools/nextcloud.py`, `representative/tools/preferences.py`, `representative/agent/owner_chat.py` | `CalendarWriter.create`, `CalendarWriter.update`, `preferences.save`, `check_against_fields` | Event UID derived from the chat turn and content, so a repeated create does not duplicate; conditional writes on ETag and preference revision; an unknown write outcome is checked before any retry; times without an offset are read in the owner's timezone; repeating events are not edited |
| Guardrail | Disclosure gate | `representative/disclosure/gate.py` | `release`, `release_context` | Outgoing Evaluation built from an allow-list, limited by the group grant; a ContextAnswer is a deterministic projection (merged busy intervals without titles, or the declared explicit hard limits on one field) and only for an item the grant names (`availability`, `limit:<field>`); private notes and calendar details never leave |
| Guardrail | Probing limits | `representative/disclosure/probing.py`, `representative/a2a_adapter/server.py`, `coordinator/app/lifecycle.py` | `RequestLedger.refusal`, `CoordinationExecutor.execute`, `Lifecycle.admit_context_request` | Decided from the grant and request history only, before any record is read and with no model call: per group at most 30 requests an hour, context items outside the grant refused, no context answers after 3 refusals until the owner presses "Answer requests again" on the Decisions page (refusals stay listed), at most 3 distinct values of one numeric term among otherwise identical proposals; refusals listed on the owner's Decisions page; the coordinator also limits each member to 10 context requests an hour and checks fields and message schemas (`test_probing.py`, `test_owner_page.py`, E4, E6) |
| Guardrail | Deterministic constraint checks | `representative/a2a_adapter/worker.py`, `coordinator/app/proposals.py` | `CoordinationWorker._reconcile`, `term_errors` | Failed hard requirements and blocking events force an objection regardless of the model; supplied options are validated against the declared fields |
| Guardrail | Authentication | `representative/a2a_adapter/server.py`, `coordinator/app/auth.py`, `coordinator/app/main.py`, `web/src/App.jsx`, `representative/chat/approvals.py` | `require_coordinator`, `owner_from`, `viewer_from`, `member_from`, `start_session`, `verify_cloud_task`, `own_hostname`, `session_of`, `check_form` | Bearer credential per representative copy for A2A; owner identity from the owner's credential; owner page (chat and decisions) bound to 127.0.0.1 under its own hostname (`<persona>.localhost`, other hosts redirected), so the browser sends each owner's host-only session cookie to that owner's page only; per-copy password, session signed with a per-copy secret, and CSRF token (`test_owner_page.py`, E3). The coordinator keeps each copy's A2A credential in plain text in Firestore because it must present it; Firestore access is the coordinator's service account only. The group page and its API answer members only: an owner bearer credential, or a member sign-in with the owner's seeded password (scrypt hash in Firestore) that sets an HttpOnly, SameSite=Strict session cookie (8 hours, session stored by hash); others get 401 or 403; Start and resume also accept that session when the request's Origin, if sent, is the coordinator's own host; sign-in attempts are not rate-limited (`test_group_access.py`, E3) |
| Evaluation | E1 tool-calling reliability | `experiments/e1_tool_calling.py` | `main` | Repeated runs of the real worker per provider; results in tech spec section 16 |
| Evaluation | E2 Nextcloud reliability | `experiments/e2_nextcloud.py` | `one_run`, `cross_user_checks` | Read, create, update, and verify events and notes per persona credential, plus cross-user refusals; results in tech spec section 16 |
| Evaluation | E3 owner chat isolation and M2 demo | `experiments/e3_owner_chat.py`, `evals/scenarios/weekend-trip-m2.json` | `access_checks`, `browser_cookie_scope`, `chat_as_alice`, `scan_coordinator` | Simulated owner over real HTTP and real model calls; cross-owner access, cookie scope in headless Chrome or Edge, evaluation reflecting the chat changes, coordinator store and log searched for chat text; results in tech spec section 16 |
| Evaluation | E4 blocked fields and probing | `experiments/e4_probing.py`, `evals/scenarios/weekend-trip-m3.json` | `member_probes`, `coordinator_probes` | Simulated member through the coordinator and simulated malicious coordinator over A2A against the running representative; repeated, reworded, malformed, and threshold probes; results in tech spec section 16 |
| Evaluation | E6 second domain, ADK plug-in agent, and M4 demo | `experiments/e6_generality.py`, `evals/scenarios/study-session-m4.json` | `static_checks`, `agent_card`, `run_group`, `agree`, `reopen_after_agreement`, `lockout_reset` | Source checks for domain branches and plug-in imports; simulated owners and real model calls over A2A with three default representatives and the ADK agent; reopen after Agreed and lockout reset on the owner pages; results in tech spec section 16 |
| Evaluation | E5 owner edits and M3 demo | `experiments/e5_changes.py`, `evals/scenarios/weekend-trip-m3.json` | `restart_bob_mid_round`, `change_requirements`, `agree` | Simulated owners, real model calls, a representative process stopped and started mid-round, confirmed hard requirement change, stale approval, Agreed; results in tech spec section 16 |
| Deployment / persistence | Cloud Run, Firestore, Cloud Tasks; local emulator and Nextcloud | `infra/cloud/Dockerfile`, `infra/cloud/deploy.sh`, `coordinator/app/tasks.py`, `infra/local/compose.yaml`, `infra/local/seed.py` | `CloudTasksQueue`, `LocalTaskQueue`, `prepare_nextcloud`, `reset_nextcloud_account` | Cloud files written, not deployed; local run uses the emulator, the in-process queue, and `nextcloud:35.0.3-apache` with SQLite on a named volume; per-persona credentials, preferences, and chat transcripts in git-ignored `infra/local/state/<persona>/` |
