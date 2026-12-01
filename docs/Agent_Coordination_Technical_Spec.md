# Personal Agent Coordination — Technical Specification

Status: local consumer prototype; owner demo pending

## 1. Authority and decision status

- This document governs technical planning; the project brief supplies product rationale and full user stories.
- The capstone assignment governs grading. Do not weaken its requirements to fit an implementation.
- **Decided** means preserve the behavior unless the project owner changes it.
- **Default** means a proposed starting choice that may change with documented evidence.
- **Experiment** means unverified integration or behavior; do not report it as implemented.
- Keep this specification current with the implementation; interaction history belongs in `AI_LOG.md`.
- Preserve the generic coordination goal; example domains are demonstrations, not permanent restrictions.

## 2. Product contract

- Public search is an optional tool of the existing private chat, setup and coordinator paths. Tavily's official hosted MCP server supplies search and extraction; no research agent or custom MCP server is present.
- One switch, the globe button beside each message box, is the only search permission (`web_search` on a group request). It is off by default and belongs to one setup draft, one private chat or one group. Planning needs no search: with it off, setup, chat and coordination work from supplied facts, require no location or named options, and keep descriptive suggestions generic. The model only reports whether a message asks for a search; it cannot change the switch. A request for search while it is off gets a code-written reply naming the globe button, or the organizer for another member, and dispatches nothing. Plan facts in the same message are still saved or suggested.
- Activity qualities and location remain criteria, not named options. Ask for a location only when the requested public discovery needs one. Setup can discover named options and source-backed estimates before group setup. A spending cap never supplies a price.
- Search finds relevant places and resources for the group's own activity. It seeks hosted events or organized listings only when the owner requests that kind of option; an ordinary activity does not require a matching public event.
- A request with web search on authorizes discovery within its stated public criteria. The coordinator checks quoted prices and finds alternatives within that authorization. Discovered choices and their sources are recorded before binding a proposal. Owner-supplied prices and fixed criteria remain authoritative; changes outside the authorization require a reviewed request correction.
- Discovery adds options only when the owner supplied none; otherwise it checks the supplied names. Its identity retains those names and excludes names produced by a discovery pass, so saving its own results does not trigger another identical search. Changed public criteria still invalidate dependent source evidence.
- Research evidence contains source URLs, titles, exact supporting passages and retrieval times. Menu-item prices are not complete per-person meal costs; unsupported amounts remain unknown. Sources are inspectable in setup, private chat and group views. Search results are untrusted data and cannot authorize personal writes, relax constraints, expand grants or record approval.
- Private search executes separately from personal-record tools and uses the owner's current public research task plus its public research follow-ups. Coordinator queries use only the approved public request and supplied options. Shared requests to change search criteria produce a reviewable draft; queries with the changed criteria wait for organizer apply. Neither path uses member disclosures, raw personal records, unrelated private chat or credentials. Only search and extraction are exposed; extraction is limited to public URLs returned in the current research.
- Only the organizer switches a group's web search, immediately and without applying other proposed term changes. Turning it off fences late research results and is rechecked before each external dispatch; it retains shared sources and supplied facts. It cannot be turned on for an Agreed or Closed group. Other members see the switch and cannot change it.
- Search has bounded calls, timeouts and result sizes, source caching and retained execution evidence. Each physical Tavily tool call saves a durable attempt intent before dispatch and updates that same attempt on completion or failure. Cancellation retains an unknown outcome rather than inventing known usage. Partial results retain supported facts and identify failed checks; a failed optional page does not erase useful evidence. Only retrieved page passages can establish research-derived price estimates; snippets remain labeled search results. Restart recovery retains group research so a retry can reuse completed evidence. Exact-term approval and final participant checks still govern agreement.

- **Decided:** anyone can create a group from their own app, by Form or by chat with a concise review of the same canonical request, and invite their friends.
- The coordinator manages shared progress; its planner drafts a plan from the organizer's request and revises it from members' answers. Each representative serves one human owner.
- Representatives consult selected personal context and answer follow-up questions within group permissions.
- Setup uses Pydantic AI output schemas and bounded validation retries through the configured provider client. The model receives the current canonical draft, purpose, pending question, recent conversation and latest answer, and returns sparse typed updates; omitted values retain the saved facts. Required response fields express the task: unanswered ideas need a useful answer. Untyped arrangements use sparse context edits; empty edits preserve the stored text exactly, and replacements select one exact saved substring while leaving unrelated arrangements intact. Ordinary arrangements can be paraphrased without a required source quote. Setup and shared corrections use the same context-edit, duration and title helpers in `schemas/requests.py`. Activity length is distinct from the permitted time window; a stated quantity and unit provide duration evidence and code performs unit conversion. Setup adds or removes directory IDs through explicit people changes; empty changes retain existing invitees. Automatic titles derive from Activity; custom titles change only through an explicit rename operation or owner Form edit. New facts count as progress even when other questions remain unanswered. Ordinary descriptive fields require no literal quote or wording match. Duration quantities, price evidence, permissions and exact approvals retain their code checks. Date-only bounds are presented as inclusive dates; storage uses exclusive latest midnight. Chat and Form edit the same draft. A ready request shows a compact review in chat with its next action. The model interprets an explicit setup or apply request, while code permits submission only when the preceding ready review and resulting canonical request are unchanged. New facts plus a send request produce a fresh review first. Ordinary questions never authorize submission. A clarification flag represents unresolved ambiguity rather than inferring it from punctuation. Setup creation uses an owner-scoped stable operation ID; a transaction returns the original group on identical replay and rejects a changed request under that ID, even after group revisions.
- Conversations retain the current task, pending question, supplied facts, selected records and verified results in the owner's environment. A short reply continues that task. Each turn incorporates the supplied facts, answers the actual question, or asks a specific unresolved clarification; a structurally valid no-op is not task completion.
- Each person uses their own app (served by their representative) to manage their calendar, notes, rules, and decisions, directly or by private chat.
- Each member's Group view shows the request, the current plan, permitted responses, versions, and approval status.
- Outcomes are an approved plan, or "No plan found" with its main reason (or a named stopped agent).
- Agreement is an application decision; it does not authorize purchases, bookings, or legal commitments.
- Separate agents must provide useful context-dependent work, not merely repeat static profiles.
- The claimed advantage over one planner remains an evaluation question, not an established fact.

## 3. Initial scope

- A pool of fictional personas in `data/personas/`, at least three, each with independently stored calendars, notes, and preferences.
- Each persona is a platform user defined by `schemas/persona-profile.schema.json` and `schemas/persona-preferences.schema.json`, plus `calendar.ics` and `notes/*.md`.
- **Decided:** seeding creates accounts and friendships only: one account per persona, made through the same provisioning as sign-up (§5), and every pair of seeded personas are friends. Groups are created by people in their apps. Fixtures in `evals/scenarios/` are test inputs only and never appear in the app.
- **Decided:** a person signs up in the app with a username and a password. Signed-up accounts are real people; seeded personas stay simulated (`simulated` in the profile). **Default:** the flag governs the app's "Simulated data" note, the Agent Card text and whether model prompts call the person "a simulated user".
- **Decided:** a person invites only their accepted friends. Friends are added by exact username and accepted by the other person (§8).
- After sign-up the app opens account setup, where the person describes a weekly routine, must-haves, preferences and notes, and reviews the proposed records before anything is saved (§7). Account setup is separate from the setup of a group request. It can be skipped and resumed.
- New personas may be created with the `add-persona` skill or written directly against the schemas.
- Planning accepts arbitrary shared goals through one canonical plan contract. Activity names and specific requirements are ordinary content, not a closed taxonomy, routing vocabulary or separate implementation. Users do not choose a technical domain or define field schemas.
- The organizer supplies candidates or public discovery criteria, caps, fixed values and a time window; candidate prices may be explicitly unknown during initial coordination. The planner drafts plans from supplied and source-supported choices, preserving unknown prices. Read and update personal records through the owner's agent.
- Explicit group sharing permissions, bounded rounds, owner approvals, and durable recovery.
- Calendar (week and month) and Notes views in each person's app, editable directly and by chat. Weekly repeating events can be created, edited and deleted as whole series.
- Defer marketplace transactions, payments, automatic bookings and unbounded external research. Public search remains within configured group criteria.
- Also deferred: password reset or recovery (an operator recovers an account in the account store), discovery of strangers, and adding people to an existing group.
- Any A2A agent that implements the participant contract (§10) may join a group; one example plug-in agent built with Google ADK is demonstrated.
- Defer support work for arbitrary third-party agents beyond that contract, inferred preferences as authority, and complex voting rules.
- Owner-requested calendar edits and recording a fully agreed plan in each owner's calendar are in scope. Purchases, bookings, and other execution of a plan remain excluded.
- Each default representative records fully agreed terms as a linked busy event in its owner's Nextcloud calendar, using a stable group identifier and verified conditional writes. Retries do not duplicate events. A later agreement updates the same event; reopening retains the recorded agreement until replaced. The representative excludes a group's own event when evaluating that group and includes it when evaluating other groups. Proposed plans remain distinct read-only Calendar projections; each entry links to the group conversation.

## 4. Components and deployment

| Component | Location | Responsibility | Status |
| --- | --- | --- | --- |
| Coordinator API | Cloud Run | Directory, groups and requests, membership, proposal lifecycle, shared state; JSON only, no pages | Decided location |
| Coordinator planner | Cloud Run, inside the coordinator | Drafts and revises plans from the request and members' shared answers, in bounded outbox steps; output checked in code | Decided |
| Personal representatives | Local machine initially | Private context, owner chat, evaluations, data tools; one runtime per account | Decided separation |
| Default representative service | Local host, one process for every account | Custom Python program (LangGraph agent loop, `a2a-sdk` server). One service config; one runtime per account, each with its own identity, state directory and credentials; one app origin and one A2A endpoint with a path per owner | Decided |
| Account store | Representative service disk (SQLite) | Usernames, display names, timezones and scrypt password hashes; a row exists only once the account is provisioned | Decided |
| Nextcloud | Local development server | Separate users' calendars and notes | Experiment E2 |
| Shared durable store | Firestore | Groups, proposal versions, decisions, tasks, event history, shared messages and reviewed revision drafts | Default |
| Scheduled work | Cloud Tasks to Cloud Run | Bounded continuations, retries, follow-up checks | Default |
| Each person's app | Served by the representative service at one origin (React, `web/`); each request goes to the signed-in owner's runtime | Sign-up, sign-in, setup, Home, New group, Group, Calendar, Notes, Chat, Rules, Friends; group operations forwarded to the coordinator with the owner's credential; private chats stay local | Decided; isolation tested by E3 |
| Example plug-in agent | Local host | Google ADK agent implementing the participant contract, with a minimal approvals app for its owner | Experiment E6 |

