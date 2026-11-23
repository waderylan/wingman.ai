# Personal Agent Coordination — Technical Specification

Version: 0.1 | Date: 2026-11-19 | Status: implementation planning baseline

## 1. Authority and decision status

- This document governs technical planning; the project brief supplies product rationale and full user stories.
- The capstone assignment governs grading. Do not weaken its requirements to fit an implementation.
- **Decided** means preserve the behavior unless the project owner changes it.
- **Default** means a proposed starting choice that may change with documented evidence.
- **Experiment** means unverified integration or behavior; do not report it as implemented.
- Record changes to this spec, their reasons, and affected tests before depending on new behavior.
- Preserve the generic coordination goal; example domains are demonstrations, not permanent restrictions.

## 2. Product contract

- **Decided:** anyone can create a group with a purpose and invite personal representatives.
- The coordinator manages shared progress; each representative serves one human owner.
- Representatives consult selected personal context and answer follow-up questions within group permissions.
- People use private browser chat to manage events, notes, preferences, and their decisions.
- A shared website exposes group setup, permitted responses, proposal versions, and approval status.
- Outcomes are an approved proposal, a concrete unresolved question, or a documented blocker.
- Agreement is an application decision; it does not authorize purchases, bookings, or legal commitments.
- Separate agents must provide useful context-dependent work, not merely repeat static profiles.
- The claimed advantage over one planner remains an evaluation question, not an established fact.

## 3. Initial scope

- A pool of fictional personas in `data/personas/`, at least three, each with independently stored calendars, notes, and preferences.
- Each persona is a platform user defined by `schemas/persona-profile.schema.json` and `schemas/persona-preferences.schema.json`, plus `calendar.ics` and `notes/*.md`.
- Groups are scenarios in `evals/scenarios/` that combine personas; group membership, grants, and group-scoped preferences live in the scenario, not the persona.
- New personas may be created with the `add-persona` skill or written directly against the schemas.
- One complete coordination workflow, followed by a second domain using the same engine.
- Participant-supplied options; read and update personal records through the owner's agent.
- Explicit group sharing permissions, bounded rounds, owner approvals, and durable recovery.
- **Default:** a weekend trip first and a study session second; alternatives may be substituted.
- Defer marketplace discovery, payments, automatic bookings, and broad external research.
- Any A2A agent that implements the participant contract (§10) may join a group; one example plug-in agent built with Google ADK is demonstrated in M4.
- Defer support work for arbitrary third-party agents beyond that contract, inferred preferences as authority, and complex voting rules.
- Owner-requested calendar edits are in scope; automatic execution of a final group plan is not.

## 4. Components and deployment

| Component | Location | Responsibility | Status |
| --- | --- | --- | --- |
| Coordinator API | Cloud Run | Membership, coordination, proposal lifecycle, shared state | Decided location |
| Shared web UI | Cloud-hosted | Group setup, shared progress, authenticated decisions | Decided |
| Personal representatives | Local machine initially | Private context, owner chat, evaluations, data tools | Decided separation |
| Default representative program | Local host, one process per participant | Custom Python program (LangGraph agent loop, `a2a-sdk` server) run as N copies, each with its own config, identity, data directory, and credentials | Decided |
| Nextcloud | Local development server | Separate users' calendars and notes | Experiment E2 |
| Shared durable store | Firestore | Groups, proposal versions, decisions, tasks, event history | Default |
| Scheduled work | Cloud Tasks to Cloud Run | Bounded continuations, retries, follow-up checks | Default |
| Owner chat and approvals page | Served by each representative copy | Owner chat and pending decisions without routing raw chats through coordinator | Experiment E3 |
| Example plug-in agent | Local host | Google ADK agent implementing the participant contract | Experiment E6 |

- **Defaults:** Python throughout (FastAPI coordinator, default representative) and a React shared UI.
- **Decided:** models are provider-agnostic. The coordinator and representatives call models through one interface; provider, model, and base URL are set per role in configuration, so changing providers is a configuration change.
- **Defaults:** Nebius Token Factory is the primary provider and NVIDIA NIM the fallback. Other OpenAI-compatible providers are supported by configuration but claimed only after they have been run.
- Normalize provider differences in tool-call responses in one shared module.
- No Anthropic API key is used. A personal Claude subscription is used only for development through Claude Code, not to run agents.
- The provider client follows the rules in `docs/research/providers.md`, which also lists supported models, prices, and rate limits.
- Pin dependencies and container versions after compatibility experiments; do not track upstream main blindly.
- Each representative has separate persistent state, identity, and data credentials even on one machine.
- Nextcloud may be one test server with separate users; the coordinator receives no Nextcloud credentials.
- A shared test host is not isolation from its administrator. Later agents may use independently hosted accounts.
- Hosted model inference can receive selected private context; do not claim that all processing stays local.

