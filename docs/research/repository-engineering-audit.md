# Repository engineering audit

- The audit identifies defects in model execution, resource use, evaluation accounting, monetary validation, calendar handling, privacy, and restart recovery. It finds no evidence establishing deliberate sabotage or attributing the defects to a particular model or author.
- The reviewed code is commit `631ac63bf622708bf08e592e36a366b8f21c7449`. Source links below refer to that implementation; the report adds no runtime changes.
- **Recheck after merge:** once the changes from both `eval-fixes` and `eval-suite` are on `main`, revisit every finding and confirm whether the failure still reproduces. Update the report with the checked commit and evidence, marking each finding fixed, still reproducible, or unverified. The current findings describe the audited commit, not the future merged code.
- Product scope and expected behavior come from the [project brief](../Agent_Coordination_Project_Brief.md), [technical specification](../Agent_Coordination_Technical_Spec.md), and [assignment](../assignment/Assignment_4_Description.md). Existing execution evidence remains in [Evaluation](../EVALUATION.md).
- Coverage includes the coordinator, hosted and connected representatives, shared schemas, web polling, deployment configuration, and evaluation paths. Evidence combines static inspection, independent reviews, selected existing checks, and isolated reproductions with simulated records and mock transports. This is not an exhaustive proof that every path is correct.
- Costs below describe reproduced token counts, configured request frequency, and operational consequences. Provider invoices and actual dollar losses are not measured. Production database costs do not describe charges from the local emulator.

