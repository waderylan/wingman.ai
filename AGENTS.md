# AGENTS.md

## Portfolio documentation

- Grading is complete. `README.md` describes the product: its purpose, audience, capabilities, examples, and demo. Keep architecture diagrams, stack lists, benchmarks, implementation details, setup commands, and course requirements in supporting documentation.
- `AGENTS.md` owns development setup, environment configuration, run commands, and verification procedures. Keep executable setup and test instructions out of the portfolio README.
- `COURSEWORK.md` preserves the previous course README, grading maps, and historical setup/deployment recipes. Original assignment documents remain in their existing paths.
- Keep the archived README content and recorded evidence intact. Link to it when moving grading-oriented material out of the portfolio README.
- The portfolio documentation rules here supersede older instructions below that require grading maps or full deployment recipes in `README.md`. The archived Capability-to-Code Map is in `COURSEWORK.md`; new capability changes must update that map.

wingman.ai, a CSCI 599 Capstone (Assignment 4): a system where people's personal AI agents coordinate toward a shared group decision, each within its owner's permissions.

## Sources of truth

- `docs/Agent_Coordination_Project_Brief.md`: what the product is, why, user stories, and excluded scope.
- `docs/Agent_Coordination_Technical_Spec.md`: how it is built. Components, A2A messages, data model, persistence, permission enforcement, approval flow, restart behavior, experiments, and milestones.
- `docs/assignment/Assignment_4_Description.md`: grading requirements. It is authoritative over both.
- Read all three before working. Point to them; do not restate them elsewhere.
- `docs/research/`: verified facts per topic (providers, A2A SDK, LangGraph, authentication, tunnels, cloud services, and others). Before working with a technology, read its topic file and follow it over memory. If a fact there turns out wrong, fix it in that file with the new evidence.
- `docs/Agent_Coordination_Launch_Video_Brief.md`: a promotional film made after the application works. It is not a requirement. Do not build features, screens, or data for it; read it only when asked to work on the film.
- If code and a spec disagree, report it in one line. Do not silently change either.
- Guardrails must be enforced in code or architecture, never only in prompts. If A2A is claimed, the A2A wire protocol must actually be in use.

## Structure