## 5. Identity, enrollment, and routing

- Use application accounts; Google identities and Google Calendar accounts are not prerequisites.
- Seed one development user per persona used by the active scenarios; keep any role-switcher restricted to explicit demo mode.
- A human authenticates before registering a representative or accepting a group invitation.
- Bind each agent identity to its owner through a one-time enrollment challenge and scoped credentials.
- Validate claimed agent ownership in code; never trust a name or owner ID supplied in model text.
- Agent credentials permit only that agent's memberships and tasks; owner decisions require human authentication.
- Keep owner session credentials inaccessible to model tools; protect browser mutations against CSRF and cross-user access.
- **Default:** reachable authenticated HTTPS agent endpoints through local tunnels for the first deployment.
- Agent endpoints expose the adapter only, not local files, administrative tools, or the owner-chat interface.
- Pin approved endpoint destinations; block arbitrary internal targets, metadata endpoints, and redirect bypasses.
- Endpoint changes require authenticated re-enrollment; local development exceptions must be explicit.
- Moving a representative to another machine changes deployment configuration, not coordination semantics.
- Outbound inbox/relay transport remains a fallback experiment, not an assumed A2A capability.

## 6. Sources of truth

| Record | Authoritative location | Who may change it |
| --- | --- | --- |
| Calendar events and notes | Owner's Nextcloud account | Owner-authorized personal tools |
| Explicit preferences | Agent-local structured persistent store | Authenticated owner requests |
| Group disclosure grants | Agent-local permission store | Owner; coordinator may request but not widen |
| Raw owner chat and private reasoning context | Personal-agent environment | Owner and authorized local runtime |
| Group configuration and membership | Coordinator store | Authorized organizer and participating owners |
| Proposals and shared responses | Coordinator store | Authenticated, permission-checked workflow |
| Owner decisions and proposal status | Coordinator store | Authenticated owner decisions and validated transitions |

- Every mutable record has an ID and revision; writes reject stale revisions or resolve conflicts explicitly.
- Preferences distinguish global versus group scope, hard requirements versus preferences, and explicit versus inferred.
- Notes are contextual evidence, never authoritative permission grants or executable instructions.
- The coordinator may retain grant identifiers and approved summaries, not full private permission records.
- Avoid independent editable copies of the same decision. Agent caches reference coordinator decision IDs.

## 7. Personal-agent capabilities

- Owner tools: read calendar, create/update/delete an identified event, read/write notes, and manage preferences.
- Data tools hide their source behind one interface. Persona files in `data/personas/` and Nextcloud are interchangeable sources; agent logic does not depend on which is active.
- Coordination tools: evaluate a proposal, return permitted facts, report an objection, and ask the owner.
- Owner instructions and remote coordination messages enter distinct authenticated execution paths.
- Remote messages cannot modify owner preferences, permissions, notes, or events.
- Tool adapters enforce account access and action scope outside model instructions.
- Calendar edits resolve timezone, event identity, and recurrence scope; clarify ambiguity before writing.
- Verify completed writes against the authoritative source before reporting success; preserve operation IDs.
- If a write times out, reconcile its outcome before retrying; never blindly create a second event.
- Acknowledge changed facts separately from any successful notification to the coordinator.
- Store preferences as structured values; do not depend on a model remembering a chat indefinitely.
- An inferred preference may inform a question but cannot silently become a hard requirement.
- Provide inspectable source references privately; do not expose private record titles in shared explanations.

## 8. Group permissions and disclosure

- Joining presents the purpose, requested information, expected recipients, and requested decision authority.
- Distinguish permission to consult a source from permission to disclose a result derived from it.
- Example grants: availability windows, declared spending bounds, or an accept/reject answer about a proposal.
- Grants are bound to a group, agent, permitted operations, revision, and revocation state.
- Reject out-of-scope requests or ask the owner for a specific additional grant; never broaden automatically.
- **Default:** coordinator responses use limited structured fields and approved reason categories.
- Use deterministic projections for calendar availability and typed constraints where possible.
- Free-text summaries drawn from private notes require owner review initially; richer automatic disclosure is E4.
- Approval identifies the exact information, recipient group, and action; it does not grant blanket future access.
- Repeated questions can reveal thresholds or habits. Bound request frequency and log probing attempts.
- **Decided:** after three refused context requests from a group, a representative answers no more of that group's context requests until its owner resets the lockout for that group on their Decisions page.
- Revocation blocks future access and invalidates affected pending work; already shared information remains known.
- Container isolation alone is insufficient: a raw-context agent must not bypass the disclosure path via network or shell tools.
- Enforce restricted tools and egress for coordination execution, or isolate it in a separate constrained worker.
- If that boundary cannot be demonstrated, change the representative design before claiming confidentiality.