- **1. Concurrent retries repeat paid group-message work.**

  The [group-message endpoint](../../coordinator/app/main.py#L301) checks for an existing message and reply, saves the owner message, and calls `conversation.answer` without first claiming execution. [Conversation persistence](../../coordinator/app/lifecycle.py#L430) deduplicates saved rows, which does not prevent two callers from starting model work before either saves a reply.

  An isolated endpoint reproduction sends two simultaneous requests with the same operation ID. Both execute the model chain, while only one owner row and one reply row remain saved. Concurrent requests with different payloads can also pass the initial receipt check; the generated answer or request draft can then correspond to a different payload from the saved owner text.

  **Cost and impact:** overlapping retries duplicate tokens and model latency, and can duplicate search work when the invoked path searches. The persisted conversation hides the extra execution. Actual production frequency and dollar loss are unknown.

  **Fix:** atomically bind the operation ID to its payload digest and a durable execution claim before invoking models. Other callers must reuse or wait for that operation. Claim ownership and recovery must work across coordinator instances and process restarts.

- **2. Idle accounts continually reread group history.**

  [Background synchronization](../../representative/service.py#L189) runs invitation synchronization every five seconds for every runtime. The [hosted runtime](../../representative/runtime.py#L99) calls the full coordinator Home endpoint on each pass. [Home assembly](../../coordinator/app/views.py#L166) queries the owner's historical groups, then [reads each group's current proposal, evaluations, and decisions](../../coordinator/app/views.py#L193), including groups whose state is already Agreed or Closed.

  **Cost and impact:** at the configured cadence, an idle account can trigger approximately 17,280 Home requests per day without a browser open. Each request entails authentication and database reads; work grows with accumulated group history. Slow passes can reduce the request count because the scheduler does not overlap the same runtime's step. Production Firestore charges for document reads and other operations; exact charges depend on location, free quota, and returned documents. See [Firestore pricing](https://cloud.google.com/firestore/pricing).

  **Fix:** use a lightweight invitation/change query for background synchronization. Reuse unchanged group projections and avoid rereading unchanged historical records solely to discover invitations or synchronize commitments.

- **3. Independent limiters do not enforce the shared provider quota.**

  [Service startup](../../representative/__main__.py#L34) creates separate owner and intake model clients. [Each client creates its own pacer](../../representative/models/client.py#L114), although both use the same provider credential. Coordinator and plug-in processes have additional independent request paths.

  An isolated admission probe permits 40 owner requests plus 40 intake requests in the same minute. The [configured NVIDIA limit](../../shared/models/catalog.py) is 40 requests per minute. This establishes a mismatch with the application's configured account limit; it is not a fresh measurement of the provider's enforced quota.

  **Cost and impact:** when traffic falls back from the primary provider, separate roles can collectively exceed the configured quota. Rate-limit failures consume requests, trigger additional retries, increase latency, and can stop useful work. A free inference route still has limited request capacity.

  **Fix:** share quota admission by provider credential across roles and processes. Queue or reroute work within the remaining allowance rather than letting each client independently spend the entire account quota.

- **4. The single-planner baseline omits failed and fallback attempts.**

  [Baseline accounting](../../evals/baselines/single_planner.py#L50) counts only the final `Answer` returned by `CoordinatorModel.complete_json`. The standalone command constructs that model without a persistent attempt ledger. Internal failed attempts and fallback therefore disappear from the baseline's reported calls, tokens, and model durations.

  A mock-transport reproduction returns an output-limit failure followed by a successful fallback. Two physical requests consume 8,232 known tokens: 10 input plus 8,192 output on the first request, then 20 input plus 10 output on the second. The baseline reports one call, 30 tokens, and zero unknown-usage calls.

  **Cost and impact:** failed work is invisible in the comparison. The reproduction shows a large accounting error under a specific failure condition; it does not establish the error magnitude in existing project results. Reported model durations also omit time spent on the failed route.

  **Fix:** derive baseline metrics from every physical attempt, including retries, fallback, failures, cancellation, and unknown usage. Preserve whole-operation wall time separately from provider attempt durations.

- **5. Evaluation totals discard known partial usage.**

  [Usage aggregation](../../experiments/m5a_planning.py#L763) adds input and output tokens only when both counts are present. If either count is missing, it increments the unknown-attempt count but discards the other known count.

  An isolated aggregation reproduction supplies 1,000 known input tokens and unknown output usage. The result reports zero known input tokens.

  **Cost and impact:** incomplete responses understate measurable consumption. Marking an attempt unknown does not justify dropping the part of its usage that is known.

  **Fix:** sum known input and output counts independently. Record missing components separately and preserve the distinction between measured usage, conservative reservations, and unknown consumption.

- **6. Monetary validation accepts negation, incomplete totals, and unrelated units.**

  [Total-price evidence validation](../../schemas/requests.py#L182) accepts a matching amount without reliably preserving the meaning of the whole statement. Isolated calls accept "The cost is not $50 per person" as evidence for a $50 total. They also accept "Tickets cost $50 per person, but mandatory equipment rental is extra and unknown" and "Dinner costs $50 per person before tax and tip." The [shared correction guard](../../coordinator/app/conversation.py#L71) returns no price errors for these candidate totals.

  [Budget parsing](../../representative/agent/intake_updates.py#L34) has a separate currency/unit problem. Calling the actual draft-update function with an empty model patch changes an existing USD budget of 100 to 50 for either "The budget is CAD 50 each" or "My budget is 50 minutes." The deterministic parser writes that amount even though the model proposes no numeric change.

  **Cost and impact:** incorrect monetary facts can enter reviewed drafts and subsequent planning, causing unnecessary revisions or unreliable affordability checks. Later semantic judgments and owner review remain additional checks; these probes do not establish that an invalid agreement reaches Agreed.

  **Fix:** validate negation, currency, units, and total completeness before accepting an amount. Preserve mandatory-extra and unknown-total qualifiers across clause boundaries. Ambiguous or foreign-currency statements must not silently supply a USD total or cap. Apply the same evidence rules to setup and shared corrections.

- **7. Acceptance scoring misses contradictory descriptive commitments.**

  [Term scoring](../../experiments/m5a_planning.py#L521) checks that descriptive plan text is nonempty. The [acceptance inspection](../../experiments/m5a_planning.py#L944) relies on that check without executing all frozen descriptive expectations in `final_outcome.terms`, `checks`, and `oracles`.

  An isolated reproduction loads the frozen `held-study-1` case, which requests North Library. Otherwise valid terms with `plan="Meet at South Library."` produce `terms_errors=[]`.

  **Cost and impact:** the `request_and_private_terms` predicate can pass a plan that contradicts a public commitment. False passes can conceal regressions and misdirect further tuning. This reproduction does not prove that an existing recorded agreement is incorrectly scored.

  **Fix:** freeze explicit, machine-checkable predicates for required descriptive commitments and execute them independently of the application's own validators and semantic judgments. Retain each failed predicate with the started run.

- **8. Group polling repeatedly transfers and parses calendar data.**

  The group page polls approximately every two seconds. [Hosted group extras](../../representative/chat/hosted_routes.py#L144) call [private evaluation rendering](../../representative/a2a_adapter/worker.py#L139), which recomputes fingerprints using current notes and calendar records. [Calendar access](../../representative/tools/personal_context.py#L88) reads and parses the calendar without persistent revision-based reuse on this path.

  **Cost and impact:** an open group tab can cause approximately 30 evidence refreshes per minute. Transfer, parsing, and response latency grow with calendar size and concurrent tabs. This path reads saved evaluation evidence and makes no model calls; its overhead is Nextcloud traffic and CPU work.

  **Fix:** reuse calendar contents while their authoritative revision remains unchanged, coalesce concurrent source reads, and avoid rebuilding unchanged evidence for every UI poll. Preserve freshness checks when source revisions change.

- **9. A rejected note creation remains permanently pending.**

  [Note creation](../../representative/agent/owner_writes.py#L105) persists an operation, attempts the write, and falls into `_recover_note` when the write is not saved. That path discards definitive creation errors. Subsequent requests using the same operation ID only reconcile against existing notes; they never attempt creation again.

  An isolated simulated rejection equivalent to HTTP 507, followed by a recovered server, produces one creation attempt across two calls. Both results say the change is still pending. Notes Retry and setup Save retain the operation ID.

  **Cost and impact:** the operation cannot recover through ordinary retry, while the UI says it is still being saved. Users can repeat requests without making progress and may need manual intervention.

  **Fix:** distinguish a definitive rejection from an uncertain send. Persist a known failure and allow an explicit retry after rejection; preserve authoritative reconciliation for sends whose outcome is unknown so retries do not duplicate notes.

- **10. All-day events break the Calendar screen.**

  [Calendar occurrence rendering](../../representative/tools/nextcloud.py#L185) accesses `.tzinfo` on event start and end values. All-day VEVENT records contain `datetime.date` values, which have no `.tzinfo` attribute.

  A simulated all-day event in memory raises `AttributeError` through `CalendarWriter.events()`. The coordination calendar reader correctly interprets the same record as local-midnight busy time.

  **Cost and impact:** a displayed range containing an ordinary all-day holiday can fail to load through `/api/calendar`, while planning continues to treat the event as busy. This creates a mismatch between visible records and coordination behavior.

  **Fix:** reuse the existing date-to-local-midnight conversion in [calendar logic](../../representative/tools/calendar.py), preserving exclusive end dates and the owner's timezone.

- **11. Voluntary departure does not freeze the former member's view.**

  [Group view selection](../../coordinator/app/views.py#L23) and [Home assembly](../../coordinator/app/views.py#L196) load frozen departure records only for members marked removed. [Voluntary withdrawal](../../coordinator/app/membership.py#L180) marks the member withdrawn without saving the equivalent snapshot.

  An isolated invocation of the actual view functions returns a planted member name added after the viewing owner withdraws. Existing timestamp filters hide some later conversation records but do not freeze the current member list and group state.

  **Cost and impact:** a departed owner can learn later membership changes and current group state. This implementation disagrees with the technical specification's frozen departure behavior. The probe uses simulated records and changes no real group.

  **Fix:** save the same departure projection for voluntary withdrawal and removal, and use it in both Group and Home reads. Preserve access to the history the person is authorized to retain without adding subsequent information.

- **12. An interrupted representative switch can prevent sign-in after restart.**

  [Hosted provisioning](../../representative/provisioning.py#L245) changes coordinator enrollment and replaces `credentials.json` before [the service changes the account's representative kind](../../representative/service.py#L159). A process exit between these writes leaves a connected account with hosted credentials. Rollback closures exist only in memory.

  On restart, the connected account selects `open_connected_runtime`; its current-agent lookup requires the missing `credentials["agent"]`. Passing simulated hosted credentials to the actual lookup produces `KeyError: 'agent'` before any network access.

  **Cost and impact:** the account runtime cannot start, repeated restarts cannot repair it, and sign-in remains unavailable until operator repair. A live process-crash reproduction is not performed in this audit; the failure follows from the persisted write order and the reproduced startup requirement.

  **Fix:** persist the replacement phase and recovery information before modifying enrollment or credentials. Reconcile interrupted switches before choosing and opening account runtimes on startup.

- **Verification and limits.** Selected existing checks pass despite these findings: 143 backend tests, seven subtests, and 86 web tests. The backend command is `.venv/Scripts/python -m pytest -p no:cacheprovider coordinator/tests/test_lifecycle.py coordinator/tests/test_planner.py coordinator/tests/test_planning.py coordinator/tests/test_plan_contract.py coordinator/tests/test_model_client.py representative/tests/test_tool_loop.py representative/tests/test_model_client.py representative/tests/test_disclosure.py representative/tests/test_probing.py representative/tests/test_structured.py evals/test_m5a_planning.py -q`, with bytecode generation disabled. Web checks use `npm test` from `web/`. These are selected mechanism checks, not a new full backend, browser, or live-model acceptance run. The audit starts no services, calls no paid providers, changes no owner data, and implements no fixes. Isolated reproduction outputs are recorded in the audit conversation; standalone execution traces are not attached to this report. Existing documentation openly identifies pending baseline comparison, browser acceptance, cloud deployment, and submission work; that unfinished work is not evidence of deception.
