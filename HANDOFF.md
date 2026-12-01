# Handoff

## Current task

- Branch `accounts-friends-setup` holds the accounts, friends and account setup work in two commits: one representative service that hosts every account, then friends, friend pickers and account setup. The spec's Accounts and setup milestone is written and its owner demo is pending.
- Work stays in the current checkout. Read AGENTS and the canonical brief, technical specification and assignment. Preserve stores, calendars, notes, approvals, credentials and original failures. Do not edit PROCESS_LOG. AI_LOG is ignored and append-only. Git is authoritative for commit and publication status.

## Implementation

- One service process (`python -m representative --config representative/config/service.json`) hosts every account: the owner app at `http://localhost:9200` and A2A at `http://127.0.0.1:9100/a2a/<owner id>`. `representative/runtime.py` builds one runtime per account, `representative/service.py` starts them and runs one scheduler, and `representative/chat/host.py` signs people in and passes each `/api` request to the session owner's app. Isolation between accounts is enforced in code in the one process: session to owner runtime, and one coordinator token per A2A path. Tests present one account's session on another's API and one account's token on another's path.
- Accounts: username and password (scrypt, SQLite `infra/local/state/accounts.sqlite`), no reset. `representative/provisioning.py` creates the state directory, Nextcloud user, coordinator enrollment and the account row, last, and undoes every resource as soon as it can exist (a lost enrollment response is removed through the enrollment's DELETE; an empty leftover state directory is reused, any other is refused as taken). A sign-up whose runtime cannot start is undone completely. Sign-out raises the account's session generation in the account store, which ends every session signed before it. The coordinator's `POST /api/enrollments` needs `ENROLLMENT_TOKEN`; `ALLOW_LOCAL_AGENT_URLS=1` is the local exception for http and loopback agent URLs. `simulated` is a boolean in the profile: seeded personas are simulated, signed-up accounts are not.
- Friends: coordinator `friendships` collection and `/api/friends*`. `/api/users` returns accepted friends only, group creation refuses a non-friend invitee, and removing a friend leaves shared groups unchanged. The Friends screen, friend requests under Needs you on Home, and friend pickers in New group (chat and Form) and the Home composer are in the web app. Seeded personas are friends of each other.
- Weekly repeating events are created, edited and deleted as whole series through the owner write path, chat tools and Calendar. A series with changed occurrences or an unusual pattern is read-only.
- Account setup (`representative/agent/setup.py`, `representative/chat/setup_routes.py`, `web/src/screens/Setup.jsx`) opens after sign-up: typed model proposals with no write tools, one review saved through `OwnerWrites` (must-haves still need confirmation), a code-only preview (`CoordinationWorker.preview`), and a Home card worked out from the records.
- `infra/local/run.ps1` runs the coordinator, the representative service and Dave's plug-in. `infra/local/seed.py` creates new accounts through provisioning (the coordinator must be running), migrates existing persona state in place, and creates the persona friendships. Experiment and evaluation scripts use the new accounts.
- The README Run section gives the order: Restart, seed, Restart.

## Evidence and limitations

- Representative tests: 306 passed with the Firestore emulator. Web tests: 64 passed.
- Not done: no browser run of sign-up, setup, Friends or the pickers; the owner has not run the Accounts and setup demo; the full model experiments have not been rerun against the new accounts; the Nextcloud user creation and deletion calls in `docs/research/nextcloud.md` stay marked Unverified until a new sign-up exercises them.
- EVALUATION owns measured outcomes; its results predate this branch and are not claimed for the one-service topology.
- Human owner acceptance, fair standalone baseline, cloud deployment and assignment submission artifacts remain pending.
- Free plans, calendar-conflict reporting, strategy targets, the shared spending rule and busy-time notes are merged from `free-plan-checks` (PR 6). Isolated real-model runs with simulated owners on that branch cover free, unknown-price, over-limit and calendar-clash plans; they have not been rerun on the one-service topology.

## Open items

- Existing groups cannot add people; the request edit has no friend picker.

## Running services

- At last check: coordinator 8010 and the representative service (9200 app, 9100 A2A, started 19:56 on November 30) run the current source with accounts alice, bob and carol; Dave's plug-in (9204, started 15:05) reports a source identity that differs from the working tree or none. `infra/local/run.ps1 Restart` loads the working tree.
- Do not run `docker compose up` on this machine without approval: the running `local-firestore-1` container predates `infra/local/compose.yaml`, has no volume or snapshots and holds every local store in memory. Recreating or stopping it erases all groups.
- Nextcloud runs on 8080. Other coordinators, apps and emulators from earlier runs may still listen; check `run.ps1 Status` and the port list before relying on a port. No cloud deployment is claimed.