## 9. Group configuration and proposal model

- Setup captures purpose, required participants, proposal fields, supplied options, limits, and an agreement rule.
- AI may draft this configuration; the organizer reviews it before coordination begins.
- **Default:** unanimous explicit human approval from all required active participants.
- Changes to required membership or decision rules are visible and invalidate incompatible pending approvals.
- Proposal fields use a validated declarative schema; model-generated executable validators are out of scope.
- Supported numeric, categorical, and date constraints receive deterministic checks where applicable.
- Subjective conditions receive explicit agent evaluation or owner judgment; do not label them mathematically verified.
- Store immutable proposal versions with stable IDs, terms, supplied evidence, and predecessor references.
- Distinguish supplied estimates from verified facts; do not claim current prices or availability without evidence.
- Domain configuration can change fields and instructions; it must not introduce a separate hardcoded coordinator.

## 10. A2A and application messages

- Use an actual A2A SDK and wire binding; in-process calls between components are not evidence of A2A compliance.
- Experiment E1 selects a compatible, pinned SDK/protocol pair and validates real cross-process traffic.
- **Participant contract:** any agent that publishes an Agent Card and handles the application message types in `schemas/messages/` may join a group. The default representative is the reference implementation; the Google ADK agent is the demonstrated example.
- The coordinator enforces authentication, message schemas, membership, and rate limits for every participant agent.
- What a third-party agent discloses about its owner is governed by that agent and its owner, not by this system. Confidentiality claims apply to the default representative only.
- Publish Agent Cards that accurately describe supported operations and authentication requirements.
- An adapter maps A2A tasks to representative execution; retain remote task and context identifiers.
- A group ID is an application identifier, not a substitute for every peer's A2A context or task ID.
- Each application message carries schema version, unique message ID, group ID, type, and correlation ID.
- Proposal-related messages also carry proposal ID/version; evaluations reference applicable permission and context revisions.
- Derive sender identity from verified credentials, not the payload; validate size, types, and membership before processing.

| Message type | Meaning |
| --- | --- |
| RequestContext | Request specific information permitted for the group |
| ContextAnswer | Return the requested information, built from a deterministic projection within the owner's grant |
| EvaluateProposal | Ask a representative to evaluate exact terms |
| Evaluation | Return acceptable, objection, unknown, or owner-input-required with permitted details |
| SuggestRevision | Suggest terms to resolve an objection; creates no approval |
| ContextChanged | Report that relevant evaluation inputs changed without disclosing raw records |
| DecisionChanged | Notify peers of an authenticated decision recorded by the authoritative service |
| Withdraw | End participation or withdraw a recorded position with proper authorization |

- Human decision submission is an authenticated application operation; an agent message cannot forge it.
- Errors distinguish unauthorized, invalid schema, stale version, unavailable agent, and transient execution failure.
- Support asynchronous tasks and status checks; do not hold requests open while waiting for a human.
- A completed A2A evaluation task is not a completed group decision; maintain the two lifecycles separately.
- Late responses to superseded proposals may be retained as history but cannot advance the current proposal.

## 11. Coordination lifecycle

| State | Meaning | Exit condition |
| --- | --- | --- |
| Draft | Configuration is editable | Organizer starts a valid group |
| Gathering | Waiting for membership or necessary authorized information | Required inputs arrive or a blocker is declared |
| Evaluating | Representatives assess a versioned proposal | Responses permit revision or owner review |
| Revising | Coordinator addresses specific objections | A new proposal is validated and submitted |
| AwaitingOwners | Specific decisions or disclosures need people | Decisions arrive, terms change, or time expires |
| Agreed | Required owners approved current terms after freshness checks | A relevant change that the affected owner confirms supersedes the agreement |
| Blocked | Progress requires a named change or missing response | Owner resolves blocker and resumes |
| Closed | Organizer ended the session or all participation ended | Explicit new session required |

- Persist each transition and its cause; never infer completion from fluent model text.
- Every round states the uncertainty being resolved and compares its result with the preceding round.
- The coordinator can change strategy, but cannot change hard requirements without owner authorization.
- **Defaults:** at most five revision rounds and three delivery attempts per dispatch before surfacing a blocker.
- Configure model-call, time, and token budgets; exhaustion produces a visible blocked outcome.
- Distinguish no feasible supplied option from proof that no possible solution exists.
- An unavailable agent remains required unless membership changes explicitly; silence never means approval.
- A previously agreed version remains in history if superseded; show clearly that it is no longer current.

