# Planning latency

Measured with `experiments/latency.py` against an isolated local stack with real models and simulated owners. Each step below is one commit; its row is measured on that commit's code.

## Method

- Scenario: Bob asks Alice to a two-hour game night within a window of 12:00 PM to 11:00 PM on one day. Alice shares busy times and is busy from 12:00 PM to 8:30 PM, so the first plan conflicts, the coordinator asks for availability, writes a second plan, both owners approve and the plan is agreed. Spending is none, so no cost question stops the run.
- Command: `python experiments/latency.py measure LABEL` starts a fresh stack, runs the scenario 5 times on different days, stops the stack and prints the table row below. Every step uses this same command and scenario, and each row is pasted from its output.
- Reported values are medians over runs. Seconds are wall-clock on a laptop against the hosted models; the models' own speed varies from hour to hour, so compare rows measured close in time and read model seconds and tokens alongside wall-clock.
- Columns: first plan = group created to first plan visible; checked plan = group created to both checks of the final plan back; agreed = both approvals to Agreed; model = coordinator model call seconds per run (synthesis, binding, public consistency); evaluation = for each plan, the slower member's time from the coordinator sending it to the evaluation being recorded, summed over plans; other = checked plan minus model minus evaluation (asks, polling, writes).
- Raw results per step: `scratch/latency/LABEL.json` (git-ignored).

## Results

| Step | Commit | Agreed | First plan (s) | Checked plan (s) | Approval to Agreed (s) | Model (s) | Evaluation (s) | Other (s) | Model calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | fe7deb4 | 5 of 5 | 19.1 | 71.3 | 6.0 | 36.3 | 30.9 | 3.7 | binding 2 calls 6.6 s 1129 reasoning tokens; public_consistency 2 calls 9.4 s 1865 reasoning tokens; synthesis 2 calls 20.3 s 3090 reasoning tokens |
| 1. thinking off for synthesis and consistency | a79048a | 5 of 5 | 11.3 | 53.2 | 5.4 | 18.3 | 30.2 | 3.6 | binding 2 calls 6.4 s 1689 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9.7 s 0 reasoning tokens |

Notes

- Step 1: a variant that also turned thinking off for binding cut model time to 21.8 s but ended 1 of 5 runs Blocked: the binding answer overlapped Alice's shared busy time twice and the group stopped. Binding keeps reasoning.
