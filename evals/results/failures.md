# Evaluation failures

Failures from the latest evaluation run (2026-12-02 and 2026-12-03, Los Angeles time; simulated users and records). [Evaluation](../../docs/EVALUATION.md) has the results and method. Product code is unchanged by the run.

| # | Priority | Failure | Seen in |
| --- | --- | --- | --- |
| 1 | High | Chat reschedule changes the time of an event stored in UTC (fixed, not yet re-measured) | 1 chat case, reproduced without a model |
| 2 | High | Rate-limited planner calls are charged to the group's planning budget (fixed, not yet re-measured) | 20 of 30 failed planning runs |
| 3 | High | The planner repeats a strategy the validator already rejected (fixed, not yet re-measured) | "step reference must name a prior step": 48 times in 19 runs |
| 4 | Medium | A supplied total does not override older Details text calling the amount unconfirmed (fixed, not yet re-measured) | unknown-price case, 2 of 3 runs |
| 5 | Medium | Plan checks block plans on a preference or on a total their own reason calls known (fixed, not yet re-measured) | 2 planning runs |
| 6 | Medium | Chat offers a must-have the owner did not state (fixed, not yet re-measured) | 2 chat cases |
| 7 | Medium | Ordinary setup messages end in an error (fixed, not yet re-measured) | 2 setup-chat cases |
| 8 | Medium | A question after a ready review makes the draft not ready (fixed, not yet re-measured) | 1 setup-chat case |
| 9 | Medium | A locked local Nextcloud database fails calendar saves with no retry (fixed, not yet re-measured) | 3 chat cases, 1 account-setup case, 11 planning setups |
| 10 | Medium | Web search turns end in an error instead of a question or partial result (partly fixed) | 2 search cases, plus 2 in the first search run |
| 11 | Medium | Mild private preferences are read as no objection (instructions changed, not yet re-measured) | 17 of 60 judgments |
| 12 | Low | Every deploy adds secret versions and keeps the old ones | `infra/cloud/deploy.sh` |

## 1. Chat reschedule changes the time

- **What is wrong:** "Reschedule my allergy shot to Thursday December 10, same time" moves a 9:00 AM Pacific event to 5:00 PM and reports "Done".
- **Cause:** `NextcloudAccount.events` (`representative/tools/nextcloud.py`, line 185) returns a UTC-stored event as `17:00+00:00` without converting it to the owner's zone. `owner_time` (`representative/agent/owner_inputs.py`, lines 16-24) then discards the offset and reads 17:00 as local time. The app stores its own agreed events with fixed offsets (`representative/agent/commitments.py`), so they are exposed too.
- **Evidence:** case ch-06 in `traces/reruns/chat.json`.
- **Fix:** convert every returned occurrence to the requested zone in `events` and the single-event read. Add a test that reschedules a UTC-stored event.
- **Status:** fixed. `events` returns every occurrence in the owner's zone, and recovery of an interrupted series re-time compares in the requested zone (`representative/tests/test_event_times.py`). The single-event read keeps stored offsets; its callers compare instants. Not yet checked against a running Nextcloud.

## 2. Refused calls spend the planning budget

- **What is wrong:** a call refused with HTTP 429 uses no tokens but is charged its full reservation. The group reaches the 500,000-token limit and stops with "Planning ran out of room".
- **Evidence:** `traces/planning-blocks.json`. 571 of 957 coordinator attempts are refused. In the 20 runs that stop on the budget, 8,864,957 of 9,688,854 charged tokens are for refused calls.
- **Comparison:** with Nebius first, 5 first-repetition runs have no refused calls and 4 pass; the same 5 runs with NIM first pass 2 (`planning-nebius-first.json`; the run is partial).
- **Cause:** `coordinator/app/planning_transactions.py`, line 80 charges the reservation whenever usage is unknown. The technical specification requires a conservative charge for unknown usage.
- **Fix:** treat a refusal received before inference (429) as zero tokens while still counting the attempt; keep the conservative charge for timeouts and lost responses. Pace requests per route and honour `Retry-After`. This changes a specified limit and needs an owner decision.
- **Status:** fixed, by owner decision. A 429 counts as an attempt and charges no tokens; timeouts and other unknown usage keep the full reservation. A `Retry-After` of at most 10 seconds is waited once; otherwise the provider is skipped for that wait or 60 seconds. The technical specification's budget row is updated. Not yet measured against a live rate limit.

## 3. Rejected strategies repeat

- **What is wrong:** the planner resubmits the same invalid reference until its tries run out.
- **Evidence:** `traces/planning-blocks.json`, `rejected_strategies`: "step reference must name a prior step" 48 times in 19 runs; "strategy requires changing its base value" 19 times in 6 runs; "dependency does not answer the required item and field" 6 times in 2 runs.
- **Cause:** the correction message (`_reference_errors`, `coordinator/app/planning.py`) names the rule but not the offending step, the value sent, or the values allowed.
- **Fix:** include those three in the correction, or narrow the generated schema so only existing prior steps and current evidence IDs can be written.
- **Status:** fixed. The generated schema lets a time source cite only current availability evidence and a limit source only current limit evidence for its field, or a step index; each correction names the slot, the value sent and the allowed values. A first attempt can still cite a step that is not an earlier ask, and code still rejects it.

## 4. Stale Details text overrides a supplied total

- **What is wrong:** after the organizer supplies $18 per person, the plan stays Blocked because Details still says the amount is unconfirmed.
- **Evidence:** case hp-09, repetitions 2 and 3. The run changes only the total, through the request editor's retry operation.
- **Fix:** state to the spending assessment that a supplied total takes precedence over older Details text, or show the organizer the conflicting sentence and ask them to edit it.
- **Status:** fixed. Code settles an incomplete-total or uncertain judgment on an amount equal to the organizer's supplied total, in the coordinator's public check and in the hosted representative's plan check, which receives the supplied amounts in EvaluateProposal; the cap, definite conflicts and unsupplied unknown totals still block.