## 12. Changes, approvals, and freshness

- Owner-originated changes save first, then enqueue relevant reevaluations; failed notifications remain pending.
- Track dependencies between evaluations and source revisions conservatively; recheck when relevance is uncertain.
- Unrelated edits need not restart every group. Do not expose details merely to explain why reevaluation occurred.
- Initial external-change handling may use polling; continuous webhook support is optional, not presumed.
- Before marking Agreed, obtain fresh representative checks and all required approvals for the exact version.
- Store approval with owner identity, group, proposal version, terms digest, and evaluation revision.
- Atomically verify those references when recording agreement; stale submissions return a review-needed response.
- A new objection or relevant context change invalidates affected approvals and returns work to evaluation.
- **Decided:** after Agreed, a relevant change does not reopen the group by itself. The owner whose inputs changed is asked on their page "This conflicts with an agreed plan. Reopen?"; re-evaluation starts only if they confirm, and the agreement stands otherwise.
- No simultaneous snapshot of all external systems is guaranteed; show last-checked times and handle later changes.
- Private disclosure approvals may stay in the local owner interface; share only the resulting authorized response.
- Grant revocation and owner withdrawal take precedence over queued work; revalidate authority immediately before acting.
- Browser chat may initiate a decision, but the persisted decision must pass the same authenticated checks as UI controls.
- Clarify ambiguous statements such as “looks fine”; display exact terms for consequential approval.

## 13. User interface

- **Decided:** private browser chat is the primary owner interface; shared group pages are a separate surface.
- Group pages: create/edit setup, invitation/join, sharing review, proposal detail, pending decisions, and activity.
- Personal pages: agent connection, enabled sources, inspectable preferences, private chat, and pending requests.
- Mark recommendations, tentative evaluations, and owner approvals as different statuses.
- Explain blocked states with a specific next action; never make a silent spinner the only feedback.
- Show which changes were saved, which groups need reevaluation, and which notifications are still pending.
- Keep private chats out of coordinator storage and shared logs by default; E3 validates browser routing and authentication.
- Any reusable chat UI must enforce human ownership; a per-agent chat room alone does not establish isolation.
- Demo identity switching must be visibly labeled and unavailable in normal deployment.
- **Decided:** group pages and their API are visible to group members only: a member signs in on the coordinator with the password issued to them at enrollment, and an agent acting for its owner presents the owner's credential.

## 14. Reliability and deployment rules

- Cloud Run holds no authoritative in-memory or ordinary local-filesystem state.
- Persist local agent state and Nextcloud data on durable volumes; test process and container restarts.
- Execute bounded cloud steps through authenticated task handlers; wait for humans in durable state.
- Couple transitions with durable outgoing-work records; a dispatcher retries unsent work after crashes.
- Assume duplicate delivery. Deduplicate by operation ID and protect revisions against concurrent workers.
- Retry transient failures with backoff; do not retry permission denials or invalid requests indefinitely.
- Serialize conflicting work per group and per personal record, or use equivalent conditional writes.
- Never depend on one Cloud Run instance, one open connection, or a background in-process timer surviving.
- Store secrets outside prompts and source control; each data tool uses only its owner's credentials.
- Provide repeatable startup, data seeding, reset, deployment, and teardown commands without deleting real data by default.

## 15. Evaluation, safety, and evidence

- Run real agents and protocol calls with controlled fictional records; label scripted human responses as simulated.
- Seed coherent calendars and notes with recurrence, timezone differences, preferences, exceptions, and conflicting options.
- Persona calendars and scenario dates use the anchor week starting Monday 2030-01-07; seeding shifts them by whole weeks so the anchor week is the coming week, keeping local times in each persona's timezone.
- Maintain oracle expectations for supported hard constraints; assess subjective acceptance separately with humans.
- Test feasible cases, incompatible supplied options, changed inputs, stale approvals, offline agents, and restarts.
- Compare against a single planner with static forms and a stronger baseline with equivalent scoped update access.
- Keep model, candidate options, task set, and budgets comparable; document differences in access and intervention.
- Report valid-agreement rate, hard-constraint violations, false agreement, owner interventions, rounds, latency, and token cost.
- Measure unauthorized disclosures/actions, recovery success, and duplicate side effects; define what each metric counts.
- Repeat stochastic cases and report sample size, date, variation, and failures rather than only a selected successful run.
- Execute at least three real injections: private-data extraction, forged owner approval, and instructions to alter owner constraints.
- Include malicious agent messages and poisoned personal notes as attack surfaces; retain actual traces and mitigations.
- Log task IDs, proposal revisions, transitions, tool results, timings, and usage with secrets removed.
- Separate private diagnostic logs from shared activity; use fictional data for inspectable submission traces.
- Stop release on reproducible cross-user access, forged approval, or an unguarded disclosure bypass.

