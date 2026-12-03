# Planning latency

Measured with `experiments/latency.py` against an isolated local stack with real models and simulated owners. Each step below is one commit; its row is measured on that commit's code.

## Method

- Scenario (from step 1 on the second table): each owner also keeps two ordinary private notes, so every plan check runs note checks. Bob asks Alice to a two-hour game night within a window of 12:00 PM to 11:00 PM on one day. Alice shares busy times and is busy from 12:00 PM to 8:30 PM, so the first plan conflicts, the coordinator asks for availability, writes a second plan, both owners approve and the plan is agreed. Spending is none, so no cost question stops the run.
- Command: `python experiments/latency.py measure LABEL` starts a fresh stack, runs the scenario 5 times on different days, stops the stack and prints the table row below. Every step uses this same command and scenario, and each row is pasted from its output.
- Reported values are medians over runs. Seconds are wall-clock on a laptop against the hosted models; the models' own speed varies from hour to hour, so compare rows measured close in time and read model seconds and tokens alongside wall-clock.
- Columns: first plan = group created to first plan visible; checked plan = group created to both checks of the final plan back; agreed = both approvals to Agreed; model = coordinator model call seconds per run (synthesis, binding, public consistency); evaluation = for each plan, the slower member's time from the coordinator sending it to the evaluation being recorded, summed over plans; other = checked plan minus model minus evaluation (asks, polling, writes).
- Raw results per step: `scratch/latency/LABEL.json` (git-ignored).

## Results

Scenario without private notes:

| Step | Commit | Agreed | First plan (s) | Checked plan (s) | Approval to Agreed (s) | Model (s) | Evaluation (s) | Other (s) | Model calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | fe7deb4 | 5 of 5 | 19.1 | 71.3 | 6.0 | 36.3 | 30.9 | 3.7 | binding 2 calls 6.6 s 1129 reasoning tokens; public_consistency 2 calls 9.4 s 1865 reasoning tokens; synthesis 2 calls 20.3 s 3090 reasoning tokens |
| 1. thinking off for synthesis and consistency | a79048a | 5 of 5 | 11.3 | 53.2 | 5.4 | 18.3 | 30.2 | 3.6 | binding 2 calls 6.4 s 1689 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9.7 s 0 reasoning tokens |

Scenario with two private notes per owner (a gift-ideas note and a weekend-chores note):

| Step | Commit | Agreed | First plan (s) | Checked plan (s) | Approval to Agreed (s) | Model (s) | Evaluation (s) | Other (s) | Model calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1. thinking off for synthesis and consistency | a79048a | 3 of 5 | 14.5 | 140.3 | 6.0 | 19.9 | 112.4 | 7.3 | binding 2 calls 6.7 s 2123 reasoning tokens; public_consistency 2 calls 2.3 s 0 reasoning tokens; synthesis 2 calls 10.9 s 0 reasoning tokens |
| 3. note checks run with the main evaluation | 6c8ec47 | 3 of 5 | 13.8 | 85.9 | 8.1 | 16.6 | 63.9 | 8.8 | binding 2 calls 5.2 s 1382 reasoning tokens; public_consistency 2 calls 2.1 s 0 reasoning tokens; synthesis 2 calls 9.3 s 0 reasoning tokens |
| 4. delivery polled every 1 s | 0ed2abd | 4 of 5 | 13.7 | 133.2 | 4.5 | 17.1 | 110.1 | 4.3 | binding 2 calls 5.3 s 1380 reasoning tokens; public_consistency 2 calls 2.1 s 0 reasoning tokens; synthesis 2 calls 9.7 s 0 reasoning tokens |
| 5. representatives call Nebius first | e0c931c | 4 of 5 | 13.2 | 48.3 | 4.6 | 17.8 | 28.0 | 5.1 | binding 2 calls 6.1 s 1942 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9.5 s 0 reasoning tokens |
| final code, weekend-chores note (10 runs) | 32d93d3 | 7 of 10 | 12.2 | 48.9 | 4.6 | 16.9 | 27.2 | 4.8 | binding 2 calls 4.9 s 1392.5 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9.8 s 0 reasoning tokens |

Scenario with two private notes per owner (a gift-ideas note and a shopping-list note), measured after the weekend-chores note was replaced:

| Step | Commit | Agreed | First plan (s) | Checked plan (s) | Approval to Agreed (s) | Model (s) | Evaluation (s) | Other (s) | Model calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| final code, shopping-list note (10 runs) | 44d600d | 10 of 10 | 12.3 | 36.9 | 4.6 | 16.0 | 16.2 | 4.9 | binding 2 calls 4.8 s 1380 reasoning tokens; public_consistency 2 calls 2.2 s 0 reasoning tokens; synthesis 2 calls 9 s 0 reasoning tokens |

Notes

- Step 1: a variant that also turned thinking off for binding cut model time to 21.8 s but ended 1 of 5 runs Blocked: the binding answer overlapped Alice's shared busy time twice and the group stopped. Binding keeps reasoning.
- Notes scenario, steps 1 and 3: 2 of 5 runs end Blocked with "Still need information", because a note check did not finish and the evaluation came back unknown. The representatives' first model route (NVIDIA) timed out at 65 s three times in one run, after which the representative sent calls to the second route for 60 s; calls on the second route (Nebius) took a median 2.7 s against 7.9 s on the first.
- Step 4: the evaluation column (110 s) is the representatives' model time on the slow NVIDIA route and varies from run to run, so read this step by its other and approval-to-agreed columns: other 8.8 to 4.3 s, approval to Agreed 8.1 to 4.5 s.
- Step 5: checked plan 133.2 to 48.3 s and evaluation 110.1 to 28.0 s. Within the measurement, three runs took about 45 s, two took 122 s and 158 s, and one run ended Blocked.
- Prompt-prefix caching: four identical 3,229-token prompts to Nebius `nvidia/Nemotron-3.5-Super-VL` each reported `cached_tokens` 0 and took 1.3 to 1.7 s, so reordering prompts to share a prefix gives no saving on this route. No code change.
- Blocked and refused-approval runs: in the 10-run weekend-chores measurement, 3 runs did not reach Agreed. In each, a note check on the chores note ("groceries on Sunday", "recycling every other Tuesday", no time of day) came back uncertain on a plan falling on that weekday. The evaluation became unknown, or Bob was asked whether the chore overlaps the evening and the approval was refused until he answered. The note-check prompt asks the owner when applicability is uncertain, so this is the designed behavior. Replacing the note with a date-neutral shopping list gave 10 of 10 Agreed, checked plan 36.9 s (range 32 to 65 s). Rows for steps 1 to 5 use the weekend-chores note and are not comparable with the shopping-list row.