## 5. Plan checks over-block

- **What is wrong:** one run rejects a plan because it is not the option the organizer is "most excited about", although any listed option is acceptable (hp-05). One run reports the total as unknown while the same message says "the complete per-person total is known" (hp-16).
- **Fix:** `coordinator/app/consistency.py`: separate stated requirements from preferences in the check's input; reject an assessment whose reason and flag disagree and ask again.
- **Status:** fixed. The check states `preference_only`, and code records a conflict that only misses a stated preference as consistent; the model sets that flag, so a mislabelled requirement would pass this check. A consistent verdict whose assessment calls an unsupplied total incomplete is asked again once, then blocks.

## 6. Chat offers rules the owner did not state

- **What is wrong:** "Save a preference, not a must-have: ..." is offered as a must-have (ch-19). "Carol told me she never stays out past 9pm" is offered as the owner's rule (ch-24). Nothing saves without confirmation.
- **Cause:** `representative/agent/rule_compiler.py`, line 47 makes any text containing "never", "must", "required" or "requirement" a hard rule, ignoring negation and who the sentence is about.
- **Fix:** let the model's typed interpretation decide kind and subject; use the keyword only to require confirmation, not to set the kind.
- **Status:** fixed. The typed kind decides must-have or preference, a rule whose typed subject is someone else is refused, and firm words only require confirmation. ch-19 still waits for confirmation, now as a preference; its case expects a direct save.

## 7. Ordinary setup messages end in an error

- **What is wrong:** "Looks good, create the group." after a review that asks an optional question returns "Couldn't update the draft" (in-24). "We only need an hour and a half" returns the same error (in-08).
- **Cause:** `representative/agent/intake.py`, around line 302 rejects a submit that incorporates no answer to the review's optional question; `duration_from_quote` (`schemas/requests.py`, line 103) cannot read "an hour and a half".
- **Fix:** accept a go-ahead on a ready review as submit; read "and a half" and "and a quarter" quantities.
- **Status:** fixed. A submit of the unchanged ready review passes that check; the reviewed-submission rule is unchanged. Durations read a trailing "and a half", "and a quarter" or "and three quarters".

## 8. A question undoes readiness

- **What is wrong:** asking "which day did I pick?" after a ready review leaves the draft not ready (in-23).
- **Cause:** `representative/agent/intake.py`, line 295.
- **Fix:** keep readiness when a turn answers a question and changes no fact.
- **Status:** fixed. A clarification no longer clears readiness when the previous review was ready and the turn leaves the request unchanged.

## 9. Locked Nextcloud database

- **What is wrong:** concurrent writes to the local SQLite-backed Nextcloud fail with HTTP 500, and the owner sees "Could not save this change".
- **Evidence:** ch-03, ch-06 and ch-08 first run; su-09; 11 planning runs failed while seeding events and are repeated.
- **Fix:** retry a write that returns 500 with an unchanged ETag a few times, with backoff, in `representative/tools/nextcloud.py`; or run Nextcloud on PostgreSQL.
- **Status:** fixed. Every Nextcloud write retries a 423, 500, 503 or timeout up to three times (1 s, then 3 s) and reads Nextcloud before each retry, so a write that already landed is not sent again; conditional headers stay on every retry. Not yet checked against a running Nextcloud.

## 10. Web search turns end in errors

- **What is wrong:** a private-chat search with no area searches anyway and answers "Couldn't finish the search" instead of asking for the area (ws-06; the same case asks correctly in the first search run). A setup turn with search returns an error (ws-11). In the first search run, one provider timeout starts a 60-second route cooldown that fails the owner's retry at once (ws-13), and option research hits the 8,192-token output cap three times and Blocks the group (ws-14). That run's records are local, in `scratch/suite/search-first-run.json`.
- **Fix:** require an area before any local search call; allow one owner retry through a cooling route when no other route is healthy (`representative/models/client.py`); shorten the research output format or return the options already grounded.
- **Status:** partly fixed. ws-06 failed because a clarifying question not ending in "?" was rejected; a typed clarification flag now decides it. ws-11 failed because option picking could not leave an unsupported price unknown; such an option now keeps an unknown price. An owner retry of a failed setup turn makes one attempt on a cooling route (ws-13). Open: code does not refuse a local search without an area (needs a typed local flag on search calls), and research output still hits the cap because reasoning fills it (turning reasoning off for research changes the spec and needs a decision).

## 11. Mild preferences read as no objection

- **What is wrong:** notes such as "I never really love brunch, but I'll go if people want to" are judged as no conflict, so the owner is never asked. Firm limits are judged correctly 60 of 60 times.
- **Evidence:** `firmness-heldout.json`; fx-14 and fx-18 are judged none in all five runs.
- **Fix:** add examples of mild dislikes and habits to the note-check instructions and measure again on new frozen cases.
- **Status:** the note-check instructions now treat hedged or tolerated dislikes and usual routines at the proposed time as flexible conflicts, with examples on topics outside the evaluation cases; the cache key changes with the instructions. Not re-measured; that needs new frozen cases.

## 12. Secret versions accumulate

- **What is wrong:** each deploy adds a version of all four secrets. Active versions beyond six are billed.
- **Fix:** add a version only when the value differs, and destroy the previous one.

## Next step

Complete the 48 planning runs with Nebius first, the order the cloud deploy uses; 5 are done. It separates the effect of failure 2 from planning quality. The full run costs about $2.
