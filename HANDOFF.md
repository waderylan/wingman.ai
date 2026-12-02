# Handoff

## Current task

- Branch `connected-agents` (worktree `../Capstone-connected-agents`) implements the Connected representatives milestone. Its owner demo is pending; a pull request is open and is not to be merged until the owner says so.
- Read AGENTS, the brief, the technical specification (§5, §10, §13 for this milestone), `EXTERNAL_AGENTS.md` and `docs/Connected_Agents_Plan.md`. The plan moves to `archive/` once the milestone is accepted. Do not edit PROCESS_LOG. AI_LOG is ignored and append-only.

## Implementation

- A person signs up with a hosted representative or connects their own A2A agent. Each runtime is an account part plus a hosted part or a connected part (`representative/runtime.py`, `representative/connected/`, `representative/chat/hosted_routes.py`).
- Connect: `/api/connect/keys` reads the Agent Card and issues the Groups key and Chat key; `/api/connect/check` requires a wrong key refused, both keys accepted and a verdict from one sample plan check on the Groups key within 60 seconds. Malformed replies fail cleanly. A connect is claimed once by the flow that started it. Connected accounts have no Nextcloud user; their owner token never leaves the service.
- Connected accounts join groups with the owner token, relay Chat to the agent with the Chat key, show Check again after `owner_input_required`, and can Reconnect or switch to hosted from the avatar menu.
- The coordinator reads text answers (`evaluation_from_text`), asks again with a new message id after an unreadable one, and stores only fixed delivery reasons, never agent text.
- Test agents: Dave's Google ADK plug-in (`plugins/adk-agent/`) and Erin's text-only plug-in (`plugins/text-agent/`), files in `infra/local/agents/<id>/` with only the two keys. Seeding connects them through the connected provisioning.

## Evidence and limitations

- Fixes 1 and 2 are committed. Connect Check sample verdicts and malformed-response handling pass 39 targeted tests (emulator 8086); integrated tests and the owner demo are pending.
- Live checks on the local stack: Dave's chat relay with a real model; real A2A plan checks from both agents (structured and text) give correct verdicts; Connect Check fails without keys and passes with them; hosted-only routes answer 404 for connected accounts.
- Not done: a full group plan with connected members through the browser (the owner demo); phone-width layout check; OpenClaw; attack cases on connected agents (M6).
- Connected agents learn agreed plans from PlanAgreed and hold them as busy for other groups; reopening or closing a group sends nothing, so the last agreed time stays until a later agreement replaces it.

## Open items

- Group membership changes are being implemented; Cloudflare tunnel support is configured through `infra/local/tunnels.ps1`; cloudflared is approved and installed. Generated HTTPS configurations and manifests stay under `scratch/tunnels/`; live enrollment/card verification is pending. The live Firestore emulator uses the packaged snapshot wrapper and a named volume; all 510 coordinator documents match their pre-activation digests after import and restart.

## Running services

- The main checkout runs feedback commit `4733fe3`, before the committed fixes, and needs updating and restart: coordinator 8010, app `http://localhost:9200`, A2A 9100, Dave's agent 9104, Erin's agent 9105, and a scratch copy of the text-only agent on 9106 (`scratch/demo-agent/`) for the connect demo. The state before switching is backed up in `scratch/state-backup-20261201-1621`; returning to main needs Dave's old files restored from it.
- `local-firestore-1` uses `capstone-firestore:local` and the persistent `local_firestore` volume. Periodic and graceful snapshots preserve the configured project. Tests use the separate emulator on 8086. The activation export is retained in the main checkout at `scratch/firestore-activation-20261201/`.
- Nextcloud runs on 8080. No cloud deployment is claimed.