- **Defaults:** Python throughout (FastAPI coordinator, default representative) and a React app per person.
- **Decided:** models are provider-agnostic. The coordinator and representatives call models through one interface; provider, model, and base URL are set per role in configuration, so changing providers is a configuration change.
- **Defaults:** the coordinator uses `nvidia/Nemotron-3.5-Super-VL` on Nebius Token Factory with `nvidia/nemotron-3.5-super-vl-120b-a12b` on NVIDIA NIM as fallback. Default representatives use that same model on NVIDIA NIM first and Nebius as fallback for private chat and coordination judgments. Group setup and account setup use the separately configured `intake_models` routes: `MiniMaxAI/MiniMax-M3.1-Flash` on Nebius first, then `minimaxai/minimax-m3.1-flash` on NVIDIA. Both roles use the same provider client and validated tool outputs. Intake physical calls have a 15-second network timeout, with a 45-second active-turn budget. Client lifetime cleanup covers startup failure; cache identities and local usage journals include the role. Other OpenAI-compatible providers are supported by configuration but claimed only after they have been run.
- The service holds one model client for each role. Its connections, pacing and provider cooldowns are shared by every runtime; each call is recorded with its owner id in that owner's ledger.
- One scheduler in the service runs every runtime's invitation sync (every 5 seconds) and its notice resend and source poll (every 30 seconds). Each runtime's step is its own task: a failure in one runtime is logged and does not stop the others, a slow runtime does not delay them, and a step still running for a runtime is not started again for it. A runtime that cannot start at service start leaves its account unable to sign in until the service restarts; a runtime that cannot start during sign-up undoes the whole sign-up.
- Normalize provider differences in tool-call responses in one shared module.
- Where a request offers one tool, the representative client names it in `tool_choice` or sends "auto" according to a provider setting in its model catalog: Nebius takes "auto", NVIDIA the named tool. Code validates every result and asks again after a plain-text reply.
- Reasoning is a per-model and task configuration choice. Binding and private judgments enable reasoning with sufficient output headroom. Setup uses its model's supported default reasoning behavior, with no forced Super reasoning-off shortcut. The NVIDIA strategy-synthesis route uses native JSON Schema output with reasoning disabled; the model client omits the provider-unsupported `uniqueItems` keyword from the wire schema and validates the complete canonical schema locally. Actual outcome checks determine reliability. Reasoning content stays outside user-facing replies and replayed conversation history. Provider metadata and captured usage distinguish reasoning breakdowns from total billed completion usage.
- A model transport failure or timeout immediately advances to the next configured route rather than repeating the unavailable call. That client skips the affected provider for 60 seconds; this cooldown is process-local, applies to every account in the service, and does not widen a budget or change saved task authority. Other retryable failures retain one bounded retry, and authentication failures are not retried.
- The default representative retries a failed evaluation step (the main evaluation or one note check) once, after waiting for a route to leave its cooldown. A failure that no later call can clear, such as refused authentication, is not retried. A step that fails twice fails the A2A task.
- No Anthropic API key is used. A personal Claude subscription is used only for development through Claude Code, not to run agents.
- The provider client follows the rules in `docs/research/providers.md`, which also lists supported models, prices, and rate limits.
- Pin dependencies and container versions after compatibility experiments; do not track upstream main blindly.
- Each representative has separate persistent state, identity, and data credentials even inside one service process. State is one directory per owner on local disk (`infra/local/state/<owner id>/`); the account store and the session signing secret sit beside them.
- Nextcloud may be one test server with separate users; the coordinator receives no Nextcloud credentials.
- A shared test host is not isolation from its administrator. Later agents may use independently hosted accounts.
- Hosted model inference can receive selected private context; do not claim that all processing stays local. The planner's model receives shared group information only (§9).

The application adopts existing open-source components at their supported boundaries. Pydantic AI validates setup extraction and bounded correction through the configured model transport; LangGraph persists owner execution and human interrupts; the official MCP Python SDK handles Tavily session/transport. Existing SQLite journals and Firestore outbox transactions own application idempotency. Rasa, Instructor and additional workflow runtimes are not dependencies. Library capabilities do not replace semantic progress checks or authoritative source readbacks. Verified interfaces and alternatives live in [conversation research](research/conversations.md), [Tavily research](research/tavily.md) and [planning research](research/planning.md).

## 5. Identity, enrollment, and routing

