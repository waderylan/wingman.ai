# Personal Agent Coordination

People describe an activity, invite friends and review a concrete plan. Each person's representative checks their own permitted calendar, notes and rules; the coordinator receives scoped answers. Every required owner approves the exact terms before agreement. All bundled people and records are simulated.

One planning contract supports unfamiliar activities without a type picker or activity-specific coordinator. Public search is an ordinary tool in setup, private Chat and coordination. The [brief](docs/Agent_Coordination_Project_Brief.md) owns product scope, the [technical specification](docs/Agent_Coordination_Technical_Spec.md) owns behavior, and the [assignment](docs/assignment/Assignment_4_Description.md) governs submission requirements. [Evaluation](docs/EVALUATION.md) records measured outcomes and limitations.

The application runs locally with separate owner apps, Nextcloud accounts and a Firestore emulator. Dave's independent Google ADK participant uses the same A2A contract and shared Group view. Owner browser acceptance, Cloud Run deployment and submission deliverables remain pending.

## Setup

Requirements: Python 3.12 with `uv`, Node.js 22 and Docker. Copy `.env.example` to `.env` and set `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `TAVILY_API_KEY`, `NEXTCLOUD_ADMIN_USER` and `NEXTCLOUD_ADMIN_PASSWORD`. Nextcloud uses the administrator values on first installation. `.env` is ignored by Git.

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
cd web
npm ci
npm run build
cd ..

# Independent Google ADK participant:
uv venv --python 3.12 plugins/adk-agent/.venv
uv pip install --python plugins/adk-agent/.venv -r plugins/adk-agent/requirements.txt pytest==9.2.0
```

## Run

Run from the repository root. Docker retains Nextcloud data and emulator snapshots in named volumes; account seeding preserves existing records and groups.

```powershell
docker compose --env-file .env -f infra/local/compose.yaml up -d
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"
.venv\Scripts\python infra\local\seed.py
powershell -NoProfile -File infra/local/run.ps1 -Action Start

# Loaded source identity and process health:
powershell -NoProfile -File infra/local/run.ps1 -Action Status

# Load source or configuration changes:
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
```

| Simulated person | Owner app | Password |
| --- | --- | --- |
| Alice | http://alice.localhost:9201 | `alice` |
| Bob | http://bob.localhost:9202 | `bob` |
| Carol | http://carol.localhost:9203 | `carol` |
| Dave, Google ADK | http://dave.localhost:9204 | `dave` |

Each app authenticates only its owner under its own hostname. Representatives run in hidden processes. The [deployment topology](docs/Deployment_Topology.md) describes storage, boundaries and recovery responsibilities.

## Use the application

1. Start on **Home**: describe a plan directly, choose **Plan with friends** or **Find ideas**, or resume a draft. Continue in ordinary language; supplied facts remain in the same draft. Optional details become questions only when needed. A concise review appears in the conversation when the request is ready. Use **Set up group**, or ask to send the unchanged reviewed request, to start coordination. Changes need a fresh review; **Edit details** opens the optional Form. **Check my plans** reads the current recorded state in private Chat.
2. Supply named alternatives or ask to find options. Public sources expand to show retrieved passages, links and times. A cap is a ceiling; an unverified required total stays unknown. Individual purchases count even when people pay separately. A plan using existing resources can state no required spending without inventing a price.
3. In **Group**, inspect the concrete plan, recorded checks and outstanding decisions. Shared messages can ask questions or suggest changes. A suggestion waits for the organizer, who applies it from the banner or its card. Decline from **Suggest a change** and say whether the day or the time is the problem. Only the organizer applies a reviewed request change. Each required owner uses **Approve** on the exact terms; chat approval words do not record a decision.
4. Ask to stop public search to revoke further calls. Existing sources remain visible. New search criteria or discovery permission require organizer review before queries use them.
5. Use **Calendar**, **Notes**, **Chat** and **Rules** for private records. Writes show verified result rows. Must-have changes show their exact condition and applicability before **Confirm**. Private questions resolve a check and do not approve a plan.
6. Edit relevant context while a plan is pending to see reevaluation and stale approvals. After agreement, the affected owner decides whether to **Reopen**. Agreed plans appear as linked, busy calendar records; retries do not duplicate them.

