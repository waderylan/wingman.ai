# Handoff

## Current task

- Consumer chat supports visible Working feedback, bounded waits, pending-message recovery, faster setup, useful ordinary follow-ups, concise in-chat review and conversational confirmation. Required personal purchases count as spending. The user requests the PR updated with the completed work.
- Work stays in the current checkout. An independent consumer-ui checkout owns PR #4; inspect its current branch and uncommitted files before integrating. Do not overwrite its consumer styles or publish another agent's unfinished edits. Git is authoritative for commit/publication status.
- Read AGENTS and the canonical brief, technical specification and assignment. Preserve stores, calendars, notes, approvals, credentials and original failures. Do not edit PROCESS_LOG. AI_LOG is ignored and append-only.

## Implementation

- One generic planning contract and shared request helpers serve setup and group corrections. Sparse context and people edits preserve untouched facts. Code converts stated duration quantities/units independently of available windows. Ordinary answers require an actual answer; factual acknowledgments derive from canonical state.
- A ready setup displays a concise review with its next action. An unchanged reviewed request may submit through ordinary confirmation. Facts plus send produce a fresh review. The original request and operation ID remain immutable during uncertain creation recovery; same-body replay returns the same group even when time or directory state changes.
- MiniMax M3.1 Flash serves the configured intake role through the existing model client; private and coordination judgments retain Super. Intake physical waits are 15 seconds; active setup/shared model work is bounded to 45 seconds. Provider failures remain recoverable, without treating a failed turn as completed submission.
- Current private status uses the Home read-only summary path after one bounded router call. General questions read all current records, selected references retain their subset, and approval-only requests filter the fresh coordinator pending index. No private evidence or second model call is needed. Source-change notices and durable retry modes remain intact.
- Web search is one switch (`web_search`, off by default) set only by the globe button; in a group only the organizer changes it. Saved requests that carry `research.enabled` or `research.allow_new_options` fail validation on edit; no compatibility path exists, and the main store is not rewritten.
- Shared Working feedback has elapsed time and reduced-motion support. Private/group messages enter the transcript immediately and reconcile stored operation receipts even when their HTTP response is lost. Same-ID retries and newer unsent text remain safe.
- Independent spending assessment covers every required participant purchase regardless of payer. Unknown totals block approval/Agreed. Turning web search off preserves otherwise valid monetary evidence. Existing unassessed plans require organizer Edit request, review and Apply changes; old approvals do not authorize new terms.

## Evidence and limitations

- EVALUATION owns measured outcomes; evals/results/conversations.json is the latest sanitized conversation result. Prior agreement/injection evidence retains its own source identity and is not claimed as a fresh current-source agreement run.
- Main source fingerprint is 7899f95cb004d5d6171603b3e1b24757c913a9ada1588ad8d987ee24b3d12251; browser bundle main-QKRrQ6dh.js. Frozen failures and later exposed recoveries remain separate. No final-source held-out success rate is claimed.
- Observed setup replies take roughly 2–7 seconds. Final private pending status returns all four authoritative pending plans in 15.213 seconds, with one router call and 2,452 input tokens. The earlier 6.511-second response is incomplete and remains a failure. Provider latency varies.
- The paid terrarium plan is actually Blocked with unknown cost, unknown evaluations and zero decisions. No live approval POST is attempted. Pending receipt/retry, desktop/mobile review and reduced-motion behavior have browser evidence. Model intake wire arguments are not captured.
- Backend/evaluation has 603 passing tests plus seven passing subtests against the 8086 test emulator; web has 55 and ADK 20. An isolated live-model run with simulated owners covers web search off and on in setup, private chat and a group. An isolated run with simulated owners (scratch/m5a/20261130123438-note-activity-abe8) asks a participant privately about a note against the requested activity, Blocks naming that activity when the preference is kept, and Blocks naming the missing cost when it is accepted. Its first re-check needed a delivery retry after the model repeatedly sent the spending assessment as quoted text; the tool loop now states that correction, which has no isolated rerun. The owner has not run this flow in the browser.
- Human owner acceptance, fair standalone baseline, cloud deployment and assignment submission artifacts remain pending. Generated suggestions can still imply affordability without verified costs; stored price/approval enforcement remains separate.

## Running services

- Main coordinator 8010 and apps 9201–9204 run the current main source. All four local accounts use America/Los_Angeles; Nextcloud events keep their original instants. Groups created before that change keep their saved timezone. The main store retains owner-created groups; do not rewrite their decisions silently.
- Do not run `docker compose up` on this machine without approval: the running `local-firestore-1` container predates `infra/local/compose.yaml`, has no volume or snapshots and holds every local store in memory. Recreating or stopping it erases all groups.
- Also listening, on earlier source: coordinators 8055, 8056, 8065, 8066 and 8075 and apps 9351–9354, 9361–9363, 9471–9473 and 9481–9482. All project stores share the 8085 emulator.
- Nextcloud runs on 8080; test emulators run on 8086, 8087 and 8089. No cloud deployment is claimed.