```
README.md            product description, examples, and launch video
COURSEWORK.md        archived course README and Capability-to-Code Map
EXTERNAL_AGENTS.md   what a connected agent must implement
AI_LOG.md            interaction log (git-ignored)
docs/                brief, tech spec, deployment topology, launch video brief, EVALUATION.md, assignment/
  research/          one file per topic: facts with evidence (providers, experiment results)
schemas/             canonical formats and validation shared by coordinator and representatives
  validation.py      JSON Schema loading, reference resolution and document validation
  messages/          application message types
  persona-*.json     persona profile and preferences formats
shared/              implementation used by both services
  web_search.py      official Tavily MCP client, cache and source-grounded discovery
  models/catalog.py  provider definitions, model capabilities and role-specific model settings
  models/tool_calls.py provider tool-call parsing and terminal-output checks
coordinator/         Python/FastAPI service on Cloud Run (JSON API only)
  app/
    main.py          service startup and authenticated JSON endpoints
    api_models.py    validated HTTP request bodies
    views.py         read-only group and Home projections with explicit shared-field lists
    lifecycle.py     public group operations and common Firestore transaction helpers
    lifecycle_rules.py pure state-transition decisions, errors and lifecycle limits
    membership.py    group creation, joining, membership changes and departure history
    decisions.py     evaluations, exact owner decisions and freshness changes
    planning_transactions.py planning admission, budgets and fenced result completion
    research_transactions.py search authority and saved public evidence
    outbox.py        durable work claims, A2A delivery, retries and recovery
    planning_work.py execution of claimed planning and public-research work
    planning.py      saved strategy construction, dependencies and binding checks
    planner.py       proposal inputs, validation and stopping checks
    model_client.py  coordinator model calls and durable attempt accounting
    a2a_client.py    authenticated participant transport
  tests/
web/                 React app served by the representative service
  src/
    main.jsx         application startup, shell and screen selection
    context.js       signed-in account context; screens import this instead of main.jsx
    navigation.jsx   links and browser navigation
    hooks.js         shared data polling and planning-start context
    components/      controls, plans, decisions, research sources and inspector components
    screens/         person-facing screens
    styles.css       shared visual tokens and styles
representative/      default personal agent service (Python, LangGraph); one process hosts every account
  coordinator_client.py owner-authenticated coordinator HTTP client
  agent/
    loop.py          bounded tool execution and terminal-result checks
    intake.py        private group-setup conversation orchestration
    intake_drafts.py  owner-local transcripts and group-to-setup-chat links
    intake_updates.py deterministic sparse request updates, dates and price evidence
    intake_review.py readiness checks, missing facts and concise setup reviews
    intake_research.py bounded optional public discovery for a setup draft
    owner_chat.py    private-turn routing, execution and recovery
    owner_inputs.py  owner-supplied identities, local times and text interpretation
    owner_tools/     explicit calendar, note and rule tool definitions bound to one owner turn
    owner_writes.py  shared verified mutation path for chat and direct app edits
  models/            representative model calls and structured extraction
  a2a_adapter/       A2A server and restricted coordination worker
  disclosure/        group grants, projections, probing limits
  tools/             Nextcloud calendar and notes, preferences store
  chat/              the sign-in host and each owner's app API (serves web/dist)
  config/            the service config: app and A2A addresses, state directory, coordinator URL, models
  tests/
plugins/
  adk-agent/         connected test agent built with Google ADK (structured answers, owner chat)
  text-agent/        connected test agent that answers in text (a2a-sdk and one model call)
domains/plan.json    canonical request and proposal commitments for every activity (data only)
data/
  personas/<id>/     one fictional user: profile.json, preferences.json, calendar.ics, notes/*.md
infra/
  local/             local stack: Nextcloud, representatives, tunnels; seed and reset
  cloud/             Dockerfile, Cloud Run, Cloud Tasks, Firestore configuration
film/                launch film (Remotion); renders to film/out/, git-ignored
demo/                live-site demo: script.html, account seeding, reset between takes, Rob's sign-up helper; evidence and baseline stay in scratch/live-demo-setup/
experiments/         experiment scripts; results go in the tech spec's experiment table
evals/
  harness.py         creates groups from fixtures through the real API and drives them as simulated owners
  scenarios/         test fixtures only: a request, members, and expected outcome; never shown in the app
  attacks/           prompt-injection cases
  baselines/         single-planner comparisons
  results/           latest run output only
scratch/             git-ignored one-off scripts and output
.agents/skills/      project skills (Codex reads these; .claude/skills/ holds pointers for Claude Code)
```

- Ask before adding a top-level directory or a dependency.
- Any A2A agent that implements the participant contract (tech spec §10) can join a group. Code in `plugins/` uses only that contract and never imports from `coordinator/` or `representative/`.
- Model provider, model, and base URL come from configuration. Provider definitions live in `shared/models/`; provider calls stay in `representative/models/` and the coordinator's model client.
- Message and proposal-field formats are defined once in `schemas/`. Coordinator and representative code validate against them; they do not redefine them.
- `coordinator/` never imports from `representative/` and never receives raw personal records, owner chats, or data credentials.
- Every outgoing representative answer passes through `representative/disclosure/`. The coordination worker in `a2a_adapter/` has no owner-write tools.
- `domains/plan.json` is the single planning contract. Activity-specific requirements remain ordinary request content; the coordinator has no activity-specific branches or alternate planning implementation.
- `data/` holds fictional records only and is labeled as simulated.
- Personas are a shared pool of platform users. A persona holds only its own data; owner rules carry their applicability scope. Group membership and friendships live in the coordinator store and grants in each agent, created at run time; fixtures hold them for tests only.
- Persona calendars and fixture dates are written against the anchor week starting Monday 2030-01-07. The seed script and the harness shift them so the anchor week is the coming week.
- New personas use simple, common first names in the Alice, Bob, Carol, Dave style (id = lowercase first name, e.g. `alice`).
- Add personas with the `add-persona` skill (see Skills) or write them directly against the persona schemas.
- `evals/results/` keeps the latest run only; replace it rather than accumulating runs.

