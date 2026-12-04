# Handoff

## Current task

- `main` holds the evaluation suite, the fixes for the v1 failures, the v2 evaluation run, the repository-engineering repairs and the deployment specification.
- `docs/EVALUATION.md` reports v2 and the repository engineering verification. `evals/results/v2/failures.md` lists the v2 failures and what to fix. v1's cases, results and failure list stay in `evals/scenarios/suite/` and `evals/results/`.
- `docs/research/repository-engineering-audit.md` maps each repository-engineering repair to its checks.
- v2 run: 141 frozen cases in `evals/scenarios/suite/v2/`, run with `evals/run.py --run v2` against product source identical to `9dfddbc`. It predates the repository-engineering repairs. Local evidence is in `scratch/suite-v2/`.

## Environment

- Containers: `local-nextcloud-1` (8080), application Firestore `local-firestore-1` (8085), test Firestore `test-firestore-8086` (8086). Recreating the Firestore emulator erases its records.
- The `local-nextcloud-1` container has `opcache.jit=off` in `/usr/local/etc/php/conf.d/zz-eval-nojit.ini`; without it, account creation through Nextcloud's web API fails. It is not in `infra/local/` and is lost if the container is recreated.

## Separate evidence

- v2 failures 1 to 3 (setup-chat duration check, note-only time limits, repeated objected option) are the largest open items.
- `evals/scenarios/planning/commitments.json` defines no v2 cases, so a new v2 planning run does not pass its descriptive check.
- Descriptive checks use bounded supported clauses. Unsupported language and conflicting frozen expectations remain unresolved.
- Shared quota enforcement covers compatible trusted clients configured for one authority.
- A complete fresh benchmark, owner browser acceptance, cloud deployment and submission artifacts remain.
- `docs/EVALUATION_RERUN.md` is not one of the allowed docs; it awaits the owner's decision to remove it.
