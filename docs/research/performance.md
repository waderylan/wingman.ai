# Planning latency

Measured with `experiments/latency.py` against an isolated local stack with real models and simulated owners. Each step below is one commit; its row is measured on that commit's code.

## Method

- Scenario: Bob asks Alice to a two-hour game night within a window of 12:00 PM to 11:00 PM on one day. Alice shares busy times and is busy from 12:00 PM to 8:30 PM, so the first plan conflicts, the coordinator asks for availability, writes a second plan, both owners approve and the plan is agreed. Spending is none, so no cost question stops the run.
- Command: `python experiments/latency.py up`, then `python experiments/latency.py bench LABEL --runs 5`, then `down`. A fresh stack is started for each step; runs use different days, so earlier agreed plans do not occupy later runs' calendars.
- Reported values are medians over runs. Seconds are wall-clock on a laptop against the hosted models; the models' own speed varies from hour to hour, so compare rows measured close in time and read model seconds and tokens alongside wall-clock.
- Columns: first plan = group created to first plan visible; checked plan = group created to both checks of the final plan back; agreed = both approvals to Agreed; model seconds = sum of coordinator model call seconds per run (synthesis, binding, public consistency); evaluation = coordinator sends a plan to a representative until the evaluation is recorded.
- Raw results per step: `scratch/latency/LABEL.json` (git-ignored).

## Results

| Step | Commit | Runs agreed | First plan (s) | Checked plan (s) | Agreed (s) | Model seconds | Evaluation (s) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Baseline | fe7deb4 | 5 of 5 | 23.6 | 79.0 | 5.3 | 47.8 | 7.5 | Per run: synthesis 2 calls, 25.0 s, 3,294 reasoning tokens; binding 2 calls, 9.1 s, 1,091; public consistency 2 calls, 13.7 s, 1,714. |