## Extending the code

- Add shared implementation to `shared/` only when both services use it. Keep canonical data definitions and validation in `schemas/`; do not create generic utility collections or duplicate a contract in a service.
- Coordinator endpoints authenticate, validate input and invoke an operation. Put read-only group and Home response assembly in `views.py`, preserving explicit shared-field lists and frozen departure views. HTTP body models belong in `api_models.py`; canonical application formats remain in `schemas/`.
- Put pure group-state decisions in `lifecycle_rules.py`. Put a state-changing operation in its membership, decisions, planning or research transaction module and expose it through `Lifecycle`. Use the facade's common helpers so transitions, events and outgoing work commit atomically. Preserve claim generations, semantic revisions, exact approvals and cumulative limits. Perform model and network calls outside transactions.
- The dispatcher owns work claims, delivery and retries. `planning_work.py` executes claimed planning and research and submits results through the fenced lifecycle operations. Add no alternate planner or activity-specific execution path.
- Extend group setup through the canonical contract and `schemas/requests.py`. Deterministic draft changes belong in `intake_updates.py`, readiness and review text in `intake_review.py`, private transcript persistence in `intake_drafts.py`, and optional discovery in `intake_research.py`. `Intake` orchestrates the conversation; it has no personal-write tools and does not bypass reviewed submission.
- Implement personal source access in `representative/tools/`. Put every mutation through `OwnerWrites`, including authoritative readback and revision checks. Define chat tools in the appropriate `agent/owner_tools/` family and preserve the router's read/write selection. Direct app edits use the same mutation path. Coordination and setup never receive those tools.
- Keep provider facts in `shared/models/catalog.py`, model routes in configuration, and request/response handling in each role's model adapter. Preserve role-specific output settings, fallback behavior and usage recording. Private owner traces stay local; coordinator attempts remain in Firestore.
- Screens import account context from `context.js`, data hooks from `hooks.js`, navigation from `navigation.jsx`, and reusable rendering from `components/`. Keep screen-specific behavior with its screen and visual tokens in `styles.css`; do not import a screen or shared context from the application entry point.
- Give key classes and functions concise docstrings where authority, input/output contracts, transaction boundaries or recovery guarantees need explanation. Do not document trivial helpers or narrate implementation line by line.
- Preserve persisted record formats during structural cleanup. A change to product behavior, permissions, privacy or a Decided contract follows the question rule below.

## Skills

- Skills live in `.agents/skills/<name>/SKILL.md`. `.claude/skills/<name>/SKILL.md` is a pointer to that file for Claude Code.
- `add-persona`: creates one fictional persona in `data/personas/` by interview or auto mode. Owner-invoked only.

## Scope

- Build only what was asked. Do not add features, reviewers, UI changes, evals, tests, or dependencies beyond the request.
- Do not pitch features. At most one line at the end of a report naming an idea; never implement it unprompted.
- Do not start the next task without being asked.
- Anything excluded or deferred in the brief stays out.

## Vocabulary and reporting

- Use only the terms defined in the brief and tech spec. Do not invent labels, IDs, tags, or process words.
- End each task with a plain-language report: what changed, the command or screen that shows it, and what is not done. No shorthand notation.
- Give times in Los Angeles time. State exactly what is running and what is not.

## Truthfulness

- Claim only what was run and inspected. A successful response or status code is not proof the result is correct; check the actual output.
- Look up current documentation for SDKs, protocols, and APIs (A2A version, framework interfaces) instead of relying on memory.
- Verify against real running agents, the real store, and real restarts. Fixtures are for repeatable unit checks only.
- Label simulated humans and simulated data as simulated. Never present them as real user validation.

