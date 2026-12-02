# AGENTS.md

CSCI 599 Capstone (Assignment 4): a system where people's personal AI agents coordinate toward a shared group decision, each within its owner's permissions.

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
README.md            setup, run, deploy, Capability-to-Code Map
EXTERNAL_AGENTS.md   what a connected agent must implement
AI_LOG.md            interaction log (git-ignored)
docs/                brief, tech spec, deployment topology, launch video brief, EVALUATION.md, assignment/
  research/          one file per topic: facts with evidence (providers, experiment results)
schemas/             JSON Schemas and proposal validation shared by coordinator and representatives
  messages/          application message types
  persona-*.json     persona profile and preferences formats
shared/              implementation used by both services: public search and model/provider catalog
coordinator/         Python/FastAPI service on Cloud Run (JSON API only)
  app/               API, A2A client, lifecycle, request and proposal checks, planner and its model client, outbox
  tests/
web/                 React app for each person, served by that person's representative
representative/      default personal agent service (Python, LangGraph); one process hosts every account
  agent/             LangGraph loop, owner path and coordination path
  models/            provider-agnostic model client and tool-call normalization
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

- Allowed docs: the brief, `Agent_Coordination_Technical_Spec.md`, `README.md`, `docs/EVALUATION.md`, `docs/Deployment_Topology.md`, files in `docs/research/`, `PROCESS_LOG.md`, `EXTERNAL_AGENTS.md` (what a connected agent must implement), the launch video brief, `AI_LOG.md`, and `HANDOFF.md` (session handoff; keep it current, replace rather than append). Do not create other Markdown files, progress logs, handoff notes, or work trackers.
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
