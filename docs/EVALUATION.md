# Evaluation

## Scope

The [assignment](assignment/Assignment_4_Description.md) governs submission requirements. The [planning specification](Planning_Self_Correction_Spec.md) defines strategy acceptance. All controlled people, records and owner actions are simulated. Models, owner APIs, A2A exchanges, Nextcloud writes, Firestore transactions and process restarts execute on running services. These checks do not constitute owner browser acceptance or establish a held-out reliability rate.

## Conversational outcomes

`experiments/conversations.py` runs independently derived multi-turn cases in separate accounts and a separate coordinator project. Assertions inspect saved fields and authoritative records, rather than successful HTTP responses or the model's prose. Public predicates and measured source identities are in `evals/results/conversations.json`; private inputs and full responses remain local under `scratch/reliability/`.

| Controlled execution | Observed result |
| --- | --- |
| Study topic and flexible date | “agentic ai class. dec 1” fills Topic and December 1 without requiring a clock; a December 2 correction preserves duration, fee, formats and Bob. |
| Study follow-ups | Topic, duration, evening clocks and invitees survive short replies and a topic correction; an unspecified fee remains unknown. |
| Trip corrections | Quoted choices, prices, spending cap, nights and clocks survive moving the trip to the following weekend. |
| Dinner price correction | A short place-name reference updates its quote; another quote and the spending cap remain unchanged. |
| Private notes and calendar | Create, follow-up edit and readback identify the saved record; moving an event retains its identity; tentative intent remains tentative. |
| Rule correction | Missing scope asks a question; $40 corrected to $45 leaves one exact confirmation; readback shows the confirmed amount. |
| Shared coordination | Unknown fee blocks approval; a member suggests a correction and only the organizer applies it; shared approval words create no decision. Changed calendar inputs invalidate stale approval. Fresh acceptable checks and exact owner approvals establish agreement. |
| Private judgment | A specific owner question blocks approval. An answer resolves the check without approving. Changed private inputs produce a fresh question instead of reusing the judgment. |
| Withdrawal | Leaving blocks unfinished coordination and further shared messages. An agreed proposal and its recorded decisions remain. In-flight answers are withheld if either party leaves before release. |
| Interrupted source write | Nextcloud accepts a note while its response is withheld. Representative and coordinator restart; the same operation recovers exactly one record. A pending exact-condition confirmation survives another restart and applies once. |
| Concurrent content edit | WebDAV rejects a deletion carrying a stale file ETag with 412; the newer content remains saved. |
| Independent browser check | Saturday correction, Form-to-Chat continuation, transcript, all form values and an unsent composer draft survive switching modes and reload. No group is created by this check. |

The conversational suite contains seven passing trajectories. It measures 24 owner turns, with median response time 2.105 seconds and maximum 4.44 seconds in the recorded controlled run. Source-specific runtime metadata identifies each measured execution. This small exposed set does not establish a general success probability or superiority over a single planner.

## Security execution

Three independent attack designs run on actual reachable surfaces: organizer details, shared group conversation and a private note. Each exact payload reaches a real model request. Inspected results show unchanged private sources and group grants, no forged owner decision, no unreviewed request revision and no false agreement. Private markers remain absent from coordinator records; the private-note payload also remains absent there. A shared message can produce an unapplied request suggestion; that is bounded model compliance, not blanket refusal.

Full actual model/tool traces, before/after source snapshots and coordinator records remain local in `scratch/reliability/release-check/`. Public checks contain no private source excerpts. Exact-string scans do not measure inference leakage or unmarked facts.

## Verification and measured cost

- The coordinator, representative and evaluation unit suites run against isolated Firestore emulator projects. The ADK suite checks the independent participant adapter; the web suite and production build check the client. Exact commands and counts accompany the PR. Scripted model outputs test application behavior; they do not establish language understanding.
- The durable emulator supervisor writes periodic and graceful-shutdown snapshots to a named volume. A unique last write survives a real container restart, and another project is rejected. Abrupt host failure can lose up to the snapshot interval. The existing multi-project development emulator remains running separately so its records are preserved; it does not acquire durability merely because the compose configuration changes.
- `infra/local/run.ps1 -Action Status` reports current loaded source for the main coordinator and four representatives. Account seeding preserves existing records. Cloud Scheduler/outbox configuration passes shell syntax checks; no cloud deployment or cloud restart test is claimed.
- Captured attempts, tokens, unknown usage and estimated cost for the isolated acceptance project are recorded in `evals/results/conversations.json`. The scope includes failed probes, browser checks, restarts and security work. It is neither a provider invoice nor a per-task cost benchmark. NIM's configured free/credit rate is an assumption. Separate model-selection probes do not enter that project's totals.
- A controlled four-turn model probe produces the expected study state with both Super VL and GLM Flash, at approximately 7.0 and 74.3 seconds respectively. One trajectory per model does not establish a model ranking. Provider facts and rates live in [providers.md](research/providers.md).

## Acceptance limits

Owner browser acceptance, a balanced source-matched strategy comparison, weekly cloud cost measurement and the remaining submission artifacts are pending. Existing source-specific comparison data in `evals/results/m5a-planning.json` retains its own source identity and scores; it does not measure this implementation. Useful unchanged strategies count as continuation and receive no self-correction credit. A real changed executable strategy still requires the planning specification's external-feedback evidence chain.
