# Planning latency

Measured with `experiments/latency.py` on an isolated local stack, using real models and simulated owners.

## Method

- Scenario: Bob asks Alice to a two-hour game night between 12:00 PM and 11:00 PM on one day. Each owner keeps two ordinary private notes (gift ideas and a shopping list), so every plan check also runs note checks. Alice shares her busy times and is busy from 12:00 PM to 8:30 PM. The first plan conflicts, the coordinator asks for availability and writes a second plan, both owners approve, and the plan is agreed. Spending is none, so no cost question stops the run.
- Command: `python experiments/latency.py measure LABEL [--runs N]` starts a fresh stack, runs the scenario N times on different days (default 5), stops the stack and prints a table row. Raw results go to `scratch/latency/LABEL.json` (git-ignored).
- Values are medians over runs. Seconds are wall-clock time on a laptop calling the hosted models. Model speed varies from hour to hour, so compare measurements taken close together and read model seconds and tokens alongside wall-clock time.
- Columns:
  - First plan: group created to first plan visible.
  - Checked plan: group created to both checks of the final plan returned.
  - Agreed: both approvals to Agreed.
  - Model: coordinator model-call seconds per run.
  - Evaluation: per plan, the slower member's time from the coordinator sending the plan to the evaluation being recorded, summed over plans.
  - Other: checked plan minus model minus evaluation (asks, polling, writes).

## Current measurement

| Commit | Agreed | First plan (s) | Checked plan (s) | Approval to Agreed (s) | Model (s) | Evaluation (s) | Other (s) | Model calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 44d600d | 10 of 10 | 12.3 | 36.9 | 4.6 | 16.0 | 16.2 | 4.9 | binding 2 calls 4.8 s 1380 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9 s 0 reasoning tokens |

Checked plan ranges from 32 to 65 s across the 10 runs.

## Facts

- Reasoning (measured in the scenario without notes): with reasoning on, synthesis takes 20.3 s for 3,090 reasoning tokens per run and public consistency takes 9.4 s for 1,865. With reasoning off, they take 9.7 s and 2.2 s. Turning reasoning off for binding as well cuts model time to 21.8 s, but 1 of 5 runs ends Blocked: the binding answer overlapped Alice's shared busy time twice. Binding keeps reasoning.
- Representative routes: on the NVIDIA route, calls time out at 65 s up to three times per run, and a note check that does not finish leaves the evaluation unknown. Representative calls on Nebius take a median of 2.7 s, against 7.9 s on NVIDIA. With Nebius first, the evaluation column is 28.0 s, against 110.1 s with NVIDIA first.
- Delivery polling every second gives "Other" of 4.3 s and approval to Agreed of 4.5 s.
- Prompt-prefix caching: four identical 3,229-token prompts to Nebius `nvidia/Nemotron-3.5-Super-VL` each report `cached_tokens` 0 and take 1.3 to 1.7 s, so prompts that share a prefix save nothing on this route.
- Note applicability: a chore note with a weekday and no time of day ("groceries on Sunday") makes a note check uncertain for a plan on that weekday. The evaluation becomes unknown, or the owner is asked whether the chore overlaps the plan, and approval waits for the answer. With that note, 7 of 10 runs reach Agreed. This is the designed behavior, because the note-check prompt asks the owner when applicability is uncertain.