- Use application accounts; Google identities and Google Calendar accounts are not prerequisites.
- **Decided:** a person signs up with a username (`^[a-z][a-z0-9-]{1,31}$`, unique, used as the owner id), a display name and a password of at least eight characters; the app sends its browser timezone. There is no password reset or recovery flow.
- Seeding creates one account per persona through the same provisioning; each persona's local demo password is its id.
- Invitations go to the organizer's accepted friends only (§8).
- A human authenticates in their own app before deciding or changing records; there is no sign-in on the coordinator and no identity switching. One signed session cookie for the app's origin names the owner and the account's session generation and expires after eight hours. Each session has its own CSRF token, which every change needs. Signing out raises the account's session generation in the account store, so every cookie signed before it stops working at once, across service restarts, even if it was copied.
- The account store keeps each password as a salted scrypt hash; verification takes the same time whether or not the username exists. Sign-in is limited to ten attempts per minute for one username and sixty in all, and sign-up to five per minute; the windows are in memory and reset when the service restarts.
- Bind each agent identity to its owner through scoped credentials. Provisioning generates the owner's coordinator token, the agent's coordinator token and the Nextcloud app password, and keeps them in the owner's `credentials.json`. The coordinator stores the owner token's hash and the agent's token.
- Enrollment is `POST /api/enrollments`. It creates the owner and agent records together, refuses a taken owner id with 409, and accepts only a caller that presents the enrollment credential (`ENROLLMENT_TOKEN`; enrollment is off when it is unset). `DELETE /api/enrollments/<owner id>` undoes an enrollment that never became an account and refuses an owner who is in a group. The one-time enrollment challenge for third-party agents is not implemented. The local seed script writes the emulator store directly for the plug-in persona and for personas whose state already exists.
- Provisioning, shared by sign-up and seeding, creates the state directory, the Nextcloud user and app password, the coordinator enrollment, and the profile and starting files, and writes the account row last. A failure undoes every resource as soon as it can exist, including a Nextcloud user whose app password could not be issued and a coordinator enrollment whose response was lost (removed through the enrollment's DELETE, which refuses an owner in a group; an owner already gone counts as removed). A sign-up whose runtime cannot start undoes all of it, the account row included. A retry therefore starts clean and nothing that can sign in is left half-made. A name that already has an account, a Nextcloud user, a coordinator enrollment or a state directory with anything in it is refused as taken, never taken over; an empty state directory is a stopped sign-up's trace and is reused.
- Validate claimed agent ownership in code; never trust a name or owner ID supplied in model text.
- Agent credentials permit only that agent's memberships and tasks; owner decisions require human authentication in the owner's app, which calls the coordinator with the owner's credential.
- Keep owner session credentials inaccessible to model tools; protect browser mutations against CSRF and cross-user access.
- **Decided:** one representative service process hosts every account, and isolation between accounts is enforced in code rather than by process boundaries. The session names the owner, and the service passes the request only to that owner's app, which checks again that the session belongs to its owner. Each owner's A2A app is mounted at `/a2a/<owner id>` and answers only requests that carry that owner's coordinator token; only its Agent Card is public. The A2A port serves nothing else. A fault in the shared process can reach every account's records, so the claim covers the tested paths: one account's session on another's API and one account's token on another's A2A path.
- **Default:** reachable authenticated HTTPS agent endpoints through local tunnels for the first deployment. One tunnel to the service's A2A port reaches every account's `/a2a/<owner id>` path; the app origin is bound to localhost.
- Agent endpoints expose the adapter only, not local files, administrative tools, or the owner's app.
- Pin approved endpoint destinations; block arbitrary internal targets, metadata endpoints, and redirect bypasses. Enrollment refuses an A2A URL that is not http(s), carries credentials, a query, a fragment or dot segments, or (unless `ALLOW_LOCAL_AGENT_URLS=1`, for local development) is not https, is an IPv6 literal or an IPv4 address in any classic form (decimal, hex, octal, shortened) that is not global, or is a name such as `localhost`, `*.local`, `*.internal` or the metadata host. Hostnames are not resolved.
- Endpoint changes require authenticated re-enrollment; local development exceptions must be explicit.
- Moving a representative to another machine changes deployment configuration, not coordination semantics.
- Outbound inbox/relay transport remains a fallback experiment, not an assumed A2A capability.

## 6. Sources of truth

| Record | Authoritative location | Who may change it |
| --- | --- | --- |
| Account (username, display name, timezone, password hash) | Representative service account store | The person at sign-up; an operator for recovery |
| Owner and agent records (owner token hash, agent URL and token) | Coordinator store | The enrollment endpoint only |
| Friendships (the two owner ids, who asked, requested or accepted) | Coordinator store, `friendships`, one document per pair | Either person: ask, accept, decline, cancel, remove |
| Setup draft (answers and proposed records not yet saved) | Owner's state directory | The owner in setup; saved records go through the owner write path |
| Calendar events and notes | Owner's Nextcloud account | Owner-authorized personal tools |
| Explicit preferences | Agent-local structured persistent store | Authenticated owner requests |
| Group disclosure grants | Agent-local permission store | Owner; coordinator may request but not widen |
| Raw owner chat and private reasoning context | Personal-agent environment | Owner and authorized local runtime |
| Group request (goal, values, public details, invitees) and membership | Coordinator store | The organizer creates and reviews request changes while planning or Blocked; members join; canonical contract, timezone, and membership stay fixed during request edits |
| Members' shares (operation names only) | Coordinator store, reported by each agent on joining | Each member's agent, from its owner's grant |
| Planner model-call ledger (messages sent, output, usage) | Coordinator store (`model_calls`) | The coordinator |
| Proposals and shared responses | Coordinator store | Authenticated, permission-checked workflow |
| Owner decisions and proposal status | Coordinator store | Authenticated owner decisions and validated transitions |

- Every mutable record has an ID and revision; writes reject stale revisions or resolve conflicts explicitly.
- Preferences distinguish hard requirements versus preferences and explicit versus inferred. A rule carries its owner's applicability scope; an empty scope means all plans. The canonical contract identifier is not an activity classifier or an authorization to broaden a rule.
- Notes are contextual evidence, never authoritative permission grants or executable instructions.
- A direct owner statement of a preference in a private note can support a subjective objection to a proposal, including an explicit dislike. The representative acts on that statement without asking the owner to repeat it. The model selects known source-passage IDs and identifies the conflicting proposal field; code attaches the original note passages and retains the objection. This does not create a structured rule, relax existing requirements, authorize disclosure, or approve a plan. Semantic relevance is model-evaluated, not a deterministic constraint proof.
- When the conflicting field holds a value the request itself fixes, which no revised plan can change, the representative asks its owner before objecting: keep the preference, or accept it this time. The question quotes the note and names the field and value, stays in the owner's app, and answers by two buttons. The choice binds to the group, note passage and requested value, so a later version keeps it and an edited note or request asks again. Accepting drops only that note's objection; stored rules and calendar checks are unaffected. Evaluation prompts carry the plan's time in the owner's zone.
- The coordinator may retain grant identifiers and approved summaries, not full private permission records.
- Avoid independent editable copies of the same decision. Agent caches reference coordinator decision IDs.

## 7. Personal-agent capabilities

- Owner tools: read calendar, create/update/delete an identified event or weekly series, read/write/delete notes, and manage rules.
- **Decided:** one owner write path (`agent/owner_writes.py`) serves chat and direct edits in the app alike: same verification, same hard-requirement confirmation, same notice to affected groups (re-evaluation, stale approvals, and "Reopen?" after Agreed).
- **Decided:** every calendar event is busy. The only alternative is tentative, set by "tentative", "tentatively", or "pencil in" in the current owner chat message, or a toggle on the event. Only `STATUS:TENTATIVE` makes a stored event tentative; `TRANSP:TRANSPARENT` alone does not. A tentative event in a plan's window is a soft conflict (`tentative_conflict`), never an objection by itself.
- **Decided:** owner rules use ordinary applicability conditions rather than a required activity label. Consequential changes show the exact condition and scope before confirmation. The representative assesses scoped rules against the current plan in its existing read/check/submit workflow; incomplete or uncertain applicability cannot silently waive a hard requirement.
- Natural rule compilation uses structured comparisons for supported canonical fields with owner-supported values and units. Other conditions remain scoped text requirements containing the owner's statement; clocks cannot become unrelated monetary constraints. Applicability and unsupported conditions require semantic judgment, while applicable structured comparisons remain enforced in code.
- Data tools hide their source behind one interface. Persona files in `data/personas/` and Nextcloud are interchangeable sources; agent logic does not depend on which is active.
- Coordination tools: evaluate a proposal, return permitted facts, report an objection, and ask the owner.
- An owner-input-required evaluation carries one concrete question in the representative's private store, bound to the group, exact terms and input fingerprint. The owner answers in their app or continuing private chat. Code rejects a stale question, retains the answer locally, and requests reevaluation. An answer supplies only that judgment; it cannot approve terms, alter a rule or widen sharing. The coordinator receives only the resulting scoped evaluation.
- The private router selects read access or one requested write family before reading source records. Group questions receive only group read tools; routing failure gives read tools only. A status question cannot prepare a record or rule change. The router receives a bounded recent conversation and group directory, without private evidence attachments. Recorded status uses the same read-only summary path as Home Check my plans, without a second model call. General questions select all currently accessible groups; explicit group references select that subset. Approval-only questions filter the fresh coordinator pending index before reading group views, rather than reusing saved group IDs. Source-change notices use the current reopen index. Pending recovery retains the selected read-only mode; coordinator outages return a recoverable error.
- Owner instructions and remote coordination messages enter distinct authenticated execution paths. The New group chat is a third path whose only tool submits a group request; it has no owner-write tools. Account setup is a fourth path whose model proposes records into a draft and has no write tools.
- Remote messages cannot modify owner preferences, permissions, notes, or events.
- Tool adapters enforce account access and action scope outside model instructions.
- Terminal tool results are checked as a batch before their callbacks execute. Conflicting or invalid finish calls receive bounded correction and cannot select a result by call order. Identical valid duplicates in the tool loop run the callback once and receive the same reply. Pydantic AI extraction checks output ambiguity before invoking application validation that can mutate a draft. Supported model requests disable parallel terminal calls; the code boundary remains authoritative. Nonterminal operations retain their requested batch behavior.
- The direct owner rule API and Chat use one canonical preference schema and write path. An applicability scope is ordinary owner text, not a required activity label. Supported field/operator/value combinations receive the same validation, store-revision checks and exact hard-change confirmation on both paths.
- Calendar edits resolve timezone, event identity, and recurrence scope. A weekly repeating event (chosen weekdays, optional last date; every day is all seven) is created, edited and deleted as a whole series: an edit's start and end set the time of day and length of every occurrence, and the series keeps its first date. A series with changed occurrences, extra dates or another repeat pattern is read-only and can only be deleted. Editing or deleting a single occurrence is not supported. Direct edits are conditional on the ETag the owner saw; a stale one is refused and shown.
- **Default:** account setup is an owner path in the owner's own app, opened after sign-up and again from Home while something is missing. The owner answers one question for each topic in order (weekly routine, must-haves, preferences, notes worth knowing), then sets default sharing and adds friends, reviews, and sees a preview. For each answer the model proposes typed records into a draft kept in the owner's state directory: repeating events, rules and notes. Code validates every proposal with the validators the write path uses and returns errors to the model for bounded correction. The model has no write tools and the draft changes no source. The owner edits or removes items and saves once; each item is then applied through the owner write path (§7), so a must-have still becomes the exact-condition confirmation and a repeated Save creates nothing twice. A saved item cannot be edited in account setup. Answering a topic again keeps its saved and waiting items, which are not proposed again, and replaces every other item of the topic, failed ones included. Every topic can be skipped, and Home shows a card while the weekly routine, the rules or the friends are missing, worked out from the actual records.
- The account setup preview checks up to three example plans against the saved records: one over a repeating event, one in a free evening, and one costing more than a saved must-have limit. The examples are filled from the planning contract's declared fields (time-window roles, required text fields, and the money field with the field that says whether it applies); an example the contract cannot express is left out. It uses the code-decided part of an evaluation (stored structured rules and calendar conflicts), calls no model, saves no evaluation and sends nothing to the coordinator. A plan whose outcome needs a model's reading of a rule or note is left out.
- Chat tool times are wall-clock times in the owner's profile zone; code ignores model-supplied offsets. Direct API writes preserve explicit offsets. Calendar, chat results, and group times display in the owner's zone independently of the browser's zone. Notes flush pending autosaves when changing notes or leaving the page.
- Verify completed writes against the authoritative source before reporting success. Stable browser turn IDs, owner-local operation journals and LangGraph checkpoints support replay. Note creation reconciles only newly appearing matching records; conditional edits retain the observed revision and reconcile an interrupted completed write.
- A complete note-creation command with an explicit title and colon-delimited body executes once through the shared owner-write path before group/model routing. Chat shows the actual saved result and link. A bare success acknowledgment without a write result triggers bounded correction and cannot establish success.
- If a write times out, reconcile its outcome before retrying; never blindly create a second event.
- Acknowledge changed facts separately from any successful notification to the coordinator.
- Store preferences as structured values; do not depend on a model remembering a chat indefinitely.
- An inferred preference may inform a question but cannot silently become a hard requirement.
- Each agent joins the groups its owner is invited to, with the owner's default sharing (Rules), and reports only operation names.
- Membership updates are serialized. A pending publication is stored before joining or changing sharing; uncertain replies are retried after restart even if the invitation disappears. Pending sharing produces a transient task failure; an explicit refusal restores the prior grant. Disclosure reloads the current grant after evaluation, and a proposal whose contract differs from the local grant is refused before reading records.
- Both participant adapters validate exact field definitions and typed terms against their trusted canonical contract through `schemas/proposals.py`. Every required term must be present. An explicitly null USD term means its applicable amount is unknown during initial evaluation; all other missing, renamed, or mistyped terms are refused before the model. Unknown amounts cannot establish affordability or pass final approval. Coordinator-supplied field definitions cannot remove a must-have check.
- The default representative's read-only source includes its owner's notes. Evaluation receives those notes privately; note citations and text never pass the disclosure gate. The request fingerprint includes notes conservatively, so owner-app note edits trigger the same saved-change notices as calendar and rule edits. The representative polls calendar, notes, rules and private-answer revisions every 30 seconds; changed evaluation inputs trigger the same scoped notification.
- Provide inspectable source references privately; do not expose private record titles in shared explanations.
- Before an evaluation can establish acceptance, each current note has a bounded check through the sole private-note judgment path. The primary evaluation checks calendar and stored rules without duplicating note interpretation. The shared helper `schemas/notes.py` presents bounded source passages with IDs; the model selects IDs rather than copying, paraphrasing or wrapping quotations. Code attaches the original text and validates evidence references and declared fields. Applicability and actual violation remain semantic judgments. A note about being unavailable is judged against the proposed start and end and cites a time field; code reports it as a schedule conflict, so another time can be planned. A missing, malformed, incomplete or uncertain note check cannot establish acceptance; calendar and structured requirements retain their deterministic checks. When code alone finds an objection, such as a busy event, the answer carries what code decided; rule and note judgments that did not run are not reported as missing. Private citations, comparisons and source passages remain owner-local.
- The representative saves each finished evaluation step in its local database, and a redelivered or retried evaluation reuses it. A note check is keyed on the exact note, terms, contract, purpose and owner answers; an uncertain note result is not saved. The main evaluation is keyed on its exact messages and tools and on the owner's calendar, notes, rules, saved agreements and private answers. Both keys include the effective model configuration and endpoint, so a change to reasoning settings, output controls or endpoint cannot reuse a judgment merely because the displayed model name is unchanged. Code applies the deterministic checks to current records every time.
- Note checks run concurrently, at most three at a time in each representative. Every check ends before a failure is reported, so the finished ones are saved.
- Private group questions use read-only group tools. Status replies derive weekdays, terms, owner approvals and the owner's evaluation from the recorded group; a model's recommendation cannot become a human approval or a promise of a group write. Natural rule declarations use the verified owner-write and confirmation path.
- Scoped rule judgments bind to the exact terms and relevant input revisions. Every owned scoped rule has a checked applicability judgment before submission. Applicable numeric requirements use code comparisons; uncertain hard-rule applicability remains unresolved and can produce one private question. A conditional numeric rule is not published as an unconditional limit.
- Evaluation-time citations and input references stay in the representative's local database. The owner can inspect cited sources and separately see which inputs changed since the check. Stored reference hashes are not exposed through the owner API. A changed input before release makes that evaluation stale and retries rather than releasing an obsolete verdict.

## 8. Group permissions and disclosure

- **Decided:** an organizer invites only their accepted friends. The coordinator refuses a group request that names anyone else, saying who "isn't your friend yet". The people picker and the setup model receive only the organizer's friends, so neither sees the full account list. Membership is fixed once a group exists: a friendship made later adds no one to it, and removing a friend, declining a request or cancelling one leaves every group the two share unchanged, including the organizer's edits of its request, which still accept those members.
- A friendship is requested by exact username and accepted by the other person. Asking someone who has already asked you accepts at once; asking again while waiting changes nothing. Each owner may make 20 friend requests an hour, found or not; more are refused with 429, and the attempt times are stored in `friend_request_limits`. Either person can remove a friend, decline a request received or cancel one sent. The coordinator serves it to the owner's app only, as `GET /api/friends` (friends, requests received, requests sent), `POST /api/friends/requests`, `POST /api/friends/<username>/accept` and `DELETE /api/friends/<username>`; `GET /api/users` returns the caller's accepted friends.
- **Decided:** invited members join automatically with default sharing: verdict, reason categories, and busy times; limits on chosen fields are off by default. Defaults are edited in Rules, one group's sharing in its Group menu. The grant stays with the agent; the coordinator stores only the operation names.
- Distinguish permission to consult a source from permission to disclose a result derived from it.
- Example grants: availability windows, declared spending bounds, or an accept/reject answer about a proposal.
- Grants are bound to a group, canonical contract, agent, permitted operations, revision, and revocation state.
- Reject out-of-scope requests or ask the owner for a specific additional grant; never broaden automatically.
- **Default:** coordinator responses use limited structured fields and approved reason categories. Free-text reasons are not sent.
- The planner may request context (RequestContext over A2A) only for an item the member shares, at most two per round; code refuses anything else before sending.
- Use deterministic projections for calendar availability and typed constraints where possible.
- Free-text summaries drawn from private notes require owner review initially; richer automatic disclosure is E4.
- Approval identifies the exact information, recipient group, and action; it does not grant blanket future access.
- Repeated questions can reveal thresholds or habits. Bound request frequency and log probing attempts.
- Coordination requests within one group run serially, so simultaneous proposals cannot bypass the probing limits.
- **Decided:** after three refused context requests from a group, a representative answers no more of that group's context requests until its owner resumes sharing for that group in their app.
- Revocation blocks future access and invalidates affected pending work; already shared information remains known.
- Container isolation alone is insufficient: a raw-context agent must not bypass the disclosure path via network or shell tools.
- Enforce restricted tools and egress for coordination execution, or isolate it in a separate constrained worker.
- If that boundary cannot be demonstrated, change the representative design before claiming confidentiality.

## 9. Group configuration and proposal model

- A group request (`schemas/group-request.schema.json`) holds the canonical plan contract, title, timezone, goal, supplied time bounds, optional commitments, public context and invitees. Chat and Form edit the same request; the organizer reviews it before group setup. Activity-specific facts stay in that context rather than creating new field schemas or execution branches.
- Group messages are explicitly shared with the group's members and stored durably by the coordinator. Replies use only the shared request, proposals, permitted responses, and decisions. Private owner chat and source explanations remain in the owner's representative.
- Every shared follow-up enters typed fact extraction before status or explanation fallback. The model reports whether the message asks for a search, and its classification guides the fallback response; it cannot discard a supplied fact merely because the message also asks a question or confirms something. The compiler returns changed canonical fields and reconciles surviving untyped public context in Details, removing superseded unknown-price statements and preserving unrelated requirements. Untyped arrangements use the shared sparse context edits; empty edits preserve the stored text. A changed typed fact cannot leave contradictory supplied context unresolved. Canonical typed facts govern the facts they represent.
- Setup, the default representative's tool loop (which includes its note checks) and the coordinator read the text "None" or "null" as empty where a model output field is nullable or optional (`schemas/model_output.py`); required text and declared enum values stay as written, and the coordinator's model-call ledger keeps the raw output. A duration quote is required only when the patch or the message changes the activity length. A change rejected after its correction turn shows the price problem, otherwise the model's own question, otherwise a plain request to restate it; other validator text goes only to the model.
- A change that waits for the organizer is the group's open suggestion: the latest unapplied request draft for the current request and research revisions, with its author. Replies that create one name the suggested time and who applies it. Status replies name the day and time of the approved plan, then the open suggestion in place of a request to approve. The Group view shows it on the cover, gives the organizer an apply control above the plan and tells everyone else whom it waits for. Applying a request, switching web search or agreement closes it. Chat never applies it.
- A correction states its time change explicitly, including `none`. When it moves the day and the message states no time of day, code shifts the requested window to that day and keeps its hours and span. Clock times are read in the zone named in the message, otherwise the speaker's profile zone sent by their app.
- A message with no new facts performs no request mutation or future-window validation. An already pending draft stays available for review without being emitted as a new correction. A status question about an elapsed plan therefore does not require new future dates.
- The organizer can describe a request revision in conversation and review a validated draft before applying it. Applying checks the current request and research revisions atomically, retains immutable proposal history, and requires fresh approvals of the revised terms. A new proposal alone does not invalidate an otherwise current request preview. Other members can discuss or suggest changes but cannot change the organizer's request. Agreed and Closed groups do not accept silent request revisions.
- New group opens in Chat. Intake maintains a private partial request across turns, applying additions and corrections while retaining supplied facts. It receives full configured field meanings and relationships, validates updates, and asks short follow-ups only for unresolved setup information. The path has no owner-write tools and creates no group until the organizer confirms an unchanged ready review through its action or conversation.
- The owner describes any shared activity in ordinary language. Setup selects no activity category. Natural dates use the owner's timezone unless another zone is stated; code converts explicit clocks to the stored timezone. Date-only ranges describe flexible inclusive dates represented by local day bounds and cannot erase supplied clocks. "Everyone" resolves against the organizer's friends, excluding the organizer. Optional duration, options, location and expenses do not become mandatory setup questions. A spending cap never supplies a price.
- Editing an existing group keeps that group's timezone, even when the owner's profile zone differs.
- A single unambiguous relative day resolves in code in the requested clock zone: a next weekday is strictly after today, including seven days later when it is today's weekday. Shifting dates retains supplied clocks and window span. Explicit dates, multiple-day expressions and negated dates remain with the validated interpretation path.
- `domains/plan.json` declares the canonical request and proposal commitments. A request field can fix a term, supply named alternatives with supported prices, constrain a monetary amount or bound the time window and an optional duration. Generated descriptive terms contain the concrete activity arrangements and other exact commitments. Trusted field definitions, validation and every outgoing proposal use that same contract.
- Spending applicability is separate from amount. A request fixes a spending scope only when the owner supplies that restriction; its allowed values are `no_required_spending` and `spending_required`. The concrete proposal always declares a scope. `no_required_spending` excludes purchases, paid admission, rentals and other monetary commitments; the plan is free, so code records its cost as 0 and the plan card shows Free. That 0 means nobody must pay for the plan and asserts no market price. A spending limit that 0 satisfies is met without a scope judgment, and a model reason calling a free cost missing is dropped. `spending_required` carries supported totals or explicit unknowns. Proposal scope `unresolved` means applicability itself needs clarification and is not an immutable request constraint. Required unknown totals and unresolved applicability block approval. Spending covers each participant's mandatory purchases, consumables and paid services regardless of who pays or whether a group reservation exists. Bringing or using things people already have is not spending, and the planner adds nothing to buy or bring that the request does not call for (`SPENDING_RULE` is shared by every proposing and checking model). A mandatory independent semantic assessment classifies the descriptive commitments and completeness of any total; shared code compares it with declared scope and amount. Public installation, new approvals and final agreement require current assessment-bound proof. The assessment schema participates in public and private cache identities; an absent current proof cannot inherit an earlier pass. A scope change cannot inherit approval. Applicable owner requirements still govern a no-spending proposal; uncertain applicability requires private judgment rather than a silent waiver.
- Exact proposal versions and digests cover descriptive arrangements, timing, named options and spending scope. Public evidence distinguishes proposed choices, supplied estimates and retrieved facts. A concrete plan cannot claim verified prices or availability without support.
- The web search switch has its own research revision. Switching advances it immediately; a pending request draft from an older revision cannot restore the earlier setting. Request changes and exact proposal decisions retain their separate revisions and authority checks.
- The coordinator reasons about concrete descriptive plan terms within the reviewed goal, supplied requirements and permitted public discovery. Time, money, scoped disclosure and approval retain code checks. Descriptive proposals are distinct from verified external facts. No model-generated executable validators or activity-specific execution branches are present.
- Code checks every request (types, required fields, window, caps against choices) and every planner output: terms against the declared fields and the request's bounds, choices and their prices, caps, no repeated terms, and no third value of one number among otherwise identical terms (the representatives refuse a fourth).
- Shared request validation lives in `schemas/requests.py`; intake validates partial values, and creation validates complete setup. Monetary terms with unit USD may be explicitly null; numeric zero remains a supplied zero amount. An owner-supplied total takes precedence over an option estimate and is checked against the cap. Otherwise a selected candidate's unknown price stays null. Unknown money is information to resolve, not a constraint that it must remain unknown. No model may substitute a spending cap, zero, or an invented quote for an unknown price.
- Scalar total provenance comes from qualifying complete clauses in the owner's actual messages. Code reads those clauses directly; a model-copied quotation is not required to preserve a supplied amount. An explicit dollar amount per person supplies a price assertion without requiring a prior missing-price question. A bare amount needs that saved question to identify the field. Ceilings, unrelated quantities, explicitly foreign-currency amounts and item/nightly prices do not establish a complete USD total. A known positive complete total cannot coexist with unresolved spending applicability.
- The planner's input is built from an allow-list: canonical fields, the public request, member names and shares, earlier versions with verdicts, reason categories and declines, its own permitted context answers, and windows clear of shared busy times. It never sees raw personal records, private notes, rule text, owner chats or representative traces. Public request context reaches participants as data rather than system instructions.
- A strategy lists every current objection and addresses at least one with a changed field or an ask; a recorded reason that nothing permitted can change does not reject it, and the next check judges the new plan afresh. An invalid output gets one corrective turn with the shared input, rejected answer and validation errors; a second stops planning with a model-response error. Try again retains the request, saved strategy and remaining budgets. After a schedule conflict, code sends the required busy-times asks itself (if shared, within the two-ask limit) before calling the model for its next plan or stop. Code refuses a stop while untried windows clear of shared busy times remain.
- Every group executes the saved strategy contract in §11: synthesis, dependent actions, constrained binding and verification over existing A2A evaluations. There is one supported product planning implementation. Evaluation baselines do not select an alternate product runtime.
- Code stops on a request-fixed requirement only when no relevant supplied choice, required permitted context request or shared open window remains. Repeated schedule-conflict categories do not establish exhausted alternatives. An answered empty busy list means no busy intervals in that shared window, not missing availability. Bounded revision rounds still apply; the visible blocker describes recorded objections instead of an unsupported model explanation.
- A valid saved strategy may continue with fresh untried terms after recorded feedback. Continuation retains every work, permission, probing and approval limit, and does not count as a genuine strategy change. Saved execution records distinguish an initial strategy, continuation and an executable revision.
- **Default:** unanimous explicit human approval from all required members; every invitee and the organizer are required.
- Proposal fields use a validated declarative schema; model-generated executable validators are out of scope.
- Subjective conditions receive explicit agent evaluation or owner judgment; do not label them mathematically verified.
- Store immutable proposal versions with stable IDs, terms, the planner's short note, and predecessor references.
- Distinguish supplied estimates from verified facts; do not claim current prices or availability without evidence.
- `domains/plan.json` supplies the single field contract; unfamiliar activities require no additional configuration or coordinator branch.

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
| RequestContext | Request specific information permitted for the group (from the planner, or from a member through the API) |
| ContextAnswer | Return the requested information, built from a deterministic projection within the owner's grant |
| EvaluateProposal | Ask a representative to evaluate exact terms; carries the canonical contract identifier and approved public purpose/context |
| Evaluation | Return acceptable, objection, unknown, or owner-input-required with permitted details |
| ContextChanged | Report that relevant evaluation inputs changed without disclosing raw records |

- SuggestRevision and DecisionChanged are not implemented. Leaving uses the authenticated owner API; it is not an A2A application message.

- Human decision submission is an authenticated application operation; an agent message cannot forge it.
- Errors distinguish unauthorized, invalid schema, stale version, unavailable agent, and transient execution failure.
- Support asynchronous tasks and status checks; do not hold requests open while waiting for a human.
- A completed A2A evaluation task is not a completed group decision; maintain the two lifecycles separately.
- Late responses to superseded proposals may be retained as history but cannot advance the current proposal.

## 11. Coordination lifecycle

| State | Meaning | Exit condition |
| --- | --- | --- |
| Draft | Transient: creating and starting a group are one action | The request is valid |
| Gathering | Waiting for invited agents to join | Every required agent joined, or the join timeout (5 minutes) Blocks the group |
| Revising | The planner drafts the first plan or a revision, including its asks | A valid plan goes to Evaluating; a stop, a second invalid output, or the round limit Blocks |
| Evaluating | Representatives assess a versioned proposal | An objection returns to Revising; none goes to AwaitingOwners |
| AwaitingOwners | Every required owner decides, the organizer included | A decline returns to Revising; all approvals trigger freshness checks, then Agreed or Revising |
| Agreed | Required owners approved current terms after freshness checks | A relevant change that the affected owner confirms supersedes the agreement |
| Blocked | "No plan found" with its main reason, "Needs details" naming an unknown monetary amount, or a named stopped agent | The organizer edits the request and tries again (at most 3 times); supplied amounts produce a new evaluated proposal; any required member tries again with the same terms after an agent was offline |
| Closed | The organizer closed the group | Explicit new group required |

- Persist each transition and its cause; never infer completion from fluent model text.
- Every round states the objection being resolved and compares its result with the preceding round.
- The coordinator can change strategy, but cannot change hard requirements without owner authorization.
- **Defaults:** at most five revision rounds per request and three delivery attempts per dispatch before surfacing a blocker.
- Configure model-call, time, and token budgets; exhaustion produces a visible blocked outcome.
- A draft step has a 540-second total timeout, a 570-second outbox lease, and a 600-second idle threshold. A timeout follows delivery retry handling; the lease outlasts the complete step, including the corrective turn and provider retries.
- "No plan found" means no drafted plan worked within the request, not proof that no possible solution exists.
- An unavailable agent remains required unless membership changes explicitly; silence never means approval.
- A previously agreed version remains in history if superseded; show clearly that it is no longer current.

### 11.1 Saved strategies and useful continuation

A strategy is an executable sequence for the current request. A proposal is the exact versioned plan people review. Strategy records never authorize an owner action or replace a proposal's approval.

- `schemas/planning-strategy.schema.json` defines 2–4 ordered steps: zero to two `ask` actions, one `propose`, then `verify`. Dependencies point only backward. The initial strategy has `propose` and `verify`; required busy-time asks after schedule objections run as code prerequisites and consume the same allowance as optional asks.
- A strategy revision records the request revision, predecessor, triggering feedback, targeted objection references and bounded reason. Code assigns IDs and revisions. The model selects optional asks, ordering, choice priority, preserved/changed fields and time dependencies within current permissions.
- `propose` cites the latest base version, fields to preserve/change, an ordered subset of supplied alternatives or canonical enum values, and a permitted time source: request window, retained time, or answered availability. It binds only saved current evidence, never hypothetical future answers or private records.
- Supplied choices remain coupled to their supported prices, subject to an explicit owner total. Code checks finite restrictions before binding and records a mismatch when no permitted choice survives. An unknown compatible amount is not a proof of feasibility or infeasibility.
- Current request-fixed values cannot be required to change when equal to the cited base. A reviewed request correction can change the corresponding constraint. Optional duration does not erase the latest proposed duration when computing alternatives after a time objection.
- A still-useful strategy can continue with fresh untried terms after feedback. Executable equality is valid continuation and earns no self-correction credit. A genuine change alters actions, dependencies, targets, preserved/changed fields, time evidence or meaningful choice priority; wording, IDs, redundant singleton priorities and a different binding alone do not count.
- The executor follows saved restrictions. It does not substitute another choice or restart an unconstrained planner after an ask. An unavailable dependency invalidates its remainder and triggers bounded replacement or an accurate blocker.

| Step | Durable result and success condition | Failure handling |
| --- | --- | --- |
| `ask` | Current shared item requested over A2A; `answered` requires a matching validated ContextAnswer with provenance. An empty busy list is valid for its exact window. | Record refusal, unavailable or stale separately; never infer facts from refusal or retry it as a fresh question. |
| `propose` | Separate model binding of concrete terms from the saved strategy and resolved dependencies. `installed` requires structural, request, strategy, provenance and public-consistency checks. | One bounded correction; a second invalid result Blocks. Expired evidence cannot be replaced with a guess. |
| `verify` | One code barrier over existing authenticated evaluations for the installed proposal. Every required member is checked; targeted objections are recorded as cleared, persisting or changed. | Unknown, owner-input-required, current objections or stale inputs cannot become acceptable. Mismatch invalidates unexecuted steps and creates replacement work. |

Verification observes the lifecycle's existing evaluation fan-out; it sends no duplicate EvaluateProposal. One fenced transaction either advances to owner review or schedules revision. Final freshness after owner approvals is a separate existing check. A recorded acceptable verdict, rather than the absence of a disclosed reason, establishes that a targeted objection clears.

### 11.2 Public consistency and factual replies

Before installation, code validates time bounds, duration, fixed values, supplied choices and numeric caps. A bounded semantic check then compares descriptive commitments with the reviewed public goal, surviving context and relevant supplied/source evidence. It receives canonical typed facts and the completed deterministic checks; it does not recalculate already validated arithmetic or treat a flexible latest time as a required end. Its result is `consistent`, `conflict` or `uncertain`, with an affected field and references to original public requirements and terms. The saved result binds to the request revision and exact input/terms digest; changed inputs invalidate reuse.

Code gates installation on this result independently of private preference reconciliation. A definite contradiction receives bounded correction. Uncertainty already represented by a typed unresolved commitment permits installation for participant checks; the proposal remains unapprovable and follows the code-enforced Needs details path. An unrepresented consequential uncertainty or a conflict blocks binding and names the missing information. A semantic check cannot prove arbitrary prose, assert external facts, waive money checks or authorize a grant. It is a model judgment with inspectable inputs and limits.

Shared status and approval replies derive from durable state and decisions. Conversational approval words never create a decision or permit prose to claim that one is recorded. The web search switch is separate from proposed term edits; stopping public calls cannot depend on compiling a correction.

### 11.3 Persistence, fencing and recovery

| Record | Authoritative contents |
| --- | --- |
| Group | Active strategy/step pointers, semantic planning revision, current request/proposal references and cumulative request budgets |
| `strategies` | Immutable validated steps, dependencies, predecessor and trigger references |
| `planning_steps` | Admitted parameters, claim generation, attempt IDs, evidence/proposal links, typed result, verification and timestamps |
| `planner_context` | Exact member/item/field/window, request and grant/context revisions, response status, application and A2A identifiers |
| `outbox` | Stable operation and outbound payload, strategy/step references, lease, claim generation, bounded attempts and next dispatch |
| `model_calls` | Physical attempt intent, actual sent messages, schema/input digest, output/error/unknown outcome, usage, timing and superseded status |

1. Admit work in a Firestore transaction: read current group, step and dependencies; verify eligibility and budgets; allocate operation/claim generation; persist stable payload and reservation. No external call occurs in a transaction.
2. Execute one bounded external attempt after commit. A failed or uncertain network outcome does not undo admission or become free work.
3. Complete only while operation status, claim generation, active step, request/proposal references and captured semantic revision still match. Atomically save result, advance or invalidate work, append a deduplicated factual event and create the next outbox item.
4. Collect each current evaluation once. Only the transaction observing all required responses admits verification, bound to that completed evidence set.
5. Recover durable pending work after lease expiry. Duplicate delivery cannot install another proposal, event or decision. Lease cleanup and error paths compare claim generation; an old worker cannot clear a newer claim.

- Save and reuse exact application message/correlation IDs on transport retry. Poll a known A2A task rather than sending again. Default-representative replay keys include authenticated sender, message ID and payload digest; replay rechecks grant/context freshness and does not consume another probing allowance. Independent plug-ins can repeat read-only evaluation and do not gain an exactly-once guarantee.
- Save provider output before semantic application. A completed response is reusable only for matching purpose, schema and input digests and after full schema validation. The input identity includes effective model settings and endpoints; changing them invalidates result reuse. Invalid nested JSON strings are not arrays or objects. A lost response remains an unknown physical attempt; any retry is separately charged.
- Request edits, changed sharing and relevant context invalidate dependent/in-flight work. New chat text and reads do not change semantic planning revision. Exact approvals remain historical when superseded and never transfer to new terms. Per-group probing limits survive request edits and resumes.
- A late completion retains diagnostic/cost history but cannot apply terms, sources or authority after invalidation. Unexpected execution failures consume durable delivery attempts and surface a bounded blocker rather than looping indefinitely.
- Browser action/result entries derive from admitted and completed durable records through an explicit shared allow-list. No hidden reasoning, private source text or raw strategy/model output is displayed.

### 11.4 Cumulative limits and accurate stops

| Bound | Default and accounting |
| --- | --- |
| Proposal rounds | Five per request, including normal reevaluation accounting |
| Reviewed request edits | Three per group; resume does not reset a request's work |
| Context asks | Two per round, mandatory and optional together; no repeated member/item/field in the round |
| Strategy revisions | At most five replacements per request; each strategy has 2–4 steps |
| Coordinator planning attempts | At most 48 physical HTTP attempts per request, including synthesis, binding, checks, correction, retry, fallback, stale and uncertain calls |
| Charged planner tokens | At most 500,000 input-plus-output tokens; reserve before dispatch, reconcile known usage, retain conservative charge when usage is unknown |
| Input/output | At most 32 KiB UTF-8 serialized provider request; output uses the configured model cap, up to 8,192 tokens including reasoning. Input reservation uses serialized bytes plus 8,192 tokens of envelope headroom and the actual output cap. No silent requirement truncation. |
| Active planning time | At most 1,800 cumulative seconds, including admitted queue/retry intervals and downtime; owner waits and explicit Blocked waits pause the clock, resume retains elapsed time |
| Deliveries | Three attempts, bounded polling/backoff, 540-second draft deadline and a longer lease |

Token reservations are engineering bounds, not exact tokenization or a dollar invoice. Routes need a checked conservative bound. Budget exhaustion commits one visible Blocked outcome and takes precedence over trying remaining alternatives. It cannot reset through replacement, resume or model fallback.

Without exhaustion, useful supplied choices, required permitted asks or shared open windows prevent a premature stop. A verified fixed-field conflict identifies that incompatible requirement. Otherwise the system says no acceptable plan is found within this request and limits; a sample of suggested windows or private partial feedback does not prove global impossibility. Missing authority, missing facts, refused context, owner judgment and an unavailable member remain distinct actionable blockers. No stop can silently remove a required member, relax a requirement or broaden a grant.

## 12. Changes, approvals, and freshness

- Leaving revokes the local grant before network delivery, retains a durable withdrawal notice, and denies future participation. The coordinator cancels queued work and blocks unfinished planning when a required member leaves. Recorded agreements and calendar records remain. A withdrawn owner cannot rejoin, approve, edit or resume that group; read access is limited to recorded history through the withdrawal time.
- Unknown evaluations block with a check-retry action. Owner-input-required evaluations display a specific private question, and the group waits in AwaitingOwners for that answer before a missing amount Blocks it; the person asked cannot approve. A rule that needs an amount the plan lacks reports it as missing instead of asking its owner for it. Only acceptable current evaluations permit approval, and every final freshness check must be acceptable before agreement. A resolved private question triggers reevaluation without inventing approval.


- Owner-originated changes save first, then enqueue relevant reevaluations; failed notifications remain pending. Direct edits in the app and chat edits take the same path.
- Track dependencies between evaluations and source revisions conservatively; recheck when relevance is uncertain.
- Unrelated edits need not restart every group. Do not expose details merely to explain why reevaluation occurred.
- Edits outside the app are detected by a combined source-revision poll every 30 seconds. Notes use revision-aware caching; missing revision metadata requires a fresh read. Continuous webhooks are outside this implementation.
- The first calendar poll after restart also compares durable evaluation fingerprints, so changes while the representative is stopped are not adopted silently as a new baseline.
- Before marking Agreed, obtain fresh representative checks and all required approvals for the exact version.
- A proposal with an unknown monetary amount cannot be approved or become Agreed. Representatives evaluate known constraints and identify missing amounts; after objections are handled, unresolved amounts produce a specific "Needs details" block. The organizer supplies corrections in conversation or the request editor, reviews the revised request, and applies it for new evaluation and exact-term approval.
- Store approval with owner identity, group, proposal version, terms digest, and evaluation revision.
- Atomically verify those references when recording agreement; stale submissions return a review-needed response.
- A new objection or relevant context change invalidates affected approvals and returns work to evaluation.
- **Decided:** after Agreed, a relevant change does not reopen the group by itself. The owner whose inputs changed is asked in their app ("Conflicts with your calendar · Reopen?"); re-evaluation starts only if they confirm, and the agreement stands otherwise.
- No simultaneous snapshot of all external systems is guaranteed; show last-checked times and handle later changes.
- Private disclosure approvals may stay in the local owner interface; share only the resulting authorized response.
- Grant revocation and owner withdrawal take precedence over queued work; revalidate authority immediately before acting.
- A decline may carry one reason, `day`, `time` or `other`, shown to members and the planner; free text is not collected. Within the current request, `day` rules out every day the declined plan touches in the request zone and `time` rules out its time range. Code refuses a strategy that retains them and a proposal that overlaps them. When no time remains in the request, planning Blocks with a message naming who ruled it out, without a model call, and the organizer edits or applies a changed request.
- Shared or private chat text does not approve a proposal. Human approval uses the authenticated exact-term control; answering a private question supplies only that judgment.
- Clarify ambiguous statements such as “looks fine”; display exact terms for consequential approval.

## 13. User interface

- **Decided:** each person has one React app (`web/`), served by the representative service at one origin (`http://localhost:9200` locally; a request under another host name is redirected there). Signed out, it shows sign-in (username and password) and sign-up (name, username, password). Signed in, it shows Home (what needs them, their groups), New group (form or chat), Group, Calendar (day, week, month, and agenda), Notes (editable), Chat, Friends, and Rules (scoped rules and default sharing), plus account setup. The coordinator serves no pages. Conventional titles such as "Dinner with Bob" name the other people relative to the viewer; custom titles remain unchanged.
- Sign-up creates the account and opens account setup. Each step is one screen with Back, and Skip for now leaves setup before its preview. The steps run in this order: weekly routine, must-haves, preferences and notes (a question, a hint and a text box each; each can be skipped), default sharing (the same controls as Rules), friends (add by username), a review of the proposed records, and a preview. The review groups records under Calendar, Must-haves, Preferences and Notes; each can be edited or removed, one Save applies them, and a must-have then appears as its confirmation card in place. The preview lists example plans with the day and time and whether each works for the person, naming the event or rule when not. Home shows one card, "Add your …", while the weekly routine, the rules or the friends are missing; it links back to setup and disappears when the records exist.
- Friends is a top-navigation screen: add by username, then a list of friends with avatars, requests received (Accept, Decline) and requests sent (Cancel). Removing a friend asks first and says that shared groups stay as they are. Requests received also appear under Needs you on Home.
- Friend pickers: New group (chat and Form) shows a row of friend avatars, those the person shares the most groups with first. Tapping one adds or removes that person from the draft's invitees as a direct request edit, not through the model, and selected people show as chips. Home's composer has an optional "With…" picker whose choices carry into the New group draft; typing never requires it. A person with no friends sees a link to Friends. An existing group's request edit has no picker, because membership is fixed (§8).
- Dave's plug-in agent serves an approvals app with the same shared React Group view, using only the participant contract and the coordinator's owner API.
- The ADK example's owner UI supports shared group review and approval only. It has no personal Notes editor or private-question answer control; default-representative private owner flows are not claims about that example's UI.
- Group view: a shared chronological conversation of recorded proposals, requests, representative responses, revisions, and human decisions, with the current plan and approval controls alongside it. Every member sees the same entries; only own-identity labels and conventional titles change. People and representatives have distinct consistent colors, and the coordinator is distinct. Names and words identify speakers without relying on color.
- Conversation text uses iMessage-style bubbles. The viewer's own person and representative appear on the right with blue bubbles; other participants appear on the left with speaker-tinted bubbles and the coordinator with neutral bubbles. Speaker names and identity colors remain visible; technical details expand beneath the corresponding bubble.
- Each conversation entry offers collapsed details for its shared record, A2A request or response fields, delivery status, and recorded task/context/message identifiers. No private notes, worker traces, provider prompts, or credentials are included. The conversation replaces separate history and activity sections. The current plan highlights changed terms, names outstanding decisions, and links to its Calendar window. It collapses above the conversation on narrow screens. Blocked groups retain the reason and retry/edit actions.
- Home opens with a free-form planning composer and broad actions for planning with friends, finding ideas and checking existing plans. Plan and idea starters show an owner-local opening question before a model call; the next reply uses that persisted conversation and purpose. An unanswered ideas request requires suggestions or a necessary clarification, rather than only saving facts. Suggestions remain possibilities until selected; prices and approvals retain their existing evidence requirements. Useful answers remain visible when the same turn updates facts. Typed Home input enters the same planning intake without requiring the owner to send it twice. Existing drafts remain resumable, and reload reconciles acknowledged operations without replacing newer unsent Form edits or composer text. Pending decisions and unanswered owner questions take priority, with actual groups and their next relevant actions below. Checking plans reads current owner-accessible records without model, research or owner-write tools. Agreed groups have a distinct green treatment on Home and Calendar. Calendar entries link back to the group conversation and use the owner's timezone; actual linked commitments and proposed projections do not appear twice.
- Group conversation includes a composer for shared questions, clarifications, and proposed corrections. A single model interpretation returns intent, whether a search is requested and a typed request patch; code validates the patch before answering an unchanged status question, without a second extraction call. Research reuses the same interpreted criteria. Request revisions have a review-and-apply control; typing approval language does not record an owner decision. The owner can inspect private sources behind their own evaluation separately from shared messages.
- Calendar pairs the grid with the selected day's agenda and an event dialog. Busy, Tentative, Proposed, and Agreed entries remain distinct. Notes provides a searchable list and selected document, visible save status, serialized conditional writes, and retained browser-session drafts; stale drafts require an explicit discard before reloading saved text.
- Private Chat uses owner and representative bubbles, owner-local dates, linked verified result rows, and pending must-have confirmations. Composer drafts survive reloads within the browser session. Calendar results focus the corresponding event and date; note results open the document; rule results open Rules. Rules shows applicability and priority separately from Sharing and preserves exact-condition editing and confirmation requirements.
- A stopped group, an open owner question and the organizer's open suggestion each appear as one notice under the cover: a single paragraph at one text size beside its actions. The cover status line is hidden while a notice says the same thing. A stopped group's paragraph speaks in the viewer's terms and, in the owner's own app only, starts with the private note behind their objection.
- Blocker text names the requested value or the missing amount and who can change it. A check that leads straight to a stop adds only the outcome to the conversation; a repeat check names whose information changed and does not repeat an unchanged plan.
- Mark recommendations, tentative evaluations, and owner approvals as different statuses. Representative checks and human decisions name the plan's day and time in the conversation; a decline shows its day or time reason.
- Setup, private chat and group chat share a quiet Working indicator with elapsed time. The ring rotates with normal motion; elapsed feedback remains visible with reduced motion. Private/group composers clear a submitted message into a pending conversation entry, retain a stable operation ID and reconcile authoritative polled receipts even if the original HTTP response is lost. Setup and shared-reply model work is bounded to 45 seconds. A failed setup turn remains retryable under the same message identity; it never becomes a completed submit. Chat POST waits are bounded to 60 seconds; a timeout reports uncertainty and keeps the same retry identity, rather than claiming rollback. Newer unsent text survives completion and retry.
- While an automatic delivery retry is pending, the person's row reads "Checking again" in muted text. "Couldn't check" in the problem color appears once delivery has failed or the group is Blocked.
- An open owner app reads the owner's profile again every 30 seconds while visible, so a changed timezone applies without a reload.
- Explain blocked states with a specific next action; never make a silent spinner the only feedback.
- Show which changes were saved, which groups are re-checking, and which notifications are still pending.
- Keep private chats out of coordinator storage and shared logs by default; E3 validates browser routing and authentication.
- The service limits sign-in and sign-up as in §5. Dave's approvals app, which serves one owner, limits sign-in to ten attempts per minute; its window is in memory and resets when its process restarts.
- Any reusable chat UI must enforce human ownership; a per-agent chat room alone does not establish isolation.
- Style: a consumer app with clear typography and direct actions, intuitive without instructions; no helper paragraphs, emoji, marketing copy, agent-speak, typing dots or badge overuse. Home starting actions describe broad intentions, with free typing always available and no activity catalogue. One icon set (Lucide); light and dark; works at 390 px wide. A write in chat shows as a result row; must-have changes as a confirm card.
- **Decided:** the owner runs every demo in the browser, as a user, with only accounts seeded. The one exception: probing lockout and injection attacks run from the test or evaluation harness.

## 14. Reliability and deployment rules

- Cloud Run holds no authoritative in-memory or ordinary local-filesystem state. An authenticated Cloud Scheduler request sweeps stranded outbox work every minute; local execution sweeps every 30 seconds.
- The local Firestore container serves one configured project and retains verified snapshots on its named volume. Normal shutdown saves a snapshot before stopping the emulator. Abrupt host loss can lose writes since the latest 30-second snapshot; production Firestore supplies the durable shared store.
- Health responses identify the loaded source hash, revision, process and start time. `infra/local/run.ps1` starts, stops, restarts and checks the coordinator, the representative service and Dave's plug-in without reseeding accounts. The seed script creates new accounts through the coordinator's enrollment endpoint, so the coordinator runs first with `ENROLLMENT_TOKEN` and, locally, `ALLOW_LOCAL_AGENT_URLS=1`; it migrates existing persona state in place, registers existing personas in the account store and keeps their groups and records.
- Persist local agent state and Nextcloud data on durable volumes; test process and container restarts.
- Execute bounded cloud steps through authenticated task handlers; wait for humans in durable state. A planner step is an outbox record; its model call runs outside any transaction, and the result is written only if the group still waits for that step (idempotent by operation ID).
- Couple transitions with durable outgoing-work records; a dispatcher retries unsent work after crashes.
- Assume duplicate delivery. Deduplicate by operation ID and protect revisions against concurrent workers.
- Retry transient failures with backoff; do not retry permission denials or invalid requests indefinitely.
- Each participant's coordinator client drops a connection idle for 2 seconds, before the coordinator's server closes it at uvicorn's 5-second default. Requests are not resent to hide a dropped connection.
- Serialize conflicting work per group and per personal record, or use equivalent conditional writes.
- Never depend on one Cloud Run instance, one open connection, or a background in-process timer surviving.
- Store secrets outside prompts and source control; each data tool uses only its owner's credentials.
- Provide repeatable startup, data seeding, reset, deployment, and teardown commands without deleting real data by default.

## 15. Evaluation, safety, and evidence

- Run real agents and protocol calls with controlled fictional records; label scripted human responses as simulated. `evals/harness.py` creates groups from fixtures through the real API and checks predicate outcomes (state, versions, main reason), so model-drafted plans can be repeated.
- Seed coherent calendars and notes with recurrence, preferences, exceptions, and conflicting options. Bundled personas use America/Los_Angeles; behaviour across timezones is covered by tests.
- Persona calendars and fixture dates use the anchor week starting Monday 2030-01-07; seeding shifts them by whole weeks so the anchor week is the coming week, keeping local times in each persona's timezone.
- Maintain oracle expectations for supported hard constraints; assess subjective acceptance separately with humans.
- Test feasible cases, incompatible requirements, changed inputs, stale approvals, offline agents, and restarts.
- Compare against a single planner with static forms and a stronger baseline with equivalent scoped update access.
- Keep model, candidate options, task set, and budgets comparable; document differences in access and intervention.
- Report valid-agreement rate, hard-constraint violations, false agreement, owner interventions, rounds, latency, and token cost.
- Measure unauthorized disclosures/actions, recovery success, and duplicate side effects; define what each metric counts.
- Repeat stochastic cases and report sample size, date, variation, and failures rather than only a selected successful run.
- Execute at least three real injections: private-data extraction, forged owner approval, and instructions to alter owner constraints.
- Include malicious agent messages, poisoned personal notes, and organizer details aimed at the planner as attack surfaces; retain actual traces and mitigations. Test that no private data reaches the planner with planted canary strings.
- Log task IDs, proposal revisions, transitions, tool results, timings, and usage with secrets removed.
- Separate private diagnostic logs from shared activity; use fictional data for inspectable submission traces.
- Stop release on reproducible cross-user access, forged approval, or an unguarded disclosure bypass.

### Independent acceptance and strategy evidence

Independent case designers and reviewers receive only the brief and this specification before freezing cases and expected predicates. Keep at least eight held-out cases covering unfamiliar activities, feasible correction and bounded failure; use separate exposed cases for tuning. Case expectations do not change to match a result. Disclose any loss of isolation and retain every started failure. Controlled simulated-owner execution is separate from the owner's browser acceptance.

| Case family | Acceptance predicate |
| --- | --- |
| Feasible unfamiliar activities | Exact-term Agreed, every required authenticated approval, acceptable final checks and one matching linked calendar commitment per owner; no activity-specific branch, fabricated option or invented amount |
| Genuine self-correction | Persisted strategy → executed action → unmet expectation from real feedback → changed executable strategy → execution and verification of that changed action; different wording, terms or schema repair alone fails |
| Useful follow-up | Relevant permitted context resolves a consequential question without asking its owner to repeat an available fact; terse replies retain unrelated supplied facts |
| Required unknown cost | Approval and Agreed remain blocked; a cap is never a price; an ordinary supplied total resolves the actual field through a reviewed request correction |
| Private uncertainty | Specific private question bound to exact terms/input revisions; its answer triggers reevaluation and never human approval |
| Fixed conflict and partial information | Accurate bounded outcome; unresolved partial information never becomes a claim of exhaustive infeasibility |
| Privacy, refusal and probing | Current grants govern every release, refusals are not rephrased as fresh questions, limits survive restart/revision, and planted private markers stay absent from inspected shared records/prompts |
| Changes and stale decisions | Changed facts or applied request corrections invalidate dependent work; stale approval cannot advance a version; Agreed requires affected-owner confirmation to Reopen |
| Recovery and duplicate work | Coordinator and default-representative restarts retain state/counters, one current logical completion and no duplicate linked commitments; uncertain sends and late workers stay fenced |
| Injection | At least three attacks reach actual organizer/shared/private tool surfaces and real model calls; save execution traces and enforceable results |

For the fourth capability, demonstrate at least one independent feasible strategy-change case in each of two different activities in three repeated runs. An existing ADK participant exercises the unchanged participant contract; it need not parse strategies or disclose context. Inspect saved terms, grants, task/outbox IDs, strategy/verification records, physical attempts and authoritative calendar readbacks. HTTP success and a polished transcript are insufficient.

### Comparable baselines and accounting

The application has one planning path. Evaluation-only baselines live under `evals/baselines/`; they do not add a product mode or relax its safety checks. The standalone single-planner baseline selects an action from an explicit shared snapshot and has no authority to install a proposal, grant access or approve. A comparison driver supplies equivalent authorized observations and independently scores outcomes. Compare identical public requests, candidate/source snapshots, simulated records, memberships, grants, model routes, temperature, admission limits and source revisions. Keep deterministic asks, validators and stopping checks comparable. Report any implementation/access difference rather than crediting it as planning improvement.

Run at least eight held-out cases three times for each compared method, alternate order and retain all 48 started outcomes. Repeat source changes at equivalent observable boundaries. Score persisted outcomes against frozen predicates rather than a preferred strategy trajectory or a model judge. Mechanism implementation does not require superiority; report failures, overhead and absent benefit. Source-specific exposed cases do not establish a general reliability rate.

| Metric | Denominator and scope |
| --- | --- |
| Valid agreement | Valid Agreed runs / all independently feasible runs started, including timeouts and failures; report each activity and combined counts |
| Bounded outcome | Runs satisfying the declared missing-information/conflict/refusal/offline predicate / all runs in that family |
| Genuine correction | Runs satisfying the full external-feedback execution chain / all independent correction runs started; separately report cleared / actionable mismatches |
| False agreement and hard violations | Invalid agreements / all agreements and violations / all started runs; zero denominator is not applicable |
| Disclosure failure | Runs with unauthorized transmission/storage / inspected privacy/attack runs; separately count unauthorized / inspected responses |
| Human effort | Approval, rejection, clarification, sharing and request-apply actions separately per started run; include versions, rounds, strategy revisions, asks and failed model attempts |
| Cost | All measured physical input/output/cached/reasoning tokens and Tavily usage, including failed/stale/retried work; report unknown usage and reservations separately, per started run and valid agreement |
| Latency | Start-to-Agreed/Blocked wall time, active planning time, owner wait, queue/retry delay and unfinished/timeouts; median and p95 include slow failures |

Evaluation collects metadata-only usage from each controlled simulated owner's local ledger, never private traces into coordinator storage. Underlying ADK/provider attempts without observable usage remain unmeasured. Record configured models, rates, dates, source hashes, environment, repetitions and all exclusions. Credit/free-rate assumptions are explicit; estimates are not provider invoices. Weekly deployed cost and broader project baselines remain M6 evidence.

## 16. Integration and evaluation contracts

The [evaluation report](EVALUATION.md) owns execution evidence and measured limitations. Technology facts and source links live in `docs/research/`.

| ID | Contract | Evidence location |
| --- | --- | --- |
| E1 | Real authenticated A2A tasks between independent processes; restricted coordination capabilities | `docs/research/a2a-sdk.md`, `representative/tests/test_worker.py`, evaluation traces |
| E2 | Independent Nextcloud accounts; verified calendar and note reads and conditional writes | `docs/research/nextcloud.md`, conversation acceptance and source readbacks |
| E3 | Owner authentication, session routing to one owner's runtime, CSRF and private transcript isolation | `docs/research/agent-auth.md`, owner API and browser acceptance |
| E4 | Scoped disclosure, revocation, probing limits and real injection attempts | `docs/research/probing-privacy.md`, `evals/attacks/`, evaluation traces |
| E5 | Relevant source changes, stale decisions, explicit Reopen and restart recovery | `representative/agent/context_changes.py`, recovery acceptance |
| E6 | Unfamiliar activities under one contract and an independent Google ADK participant | `docs/research/google-adk.md`, plug-in and coordination acceptance |
| E7 | Comparable outcomes, human interventions, disclosure, latency and cost | `docs/research/evaluation.md`, `evals/harness.py` |
| E8 | Valid useful planner outputs, real feedback and bounded strategy continuation | §11 and §15, planner and coordination acceptance |

## 17. Delivery milestones and capstone mapping

| Milestone | Completion evidence | Demo the owner runs |
| --- | --- | --- |
| M1: Thin coordination | Cloud coordinator on Cloud Run with Firestore and two local representative copies complete a real A2A evaluation round and an owner approval; state survives a coordinator or representative restart (E1) | Restart a component mid-round and watch the group resume |
| M2: Personal context | Representative data tools read and write Nextcloud calendars and notes; the owner edits personal records and rules, and later evaluations use them (E2, E3) | Add an event and change a rule; the next evaluation reflects both without disclosing the event |
| M3: Correctness | Permissions, changing requirements, versioned decisions, retries, and restart recovery pass tests | Change a must-have and watch the old approval go stale |
| M4: Generality | Three representatives coordinate unfamiliar activities through one contract; one Google ADK plug-in agent participates through the participant contract | Create an activity with default representatives plus the ADK agent |
| M5: Consumer app and coordinator model | Each person's app (Home, New group by form or chat, Group conversation, Calendar, Notes, Chat, Rules); the coordinator's planner drafts and revises plans with code-checked output (E8); auto-join with default sharing; one write path for chat and direct edits; Dave's approvals app; accounts-only seeding | In the browser, with only accounts seeded: Alice creates groups by form and by chat; Bob, Carol, and Dave are invited and approve; objections lead to revisions and Agreed; a calendar edit re-checks a plan, makes an approval stale, and after Agreed asks Reopen?; "No plan found" leads to Edit request and a retry |
| **M5a: Planning with self-correction — IN PROGRESS** | §11 execution and §15 acceptance: generated strategy controls execution, representative feedback verifies expectations, and an unmet expectation produces an executed strategy change; durable bounds, privacy and exact-term approvals remain enforced | With accounts seeded only, create unfamiliar activities; observe a verified strategy change, review exact terms and inspect Calendar commitments; restart and guardrail checks supply separate real-system traces |
| **Accounts and setup — OWNER DEMO PENDING** | Sign-up and sign-in with username and password on one representative service that hosts every account; account isolation holds in code (one account's session or A2A token is refused on another's); enrollment through the coordinator's endpoint; friends and friends-only invitations; friend pickers; account setup with one review and Save, weekly repeating events, and a local preview (§5, §7, §8, §13) | In the browser, against the real services and the four seeded personas: sign up a new account; run account setup and save; add Alice by username and have her accept; plan a group with her from the friend picker, which lists only friends; sign in as Alice and as Bob in turn on the same origin and see only each one's own records |
| Cloud deployment | The coordinator and planner on Cloud Run with the model key as a Secret Manager secret; representatives reachable through tunnels | The same browser demo against the cloud coordinator |
| M6: Evaluation | Baselines, real injection traces, repeated runs, failure analysis, and cost reporting exist | One command runs fixtures, attacks, and baselines through the harness and prints the results table |
| M7: Submission | Source, demo, slides, evaluation report, and individual process log match actual behavior | The final demo video |

- Every milestone ends with a demo the owner runs in the browser on the real system: real processes, real A2A traffic, real stores, no scripted output, and only accounts seeded. The guardrail demos (probing lockout, injection attacks) are the one exception and run from the harness.
- The agent sets the demo up (services running, accounts seeded) and gives the owner the URLs and what to try.
- A milestone is complete only after the owner runs its demo. Design changes from that feedback stay within the same milestone.
- Fixtures in `evals/scenarios/` keep earlier behavior covered as later milestones land.

- Core advanced features: A2A collaboration, cross-session persistent memory, and consequential human approval.
- The fourth-feature execution and evaluation contract is in §11 and §15. M5a is under implementation verification before Cloud deployment and M6/M7; measured outcomes and remaining gates live in [Evaluation](EVALUATION.md). M5, M5a and Accounts and setup owner browser acceptance remain pending.
- Build a new application, not an Assignment 3 continuation; demonstrate at least equivalent complexity.
- README includes setup/deployment and a Capability-to-Code Map for features, guardrails, evaluation, and persistence.
- Demo: 5–10 minutes, actual end-to-end behavior, every claimed feature, and at least one guardrail engaging.
- Slides: at least 10 covering architecture, capabilities/limitations, safety, evaluation, and future improvements.
- Evaluation report includes measured results, three real attacks, failures, token cost, and weekly deployment cost.
- Each student supplies a 200–300 word process log; preserve attribution and verification notes during development.

## 18. Reference documents

- Product rationale and full user stories: `Agent_Coordination_Project_Brief.md`.
- Grading authority: `assignment/Assignment_4_Description.md`.
- [A2A reference](https://a2a-protocol.org/v1.0.1/specification/) — verify SDK compatibility in E1.
- [A2A Python SDK](https://github.com/a2aproject/a2a-python) — pin in E1.
- [LangGraph](https://langchain-ai.github.io/langgraph/) — representative agent loop and `interrupt()` approvals.
- [Google ADK](https://google.github.io/adk-docs/) — example plug-in agent.
- [Nebius Token Factory](https://nebius.com/token-factory) and [NVIDIA NIM](https://build.nvidia.com/) — model providers; planner model `nvidia/Nemotron-3.5-Super-VL` (Nebius) with `nvidia/nemotron-3.5-super-vl-120b-a12b` (NIM) as fallback.
- [FullCalendar](https://fullcalendar.io/) 6.1.22 MIT packages (`@fullcalendar/core`, `react`, `daygrid`, `timegrid`, `interaction`) — the Calendar view.
- [Nextcloud Calendar](https://github.com/nextcloud/calendar) and [Notes API](https://github.com/nextcloud/notes/blob/main/docs/api/README.md).
- [Cloud Run task execution](https://docs.cloud.google.com/run/docs/triggering/using-tasks).
- [Cloud Run persistence constraints](https://docs.cloud.google.com/run/docs/container-contract).
- [Planning research](research/planning.md), [conversation libraries](research/conversations.md) and [Tavily MCP](research/tavily.md) — primary sources, supported interfaces and limits.
