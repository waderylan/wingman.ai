# Handoff

`AGENTS.md`, the [brief](docs/Agent_Coordination_Project_Brief.md), [technical spec](docs/Agent_Coordination_Technical_Spec.md), and [assignment](docs/assignment/Assignment_4_Description.md) govern this repository. Address the owner as rwade; use short direct bullets.

## Working rules

- Work in the current checkout on main. Commit working blocks; push only when asked. No new branches or worktrees.
- rwade authorizes Codex native GPT-6.1 Sol high subagents. Do not use the design-taste-frontend skill. Reviews use fresh isolated context, product requirements and ordinary goals, without implementation or prior results.
- The required review order is functional fixes, independent design review, design corrections, then a fresh simulated-user review last.
- Start services hidden and browsers headless. Never touch port 8000, which belongs to another project.
- No owner records or groups are reset or seeded. The owner runs and accepts the milestone demo; simulated reviews do not count as acceptance. Do not edit PROCESS_LOG.md or the launch-video brief.

## Current work

- M1-M4 run locally. M5's connected owner apps and shared coordination workflow are implemented; owner acceptance remains pending. Current behavior and boundaries live in the technical spec and README Capability-to-Code Map.
- The requested eight improvements cover shared questions/corrections, private Chat group context, conversational request edits, practical shared explanations, useful Home summaries, real agreed calendar commitments, private source explanations, and natural Rules entry.
- Functional integration and independent design corrections are complete. The fresh final simulated-user reviewer completes dinner creation, reviewed correction, exact-term approvals, Agreed Calendar links, private Chat and Rules. Its date and note defects are fixed and browser-verified; original failures remain recorded.
- Design review: `scratch/connected-ux/design-review/feedback.json`. Its material fixes cover mobile composer and approval access, event status controls, edit identity, blocked-plan hierarchy and repeated notices. Browser verification: `scratch/connected-ux/ui-fixes-verification.json`, `fixed-*.png`.
- Earlier simulated reviews and real model replays remain in `scratch/connected-ux/`; recorded failures are retained as evidence. The interrupted third and earlier partial final reviewers are not the final fresh review.
- The connected UX work is complete in the current commit. No push is requested. No further implementation starts without rwade's next request.

## Verification

- Coordinator and representative suite: 182 passed, zero skipped; `scratch/connected-ux/final-tests.xml`. ADK plug-in: 8 passed. Web: 23 passed; production build passes. No dependencies added.
- Final fresh simulated-user report: `scratch/connected-ux/post-design-mock/feedback.json`. Date regression passes in `followup.json`; the named note's exact title, full body, result link and reload persistence pass in `note-followup-final.json`. These are simulated observations with fictional accounts, not owner acceptance.
- Real configured-model replays cover typed conversational corrections, explicit timezone conversion, recorded approval status, scoped natural rules, and subjective note applicability. Evidence: `scratch/connected-ux/final-functional-fixes/verified.json` and neighboring replay directories. Subjective note and text-rule meaning remains model-evaluated.
- Real Nextcloud verification finds one linked event per Alice/Bob for the isolated agreed dinner, at the exact approved instants: `scratch/connected-ux/real-nextcloud-commitments.json`. Fixed-offset writes serialize in UTC and conditional updates compare equivalent instants.
- A real restart retains recorded shared messages and human decisions across six main/isolated groups: `scratch/connected-ux/persistence-after.json`. Coordinator privacy scan finds no matches for five private note passages across 259 isolated documents including model-call records: `privacy-scan.json`.
- Main app authentication and existing group states are inspected in `scratch/connected-ux/final-service-status.json`; the final simulated dinner remains Agreed after the representative restart. No owner decisions are fabricated.
- Physical mobile keyboard behavior, new M6 evaluation/baselines and complete injection-trace deliverables, cloud deployment, and owner milestone acceptance remain unverified or deferred.

## Running locally

- Main Firestore emulator: 127.0.0.1:8085; Nextcloud: 127.0.0.1:8080. Keep both running; stopping the in-memory emulator loses coordinator state.
- Main coordinator: 127.0.0.1:8010, emulator project `demo-capstone`. Before starting it explicitly set `FIRESTORE_EMULATOR_HOST=127.0.0.1:8085` and `GCP_PROJECT_ID=demo-capstone`; `.env` alone does not select the emulator.
- Main apps: http://alice.localhost:9201, http://bob.localhost:9202, http://carol.localhost:9203, http://dave.localhost:9204. Simulated passwords are lowercase first names. A2A ports9101-9104. All four apps/agents and the coordinator run with the current functional sources and production UI.
- Main owner groups: `dinner-69b7d0b2` is Blocked v2; `dinner-405309c7` is AwaitingOwners v2. Owner states and recorded decisions survive restarts.
- Earlier isolated review stack is stopped: coordinator8025, apps9321-9324, A2A9221-9224, project `ux-20261125094416`; manifest/config/state in `scratch/connected-ux/verification/`. Existing simulated review groups remain intact.
- Fresh final mock stack is stopped: coordinator8045, apps9341-9344, A2A9241-9244, project `uxmock-20261125110221`; manifest/config/state in `scratch/connected-ux/final-mock/`. The reviewer creates its own groups through the UI after accounts-only seeding. Its records and reports remain intact.
- All isolated review services and review browsers are stopped. Main services remain running. Test accounts and directories are preserved.
- Latest service logs are under `scratch/connected-ux/` and the corresponding isolated-stack directories. Port9521 and the earlier isolated9152 service are stopped. Nothing is deployed to cloud.

## Remaining scope

- Follow the planning-with-self-correction priority in technical spec section 17. This note records the requested focus; implementation and evaluation work are not started by this documentation change.
- The owner can review the main apps and run the browser demo in README; existing groups and owner decisions remain intact.
- Automatic learning is deferred; owner-confirmed improvement ideas are in the explicitly requested `docs/Improvement_Ideas.md`.
- M6 fair baselines and real injection traces, M7 submission work, cloud billing/tunnels/deployment, and owner acceptance remain separate work. Do not start them unasked.
