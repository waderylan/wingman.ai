# Handoff

For the next agent session working with rwade (Rylan Wade) on this capstone. `AGENTS.md` and the tech spec still govern; this file covers the working relationship, current state, and open items that they don't.

## Your role

- You are the **coordinator**, not the builder. Run each milestone this way:
  1. Launch one Opus subagent (`general-purpose`, `model: opus`, background) with a self-contained brief.
  2. When it reports, review it yourself: run all test suites, scan for secrets and dates, check the diff for scope, and confirm git ignores state, `.env`, `.venv` and `dist`.
  3. For UI or other large work, also launch an **independent Opus reviewer** that does not edit, and relay its findings to the builder with `SendMessage`.
  4. Send fixes back to the same builder with `SendMessage`. Do not start a new agent for fixes.
  5. Commit yourself, then append an `AI_LOG.md` entry with the hash.
  6. Push only when rwade says so.
- Every builder brief tells the subagent:
  - Read `AGENTS.md`, the spec, the README, and the relevant `docs/research/` files.
  - Do not commit.
  - No dates.
  - Simulated owners are fine if labeled.
  - Leave the demo running and seeded.
  - Keep the final report SHORT.
- After committing, open the demo pages for rwade with `Start-Process` and give a short table of logins.
- Read passwords from `infra/local/state/<user>/credentials.json` (`owner_password`). They are fictional and local, so showing them to rwade is fine.

## How rwade wants answers

- Short bulleted lists, plain words, no filler. Address them as "rwade". Long reports confuse them ("there is so much text this is so confusing"). Lead with "did it work" and "what you need from me".
- Explain at the level asked; "tldr" or "like a hs freshman" means very short.
- **Never use dates or timelines.** Plan by milestone order only. A fixed deadline may be named when relevant: December 10, 2026, 11:59 p.m., no grace days.
- Give a recommendation, not a survey. Ask only for decisions that are truly theirs, and offer a recommended default.
- Commits: a subject plus 1–4 `-` bullets. Never a Claude co-author line.
- Never mark anything as "accepted by the owner" or approved unless rwade says so explicitly. The permission classifier blocks this.
- Names: simple first names (`alice`, `bob`, `carol`, `dave`) for personas and examples.
- UI taste (also in `AGENTS.md` Code):
  - Modern SaaS in the style of Linear, Stripe or Apple; intuitive without instructions.
  - No helper text, no emoji, no marketing copy.
  - Icons only when they carry meaning, from one SVG set (Lucide).

## Current state

| Milestone | State | Commit |
| --- | --- | --- |
| Research, env template | done | `a744073` |
| M1 Thin coordination | done locally; **Cloud Run not deployed** | `40f6a0e` |
| M2 Personal context (Nextcloud, owner chat) | done | `3d70633` |
| M3 Correctness (stale approvals, probing limits, resume) | done | `783e7a2` |
| M4 Generality (alice/bob/carol + dave ADK agent, study-session domain) | done | `65147c9` |
| M5 Product UI | committed; **not pushed; waiting for rwade's design feedback** | `c78e544` |
| M6 Evaluation | not started | — |
| M7 Submission | not started | — |

- `origin/main` is at `65147c9`. Push M5 when rwade says to.
- E1–E3 were accepted by rwade. E4–E6 results are recorded in spec §16 but **not yet accepted**.

## Running locally

- **Docker:** `local-firestore-1` (127.0.0.1:8085) and `local-nextcloud-1` (127.0.0.1:8080).
- **Coordinator:** port **8010**. rwade's other project, Kessel Gateway, holds 8000; never stop it.
  - Start: `$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"; .venv\Scripts\python -m uvicorn coordinator.app.main:app --port 8010`
- **Representatives:** `python -m representative --config representative\config\<alice|bob|carol>.json`.
  - A2A ports: 9101–9103.
  - Owner pages: `http://<name>.localhost:9201-9203`.
