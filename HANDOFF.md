# Handoff

`AGENTS.md`, the project brief, technical spec, and assignment govern this repository. Address the owner as rwade; use short technical bullets. Rylan Wade is the external name.

## Working rules

- Work in the current checkout on main. Commit working blocks; push only when rwade asks.
- rwade authorizes subagents. Reviews and simulated-owner checks use isolated agents given only the brief/spec and the current requested behavior.
- Start background services hidden and use headless browsers. Never touch port 8000; it belongs to another project.
- The owner runs and accepts milestone demos in the browser. Automated checks on simulated accounts do not count as owner acceptance.
- Keep the project brief and launch video brief unchanged unless rwade asks to edit them. `PROCESS_LOG.md` belongs to Rylan Wade.

## Current state

- M1-M4 run locally. M5 includes the owner apps, user-created groups, coordinator planner, and shared Group conversation. Owner acceptance remains pending.
- Group uses one shared React view for default representatives and Dave's ADK approvals app. Every member sees the same recorded entries; person labels and conventional group titles vary by viewer. Representatives show one named label without a second "Your representative" line. People and representatives have distinct colors; the coordinator is distinct. Conversation text uses iMessage-style bubbles: own person/representative messages on the right in blue, others on the left in speaker tints, coordinator neutral; A2A details sit beneath the bubble. Current terms, approval state, and controls stay beside the conversation; technical A2A fields are collapsed per entry. On mobile, current terms collapse above it.
- Home colors Agreed groups green. Calendar renders Agreed plans as green read-only entries and Proposed plans as outlined read-only entries; each links to its group conversation. Group links focus Calendar on its date. These are projections of coordinator state, not writes to Nextcloud.
- Default representatives read private notes during evaluation. Direct owner preferences can cause proposal-specific objections backed by a known note and exact quote. Citation validation and the disclosure gate keep evidence private; notes do not write structured rules, change grants, or approve proposals. Meaning remains model-evaluated.
- Owner-app note edits participate in source fingerprints and notify groups. A dedicated poll for edits made directly in Nextcloud Notes is not implemented; subsequent evaluations or source checks consult them.
- Deferred learning and clarification ideas are in `docs/Improvement_Ideas.md`, explicitly requested by rwade. Automatic learning is not implemented.

## Current requested work

- rwade requests an easy New group chat, committed first, followed by an intuitive rework of Calendar, Notes, Chat, and Rules using the coordination UI's visual clarity rather than copying its content.
- Intake keeps validated partial drafts, uses full field metadata, resolves natural/date-only owner-local windows, preserves nights and per-person caps, and grounds price/invitee changes in owner input. Unknown monetary amounts stay explicit nulls through form, request, planner and participant checks; no approval or Agreed transition is allowed until amounts are supplied.
- New group opens in Chat, retains the draft across reloads, previews known facts and Unknown costs, and requires explicit review/Create. Model or validation failures lock Review rather than silently accepting a failed correction. Replies are not sliced at 600 characters.
- First phase verification: 66 representative tests, 41 coordinator tests, 7 plug-in tests, and 15 frontend tests pass; build passes. Live model transcript/restart/correction: `scratch/intake-work/ski-8b6a0971/results.json`. Isolated real A2A over real Bob records returns unknown for null price: `scratch/intake-work/unknown-money-live.json`. Independent browser checks pass the ski flow, correction, review, reload and 390px layout without creating a group: `scratch/intake-work/browser/`.
- Intake is committed as `189df4f`. Calendar/Notes/Chat/Rules use the shared app style: selected-day agenda and event dialog; searchable notes with visible draft/save/failure state; private chat bubbles with linked verified results; type and priority filters separate from Sharing. Calendar uses owner-local today and retains the selected day across views. Group-to-calendar links include the plan date, including blocked plans.
- Notes serializes conditional writes across editor remounts, retains unsaved text in session storage, and shows failure status beside the affected note after navigation. Retry reconciles an uncertain outcome; stale edits require an explicit discard before reloading saved text. No automatic note learning is implemented.
- Dave's standalone entry point establishes the shared-schema import path before importing its evaluator. Its actual app and A2A Agent Card load after restart.
- No push is requested.

## Verification

