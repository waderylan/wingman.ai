# Evaluation

## Scope

The [assignment](assignment/Assignment_4_Description.md) governs the evaluation requirements. M5a's protocol and acceptance gates are defined in the [planning specification](Planning_Self_Correction_Spec.md). Results use fictional people and records with simulated owner actions. Actual coordinator processes, model calls, A2A messages, Firestore records and calendar writes execute during controlled runs; these runs are separate from owner browser acceptance.

## M5a development verification

Development cases are available to implementation authors for debugging. They are not held-out measurements and do not establish a reliability rate or an improvement over the baseline.

| Run | Observed outcome | Inspected evidence |
| --- | --- | --- |
| `development-study-first` | Fails: changed calendar produces a real objection and shared busy-time answer, but generated replacement targets do not match the recorded objection. Planning stops without agreement. | Saved invalid model outputs, actual A2A evaluations, immutable proposals and unchanged source event. |
| `development-study-target-grounding` | Passes: a new busy event invalidates the earlier approval; a generated replacement changes the time dependency and executes a clear alternative; fresh exact-term approvals produce Agreed. | Two saved model-generated strategies, linked execution and external mismatch, changed executable policy, matching verification, rejected stale approval, one authoritative linked commitment per owner and no exact private-canary matches. |
| `development-dinner-baseline-second` | Single-step baseline passes: unknown quoted cost blocks agreement; the organizer reviews and supplies a quote; new checks and approvals produce Agreed. | Null initial price, reviewed request revision, exact current approvals, freshness checks and authoritative linked commitments. |
| `development-dinner-strategy-serial` | Strategy mode passes the same unknown-price/request-correction workflow and reaches Agreed. A reviewed request correction alone does not count as a genuine strategy change. | Current request revision, known supplied quote, exact approvals, fresh checks and linked commitments. |

Private raw records remain under the corresponding `scratch/m5a/<run>/` directory. Sanitized `result.json` files retain all reported predicates and failures. Exact-string canary absence is limited evidence and does not measure inference leakage. Interrupted setup and failed model probes remain separate artifacts; they are not silently replaced by passing runs.

## Integration and source review

- The coordinator and representative suite passes 261 tests against isolated emulator projects. The native ADK suite passes 10 tests. The web suite passes 28 tests and its production build succeeds. These checks establish covered behavior, not real-system reliability.
- A fresh isolated full source review has no remaining material findings after focused rechecks. Recovery fixes cover lost A2A tasks, duplicate refused requests, durable completed model responses and separate verification records/events for each proposal. The review report is `scratch/m5a/full-code-review/feedback.json`.
- Four actual natural-language queries cover shared group questions, private group lookup, conversational dinner setup and a time correction. Responses retain the current approved terms and the corrected setup fields. Desktop and 390-pixel browser checks show no page errors or horizontal overflow. The setup draft creates no group. Evidence is `scratch/m5a/natural-queries.json`; these are simulated interactions, not owner acceptance.

## Frozen paired comparison

The controlled comparison runs eight independently designed held-out cases three times per mode: 48 planned runs and 24 pairs. Each uses fresh simulated accounts and an isolated emulator project. Mode order alternates; fixture expectations remain unchanged. Production source SHA-256 is `d1284b63b24514649b23df38b76249de465811f2d119313b29e5d295e929eb27`; the held-out fixture SHA-256 is `1140d28e03d7cbd26dcc72a48ef00585b54464cd5561aac0f7adb92106ed82ea`. The running comparison retains each result in `scratch/m5a/frozen-heldout-48/results.json`. Aggregate outcomes remain pending.

## Provider limitation

The configured Nebius account denies access to the primary coordinator model. Real M5a probes use the configured NIM fallback; failed primary attempts remain in the attempt records and missing usage remains unknown. This is an account-access observation, not evidence of a global model retirement. Current provider evidence lives in [providers.md](research/providers.md).

## Remaining gates

- Complete the frozen held-out paired comparison and report every started run, including failures, setup failures, timeouts and unknown usage. Report exact denominators, models, source fingerprints and added planning overhead; no superiority claim is established by development cases.
- Inspect real restart recovery, ADK interoperability and three prompt-injection executions with traces and mitigations. Unit checks do not substitute for those executions.
- Finish the fresh full code review and address material findings before declaring the implementation verified.
- M5/M5a owner browser acceptance, M6's broader evaluation and cost report, and M7 submission artifacts remain separate work.