- **ADK agent (dave):** `plugins/adk-agent/`, with its own `.venv`, on port 9104. Dave has no owner page; he signs in on the group page or uses `seed.py decide --as dave`.
- **Seed, start and ask:** `infra/local/seed.py seed|start|ask|resume|decide --scenario evals\scenarios\<id>.json`. Seeding issues new passwords and recreates the Nextcloud users.
- **Current demo:** `study-session-m4`, seeded in Draft; group page http://127.0.0.1:8010/groups/study-session-m4.
- **Tests:**
  - `.venv\Scripts\python -m pytest representative\tests` (37)
  - With `FIRESTORE_EMULATOR_HOST`: `pytest coordinator\tests` (16)
  - `plugins\adk-agent`: `.venv\Scripts\python -m pytest tests` (2)
  - `web`: `npm test` (6)

## Open items, in recommended order

1. **Wait for rwade's M5 feedback**, then iterate on the UI with the same builder.
2. **The chat model is fragile.** Twice, a small change to the owner-chat system prompt made it save events as free time. Fix this in code, not in the prompt: a strict tool schema, or a check that new events are busy unless the owner says otherwise.
3. **Domain-scoped chat tools.** The chat model filed a study-session fee limit under weekend-trip's `cost_per_person_usd`. Offer only the fields of the domains the owner is in, or ask which plan the change is for.
4. **E5 and E6 have not been rerun** since the move to port 8010 and the field-label change.
5. **Cloud deployment** (part of M1's goal, required by the assignment):
   - Needs from rwade: a GCP project ID with billing.
   - Steps: fill in `.env`, run `infra/cloud/deploy.sh`, then set up a tunnel (Tailscale Funnel) for the representatives.
   - Things to verify (E1 unknowns):
     - Funnel passes the `Authorization` header through.
     - The Cloud Tasks OIDC audience is accepted (`verify_cloud_task` has never been run).
   - `seed.py` refuses to run against non-emulator Firestore, so real seeding needs a path.
6. **Smaller gaps:**
   - No rate limit on sign-in.
   - The coordinator→representative token is stored in plain text in Firestore; documented in the README auth row.
   - Dave has no owner page.
   - A stray `plugins/adk-agent/.gitkeep`.
7. **Then M6 (Evaluation), then M7 (Submission)**, per spec §17.

## Pitfalls already hit

- **Windows `localhost`:** about 5 s per request from Python. Use 127.0.0.1 server-to-server. Python can't resolve `*.localhost`, so scripts send a Host header.
- **NIM:** pace at 40 requests per minute or less. Nemotron needs `enable_thinking: false`; see `docs/research/providers.md`.
- **Firestore emulator:** contention showed up as transaction lock timeouts. The outbox lease bug behind it is fixed in M5.
- **Nextcloud admin calls** need a 60 s timeout.
- **`AI_LOG.md` edits:** never use a global `sed` for the `Commit:` line. It once overwrote earlier entries.
- **Background processes:** started with `nohup` or `Start-Process`, they survive the shell; stop them by port (`Get-NetTCPConnection -LocalPort <p>`).

## Where things are

- Rules: `AGENTS.md` (`CLAUDE.md` imports it).
- Spec: `docs/Agent_Coordination_Technical_Spec.md`. §16 holds the experiments and results; §17 holds the milestones.
- Course context for rwade: `docs/Deployment_Topology.md` (why this is an alternative topology).
- Assignment: `docs/assignment/`.
- Research: `docs/research/`.
- Interaction history: `AI_LOG.md`, git-ignored and local only.
- Scratch, screenshots and logs: `scratch/`, git-ignored. M5 screenshots are in `scratch/m5/`.
- Memory, outside the repo: `~/.claude/projects/C--Users-Rylan-Wade-Desktop-CS599-AAI/memory/`, holding the no-dates, simple-names and UI-style notes.
