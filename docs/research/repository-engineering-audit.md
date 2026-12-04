# Repository engineering audit

- The audit identifies defects in model execution, resource use, evaluation accounting, monetary validation, calendar handling, privacy, and restart recovery. It finds no evidence establishing deliberate sabotage or attributing the defects to a particular model or author.
- The reviewed code is commit `631ac63bf622708bf08e592e36a366b8f21c7449`. Source links below refer to that implementation; the report adds no runtime changes.
- **Recheck after merge:** once the changes from both `eval-fixes` and `eval-suite` are on `main`, revisit every finding and confirm whether the failure still reproduces. Update the report with the checked commit and evidence, marking each finding fixed, still reproducible, or unverified. The current findings describe the audited commit, not the future merged code.
- Product scope and expected behavior come from the [project brief](../Agent_Coordination_Project_Brief.md), [technical specification](../Agent_Coordination_Technical_Spec.md), and [assignment](../assignment/Assignment_4_Description.md). Existing execution evidence remains in [Evaluation](../EVALUATION.md).
- Coverage includes the coordinator, hosted and connected representatives, shared schemas, web polling, deployment configuration, and evaluation paths. Evidence combines static inspection, independent reviews, selected existing checks, and isolated reproductions with simulated records and mock transports. This is not an exhaustive proof that every path is correct.
- Costs below describe reproduced token counts, configured request frequency, and operational consequences. Provider invoices and actual dollar losses are not measured. Production database costs do not describe charges from the local emulator.

- **3. Independent limiters do not enforce the shared provider quota.**

  [Service startup](../../representative/__main__.py#L34) creates separate owner and intake model clients. [Each client creates its own pacer](../../representative/models/client.py#L114), although both use the same provider credential. Coordinator and plug-in processes have additional independent request paths.

  An isolated admission probe permits 40 owner requests plus 40 intake requests in the same minute. The [configured NVIDIA limit](../../shared/models/catalog.py) is 40 requests per minute. This establishes a mismatch with the application's configured account limit; it is not a fresh measurement of the provider's enforced quota.

  **Cost and impact:** when traffic falls back from the primary provider, separate roles can collectively exceed the configured quota. Rate-limit failures consume requests, trigger additional retries, increase latency, and can stop useful work. A free inference route still has limited request capacity.

  **Fix:** share quota admission by provider credential across roles and processes. Queue or reroute work within the remaining allowance rather than letting each client independently spend the entire account quota.

- **7. Acceptance scoring misses contradictory descriptive commitments.**

  [Term scoring](../../experiments/m5a_planning.py#L521) checks that descriptive plan text is nonempty. The [acceptance inspection](../../experiments/m5a_planning.py#L944) relies on that check without executing all frozen descriptive expectations in `final_outcome.terms`, `checks`, and `oracles`.

  An isolated reproduction loads the frozen `held-study-1` case, which requests North Library. Otherwise valid terms with `plan="Meet at South Library."` produce `terms_errors=[]`.

  **Cost and impact:** the `request_and_private_terms` predicate can pass a plan that contradicts a public commitment. False passes can conceal regressions and misdirect further tuning. This reproduction does not prove that an existing recorded agreement is incorrectly scored.

  **Fix:** freeze explicit, machine-checkable predicates for required descriptive commitments and execute them independently of the application's own validators and semantic judgments. Retain each failed predicate with the started run.

- **Verification and limits.** Selected existing checks pass despite these findings: 143 backend tests, seven subtests, and 86 web tests. The backend command is `.venv/Scripts/python -m pytest -p no:cacheprovider coordinator/tests/test_lifecycle.py coordinator/tests/test_planner.py coordinator/tests/test_planning.py coordinator/tests/test_plan_contract.py coordinator/tests/test_model_client.py representative/tests/test_tool_loop.py representative/tests/test_model_client.py representative/tests/test_disclosure.py representative/tests/test_probing.py representative/tests/test_structured.py evals/test_m5a_planning.py -q`, with bytecode generation disabled. Web checks use `npm test` from `web/`. These are selected mechanism checks, not a new full backend, browser, or live-model acceptance run. The audit starts no services, calls no paid providers, changes no owner data, and implements no fixes. Isolated reproduction outputs are recorded in the audit conversation; standalone execution traces are not attached to this report. Existing documentation openly identifies pending baseline comparison, browser acceptance, cloud deployment, and submission work; that unfinished work is not evidence of deception.
