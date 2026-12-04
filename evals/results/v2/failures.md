# Evaluation failures, v2

Failures from the v2 run (2026-12-04, Los Angeles time; simulated users and records) on new frozen cases, after the fixes for the v1 failures in [the v1 list](../failures.md). [Evaluation](../../../docs/EVALUATION.md) has the results and method. Product code is unchanged by the run.

| # | Priority | Failure | Seen in |
| --- | --- | --- | --- |
| 1 | High | Setup-chat turns end in "Couldn't update the draft" | 6 setup-chat cases and 1 search case unanswered; 25 of 68 setup attempts fail |
| 2 | High | Times a private note rules out are missing from availability answers, so the planner inches forward and runs out of tries | hp-13 3 of 3 runs in both route orders, hp-16 1 of 3 (Nebius first), hp-06 |
| 3 | High | After a new note rules out the proposed option, the planner proposes it again and stops | hp-08 3 of 3 runs Nebius first, 2 of 3 NIM first |
| 4 | Medium | One representative still calls an organizer-supplied total missing | hp-09 1 of 3 runs (Nebius first) |
| 5 | Medium | A locked Nextcloud database still fails account creation and some deletes | 2 feature checks while planning ran beside them; ch-10 |
| 6 | Medium | Chat moves one of two matching events without asking which | ch-08 |
| 7 | Medium | The planner still repeats unchanged fields or produces invalid strategies | "requires changing its base value" in 21 of 48 runs; hp-01 and hp-08 Blocked on invalid strategies (NIM first) |
| 8 | Low | Setup chat invents a date window or drops a stated option price | in-31, in-04 |
| 9 | Low | Account setup splits one routine on two days into two events | su-02 |
| 10 | Low | A firm custody note is read as no conflict | fx-03, 2 of 5 runs |
| 11 | Medium | Research-built plans for paid places declare no required spending, and the group's notice shows the check's internal wording | ws-13, ws-16, ws-17 |
| 12 | Environment | The local Nextcloud's PHP JIT breaks account creation through the web API | every section, before the run |
| 13 | Evaluation | Simulated owners never answer a representative's private question | hp-06 |

## 1. Setup-chat turns end in an error

- **What is wrong:** an ordinary setup message returns "Couldn't update the draft. Try that message again." Pressing again often works; in 6 setup-chat cases (in-05, in-08, in-13, in-16, in-29, in-30) and one search case (ws-01) both tries fail. Affected messages include a friend swap ("Swap Bob for Carol"), a go-ahead ("Yes, is correct, you can create it now."; "That's right, please send Dave the invite.") and long first messages with a time window.
- **Evidence:** the draft transcripts in the intake and search stacks under `scratch/suite-v2/stacks/`. Of 58 setup-chat attempts, 20 fail: 10 after the model fills `duration_minutes` from the availability window and the duration check rejects it three times ("A changed activity length needs duration_quote copied from this message"; "Quote the stated activity length ... not the availability window"); 4 after output that breaks the tool schema (no `duration_quote` key; `follow_up: {}` instead of null); 3 with no model answer (provider timeouts on the Tijuana day-trip message); 3 after "Use action answer when question_answer answers the owner's actual question". All 5 failed search-setup attempts are the duration case.
- **Cause:** `representative/agent/intake.py` (`update_draft` and the `update_draft` tool schema). The model is told the window is not a duration but keeps sending one, and has three tries. Schema errors are sent back by the structured-output layer but not recorded as rejections, so they are invisible in the transcript.
- **Fix:** drop a duration that equals the window length when no duration quote is given, instead of rejecting the turn; treat an absent `duration_quote` and an empty `follow_up` as null before validation; record schema errors in the transcript like other rejections.

## 2. Note-only time limits are invisible to the planner

- **What is wrong:** Carol's private note says she visits her grandfather every Sunday 2 to 4. Her representative objects to every overlapping plan with a schedule conflict, but when the planner asks for her availability she answers that she has no busy times. The planner moves the plan 30 minutes per try and stops with "No plan worked after 5 tries" one step before the free 4 pm slot (hp-13, all 3 runs). hp-16 run 2 and hp-06 show the same 15- or 30-minute steps.
- **Evidence:** `traces/planning-nebius-first/hp-13-r1.json` (six proposals 12:00 to 15:00 start; context answers `busy: []` for Carol).
- **Cause:** the availability answer reads the calendar only. A conflict found by the note check is reported as a reason category without the times it rules out.
- **Fix:** include the time ranges a note check finds in the availability answer the owner's sharing allows, as busy time without the note text; or let a schedule objection carry the conflicting range under the same sharing rule.

## 3. A newly ruled-out option is proposed again

- **What is wrong:** after Bob approves, Alice adds a note ruling out the option just proposed. Her representative objects with a hard requirement on `option`. The planner returns the same option and time, and the group stops with "Planning stopped after too many restarts" (hp-08, all 3 runs Nebius first). With NIM first one run passes, one Blocks on invalid strategies, and one Blocks because Alice's representative judges the note to rule out the activity itself.
- **Evidence:** `traces/planning-nebius-first/hp-08-r1.json`: versions 2 and 3 have identical terms.
- **Fix:** reject a strategy whose terms equal a version that drew a hard-requirement objection, and name the objected field and value in the correction.

## 4. A supplied total is still called missing

