# Handoff

## Current task

- Cloud deployment per `docs/Deployment_Topology.md` is deployed on `main` (commit a9e214c plus the cloudflared default-path fix and docs). Website `https://web-50928469041.us-central1.run.app`, coordinator `https://coordinator-50928469041.us-central1.run.app`, project gen-lang-client-0023778155, us-central1, production Firestore. Not pushed.
- Automated public checks pass: `scratch/cloud-deployment/check_public.py` (17 of 17) and `deploy.sh` verification. Results are in `docs/EVALUATION.md`, Cloud deployment.
- Open: owner browser acceptance; a full cloud planning group and approval; section 10 redeploy, representative restart and tunnel recreation rows; measured cost and the seven-day projection (Billing Reports lag up to a day). Budget "Capstone cloud deployment" is $20 with 50/80/100% alerts.

## Running

- Cloud Run: `coordinator` and `web`, minimum instances zero; Scheduler `coordinator-outbox-recovery` calls `/tasks/sweep` every minute.
- Laptop, cloud mode: representative service (9220 owner API, 9120 A2A), Dave (9124), Erin (9125), four quick tunnels (`scratch/cloud-deployment/tunnels.json`), and container `capstone-cloud-demo-nextcloud-1` on 8081. Status: `infra/local/run.ps1 -Mode Cloud -Action Status`; stop: `-Action Stop` and `infra/local/tunnels.ps1 -Mode Cloud -Action Stop`; repair after sleep or a network change: `infra/local/up.ps1 -Mode Cloud`.
- Cloud-mode secrets and demo passwords are in `.env.cloud` (git-ignored). Cloud-mode state is in `infra/local/cloud-state/` and `infra/local/cloud-agents/`; local development state is untouched.

## Environment

- Containers: `local-nextcloud-1` (8080), application Firestore `local-firestore-1` (8085), test Firestore `test-firestore-8086` (8086). Recreating the Firestore emulator erases its records.
- `local-nextcloud-1` has `opcache.jit=off` in `/usr/local/etc/php/conf.d/zz-eval-nojit.ini`; without it, account creation through Nextcloud's web API fails. The cloud Nextcloud mounts `infra/local/nextcloud-nojit.ini` for the same setting.
- Cloudflare rate-limited quick-tunnel creation (HTTP 429) on the morning of 2026-12-04; check the newest `*.err.log` before retrying, and do not retry in a loop.
- The local-mode tunnels (`scratch/tunnels/`) are not running.

## Evaluation state

- `docs/EVALUATION.md` reports v2 and the repository engineering verification; `evals/results/v2/failures.md` lists v2 failures. v2 failures 1 to 3 (setup-chat duration check, note-only time limits, repeated objected option) are the largest open items.
- `evals/scenarios/planning/commitments.json` defines no v2 cases, so a new v2 planning run does not pass its descriptive check.
- `docs/EVALUATION_RERUN.md` is not one of the allowed docs; it awaits the owner's decision to remove it.
