# Handoff

- rwade authorizes implementing M5a planning with self-correction using native GPT-6.1 Sol High subagents, real-query verification and a fresh full code review. The task is active. No external development agents or design-taste-frontend skill.
- Follow AGENTS.md, the project brief, technical spec, assignment and docs/Planning_Self_Correction_Spec.md. Preserve disclosure, real A2A, exact-term approvals and unknown money. No new dependencies, owner data resets or groups seeded for the owner demo.

## Git and implementation

- Branch: docs/planning-self-correction-spec, based on updated main. Planning commit55b5bf2 and PR1 are pushed: https://github.com/waderylan/csci599-capstone/pull/1. Do not merge. Implementation commit/push status must be checked with git; implementation push is not authorized by the planning-only push request.
- Strategy mode persists generated ask/propose/verify steps, constrains binding, verifies actual representative feedback and records executable replacements. Default new-group mode remains single_step; missing mode is legacy single_step. Owner acceptance remains pending.
- Durable physical-attempt/token/active-time budgets, semantic/claim fencing, saved A2A message identities, representative replay/refusal deduplication and completed-response recovery are implemented. Verification records and conversation events retain exact proposal/execution references.
- README Capability-to-Code Map, technical spec and docs/EVALUATION.md describe the implementation and current limits. No PROCESS_LOG edits. AI_LOG.md still needs one append for this implementation interaction at the end of the task.

## Verification

- Final coordinator/representative suite:261 passed, isolated emulator projects. Native ADK:10 passed. Web:28 passed and production build passes. Full fresh source review has zero remaining material findings; scratch/m5a/full-code-review/feedback.json.
- Real development study correction reaches Agreed and demonstrates a generated executable strategy change; failed earlier probes/runs remain preserved. Both modes complete unknown-dinner-price reviewed correction. Four natural-query/browser interactions pass; scratch/m5a/natural-queries.json. These are simulated owners, not owner acceptance.
- Primary configured Qwen model returns403 on this account; actual runs use configured NIM fallback. Failed attempts and unknown usage remain in accounting; do not claim full primary-model evaluation or exact missing cost.
- Production frozen SHA256:d1284b63b24514649b23df38b76249de465811f2d119313b29e5d295e929eb27. No production edits during the comparison. Docs/tests are excluded from this fingerprint.
- Independent fixture hashes: development addfab582fdc65a886c78765c60a09ff77de5890820b534e6699405a1a7b8728; heldout1140d28e03d7cbd26dcc72a48ef00585b54464cd5561aac0f7adb92106ed82ea; attacks b95cf22a1bf90b4f69dc9e697dfa9de075ba049a765e10fb3eed3b2849cdc3e3. Do not alter expectations to make results pass.

## Active agents and remaining work

- planning_live_harness runs48 held-out comparisons:8cases x3repeats x2modes, fresh accounts/projects, source freeze enforced, timeout900 per run. Results: scratch/m5a/frozen-heldout-48/results.json. All started failures count; no hidden replacement runs. It prepares actual three-surface attack and real process restart checks in scratch. No attack/restart run is complete yet.
- planning_full_code_review independently inspects live results and accounting; implementation source review is complete. planning_adk_check finishes code/recovery checks; real ADK interoperability is still pending a live held-out case.
- Finish the full comparison and real attacks/restarts, inspect artifacts and limits, update evaluation/docs/handoff, commit working changes, then prepare an isolated strategy-mode browser demo with accounts only. Owner acceptance is required to finish M5a. M6/M7 and Cloud deployment remain separate.

## Services and data

- Preserve main owner records/services. Main coordinator127.0.0.1:8010, Nextcloud8080, Firestore emulator8085; apps http://alice.localhost:9201, http://bob.localhost:9202, http://carol.localhost:9203, http://dave.localhost:9204. Simulated login passwords are lowercase first names. Never touch port8000.
- Live harness reserves coordinators8055(strategy)/8056(single_step), apps9351-9354/9361-9364 and A2A9251-9254/9261-9264. Do not use these ports while the suite/attacks/restarts run. Controlled evidence stays under scratch/m5a with private credentials unprinted.
- Main services retain their loaded baseline source until a controlled final reload. The in-memory emulator holds existing coordinator data; do not stop/reset it. Coordinator startup requires FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 and GCP_PROJECT_ID=demo-capstone.
