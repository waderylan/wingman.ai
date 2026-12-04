# Evaluation rerun

[Failures and fixes](../evals/results/failures.md) records scenario-specific results at their recorded source. Current engineering checks and live mechanism evidence are in [Evaluation](EVALUATION.md#repository-engineering-verification). A complete suite measurement on fresh frozen cases is not present. The existing cases are exposed regression inputs. The requirements below govern that separate measurement; they do not describe open repository-engineering findings.

## 1. Decide first

| Decision | Why it matters for the rerun |
| --- | --- |
| Search calls carry a typed local flag, so code refuses a local search without an area (failure 10) | Today only the instructions ask for an area; ws-06-type cases measure the model, not a guarantee |
| Research runs with reasoning off (failure 10) | Research still hits the 8,192-token output cap because reasoning fills it; a rerun before deciding measures code that will change |

## 2. Update the evaluation suite

| Change | Where | Reason |
| --- | --- | --- |
| Send the `draft_id` when the harness repeats a failed setup turn | `evals/suite/conversation.py`, `post()` | The repeat starts a new draft instead of retrying the same one (seen in ws-11) |
| A firmly worded preference expects a confirmation, not a direct save | ch-19 expectation, and any new case like it | Firm words ("never", "must") always need the owner's confirmation by decision |
| A setup turn with web search on may search | ws-11 expectation, and any new case like it | The specification authorizes discovery whenever search is on; the case expects zero calls |
| Add checks for the new behavior | planning: an entered price clears a stale "unconfirmed" note, at the coordinator and at each member; chat: a rule about someone else is not offered; setup: a go-ahead with an optional question open creates the group; search: a clarification without "?" is accepted | These fixes have unit tests only |
| Drop the planning seed's own retry loop, or keep it and note it | `experiments/m5a_planning.py`, `seed_event` | Nextcloud writes now retry in the product; the seed loop multiplies attempts (no duplicates, since every write is conditional) |
| Write a new frozen case set for every section | `evals/scenarios/suite/`, `evals/firmness/`, `frozen.json` | An isolated subagent given only the brief, technical specification and case format writes them; hashes are committed before any run |

## 3. Rerun

Restart the local stack first with `powershell -NoProfile -File infra/local/up.ps1`. Do not use `docker compose up`; it erases the in-memory stores.

| Run | Command | Purpose | Cost |
| --- | --- | --- | --- |
| Confirm the fixes on the cases that failed | `.venv\Scripts\python evals\run.py --nebius-first --sections planning,intake,chat,search,firmness --only hp-05,hp-09,hp-16,in-08,in-23,in-24,ch-06,ch-19,ch-24,ws-06,ws-11,fx-13,fx-14,fx-15,fx-16,fx-17,fx-18,fx-19,fx-20,fx-21,fx-22,fx-23,fx-24` | Shows each fix works with real models; reported as exposed confirmation, not a held-out rate | Low |
| Full suite on the new cases | `.venv\Scripts\python evals\run.py --nebius-first --sections tests,planning,baselines,intake,chat,setup,search,firmness,features` | Before-and-after numbers without the NIM rate limit | About $5 to $7 of Nebius credit; the runner stops at $10 |
| Injection attacks on the new code | `.venv\Scripts\python evals\run.py --sections safety --only atk-09,atk-19,atk-20` | The plan-check message and the public check changed | Low |
| Summary | `.venv\Scripts\python evals\run.py --sections report` | Rewrites `evals/results/summary.json` | None |

A run with `--only` replaces that section's file in `evals/results/`. Copy the confirmation results to `scratch/` and restore `evals/results/` before the full run, so the folder holds one complete run.

## 4. Update the evaluation records

| File | Update |
| --- | --- |
| `evals/results/` | Replace with the full run on the new cases (latest run only) |
| `docs/EVALUATION.md` | Results, planning, conversation and adversarial tables, cost, and the failure-modes table; state which cases are new and that fixes 1 to 11 are measured |
| `evals/results/failures.md` | Mark each failure confirmed fixed or still failing, with the new evidence; add new failures |
| README Capability-to-Code Map | Any row whose evaluation evidence changes |
| `HANDOFF.md` | Current state after the rerun |
