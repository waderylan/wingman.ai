# Handoff

## Current task

- `main` contains the connected-representative and membership workflows plus the review fixes. [PR #7](https://github.com/waderylan/csci599-capstone/pull/7) is merged; `origin/main` is the shared source. Only the coordinating Codex session commits; implementation subagents do not commit.
- The owner browser demo remains pending. Read `AGENTS.md`, the brief, technical specification, assignment and `EXTERNAL_AGENTS.md`. Do not edit `PROCESS_LOG.md`.

## Implementation and verification

- Agreed plans notify every member's agent through durable PlanAgreed work; connected test agents record those times as busy for other groups. Dave's invalid-field errors identify valid fields, and exhausting the model-call limit fails cleanly.
- Connect Check requires correct key separation and a sample plan verdict within 60 seconds; malformed replies fail cleanly. Real Dave and Erin checks pass locally and through HTTPS; swapped keys fail.
- Any member adds their own accepted friends in group chat; only the organizer removes people. New members join under their own permissions, check the current terms and approve. Only a current proposal from the current request retains other approvals; edited requests require fresh approval. Active planning excludes departed members' constraints. Closed groups reject late joins, retain owner sharing controls and use generation-bound join deadlines. Removed members cannot act or rejoin; their history is frozen at departure and hosted grants revoke during sync.
- Tests: 806 coordinator/representative/planning tests plus 7 subtests pass. Regressions cover stale request approvals, Closed joins and owner sharing, departed-member constraints, deadline generations and legacy recovery, real-SDK Chat cancellation/replay, and durable replacement rechecks through the real coordinator API with simulated data on 8086. Live simulated Erin over HTTPS receives one send for two overlapping requests; reloading the local relay replays the persisted reply without a network call. Owner browser acceptance remains pending.
- Connected Chat coalesces overlapping operation IDs through saved task receipts and replies; runtime close cancels local relay tasks. Reconnect and switch save owner-local refresh intent before enrollment changes, then retry exact notices with per-group progress after failures or restart.
- The Firestore snapshot wrapper is packaged into `capstone-firestore:local`; only its persistent state volume is mounted. All 510 coordinator documents match their export digests after import and a live restart. The backup remains in the main checkout at `scratch/firestore-activation-20261201/`.

## Running services

- The main checkout is on `main` and runs the committed main source: coordinator 8010, owner app `http://localhost:9200`, hosted A2A 9100, Dave 9104 and Erin 9105. The scratch text-only connect-demo agent remains on 9106. Nextcloud runs on 8080; persistent app Firestore on 8085; tests use the separate emulator on 8086.
- Three local cloudflared processes expose only the A2A ports. `powershell -NoProfile -File infra/local/tunnels.ps1 -Action Status` lists their current HTTPS URLs. Generated configurations and process manifests live in ignored `scratch/tunnels/`; recreating tunnels requires seeding and restarting services. Public cards, registered addresses, bearer authentication and real plug-in verdicts pass through those HTTPS URLs. Cloud Run is not deployed.
- The two Firestore verification containers created for this fix are stopped; their volumes and backups are retained. The state before the connected-agent migration remains in `scratch/state-backup-20261201-1621/`.

## Owner demo and remaining work

- At `http://localhost:9200`, sign in as simulated Alice. Create a group with Bob through the browser, then message `Add Carol`. Carol joins and checks the plan; only her new exact-term approval is required if Alice and Bob already approved unchanged terms. As Alice, message `Remove Bob`; other approvals stand. The people list identifies the organizer. Bob sees only his departure history and cannot send or approve.
- The connected-representative and membership browser demos, phone-width inspection, OpenClaw and M6 attacks remain pending. These are not completed by simulated tests. No submission or cloud milestone is started.
