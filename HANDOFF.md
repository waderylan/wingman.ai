# Handoff

## Current task

- Branch: `fix/repository-engineering`. Worktree: `C:/Users/Rylan Wade/.codex/worktrees/1e1f/Capstone`.
- `eval-suite` and `eval-fixes` are merged. The twelve repository-engineering findings have code, regression checks and independent review. The open finding list is empty; [engineering verification](docs/research/repository-engineering-audit.md) owns its evidence map.
- PR #12 uses its existing remote head `docs/repository-engineering-audit`; the renamed branch and that compatibility head contain the same work. No merge into `main` is performed.
- Runtime verification code is `19f047f`. Documentation owns present behavior; interaction details stay in ignored `AI_LOG.md`. `PROCESS_LOG.md` is untouched.

## Verification

- Backend and evaluation: 1,004 tests and 7 subtests pass on Firestore `127.0.0.1:8086`.
- Plug-ins: 31 ADK tests and 13 text-agent tests pass. Web: 86 tests and production build pass.
- Real-service exposed checks: 28 of 28 pass with simulated owners, real configured models, authenticated A2A, Firestore, Nextcloud, exact approvals, private writes and service restarts.
- The coordinator container builds and starts against the separate test emulator. Health is ready, owner authentication is enforced, and quota/sync APIs are present.
- [Evaluation](docs/EVALUATION.md#repository-engineering-verification) owns detailed counts, limits and source attribution. Local evidence is in `scratch/repository-engineering/`.

## Running state

- Nextcloud `local-nextcloud-1` on 8080, application Firestore `local-firestore-1` on 8085, and separate test Firestore `test-firestore-8086` on 8086 are running.
- Project application listeners on 8010, 9200, 9100, 9104 and 9105 are absent at the final check. Other agents' application services are not restarted by this task.
- Isolated validation listeners on 18110, 11420, 11421 and 11422 are stopped. `capstone-repository-engineering-check-20261204` on 18018 is stopped. The image, container and simulated records are retained; no user data is removed.
- Retained live project: `suite-1203235947-b8fb2e`. Its manifest is `scratch/suite/stacks/1203235946-f685-repository-engineering/manifest.json`.

## Separate evidence

- A complete fresh benchmark, owner browser acceptance, Cloud Run deployment and submission artifacts remain outside this repair task.
- Descriptive checks use bounded supported clauses. Unsupported language and conflicting frozen expectations remain unresolved; original fixture bytes, hashes and recorded scores are preserved.
- Shared quota enforcement covers compatible trusted clients configured for one authority. Independent external agents and older unconfigured clients remain outside that bound.