## Code

- Smallest clean design that works, readable by an intern. No dead code, speculative abstraction, unused options, or comments that restate the code.
- Fix root causes in shared code. Never hardcode behavior to make a specific test or example pass.
- Write a test only for behavior that could break and matters. Never add tests to raise the passing count.
## UI

- The app looks and feels like a polished consumer planning app people would download (Partiful, Apple Invites, Airbnb trips, iMessage), not an internal tool or a demo. Desktop-first: designed for a laptop browser window with a top navigation bar; at phone width the same screens stack to one column.
- Visual tokens (type scale, palette, radii, shadows, spacing, motion) are defined once in `web/src/styles.css`. Screens use tokens, never ad hoc values. Light and dark themes both meet WCAG AA contrast.
- Speak in the person's terms. Never show protocol or internal state: proposal versions, verdict or blocker names, operation names, raw JSON, retry counts. Each status says what it means for the viewer ("Waiting on Bob", "You're in", "Doesn't work for Carol").
- A plan renders as an invite card: date and time large, then place, then people with avatars and their status. Changes from the previous plan are highlighted in place.
- Appeal comes from bold typography, flat confident color, and scale, not decoration. Every group has its own flat color and a name set large. Light mode washes the group page in that color and fills the next-up card, decision bar and agreed plan with it; dark mode keeps those surfaces neutral and shows the color in a date square beside the group's name and on Home. Every person has a consistent avatar color. No stock or fetched imagery.
- Representatives and the coordinator appear as secondary speakers, smaller and indented under their person; people are the headline. Group conversations use rounded bubbles without tails, with the viewer's own person and representative on the right.
- Status is words in context ("Bob approved", "Waiting on Dave"), colored only when it asks the viewer to act or signals a problem.
- Frame only surfaces that are objects (the plan, a dialog, a menu); everything else is laid out with spacing and plain dividers. Controls are at least 36 px tall (44 px at phone width).
- Copy is short and plain. One-line hints and inviting empty states are allowed where a first-time user needs them; no marketing copy, filler, or exclamation marks.
- Icons from one consistent SVG set, only for actions and navigation where they add meaning, always inline.
- The under-the-hood inspector (off by default, on for the local demo) is the only place model names, token counts, timings and raw A2A messages appear.
- No AI-isms: no anthropomorphic or "agent"-speak copy ("Your agent objects"), no typing dots, no sparkle motifs. Working state shows as a quiet progress cue.
- Must not appear (common AI design tells): eyebrow or uppercase letter-spaced labels above headings; dots or pills before status words; icons in tinted squares or circles; "A · B · C" meta strings; colored stripes on card or banner edges; rows of identical cards; gradients, glows, glass, orbs, or background patterns; bounce or overshoot easing; greeting heroes ("Good evening, Alice"); emoji; faint grey for content people need to read; trendy default fonts (Inter, Space Grotesk, Geist, Instrument Sans or Serif, Fraunces, Bricolage Grotesque).
- Motion is brief and purposeful (sheet and card transitions, state changes, a clear moment when a plan is agreed) and is disabled under `prefers-reduced-motion`, except the working spinner, which keeps rotating.
- Home provides free-form planning and broad starting actions, leads with what needs the viewer and upcoming plans, and never prescribes activity categories or requires a button before typing.
- A write in chat shows as a result row, not as model prose; replies are one or two sentences.

## Docs