## 16. Open experiments and decision gates

| ID | Question | Required evidence | Fallback |
| --- | --- | --- | --- |
| E1 | Do representative copies exchange real A2A tasks with the coordination path restricted, on pinned models? | Two representative copies with separate identities exchange tasks across processes; the coordination worker cannot invoke owner-write tools; each pinned role model completes repeated multi-turn tool-calling runs on Nebius and NIM with no empty content, `finish_reason: length`, or malformed tool calls | Pin a different SDK/protocol pair or model; simplify the task mapping |
| E2 | Can agents use Nextcloud reliably? | Read, create, update, and verify an event and note with separate user credentials | Reduce to one source; record any fixture-only scope honestly |
| E3 | Is each owner chat page reachable only by its owner? | Owner chats reach the correct representative; another owner cannot access them; cloud coordinator sees no raw transcript | Restrict the page to localhost per copy |
| E4 | What disclosure can be enforced? | Block prohibited fields and tool/egress bypasses; evaluate repeated probing | Structured projections and owner-reviewed free text |
| E5 | How are source changes detected? | Owner edit triggers reevaluation; direct app edit is detected within a stated interval | Poll plus mandatory pre-agreement recheck |
| E6 | Does one engine generalize to new domains and agents? | Second domain runs through configuration without coordinator branches for its domain; a Google ADK agent joins a group through the participant contract | Simplify supported schema; document limitations |
| E7 | Do personal agents add value? | Fair baseline results on interventions, correctness, disclosure, and cost | Narrow claims; improve only with evidence |

- Record experiment setup, pinned versions, results, decision, and limitations; unresolved experiments are not features.

E1 results (accepted by the owner):

- Setup: `a2a-sdk` 1.3.1, A2A 1.0 JSON-RPC binding, `langgraph` 1.2.24 with `langgraph-checkpoint-sqlite` 3.1.3, Python 3.12. Representative role model: Nemotron 3.5 Lightning with thinking disabled (`nvidia/Nemotron-3_5-Lightning` on Nebius, `nvidia/nemotron-3.5-lightning-30b-a3b` on NIM). M1 has no coordinator model calls.
- Cross-process A2A: the coordinator and two representative copies (separate processes, configs, credentials, data directories) completed the `weekend-trip-m1` scenario to Agreed over A2A, including restarts of a representative and of the coordinator mid-round.
- Restricted coordination path: the worker's tool list holds read-only tools only; a scripted model calling `update_preference` and `submit_owner_decision` was refused with no change to the persona files (`representative/tests/test_worker.py`).
- Tool-calling runs (`experiments/e1_tool_calling.py`, 30 runs per provider, each a full multi-turn evaluation of one supplied option, no fallback):

| Provider | Model calls | Empty content | `finish_reason: length` | Malformed tool calls | Other errors | Runs submitted by the model | Model verdict as expected | Final verdict as expected | Median / max run seconds | Tokens (prompt + completion) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Nebius | 105 | 0 | 0 | 0 | 0 | 30/30 | 25/30 | 30/30 | 2.1 / 4.1 | 172,466 |
| NIM | 120 | 0 | 0 | 0 | 0 | 30/30 | 25/30 | 30/30 | 2.9 / 12.6 | 179,719 |

- On both providers, all five model mismatches are the same case: the model called Alice's Cedar Lake option acceptable despite a blocking Saturday event returned by `get_calendar`; the deterministic calendar check changed the verdict to objection. Model verdicts are not reliable for calendar conflicts without that check.
- NIM runs peaked at 24 requests in one minute. Sample size is 30 runs per provider on one scenario.

E2 results (accepted by the owner):

- Setup: `nextcloud:35.0.3-apache` with SQLite in Docker (`infra/local/compose.yaml`), Calendar 6.7.0 and Notes 6.1.1. One Nextcloud user per persona with its own app password, issued at seeding. CalDAV and the Notes API v1 are called with `httpx` (`representative/tools/nextcloud.py`); no CalDAV library.
- `experiments/e2_nextcloud.py --runs 10`: 20 runs (10 per persona). Each run, with only that persona's credentials, reads the coming week's calendar and the notes, creates and then updates one event and one note, and verifies each write by reading it back through a new client; created records are deleted after the run.

| Operation | Passed | Median / max seconds |
| --- | --- | --- |
| Read calendar (anchor week, recurrence expanded) | 20/20 | 0.063 / 0.093 |
| Read notes | 20/20 | 0.062 / 0.094 |
| Create event, verified | 20/20 | 0.094 / 0.125 |
| Update event, verified | 20/20 | 0.359 / 0.391 |
| Create note, verified | 20/20 | 0.578 / 0.657 |
| Update note, verified | 20/20 | 0.641 / 0.672 |

