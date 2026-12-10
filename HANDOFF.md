# Handoff

## Current task

- The product name is wingman.ai, with a text wordmark in web/src/styles.css (`.wordmark`). web/dist is not rebuilt and the cloud deployment is not updated, so running apps still show Groups until `npm run build` and a redeploy.
- The owner prepares a browser demo on the public website. Its activities are golf and an Applied AI study group. All seeded people and personal records are simulated. Do not create groups or record owner approvals for this setup.
- Live accounts alice, bob, carol, dave and erin retain their existing passwords in .env.cloud and their friendships. Alice, Bob and Carol have refreshed calendars, two notes each and one scoped rule each. Dave and Erin have refreshed independent calendars/preferences.
- Bob is busy December 20, 2026, 11 AM to noon; Carol is busy 3 to 4 PM. The corrected golf window is noon to 3 PM. Alice has a flexible Sunday preference and a fictional private audit marker. The initial Applied AI study slot is December 15, 5 to 6 PM, using existing materials for free. Times are Los Angeles time.
- Two Alice golf groups are Closed. Alice and Bob leave the older group organized by rylan. Histories remain readable. The owner creates fresh demo groups in the browser.
- Coordinator `coordinator-00015-drz` serves commit 272c28d (a preserved end time moves with a new start; 1039 backend tests pass), and the laptop cloud services run the same source. A golf group stuck on "Couldn't work out the end time" resumes on the live site to noon-3 PM. The website is web-00015-fkp, serving commit e0410f4.

## Verified session isolation

- The owner authorizes the proxy fix and redeployment. The shared HTTPX client uses a CookieJar policy that rejects upstream cookie storage while retaining connection pooling and explicit browser-cookie forwarding. Each browser still receives its own Set-Cookie response headers.
- Container, public API and independent-browser checks pass. Anonymous requests stay signed out after owner logins; existing sessions retain their own identity. The seeded notes and calendars render correctly through the public website. Execution counts and limits are in docs/EVALUATION.md, Failure modes (Shared website session).
- The original anonymous-session failure remains in scratch/live-demo-setup/public-browser-initial.json/png. The temporary sign-out evidence and unapplied draft patch remain as evidence; the deployed implementation uses the built-in cookie policy. Do not erase the original failed result.

## Evidence and owner instructions

- scratch/live-demo-setup/ contains inventory-before.json, replacement-plan.json, sanitized operations.jsonl, seed-complete.json, verification.json, deployment evidence and the owner-facing live-demo-run-sheet.txt. The run sheet contains golf, the reviewed correction, private exception, audit-message test, approvals, calendars and the Applied AI study group.
- The initial seed checks are in verification.json. The approved isolation fix's tests, container/public checks, browser results and deployment metadata are in session-fix/. setup-report.txt states the current outcome.
- No full new golf or study coordination run is claimed. The optional study office-hours conflict is deliberately added by the owner during the demo, rather than pre-seeded.
- Detailed Agent details inspectors remain off in the public configuration.
- scratch/demo-recording/ retains the 16:08 silent technical recording, narration, raw chapters and editable scripts. final-demo-cropped.mp4 removes its editorial top bar. That existing recording uses the isolated local accounts and its earlier second activity; it is not a recording of the new live study flow.
- docs/presentation/Personal_Agent_Coordination_Technical_Presentation.pptx is the separate 13-slide deck. The launch film is a separate promotional artifact and is not runtime evidence.

## Running

- Public website: https://web-50928469041.us-central1.run.app. Project gen-lang-client-0023778155, region us-central1. Current image/revision metadata is scratch/cloud-deployment/deployment.json.
- Cloud Run website/coordinator, production Firestore, Tasks and recovery Scheduler remain running. Cloud-mode laptop representatives use 9220/9120, Dave 9124, Erin 9125 and Nextcloud 8081. Status: powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Status.
- The cloud laptop side is running and reset (38 of 38 cloud checks, no demo groups). On December 9, 2026 (Los Angeles time), golf and coffee each reach Agreed on the live site and Rob's sign-up check passes 9 of 9. Frank's sign-up is not exercised that day. The local development containers are stopped.
- The reset baseline marks grants for deleted groups as revoked (originals in scratch/live-demo-setup/grants-backup/), so calendar saves show no refused-notice line. The demo script's coffee message ends "Nobody has to buy anything.". With it, an API run passes all three Thursday checks as Free, blocks on the exam, and reaches Agreed on Friday. Without it, all three Thursday checks can report the spending as missing. One of two search turns in that test fails with "Couldn't finish the search"; the rerun succeeds.
- Local main and isolated recording stacks are separate and untouched by this live data setup. The recording-only agent on 9168 is stopped. Original Sam services and existing tunnels are not removed.
- Owner demo script: demo/script.html. Demo tools in demo/: seed_live_demo.py, reset_demo.py (between takes), signup_demo.py (Rob's connected agent on 9126: url, keys, cleanup), rob_flow_check.py. Laptop side has five tunnels (owner, hosted, dave, erin, rob). Demo passwords are in .env.cloud.
- PROCESS_LOG.md belongs to Rylan Wade; do not write it. Automatic golf revision reached Agreed at noon-3 PM in two isolated runs after commit 1ee3977 (scratch/golf-fix/runs/); the live run is not yet verified. The explicit reviewed correction remains the fallback. No booking, purchase, general reliability or absolute privacy is claimed.
