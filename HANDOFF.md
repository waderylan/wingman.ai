# Handoff

## Current task

- Runtime fixes are merged into main: db63eea. Commit 65e0d8b adds the reviewed 13-slide presentation. Cloud coordinator coordinator-00013-v6p and website web-00008-pvg serve 65e0d8b; direct health and source checks confirm it. Both cloud-mode laptop services and the local app load current runtime source.
- Public website: https://web-50928469041.us-central1.run.app. Project gen-lang-client-0023778155, region us-central1. Image/revision metadata lives in scratch/cloud-deployment/deployment.json.
- Post-deployment public checks pass 38 of 38. Four additional checks through the public website confirm clock-only follow-ups retain December 18–20 and the one-hour activity length. No group is created by that probe.
- The accepted golf recording path uses an explicit organizer correction from the rejected 11 AM start to December 20 noon–3 PM. Four owners approve; the group is Agreed, each hosted calendar has one matching linked event and Sam records PlanAgreed. Automatic golf revision remains unreliable and is not presented as fixed.
- The owner wants a simple recording that checks the assignment boxes. Omit the process restart from the video; explain persistence over saved records. Do not start another broad repair loop.

## Evidence and artifacts

- docs/EVALUATION.md, Demo rehearsal and setup corrections, records the passing and failed evidence. Backend: 1,031 tests plus 7 subtests. Text agent: 15 checks. Final real-model scope probes: 12 of 12. All people and records are simulated.
- .claude/worktrees/demo-prep/scratch/demo-runtime/20261205-142053/golf-simple/ holds the failed automatic revision, reviewed correction, four approvals and calendar readbacks. Group: group-07566ae8e9cae9a92fa60ce57ecdae13.
- The same runtime's portrait/ holds the second activity, refused stale approval, audit-message guardrail, restart evidence, final calendars and browser/final/ screenshots. Its successful continuation retains the failed initial approval checkpoint.
- docs/presentation/Personal_Agent_Coordination_Technical_Presentation.pptx contains 13 slides with notes.
- .claude/worktrees/demo-prep/scratch/hype-video/launch-reviewed.mp4 is a 57-second animated nine-hole example with a simulation label. Human listening remains pending.
- .claude/worktrees/demo-prep/scratch/demo-materials/ holds rehearsal-results.txt, run-sheet.txt, narration.txt, coverage.txt, artifact-review.txt and checks. The recording draft uses the manual golf correction and no process restart.
- scratch/cloud-deployment/demo-fixes-* holds deployment logs, public checks and the actual public setup probe. The PowerShell wrapper returns a nonzero result after native stderr output; service revisions, direct health checks and public functional checks confirm the deployment itself succeeds.

## Running

- Production Cloud Run coordinator/web, Firestore, Tasks and recovery Scheduler remain running. Cloud-mode laptop representatives use 9220/9120, Dave 9124, Erin 9125, Nextcloud 8081 and the recorded cloud tunnels. Use infra/local/run.ps1 -Mode Cloud -Action Status.
- Local main app: http://localhost:9200; coordinator 8010; hosted A2A 9100; Dave/Erin 9104/9105; Nextcloud 8080; application emulator 8085.
- Isolated simulated rehearsal: http://localhost:9240, coordinator 8020, hosted A2A 9140, Sam 9166 and its public tunnel. Project demo-golf-20261205-142053 uses the separate test emulator 8086. State and accounts remain as evidence. The worktree's scratch/demo_runtime.py status checks it; preserve its records.
- Original Sam/r1 on 9106 belongs to the resumed session and remains untouched. The separate public sign-up probe's temporary agent and tunnel are stopped; its account remains as evidence.

## Remaining

- Record and time the owner's video. The assignment specifies 5–10 minutes; the owner requests at least 10 minutes of material. The separate launch film does not replace runtime evidence.
- Owner browser acceptance remains separate from simulated rehearsals. PROCESS_LOG.md belongs to Rylan Wade and is absent; do not write it.
- No booking, purchases, universal reliability, absolute privacy or successful automatic golf revision is claimed.