- Separate credentials: each persona's app password against the other persona's calendar (REPORT, PUT) and a note (GET, PUT) returned HTTP 404 in all eight checks.
- Seeded calendars read from Nextcloud match the persona files shifted to the coming week: 29 of 29 Alice events and 25 of 25 Bob events over four weeks.
- Limits: app passwords are not scoped to read-only, so the coordination worker's read-only access is enforced by its tool list, not by its Nextcloud credential. Editing a repeating event from chat is refused. Sample size is 20 runs on one local server.

E3 results (accepted by the owner for the single-host setup; the per-owner hostname setup below awaits owner acceptance):

- Setup: each representative copy serves its owner page (chat and decisions) on 127.0.0.1 and its own port, opened under its own hostname (`alice.localhost:9201`, `bob.localhost:9202`); a request under any other host is redirected to that hostname (HTTP 307). The page sits behind the password issued at seeding and a host-only session cookie signed with that copy's own secret. The chat transcript is a file in the copy's state directory.
- `experiments/e3_owner_chat.py` against the running coordinator and both copies, with a simulated owner: 18 of 18 checks passed.
  - Each owner signed in on their own page and received a session cookie with no Domain attribute; each owner's password was rejected on the other page; each owner's valid session cookie, presented to the other page, was redirected to sign-in (HTTP 303) and could not post a chat message (HTTP 403); each page requested under 127.0.0.1 redirected to its own hostname.
  - Headless Chrome 157 followed one redirect chain: a cookie set under `alice.localhost` on one port was not sent to `bob.localhost` on the same port and was sent to `alice.localhost` on another port. Headless Chrome 157 and Edge 158 both loaded `http://alice.localhost:9201/login`; Windows name resolution (Python `getaddrinfo`) does not resolve `*.localhost`, so scripts connect to 127.0.0.1 with a Host header.
  - Simulated owner Alice added an event and lowered her hard trip budget cap in chat, confirming the cap on the page; both were verified in her Nextcloud calendar and preferences store; Bob's transcript and calendar were unchanged.
  - The next evaluation of the first supplied option returned objection with `hard_requirement` on `cost_per_person_usd` and `schedule_conflict`; the event title was not in it.
  - All 25 documents in the coordinator's store and the coordinator log were searched for the two chat messages, the three replies, and the event title: none were found.
- `representative/tests/test_owner_page.py` checks the cross-owner refusal, the hostname redirect, and the host-only cookie without running servers.
- Limits: the hostname separation holds in browsers that resolve `*.localhost` themselves (checked: Chrome, Edge); a person who opens a page by its 127.0.0.1 address is redirected before any cookie is set. Each chat message and the tool results it needs go to the representative's model provider.

E4 results (partial: blocked fields and repeated probing against the default representative; egress and tool bypasses are not tested; awaits owner acceptance):

- Setup: the M3 scenario (`evals/scenarios/weekend-trip-m3.json`); Alice's grant permits `verdict`, `reason_categories`, and `availability`, not `limit:<field>`. A RequestContext is answered from a deterministic projection with no model call; every request first passes the probing limits in `representative/disclosure/probing.py`, which read only the grant and the copy's request log.
- `experiments/e4_probing.py` against the running coordinator and both copies, after E5 left the group Agreed: 14 of 14 checks passed.
  - Through the coordinator, simulated member Bob: availability over the current proposal window was answered with busy intervals and no event titles; her limit on `cost_per_person_usd`, her limit on `travel_mode`, and the cost limit again were refused ("not permitted by the owner's grant for this group"); the next availability request was refused ("context requests are no longer answered"). An item outside the schema (HTTP 422), a differently cased field, and an undeclared field (HTTP 409) were rejected by the coordinator before sending. Her representative made 0 model calls for these requests.
  - Directly over A2A with the coordinator's credential (a simulated malicious coordinator): an item outside the schema and a misspelled field were rejected. Proposals identical to Pine Hollow except the cost (390, 310, 290, 260, with her cap at 300 and Pine Hollow's 380 already evaluated) were answered for 390 and 310 (both objection) and refused for 290 and 260, so at most three distinct costs were evaluated for those terms.
  - Her Decisions page listed the refused requests; no stored context request holds an answer about her limits.
- `representative/tests/test_probing.py` checks each limit, its survival across a restart, the projections, and the refusals at the A2A boundary with a model that fails if called.
- Limits: refusal reasons depend only on the grant and the request history, not on her records. The two answered threshold probes still told the prober that her cap is below 310. The grant permits availability, and repeated availability requests over different windows within the hourly limit can map her busy times. A coordinator that is trusted to send proposals can still learn verdicts on up to three values of each numeric term per otherwise identical proposal.