- Allowed docs: the brief, `Agent_Coordination_Technical_Spec.md`, `README.md`, `COURSEWORK.md`, `docs/EVALUATION.md`, `docs/Deployment_Topology.md`, files in `docs/research/`, `PROCESS_LOG.md`, `EXTERNAL_AGENTS.md` (what a connected agent must implement), the launch video brief, `AI_LOG.md`, and `HANDOFF.md` (session handoff; keep it current, replace rather than append). Do not create other Markdown files, progress logs, handoff notes, or work trackers.
- `docs/research/` holds one file per topic with facts and their evidence. No plans, status, or task lists; update the topic's file rather than adding a new one.
- Write in the present tense about the current state. No references to earlier versions or history.
- Each fact lives in one file. No filler, importance claims, or rationale unless a decision cannot be understood without it.
- When a feature, guardrail, eval, or deployment detail changes, update its row in the README Capability-to-Code Map in the same commit.
- `PROCESS_LOG.md` belongs to Rylan Wade. Do not edit it.

## Interaction log

- `AI_LOG.md` (git-ignored) records interactions that change files, run experiments or evals, deploy, or settle a decision. Skip information-only questions.
- One short entry per interaction, appended at the end of the turn:

  ```
  ## YYYY-MM-DD HH:MM (LA) | tool, model | short title
  - Prompt: verbatim user prompt
  - Done: 1-4 bullets on what changed, what ran, and what it showed
  - Decided: decisions made or open questions, if any
  - Commit: hash, or none
  ```

- Keep an entry under about 10 lines. State facts; no narration.
- Append only, in a single append operation. Never rewrite, reorder, or summarize existing entries.
- Use the model name the runtime reports; otherwise omit it. Replace secrets and personal data with `[REDACTED]`.

## Git and safety

- Work in the current checkout and branch. Do not create branches or worktrees unless asked.
- Commit after each substantial, working block of work, not after every small change. Push or merge only when asked.
- Commit messages: a concise subject, then a body of 1-4 `-` bullets summarizing the changes.
- Never delete files, branches, or data without first listing what will be removed and getting approval.
- Secrets live only in `.env` (git-ignored). Never print, log, or commit them; `.env.example` holds placeholders only.
- Leave nothing behind: one-off containers run with `--rm`, and a script removes the test accounts, store projects and processes it creates once its evidence is saved.

## Session start: tunnels

- On the first message of a new session, before the task, run `powershell -NoProfile -File infra/local/up.ps1 -IfNeeded` from the repository root. Skip it when the message is information-only and needs no running stack.
- The script checks that each tunnel answers from the public internet. When all do, it changes nothing. When one does not (sleep, a network change), it restarts the tunnels, seeds accounts so the enrolled addresses are refreshed, and restarts the services.
- Do this without asking and without reporting it. Report only if the script fails, with its error.
- A successful restart writes `scratch/tunnels/last-started.json`: when the tunnels last started (Los Angeles time) and their addresses. Read it to learn how old the tunnels are; do not edit it.
- Run `up.ps1` without `-IfNeeded` only to force a restart. Never start or recreate Docker containers for this.

## Milestone demos

- Work one milestone of the tech spec at a time. Do not start the next one unasked.
- The owner runs every demo as a user, in the browser. Nothing is scripted or pre-seeded except accounts: the agent starts the services and seeds accounts only (`infra/local/seed.py`), never groups. The one exception is the guardrail demos (probing lockout and injection attacks), which run from the test or evaluation harness.
- To finish a milestone, set up its demo on the real system: start the services, seed the accounts, and give the owner the URLs, the steps to try, and what each step should show.
- The owner views, interacts, and gives feedback. Apply design changes from that feedback within the same milestone, then set the demo up again.
- A milestone is complete only after the owner has run its demo and accepted it.

## Deciding vs. asking

- Implementation details: decide, and state the choice in one line in the report.
- Product behavior, permissions, privacy, scope, a change to anything marked Decided in the tech spec, or resolving an Experiment: stop and ask one short question.
- If the same approach fails twice, stop and explain what was tried and what is blocking.

## Testing and review

