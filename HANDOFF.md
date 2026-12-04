# Handoff

## Current task

- Branch `eval-fixes` (pull request 14, stacked on `eval-suite`) holds the fixes for the v1 evaluation failures and the v2 evaluation run that measures them.
- `docs/EVALUATION.md` reports v2 in the present tense, with a section on each v1 fix and its measured effect. `evals/results/v2/failures.md` lists the v2 failures and what to fix. v1's cases, results and failure list stay in `evals/scenarios/suite/` and `evals/results/`.

## v2 run

- Cases: 141 new frozen cases in `evals/scenarios/suite/v2/`, written by six isolated, differently seeded subagents; hashes and seeds in `frozen.json`. The attack file is unchanged.
- Run on 2026-12-04, 00:21 to 02:12 Los Angeles time, with `evals/run.py --run v2`. Product source is identical to `9dfddbc`. Lane logs, stacks and authoring files are in `scratch/suite-v2/`; planning store snapshots are `scratch/m5a/1204002148-*` (Nebius first) and `scratch/m5a/1204011533-*` (NIM first).
- Results: planning 37 of 48 (Nebius first) and 38 of 48 (NIM first); baselines 2 and 32 of 39 against the product's 31; setup chat 24 of 32; private chat 28 of 30; account setup 9 of 10; search 16 of 17; firmness 171 of 180; injection 3 of 3; features 46 of 46. Nebius spend $5.66.

## Environment

- The local `local-nextcloud-1` container has `opcache.jit=off` in `/usr/local/etc/php/conf.d/zz-eval-nojit.ini`; without it, account creation through Nextcloud's web API fails. It is not in `infra/local/` and is lost if the container is recreated.
- No evaluation services are running. The containers `local-firestore-1` (8085), `test-firestore-8086` and `local-nextcloud-1` are running.

## Outstanding

- v2 failures 1 to 3 (setup-chat duration check, note-only time limits, repeated objected option) are the largest open items.
- `docs/EVALUATION_RERUN.md` is not one of the allowed docs; it awaits the owner's decision to remove it.
- Owner browser acceptance and cloud deployment remain separate work.