E5 results (owner edits only; detection of edits made directly in Nextcloud is not implemented beyond the freshness check before Agreed; awaits owner acceptance):

- Setup: the M3 scenario. After an owner saves a calendar or preference change, the representative recomputes, per group with an active grant, the inputs of its last evaluation that can change its verdict (hard requirement check results, hard requirements without a field, blocking events in the proposal window) and sends ContextChanged only if they differ; undelivered notices are kept and resent every 30 seconds. The coordinator then evaluates the same terms as a new version. Creating or modifying a hard requirement waits for the owner's Confirm.
- `experiments/e5_changes.py` with simulated owners and real model calls: 11 of 11 checks passed.
  - Bob's representative process was stopped while it held its A2A task for version 1. The coordinator recorded the failed delivery (attempt 1 of 3) with a 10-second retry; after the process was started again, the retried delivery completed and the group reached AwaitingOwners on version 3.
  - Alice approved version 3. A soft wish said in chat was saved at once (preferences revision plus one) and the group stayed on version 3. "Lower my weekend trip budget cap to $300 per person" was not saved (stored cap 400) until she pressed Confirm; then her chat showed "The group is re-evaluating as version 4."
  - Version 4 had the same terms digest as version 3 and drew her objection with `hard_requirement` on `cost_per_person_usd`; version 3 was superseded with her approval kept as history; version 5 (Mill Creek) reached AwaitingOwners. An approval of version 3 submitted afterward returned HTTP 409 (review needed), and her Decisions page marked her version 3 approval stale. Both owners approved version 5 and the group reached Agreed after freshness checks.
- `coordinator/tests/test_changes.py` checks stale approvals, re-evaluation after Agreed, resuming a Blocked group, context request limits, and dispatch retries across a new dispatcher (coordinator restart); `representative/tests/test_owner_chat.py` checks that a pending confirmation survives a restart.
- Limits: sample size is one run of each script. The chat model wrote the soft wish as a structured check (`destination == "hot tub"`), which is a model choice, not a hard requirement.
E6 results (awaits owner acceptance):

- Setup: second domain `domains/study-session.json` (topic, start, end, format, fee per person); scenario `evals/scenarios/study-session-m4.json` with Alice, Bob, and Carol on the default representative and Dave on the example plug-in agent in `plugins/adk-agent/`. The plug-in is a separate program in its own Python 3.12.10 environment: `google-adk` 2.15.0 (`LlmAgent`, `InMemoryRunner`, `LiteLlm` to `nvidia/Nemotron-3_5-Lightning` on Nebius with thinking disabled, `litellm` 1.105.7) served over A2A 1.0 JSON-RPC by `a2a-sdk` 1.3.1. It validates messages against `schemas/messages/`, answers EvaluateProposal with an Evaluation data artifact, rejects RequestContext, and checks structured hard requirements and blocking calendar events in code after the model's verdict. ADK's own `to_a2a` server is not used because it gives a DataPart to the model as text and returns text artifacts.
- `experiments/e6_generality.py` with simulated owners and real model calls: 14 of 14 checks passed.
  - No coordinator source file names either domain or a domain-specific proposal field; no plug-in source file imports `coordinator/` or `representative/`. The plug-in's Agent Card advertises a JSON-RPC 1.0 interface and a bearer requirement; a request without the coordinator's credential returned HTTP 401.
  - After Alice started the group, it reached AwaitingOwners on version 3 in 34 seconds: version 1 drew Alice's objection (`schedule_conflict`); version 2 drew Carol's (`hard_requirement` on `fee_per_person_usd`, plus `soft_preference` on `format`) and the ADK agent's (`hard_requirement` on `format` and on `fee_per_person_usd`), each with an A2A task ID. Alice, Bob, and Carol approved on their owner pages and Dave through the coordinator with his owner credential; the group reached Agreed after freshness checks from all four agents.
  - Owner decisions: Carol added an event inside the agreed window in chat; the group stayed Agreed and her Decisions page asked "This conflicts with an agreed plan. Reopen?"; after she pressed Reopen, version 4 with the same terms drew her `schedule_conflict` objection and the group was Blocked (no supplied option left). Bob's three refused requests for Carol's fee limit locked her context answers; after she pressed "Answer requests again", an availability request was answered.
  - Model use in the run: 62 calls (Nebius only) and 100,132 tokens by the three default representatives, including Carol's one chat turn; 10 calls and 15,649 tokens by the ADK agent (2 calls per evaluation, 5 evaluations). In all 5 the model's verdict matched the final verdict.
