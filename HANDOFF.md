# Handoff

## Task and authorization

- Implement a consumer Home with free typing and broad planning, ideas and current-plan actions, backed by the existing conversations. Public frontend skills and isolated frontend/integration/acceptance subagents are explicitly authorized. Arbitrary activities use the one generic planning contract.
- Work in the current checkout, `main`. Git is authoritative for commit and publication: `git status --short --branch`, `git rev-parse HEAD`, and `git log -1 --format=full`. This task includes a tested local commit; no new branch, push or PR is requested for this block. Earlier planning/search PR work is merged into main.
- Read AGENTS and its three canonical requirements. Address rwade in short bullets. Preserve data and failures; do not edit PROCESS_LOG, reset stores or expose credentials. Secrets stay in ignored `.env`.

## Current implementation

- The brief/spec own behavior; README owns setup and the capability map. Home supports free input, Plan with friends, Find ideas, Check my plans, resume drafts and priority owner actions. Existing typography, icons, light/dark colors and control geometry remain canonical.
- Owner-local opening questions and their purpose persist without a model call. Separate opaque handoffs and stable operation IDs carry first messages once into the real intake. Unsent composer text, separate conversations and newer Form edits survive navigation/reload. No user text goes into query strings.
- Idea responses require an answer or necessary clarification in the actual structured schema; useful prose remains visible alongside factual updates. Suggestions remain unselected. Shared request helpers enforce context refresh and title policy for setup and group corrections. Automatic names derive from Activity; explicit renames change custom names. Existing privacy, permission and exact approval paths apply.
- Current-plan starts use code-selected owner-accessible records without model, research or owner-write tools. Their pending recovery tolerates temporary coordinator unavailability. ADK stays on its participant-contract path.
- Frontend Design and Web Design Guidelines are installed globally as reviewed pinned text packages. `docs/research/frontend.md` owns sources, pins and safety facts. No application dependency is added for the skills; no executable skill payload or install hook is used.

## Verification and evidence

- `docs/EVALUATION.md` owns results and limits; `evals/results/conversations.json` is the sanitized current consumer-flow result. Latest backend/evaluation run passes 538 tests plus seven subtests in 73.17 seconds. ADK passes 20 with one existing Starlette/httpx deprecation warning. Web passes 37 and production build succeeds. Compileall and diff checks pass.
- `scratch/consumer-ui-acceptance/frozen.json` freezes four independently generated novel cases before implementation inspection. Initial source `b2cc87a77df2` has three passes and one ideas failure. Preserve all failed replays and two pre-input harness errors. No pooled final-source reliability rate is justified.
- Final source `f81a41b4e31c117525ccdf0700363e01d241e0e63d2539e359a5c66db35b81f4` passes the exposed quilt ideas/cap correction and origami Form/reload/clock correction core checks. Server JSONL readback matches returned fields; fixed opening uses zero model calls; groups 17 and approvals one are unchanged. Mobile light/dark, keyboard focus and desktop/populated layouts are inspected. See `naming-policy-final/summary.json` and `home-visual/` under that evidence directory.
- Remaining limitation: generated suggestions can imply affordability without verified costs. Actual money remains cap-only; there is no stored price, selected idea, purchase or approval. Human acceptance, general reliability and provider wire-payload capture are not established.
- `accounting-correction.json` supersedes raw journal-row call-count errors without rewriting originals. Initial cases use nine physical calls/226,739 tokens; final recovery four/26,995. Captured acceptance phases total 33 completed calls/377,438 tokens across sources. Model-attempt durations are not full-task latency. `scratch/generic/usage-summary.json` separately covers selected projects across lifetimes with failed/unknown usage, not just this UI.
- Prior agreement, replan, injection, privacy and source-control measurements retain their own source identities in EVALUATION and `evals/results/m5a-planning.json`. They are not rerun agreement claims for the consumer Home source.

## Local runtime and remaining acceptance

- `scratch/generic/final-health.json` records all 21 services at the tested source. Main coordinator 8010/apps 9201–9204 and owner-demo 8055/apps 9351–9354 each have zero groups. Generic 8056/apps 9361–9363 retains 17 groups; security 8075/apps 9471–9473 retains three; development recovery 8066/apps 9481–9482 retains one Agreed group. Query each `/health` or `/api/hello` runtime to distinguish commit revision from source fingerprint.
- Main Alice is `http://alice.localhost:9201`. Nextcloud uses 8080; Firestore uses 8085, with the separate test emulator on 8086. Old development 8065 and the superseded security stack are stopped; data remains preserved. No cloud deployment is claimed.
- Verified process helpers under `scratch/generic/` control retained services without resetting records. Preserve calendars, notes, identities, grants, drafts and agreements. Owner browser acceptance is pending; a simulated owner does not complete a milestone.
