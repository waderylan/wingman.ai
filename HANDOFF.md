# Handoff

## Current task

- `refactor/project-structure` contains the code cleanup. The branch is unmerged and unpushed. The code revision is `fdcb0f8`; the final documentation commit records verification.
- `AGENTS.md` defines the current structure, extension rules and verification requirements. `CLAUDE.md` imports it. `PROCESS_LOG.md` belongs to Rylan Wade and is unchanged.

## Code organization

- `shared/` owns public search, the provider/model catalog and provider tool-call parsing. `schemas/validation.py` owns schema loading and reference resolution.
- Coordinator endpoints and HTTP models are separate from read-only group/Home projections. `Lifecycle` delegates to membership, decisions, planning and research transaction modules; pure decisions live in `lifecycle_rules.py`. The dispatcher owns claims/retries; `planning_work.py` owns claimed planning execution.
- Private setup separates transcripts, sparse updates, reviews and research. Personal calendar, note and rule tools bind to one owner turn and use `OwnerWrites`. Owner chat keeps routing, execution and recovery. The owner-authenticated coordinator client is separate from browser endpoints.
- React screens import account context, hooks, navigation and focused components directly. Visual styles and product flows are unchanged. Key classes and functions have selective docstrings.
- Dependency versions, canonical JSON contracts and persisted record formats are unchanged. Transaction/execution body comparison confirms 29 relocated methods preserve their executable bodies after receiver and canonical-import renames.

## Verification

- Backend: 806 tests and 7 subtests pass against the separate Firestore emulator on 8086. Frontend: 85 tests and the production build pass. Plug-ins: 29 ADK tests and 10 text-agent tests pass.
- Two isolated simulated-owner browser scenarios reach Agreed through actual model calls and authenticated A2A: paper folding with Alice, Bob and Dave's ADK agent; table-tapping rhythms with Alice, Carol and Erin's text agent.
- Real checks cover private note/calendar/preference writes, authoritative readbacks, cross-account isolation, sparse setup corrections, organizer-applied timing changes, stale approval rejection, exact approvals and final freshness. Shared approval words create no owner decision.
- Coordinator and representative restarts preserve pending decisions, browser sessions and private records. Post-agreement representative restart preserves one linked calendar event per hosted owner. Both connected agents retain their agreed time.
- Readbacks inspect 93 paper-scenario coordinator documents and 65 rhythm-scenario documents. Private canaries and note/event titles are absent from shared storage and coordinator model inputs.
- Evidence includes the rhythm setup guard rejecting invalid model-supplied supporting quotes and an unchanged saved-turn retry succeeding. Browser evidence also retains a selector failure for duplicate Approve controls and successful continuation of that same group. Neither issue changes product behavior.
- `scratch/refactor-verification.json` indexes logs, real-system evidence and screenshots. `scratch/refactor-live/` retains simulated records. These checks do not complete the owner's browser acceptance or establish a general reliability rate.
- The coordinator container builds from the repository root, starts against the real test emulator and returns ready health with code revision `fdcb0f8`. Its unauthenticated owner endpoint returns 401. Cloud Run is not deployed.

## Running services

- Coordinator: 8010. Representative service: `http://localhost:9200`, hosted A2A: 9100. Dave: 9104. Erin: 9105. The local runner reports the coordinator and representative service running the current source.
- Nextcloud: 8080. Application Firestore: 8085. Test Firestore: 8086. The ten existing application groups retain their state, request/proposal references and memberships across the main-service restart.
- Both isolated verification stacks and the `capstone-refactor-check-20261201` container are stopped. Their records, logs, screenshots and container artifacts are retained. Other unrelated development processes are not managed by this task.

## Outstanding

- The refactor branch is available for review and merge; nothing is pushed or merged.
- Owner browser acceptance, cloud deployment and submission milestones remain separate work. No new milestone starts in this task.