- Representative tests: 66 passed. Coordinator tests: 41 passed against isolated emulator projects. ADK plug-in tests: 7 passed in its own environment. Frontend tests: 17 passed; production build passes. No dependencies added.
- Real A2A to the running Bob representative evaluates the existing taco proposal as an objection on venue. The exact private note text is absent from its released response and all 68 coordinator group/model-call/outbox documents inspected. Evidence: `scratch/group-ui/bob-note-a2a.json`.
- A real coordinator restart preserves both existing group states, proposal versions, and approval history. Evidence: `scratch/group-ui/coordinator-restart.json`.
- An independent read-only browser check on simulated Alice/Bob/Dave accounts confirms matching shared conversation records, owner timezones and own labels, viewer-relative conventional titles, collapsed technical details, desktop/mobile/light/dark rendering, mobile collapse, and working Agreed/Proposed calendar links in week/day/month views. No horizontal overflow or page exceptions in inspected states. Evidence: `scratch/group-ui/independent-review/`.
- New approval submissions and blocked-state interactions are not exercised in this browser check. Existing route/lifecycle tests cover decisions and stale approvals. This check does not replace M6 evaluation or owner acceptance.

- The iMessage-style bubble layout passes a read-only browser check across Alice/Bob/Dave on desktop/mobile in light/dark themes: own speakers align right, others left, protocol details expand, and no document overflow or page exceptions occur. Evidence: `scratch/group-ui/bubbles-review/`.
- Personal-page browser evidence is in `scratch/personal-pages/review/`: desktop/mobile, light/dark, owner-local Calendar navigation, event-dialog cancellation, Notes search and selection, Chat draft retention and exact-note result links, Rules filters/editors, and Sharing controls. One explicitly simulated read-only private Chat query checks owner timezone; personal records, rules, groups, and owner decisions remain unchanged. Notes mutation checks use browser-intercepted responses only.
- Mocked Notes checks confirm visible PUT503 failures after navigation, retained draft/error on return, HTTP412 recovery on desktop/mobile, and waiting for a delayed save before reusing the returned ETag. These are browser behavior checks, not evidence of new live writes. Both existing groups retain their state and current proposal after the representative restart.

## Running locally

- Firestore emulator: 127.0.0.1:8085. Nextcloud: 127.0.0.1:8080. Docker volumes and owner records remain intact.
- Coordinator JSON API: 127.0.0.1:8010; current startup uses `--env-file .env`.
- Alice: http://alice.localhost:9201; Bob: http://bob.localhost:9202; Carol: http://carol.localhost:9203; Dave: http://dave.localhost:9204. Each simulated password is the lowercase first name. A2A ports: 9101-9104.
- All four agents/apps and the coordinator run; authenticated home responses and all four Agent Cards are inspected. Verification services on 8020/9121-9124/9221-9224 and the isolated intake A2A service on 9152 are stopped. Cloud deployment is not run.
- Current service logs: newest per-service files in `scratch/intake-work/`; group UI review artifacts remain in `scratch/group-ui/`. Coordinator restarts produce transient connection errors in polling agents, which retry.
- Do not reseed over the owner's groups. `infra/local/seed.py` resets state and records.

## Existing owner groups and open work

- `dinner-69b7d0b2` is the owner's taco group, Agreed on version 1. The updated source check asks Alice/Bob to Reopen; existing agreement remains until an owner confirms. A direct diagnostic A2A evaluation returns Bob's objection; no owner decision is forged or changed.
- `dinner-405309c7` is the In-N-Out group with Alice/Bob/Dave, awaiting approvals on version 2 after source fingerprints change. Earlier decisions remain in its conversation/history.
- The browser owner should refresh, inspect both accounts' conversation, expand an A2A response, follow Calendar links, and use Reopen on the taco group to exercise the changed evaluation.
- E7 fair baselines, M6 evaluation deliverables including three real injection traces, and M7 submission remain open. Do not start them unasked.
- Cloud configuration exists but deployment/project billing/tunnels are not verified. Dave has no durable local approval graph; coordinator decisions persist. Pending A2A tasks in participant adapters are in memory and retried by the coordinator.
- Intake uses guarded draft updates; semantic interpretation remains model-dependent and organizer review remains required. Agreed calendar projections do not themselves become busy records for future evaluations. Those are documented improvement ideas.
- Owner-held brief/spec differences include fixed supported types, unanimous agreement, auto-join, and unimplemented leave/revoke. The launch-video brief is not an application requirement.
