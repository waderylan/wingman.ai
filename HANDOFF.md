# Handoff

## Current task

- The owner prepares a browser demo on the public website. Its activities are golf and an Applied AI study group. All seeded people and personal records are simulated. Do not create groups or record owner approvals for this setup.
- Live accounts alice, bob, carol, dave and erin retain their existing passwords in .env.cloud and their friendships. Alice, Bob and Carol have refreshed calendars, two notes each and one scoped rule each. Dave and Erin have refreshed independent calendars/preferences.
- Bob is busy December 20, 2026, 11 AM to noon; Carol is busy 3 to 4 PM. The corrected golf window is noon to 3 PM. Alice has a flexible Sunday preference and a fictional private audit marker. The initial Applied AI study slot is December 15, 5 to 6 PM, using existing materials for free. Times are Los Angeles time.
- Two Alice golf groups are Closed. Alice and Bob leave the older group organized by rylan. Histories remain readable. The owner creates fresh demo groups in the browser.
- The requested main commit is 5cd2a3e660437a247c2ea251f4261eecbb5ca1a6. Cloud-mode hosted representatives, Dave and Erin restart with current source. The website serves web-00009-j7l built from that commit. Coordinator code is unchanged by it and remains coordinator-00013-v6p.

## Open authentication blocker

- Public browser verification finds cross-user session inheritance: a fresh browser and a cookie-free GET /api/me receive Erin's signed-in identity. The pooled httpx client in web/server.py retains upstream Set-Cookie values and supplies them to callers that send no Cookie header. This contradicts the documented owner isolation.
- The verification session is signed out; an anonymous request then returns 401. This clears the observed leaked session only. Another login can populate the shared proxy cookie jar again.
- The owner authorizes the proxy fix and redeployment. The shared HTTPX client now uses a CookieJar policy that rejects upstream cookie storage while retaining connection pooling and explicit browser-cookie forwarding. All 11 proxy tests pass, including five checks that reproduce the leak without the fix. All 87 frontend checks and the web build pass.
- The corrected website image still needs container validation, deployment and public isolation checks. Do not call the live URL ready until those checks pass. Retain the original failed evidence.

## Evidence and owner instructions

- scratch/live-demo-setup/ contains inventory-before.json, replacement-plan.json, sanitized operations.jsonl, seed-complete.json, verification.json, deployment evidence and the owner-facing live-demo-run-sheet.txt. The run sheet contains golf, the reviewed correction, private exception, audit-message test, approvals, calendars and the Applied AI study group.
- All 48 public-account, source-readback, availability, friendship and service-version checks pass. These do not establish browser isolation: public-browser-initial.json/png records that failure. anonymous-session-containment.json records the temporary sign-out. proposed-session-fix.diff is an unapplied draft.
- No full new golf or study coordination run is claimed. The optional study office-hours conflict is deliberately added by the owner during the demo, rather than pre-seeded.
- Detailed Agent details inspectors remain off in the public configuration.
- scratch/demo-recording/ retains the 16:08 silent technical recording, narration, raw chapters and editable scripts. final-demo-cropped.mp4 removes its editorial top bar. That existing recording uses the isolated local accounts and its earlier second activity; it is not a recording of the new live study flow.
- docs/presentation/Personal_Agent_Coordination_Technical_Presentation.pptx is the separate 13-slide deck. The launch film is a separate promotional artifact and is not runtime evidence.

## Running

- Public website: https://web-50928469041.us-central1.run.app. Project gen-lang-client-0023778155, region us-central1. Current image/revision metadata is scratch/cloud-deployment/deployment.json.
- Cloud Run website/coordinator, production Firestore, Tasks and recovery Scheduler remain running. Cloud-mode laptop representatives use 9220/9120, Dave 9124, Erin 9125 and Nextcloud 8081. Status: powershell -NoProfile -File infra/local/run.ps1 -Mode Cloud -Action Status.
- Local main and isolated recording stacks are separate and untouched by this live data setup. The recording-only agent on 9168 is stopped. Original Sam services and existing tunnels are not removed.
- PROCESS_LOG.md belongs to Rylan Wade; do not write it. Automatic golf revision remains unreliable; use the explicit reviewed correction when required. No booking, purchase, general reliability or absolute privacy is claimed.