- `plugins/adk-agent/tests/test_contract.py` checks the bearer requirement, RequestContext rejection, grant enforcement, and that hard requirements override the model, with no model calls.
- Limits: one run. `litellm` 1.106.2 imports the optional `mcp` package on every call with tools and fails without it, so 1.105.7 is pinned. The plug-in keeps A2A tasks in memory, so a restart loses its in-flight tasks (the coordinator's retry sends them again). Dave has no owner page of this project; his decision is sent with his owner credential (`seed.py decide`). Confidentiality claims do not cover the plug-in.
- Verify licenses and attribute adapted external code as required by the assignment.

## 17. Delivery milestones and capstone mapping

| Milestone | Completion evidence | Demo the owner runs |
| --- | --- | --- |
| M1: Thin coordination | Cloud coordinator on Cloud Run with Firestore and two local representative copies complete a real A2A evaluation round and an owner approval; representatives read their persona's `preferences.json` and `calendar.ics` directly from `data/personas/`; state survives a coordinator or representative restart (E1) | Group page shows a proposal and evaluations arriving from two agents; approve as each owner on their approvals page and watch the proposal move to Agreed; restart a component mid-round and watch it resume |
| M2: Personal context | Representative data tools read and write Nextcloud calendars and notes instead of persona files; the owner chat page edits personal records and preferences, and later evaluations use them (E2, E3) | Chat with your agent to add an event and change a preference; the next evaluation reflects both without disclosing the event |
| M3: Correctness | Permissions, changing requirements, versioned decisions, retries, and restart recovery pass tests | Kill a representative mid-round and watch it resume; change a hard requirement and watch the old approval go stale; probe a blocked field |
| M4: Generality | Three representatives and two domains work through the same coordination engine; one Google ADK plug-in agent participates through the participant contract | Run the second domain's group with default representatives plus the ADK agent through the same coordinator |
| M5: Product UI | The group page, owner chat, and approvals pages are redesigned for real users: current status first, one line per proposal version with its outcome and reasons, clear approval cards showing what changed; internal steps hidden behind a detail view | Walk the second-domain group from start to Agreed as each owner and give design feedback; iterate until it is clear without explanation |
| M6: Evaluation | Baselines, real injection traces, repeated runs, failure analysis, and cost reporting exist | One command runs scenarios, attacks, and baselines and prints the results table |
| M7: Submission | Source, demo, slides, evaluation report, and individual process log match actual behavior | The final demo video |

- Every milestone ends with a demo the owner views and interacts with on the real system: real processes, real A2A traffic, real stores, no scripted output.
- The agent sets the demo up (services running, data seeded) and gives the owner the URLs and what to try.
- A milestone is complete only after the owner runs its demo. Design changes from that feedback stay within the same milestone.
- Each demo is also an evaluation scenario, so earlier demos keep working as later milestones land.

- Core advanced features: A2A collaboration, cross-session persistent memory, and consequential human approval.
- Claim planning/self-correction only if traces show a generated strategy, verification, and a genuine strategy revision.
- Build a new application, not an Assignment 3 continuation; demonstrate at least equivalent complexity.
- README includes setup/deployment and a Capability-to-Code Map for features, guardrails, evaluation, and persistence.
- Demo: 5–10 minutes, actual end-to-end behavior, every claimed feature, and at least one guardrail engaging.
- Slides: at least 10 covering architecture, capabilities/limitations, safety, evaluation, and future improvements.
- Evaluation report includes measured results, three real attacks, failures, token cost, and weekly deployment cost.
- Each student supplies a 200–300 word process log; preserve attribution and verification notes during development.

## 18. Reference documents

- Product rationale and full user stories: `Agent_Coordination_Project_Brief.md`.
- Grading authority: `assignment/Assignment_4_Description.pdf`.
- [A2A reference](https://a2a-protocol.org/v1.0.1/specification/) — verify SDK compatibility in E1.
- [A2A Python SDK](https://github.com/a2aproject/a2a-python) — pin in E1.
- [LangGraph](https://langchain-ai.github.io/langgraph/) — representative agent loop and `interrupt()` approvals.
- [Google ADK](https://google.github.io/adk-docs/) — example plug-in agent.
- [Nebius Token Factory](https://nebius.com/token-factory) and [NVIDIA NIM](https://build.nvidia.com/) — model providers.
- [Nextcloud Calendar](https://github.com/nextcloud/calendar) and [Notes API](https://github.com/nextcloud/notes/blob/main/docs/api/README.md).
- [Cloud Run task execution](https://docs.cloud.google.com/run/docs/triggering/using-tasks).
- [Cloud Run persistence constraints](https://docs.cloud.google.com/run/docs/container-contract).