The owner demo starts with accounts only. The owner creates groups and supplies decisions in the browser. Probing and injection checks run separately through evaluation tools. Scripted simulated-owner execution does not complete owner acceptance.

## Tests and evaluation

```powershell
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"
.venv\Scripts\python -m pytest coordinator\tests representative\tests evals\test_m5a_planning.py
plugins\adk-agent\.venv\Scripts\python -m pytest plugins\adk-agent\tests
cd web
npm test
npm run build
cd ..
```

Firestore-backed tests use isolated projects and skip without `FIRESTORE_EMULATOR_HOST`. Scripted model outputs check application rules; conversational reliability requires actual model calls and saved-state readbacks. `experiments/conversations.py` exercises exposed multi-turn regressions. `experiments/m5a_planning.py` records real strategy execution in isolated simulated accounts and store projects. `evals/harness.py` drives canonical scenario requests through the real API. `evals/baselines/single_planner.py --input snapshot.json` selects an evaluation-only action from a shared snapshot; it runs no alternate product mode. These tools create test groups and can edit simulated records; they are separate from the accounts-only owner demo. Exposed regression fixtures do not establish blind acceptance.

[Evaluation](docs/EVALUATION.md) owns commands/results, source identities, observed failures, injection evidence and measured cost. [Technology research](docs/research/conversations.md) documents the adopted open-source components and their limits. A structurally valid response or passing layout check does not establish useful conversation progress.

## Deploy the coordinator

`infra/cloud/deploy.sh` uses `GCP_PROJECT_ID`, `GCP_REGION` and the configured model/Tavily keys from `.env`, authenticated `gcloud` and a billing-enabled project. It configures Firestore, service accounts, Cloud Tasks, Artifact Registry, Secret Manager, Cloud Run and authenticated Scheduler recovery. The container serves JSON APIs and includes the canonical schema and shared MCP client. Each representative needs an authenticated public HTTPS A2A endpoint configured through a tunnel. No cloud deployment is claimed by local tests. `infra/cloud/teardown.sh` removes the configured service, recovery schedule and queue.

## Capability-to-Code Map