- Reviews, simulated users, and new evaluation cases come from an isolated subagent given only the brief and tech spec, not the implementation or prior results.
- Prompt-injection tests run against the system's real attack surfaces and save their execution traces.
- Run backend checks against the separate Firestore emulator on `127.0.0.1:8086`; `8085` holds application data. Use `.venv\Scripts\python -m pytest coordinator/tests representative/tests evals/test_m5a_planning.py` with `FIRESTORE_EMULATOR_HOST` set. Run plug-in checks in their compatible environments and frontend checks with `npm test` and `npm run build` in `web/`.
- Validate structural changes through real application behavior as well as focused tests: private writes and authoritative readbacks, multi-turn setup, authenticated A2A checks, exact owner approval, and restart recovery when those paths change. Use isolated simulated accounts and store projects for scripted acceptance, retain the evidence in `scratch/`, and preserve the owner's existing records. Automated acceptance does not complete the owner's browser demo.
- Update the README Capability-to-Code Map when responsibilities move. Include every shared module in runtime source hashing, experiment fingerprints and the coordinator container build context. Check the container locally when its packaging changes; cloud deployment remains a separate task.

## Development setup

### Run locally

Requires Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22, and Docker. Commands below use PowerShell.

```powershell
git clone https://github.com/waderylan/wingman.ai.git
cd wingman.ai
Copy-Item .env.example .env
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/adk-agent/.venv
uv pip install --python plugins/adk-agent/.venv -r plugins/adk-agent/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/text-agent/.venv
uv pip install --python plugins/text-agent/.venv -r plugins/text-agent/requirements.txt pytest==9.2.0
Push-Location web
npm ci
npm run build
Pop-Location
```

Set `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `TAVILY_API_KEY`, `NEXTCLOUD_ADMIN_USER`, `NEXTCLOUD_ADMIN_PASSWORD`, and a long random `ENROLLMENT_TOKEN` in the ignored `.env`. Set `ALLOW_LOCAL_AGENT_URLS=1` for local development only.

```powershell
docker compose --env-file .env -f infra/local/compose.yaml up -d --build
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
.venv\Scripts\python infra\local\seed.py
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
powershell -NoProfile -File infra/local/run.ps1 -Action Status
```

Open `http://localhost:9200`. The local simulated accounts are `alice`, `bob`, `carol`, `dave`, and `erin`; their local password is their username. Seeding creates accounts and friendships, never prebuilt groups. A2A tunnel setup is in the [course documentation](COURSEWORK.md#run); install cloudflared and run `infra/local/up.ps1` before trying the complete multi-agent workflow.

### Recorded deployment status

the former Cloud Run demo and supporting queue, schedule, and images were removed after grading. There is no live public app. The deployment code and [recorded cloud acceptance](docs/EVALUATION.md#cloud-acceptance) remain available.

### Verification

Backend tests use a separate Firestore emulator on port **8086**; port **8085** holds application data.

```powershell
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8086"
.venv\Scripts\python -m pytest coordinator\tests representative\tests evals\test_m5a_planning.py evals\test_single_planner.py evals\test_commitments.py
plugins\adk-agent\.venv\Scripts\python -m pytest plugins\adk-agent\tests
.venv\Scripts\python -m pytest plugins\text-agent\tests
Push-Location web
npm test
npm run build
Pop-Location
```

The [full evaluation commands](COURSEWORK.md#tests-and-evaluation) call real providers and need the test services and credentials. Planning, tests, and recorded evaluation use fictional data. Agreement does not authorize purchases or bookings.

### Technical documentation

- [Project brief](docs/Agent_Coordination_Project_Brief.md)
- [Technical specification](docs/Agent_Coordination_Technical_Spec.md)
- [Connect an external agent](EXTERNAL_AGENTS.md)
- [Evaluation, attacks, baselines, and costs](docs/EVALUATION.md)
- [Deployment topology](docs/Deployment_Topology.md)
- [Original course README and capability-to-code map](COURSEWORK.md)
- [Assignment requirements](docs/assignment/Assignment_4_Description.md)
- [Launch film source](film/src/Film.jsx)
