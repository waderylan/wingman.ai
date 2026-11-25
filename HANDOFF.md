# Handoff

`AGENTS.md`, the project brief, technical spec, and assignment govern this repository. Address the owner as rwade; use short technical bullets. Rylan Wade is the external name.

## Working rules

- Work directly in the current checkout and branch. Use an isolated reviewer given only the brief and spec for reviews and simulated-owner checks.
- The consumer overhaul is one commit. Push only when rwade asks.
- Start background services hidden and use headless browsers. Never touch port 8000; it belongs to another project.
- The owner runs the milestone demo in the browser. Automated simulated-owner checks do not count as owner acceptance.
- Keep the project brief and launch video brief unchanged unless rwade asks to edit them.

## Current state

- M1?M4 run locally. M5 includes the consumer app, user-created groups, and coordinator planner; owner demo and acceptance remain pending.
- The overhaul and review fixes pass regression checks and live simulated-owner verification; the overhaul is committed locally; owner demo and acceptance remain pending.
- Local checks: representative 50 passed; coordinator 34 passed against the Firestore emulator; ADK plug-in 4 passed in its own environment; frontend 7 passed and production build passes.
- Review fixes cover ambiguous chat rule scoping, explicit tentative events, owner-local times, proposal type versus local grant, complete typed proposals against trusted local fields, pending membership publication and restart retry, current-grant disclosure, concurrent probing, first-poll context checks, planner asks and timeout, note autosave flush, sign-in limits, and the approved UI cleanup.
- Live simulated-owner checks cover four-member groups created by form and by chat to Agreed, an approval across a coordinator restart, a must-have confirmation across a representative restart, note flush on navigation, owner-local calendar create/update with a Tokyo browser, and real A2A rejection of omitted/renamed fees by the default and ADK participants. Screenshots cover 24 desktop/mobile, light/dark cases.
- Full experiment tables are in spec section 16. E1 and E2 are not rerun; the review-fix checks do not replace E3?E8 experiment runs or owner acceptance.

## Local services and checks

- Docker: `local-firestore-1` on 8085; `local-nextcloud-1` on 8080.
- Coordinator: 8010; start with `--env-file .env` for planner credentials.
- Apps: http://alice.localhost:9201, http://bob.localhost:9202, http://carol.localhost:9203, http://dave.localhost:9204. Each simulated account password is its first name in lowercase.
- A2A: 9101?9104. Only the owner's app is shown in the browser.
- Tests: `.venv/Scripts/python -m pytest representative/tests`; set `FIRESTORE_EMULATOR_HOST=127.0.0.1:8085` for `coordinator/tests`; use `plugins/adk-agent/.venv/Scripts/python -m pytest plugins/adk-agent/tests`; in `web`, `npm test` and `npm run build`.
- Existing headless browser environment: `scratch/overhaul/pw/Scripts/python.exe`, Playwright with installed Chrome.
- Verification artifacts: `scratch/codex-review/`. Separate verification services on 8020, 9121?9124, and 9221?9224 are stopped. Their separate emulator project and artifacts remain in `scratch/codex-verification/`; the main demo remains on 8010/9201?9204 with zero groups.
- Account seed: `infra/local/seed.py`. It resets local state, emulator documents, and simulated Nextcloud accounts; do not run it over existing work without authorization.

## Open work

- The local coordinator, four personal apps, Nextcloud, and Firestore emulator run with current code. No test services run. Give rwade the README browser demo. M5 is not accepted until rwade runs it and accepts it.
- Owner-held brief conflicts: planner-generated options; fixed supported types and unanimous agreement; auto-join rather than reviewing scope before joining; no custom type; leave/revoke story remains unimplemented. The launch-video framing also refers to a coordinator interface.
- Cloud deployment is not run. Deployment configuration includes Nebius and NIM routes with separate Secret Manager secrets. GCP billing/project setup and tunnels remain necessary.
- Dave has no durable local approval graph. His committed decisions live in the coordinator, and his in-flight A2A tasks are in memory.
- One simulated calendar verification event remains in Alice's Nextcloud calendar in 2031; the note used for autosave verification is restored exactly.
- New-group chat can add optional values the organizer did not mention; the organizer reviews the form before Create.
- Sign-in windows are process-local. Coordinator-to-representative tokens are stored in plaintext in the local Firestore model.
- E7 baseline evaluation, M6 evaluation deliverables, and M7 submission are not started. Do not start them without being asked.