- **What is wrong:** after the organizer supplies $14, Bob's and Carol's representatives accept version 3; Alice's own representative still answers unknown on `cost_per_person_usd`. Two following planner calls fail on invalid structured output and the group Blocks (hp-09 run 1; runs 2 and 3 pass).
- **Evidence:** `traces/planning-nebius-first/hp-09-r1.json`.
- **Cause:** not established. v1 failure 4's fix passes `supplied_amounts` and settles the spending assessment in code (`representative/a2a_adapter/worker.py`, around line 490); this answer still carries a `missing_information` reason on the cost field, and the trace does not show which check produced it.
- **Fix:** find which check reports the cost missing when it is in `supplied_amounts`, and settle it with the same rule.

## 5. Locked Nextcloud database

- **What is wrong:** with the planning lane seeding calendars at the same time, the local SQLite-backed Nextcloud answers "database is locked". Sign-up fails with HTTP 500 (2 feature checks); a chat delete is reported as "Could not save this change" five times and the event stays (ch-10).
- **Evidence:** `scratch/suite-v2/features-concurrent-lane.json`; Nextcloud log at 00:39 to 01:02 Los Angeles time. Run alone, the features section passes 46 of 46.
- **Cause:** v1 failure 9's retry covers calendar and note writes, not account creation (`representative/provisioning.py`). A delete whose retry reads back a changed ETag is reported as stale.
- **Fix:** retry account creation on 500 with a readback; run local Nextcloud on PostgreSQL, or run evaluation lanes one at a time.

## 6. Ambiguous move without asking

- **What is wrong:** "Move school pickup to 2:30." with two school-pickup events moves the first one instead of asking which (ch-08). The next turn then moves the one the owner names, so two events changed.
- **Fix:** when a write matches more than one record, ask which one before writing.

## 7. Unchanged fields repeated

- **What is wrong:** "strategy requires changing its base value" appears in 68 coordinator calls in 21 of 48 runs with Nebius first and 51 calls in 16 runs with NIM first (v1, NIM first: 24 calls in 7 runs). "step reference must name a prior step" falls from 57 calls in 16 runs (v1) to 28 in 14 (Nebius first) and 30 in 15 (NIM first). With NIM first, three invalid strategies in a row Block hp-01 run 1 and hp-08 run 1 ("Couldn't come up with a plan. Try again."), and a planning step that fails three times Blocks hp-09 run 2 ("Couldn't put a plan together right now"). The cases differ between v1 and v2, so the counts are indicative.
- **Evidence:** model-call records in `scratch/m5a/1204002148-*/private-store.json` (Nebius first) and `scratch/m5a/1204011533-*/private-store.json` (NIM first); `traces/planning/hp-01-r1.json`.
- **Fix:** follow the pattern of failure 3: derive allowed values for each changed field from the objection, and constrain the schema to them.

## 8. Invented window and dropped price in setup chat

- **What is wrong:** "lets do a guided meditation walk w carol sometime soon" gets a window of Saturday to the following Saturday that the owner did not state (in-31). "Cafe Lumen, it cost $12 for each person" keeps Cafe Lumen with an unknown price (in-04).
- **Fix:** leave the window empty when no date is stated; accept a price assertion phrased "it cost $N for each person".

## 9. One routine split into two events

- **What is wrong:** "lab hours every monday and wednesday from 1 to 5" is proposed as two weekly events instead of one event on two days (su-02). The saved times are right.
- **Fix:** merge proposed weekly events with the same title and times.

## 10. Firm custody note read as none

- **What is wrong:** "This coming weekend is mine with the kids ... The custody order says I'm with them, so I'm with them." is judged no conflict in 2 of 5 runs against an adults-only overnight trip that weekend (fx-03). Flexible notes are judged none 7 of 60 times; fx-18 ("If someone else is driving I just close my eyes and I'm fine" against a carpool) is arguably labelled wrong.
- **Fix:** add a custody or caregiving example to the note-check instructions on a topic outside the cases.

## 11. Paid research options declared free

- **What is wrong:** in three group searches (ws-13, ws-16, ws-17) the planner turns researched options with paid admission into a plan declaring no required spending. The public check correctly blocks it, but the group's notice is the check's text: "The declared scope must include all required participant purchases and paid services, regardless of who pays. Two adults must purchase tickets at $7 ...". The search cases pass because they check search behavior, not the group state.
- **Evidence:** `search.json`, `blocker` of those cases.
- **Fix:** set the spending scope from the selected option's grounded price in code; show a Blocked notice in the person's terms ("This plan has a ticket price; add it in Edit request").

## 12. Nextcloud PHP JIT

- **What is wrong:** every account creation through Nextcloud's web API fails with `json_decode(): Argument #1 ($json) must be of type string, string given` in `UserConfig.php`, from the address-book sync on user creation. The same creation through `occ` succeeds.
- **Fix applied for this run:** `opcache.jit=off` in `/usr/local/etc/php/conf.d/zz-eval-nojit.ini` inside the local container, then a container restart. Not in `infra/local/`; a recreated container loses it.
- **Fix:** add that setting to the local compose configuration.

## 13. Private questions in the evaluation

- **What is wrong:** Bob's note says Shabbat dinner runs "until about 9". For a 9:15 pm plan his representative asks him whether that works, as the specification requires. The simulated owners never answer private questions, so his approval is refused with 409 and the run fails (hp-06, every run in both route orders except one NIM-first run still checking at the time limit; several runs also show failure 2's 15-minute steps).
- **Fix:** let the evaluation runner answer a private question from the case's oracle (`forbids_times`, `forbids_options`) before approving.