| Capability | Source and entry points | Enforced behavior and evidence scope |
| --- | --- | --- |
| Consumer Home and guided starts | `web/src/screens/Home.jsx`, `web/src/screens/Home.css`, `web/src/start.js`, `web/src/suggest.js`, `web/src/screens/NewGroup.jsx`, `representative/agent/intake.py`, `representative/agent/owner_chat.py`, `representative/chat/api.py` — `startFromHome`, `homeSuggestions`, `chatSuggestions`, `mergeIntakeDraft`, `Intake.start`, `check_plans_reply`, `WorkingIndicator` | Free typing and broad actions enter existing conversations. Home, setup and private chat offer starting points built in the browser from the owner's open evenings, frequent people and last agreed plan. Opening questions and their purpose persist owner-locally without a model call. Ideas require a useful reply or necessary clarification; suggestions remain unselected possibilities. Typed first messages submit once; separate drafts, unsent text and newer Form edits survive navigation/reload. Ready setup shows an in-chat review; model intent can submit only an unchanged ready review. Stable owner operation IDs deduplicate creation and reject changed-body replay. Checking plans uses current owner-accessible records without model, research, confirmation or owner-write tools. |
| Generic setup and one contract | `domains/plan.json`, `schemas/requests.py`, `schemas/proposals.py`, `representative/agent/intake.py`, `web/src/screens/NewGroup.jsx` — `Intake.reply`, `apply_context_edits`, `duration_from_quote`, `resolved_title`, `request_errors`, `term_errors` | Chat and Form share one reviewed draft. Direct typed interpretation, contextual follow-ups, flexible dates and useful-progress validation; no activity classifier or per-activity runtime. Sparse context and people changes preserve untouched facts. A stated duration is distinct from the available window and converts from quantity/unit evidence; new facts count while other questions remain pending. Automatic names follow Activity and custom names require an explicit rename. Sparse invitee updates preserve named people without expanding ordinary words into invitations. |
| Shared conversational follow-ups | `coordinator/app/conversation.py`, `coordinator/app/lifecycle.py`, `schemas/model_output.py`, `web/src/screens/GroupView.jsx` — `answer`, `compile_correction`, `without_placeholders`, `rejected_reply`, `status_reply`, `open_suggestion` | Typed fact extraction precedes status/explanation fallback. Canonical facts and surviving Details retain supplied changes without obsolete uncertainty. One combined interpretation incorporates typed changes before answering status; unchanged status needs no second model call. Status preserves the request, revisions and search permission; an existing pending draft is not emitted again. Only organizer review applies terms; chat never records approval. Setup and coordinator model output reads the text "None" or "null" in nullable or optional fields as empty. A rejected change shows a price problem or the model's own question; other validator text stays internal. An open suggestion names its time and waits visibly for the organizer; a new day keeps the requested hours, and clock times use the speaker's zone. |
| Public search through official MCP | `web_search.py`, `schemas/research.py`, `representative/agent/owner_chat.py`, `coordinator/app/outbox.py`, `web/src/ui.jsx` — `Tavily`, `discover_options`, `research_criteria`, `ResearchSources` | Bounded search/extraction, exact passages and durable attempts. Each research answer carries its own expandable globe with links, passages and retrieval times. Global resources need no area; local discovery asks for missing geography before network calls. Supported partial results remain reusable. Discovery identity excludes generated names while preserving supplied names; lookup retains checked names and narrows permission. Organizer stop revokes immediately through chat or Edit request. |
| Source-supported monetary terms | `schemas/requests.py`, `schemas/proposals.py`, `schemas/research.py`, `coordinator/app/proposals.py` — `supplied_total_quote`, `choice_price`, `unresolved_fields`, `bound_errors`, `grounded_options` | Complete owner clauses or explicit dollars per person establish price evidence. Bare amounts need a saved price question. Caps, quantities, foreign-currency amounts, snippets and isolated item prices cannot supply a complete USD total. Owner totals take precedence; required unknowns block approval. Mandatory independent spending assessments cover every participant commitment regardless of payer; code rejects scope/total mismatches and missing current assessment proof before new approval. |
| A2A collaboration | `coordinator/app/a2a_client.py`, `representative/a2a_adapter/server.py`, `schemas/messages/` — `A2AParticipantClient`, `CoordinationExecutor` | Authenticated A2A JSON-RPC between independent processes; application schemas and membership checked. Joining and owner decisions are authenticated app operations, not agent approval messages. |
| Saved multi-step planning | `schemas/planning-strategy.schema.json`, `schemas/planning.py`, `coordinator/app/planning.py`, `coordinator/app/outbox.py` — `strategy_schema`, `binding_errors`, `verify_strategy` | Generated ask/propose/verify restrictions control execution. Real feedback drives bounded continuation or executable revision. Useful unchanged policies continue; only changed executable behavior counts as self-correction. |
| Public requirement consistency | `coordinator/app/consistency.py`, `coordinator/app/lifecycle.py`, `coordinator/app/outbox.py` — `check_public_plan`, `allows_proposal` | Code validates time, duration, fixed values, choices and caps before semantic checking. Canonical facts, actual members and timezone govern resolved details. Nonmonetary source labels can express faithful summaries of retrieved evidence; monetary provenance remains strict. Represented typed uncertainty permits participant checks while approval stays blocked; conflicts and unrepresented uncertainty block binding. Saved checks bind exact inputs; semantic judgment is not proof. |
| Durable planning and recovery | `coordinator/app/lifecycle.py`, `coordinator/app/model_client.py`, `coordinator/app/outbox.py` — `admit_model_attempt`, `_completed_attempt`, `Dispatcher.sweep` | Firestore transitions/outbox, stable operations, claim fencing and cumulative budgets. Replay matches purpose/schema/input, including effective model settings and endpoints. Unknown billed work remains accounted. |
| Model provider recovery | `representative/__main__.py`, `representative/config/`, `representative/models/catalog.py`, `representative/models/client.py`, `coordinator/app/model_client.py` — `ModelClient.complete`, `CoordinatorModel.complete_json` | Setup has its own configured model routes, 15-second physical waits and role-bound cache/usage identity; private judgments retain their configured reasoning model. Setup and shared replies bound active model work to 45 seconds, preserve durable state and expose recoverable errors. Transport errors/timeouts advance directly to fallback and skip the unavailable provider for 60 seconds in that client. Other transient errors retain bounded retries. NVIDIA strategy synthesis uses native JSON Schema with reasoning disabled; full canonical validation follows the provider grammar. Binding and semantic judgments retain reasoning. Existing task authority, physical-attempt accounting and work limits govern recovery. |
| Human approval and freshness | `coordinator/app/lifecycle.py`, `coordinator/app/main.py`, `web/src/screens/GroupView.jsx` — `record_decision`, `record_evaluation`, `reopen`, `declined_times`, `no_time_left` | Authenticated owner decisions bind exact proposal/version/digest/evaluation. A decline's day or time reason is ruled out of later proposals in code, and planning Blocks when nothing remains. Changed inputs invalidate stale approval; every final check must be acceptable. Reopen after agreement requires affected-owner confirmation. |
| Owner-local persistent memory | `representative/agent/conversation_state.py`, `representative/agent/owner_writes.py`, `representative/agent/confirmation.py` — `ConversationState`, `OwnerWrites` | Local SQLite/LangGraph state retains turns, selected records, pending confirmations and operation outcomes. Interrupted writes reconcile authoritative sources before retry. |
| One terminal tool result | `representative/agent/loop.py`, `representative/models/structured.py`, `representative/models/client.py`, `coordinator/app/model_client.py` — `build_tool_loop`, `structured_result` | Loop and Pydantic extraction reject ambiguous terminal results before mutating validation. Identical valid loop duplicates execute the callback once. Configured requests disable parallel terminal calls; code still enforces the boundary. Nonterminal write batches retain each requested operation. |
| Current private-chat status | `representative/agent/group_conversation.py`, `representative/agent/owner_chat.py`, `representative/chat/api.py` — `route_owner_message`, `check_plans_reply` | A bounded router selects all current plans or explicit references. Approval-only replies filter the fresh coordinator pending index before group reads. The Home summary path reads recorded checks and source-change notices without private evidence, a second model call or owner-write tools. Saved read-only modes support same-operation recovery; outages return a recoverable error. |
| One private write path | `representative/agent/owner_chat.py`, `representative/agent/owner_writes.py`, `representative/chat/api.py`, `representative/tools/nextcloud.py` | Chat and direct edits share verification, ETag/revision checks and source writes. Read/group-status paths have no write tools. Hard changes need exact-condition confirmation. |
| Scoped private rules and owner API | `schemas/persona-preferences.schema.json`, `schemas/preferences.py`, `representative/tools/preferences.py`, `representative/agent/owner_writes.py`, `representative/chat/api.py` | Chat and direct rule APIs share canonical fields, applicability scope, revision checks and exact hard-change confirmation. Complete scoped judgments and applicable numeric comparisons govern participant acceptance; uncertain hard checks remain unresolved. Conditional bounds cannot become unconditional disclosed limits. |
| Calendar and note context | `representative/tools/personal_context.py`, `representative/tools/nextcloud.py`, `representative/agent/context_changes.py`, `schemas/notes.py` — `note_passages`, `compile_note_check`, `note_check_key` | Read-only sources and mandatory per-note judgments selecting passage IDs; code attaches original text. Cache keys bind exact inputs/answers and effective model settings/endpoint. Empty rule sets need no primary model judgment. Operational model failures fail the A2A task for bounded retry; genuine missing facts remain distinct. Incomplete/uncertain checks cannot establish acceptance; original content and comparisons stay private. |
| Linked calendar commitments | `representative/agent/commitments.py`, `representative/agent/private_evidence.py`, `plugins/adk-agent/personal_context.py` — `AgreedCommitments`, `PrivateEvidence` | One verified linked busy event per owner/agreement; own-group events excluded during checks. Citations and changed-input details stay local. |
| Permissions, withdrawal and disclosure | `representative/disclosure/gate.py`, `representative/agent/membership.py`, `coordinator/app/lifecycle.py` — `release`, `release_context`, `withdraw` | Allow-listed outgoing responses, current grants rechecked before release, group-specific scopes and revocation. Leaving denies future work while retaining recorded agreements/history. |
| Probing limits | `representative/disclosure/probing.py`, `coordinator/app/planner.py`, `coordinator/app/lifecycle.py` — `RequestLedger`, `numeric_variant_errors` | Durable per-group refusal/rate/numeric-variant limits. Rewording a description or revising a request cannot reset authority or probing history. |
| Authentication and isolation | `representative/chat/api.py`, `representative/a2a_adapter/server.py`, `coordinator/app/auth.py`, `plugins/adk-agent/owner_app.py` | Per-owner hostname/session/CSRF and credentials, member-scoped coordinator access, pinned A2A endpoints; no personal-source credentials in model tools or coordinator data. |
| Independent participant | `plugins/adk-agent/`, `schemas/messages/`, `schemas/proposals.py`, `schemas/notes.py` — `ContractExecutor`, `reconcile`, `join_invitations` | Google ADK participant imports the shared contract/helpers without coordinator/default-representative implementation imports. The supported model callback rejects conflicting terminal results before tool execution. Its owner app supports shared group review and approval, without a personal Notes editor or private-question answer UI. |
| Owner screens and shared conversation | `web/src/screens/`, `web/src/styles.css`, `web/src/conversation.js`, `web/src/participant.jsx` | Home, Chat/Form setup, Group, Calendar, Notes, Chat and Rules in one token set (Onest, pastel group colors, light and dark with a saved switch). Groups show as a tinted page with an invite-style plan; status is plain words. In-chat setup review, actual decisions/status, reviewed request diffs, inspectable public sources and private verified result rows. Shared Working feedback includes elapsed time and reduced-motion support; pending private/group sends reconcile saved operation receipts, retain drafts and offer same-ID retry after bounded waits. |
| Quantitative and security evaluation | `evals/harness.py`, `experiments/conversations.py`, `experiments/m5a_planning.py`, `evals/attacks/`, `evals/results/` | Real API/model/A2A/store/restart checks plus independent frozen cases and actual injection traces. Latest sanitized output retains measured source identities and failures. Controlled simulated people are not human acceptance. |
| Standalone single-planner baseline | `evals/baselines/single_planner.py`, `experiments/e8_planner.py` — `messages`, `one_step` | Evaluation-only shared snapshots, bounded correction and shared validators. No group mutation or alternate product runtime. End-to-end comparative utility requires a source-matched driver and measured results. |
| Deployment and persistence | `infra/local/compose.yaml`, `infra/local/firestore.py`, `infra/local/run.ps1`, `infra/local/seed.py`, `infra/cloud/` | Account-preserving seed, source-aware hidden processes, periodic/graceful emulator snapshots; configured Cloud Run/Firestore/Tasks/Scheduler and Secret Manager. Cloud execution and weekly cost remain unverified until deployed. |
