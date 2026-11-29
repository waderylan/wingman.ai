# Deployment topology

## Runtime

The coordinator is a FastAPI JSON service with Firestore and a durable outbox. Its Cloud Run configuration uses Cloud Tasks for bounded execution and an authenticated Cloud Scheduler recovery request every minute. Cloud deployment is not running; deployment and redeployment acceptance remain pending.

Default representatives run as independent Python processes with separate owner credentials, data directories and Nextcloud accounts. Their LangGraph checkpoints, operation journals, permissions and private evidence live on persistent local disk. Dave's independent Google ADK example uses the participant contract and its own approvals app.

Each owner's React app is served by that owner's representative on a distinct localhost hostname. The coordinator receives authenticated group operations and scoped A2A responses, never the owner's raw calendar, notes, private chat or source credentials. Hosted model inference can receive permitted private context; the shared host administrator is outside the isolation claim.

## Local execution

`infra/local/compose.yaml` runs Nextcloud with a persistent volume and a Firestore emulator restricted to one configured project. `infra/local/firestore.py` imports a verified snapshot, snapshots every 30 seconds, and saves before normal shutdown. An abrupt host failure can lose writes since the last snapshot. The production shared store is Firestore, rather than emulator snapshots.

`infra/local/seed.py` creates missing simulated accounts without clearing existing groups or records. `infra/local/run.ps1` manages the coordinator and configured representatives, verifies project processes before stopping them, and checks loaded source identities. [README](../README.md) owns setup commands, URLs and the Capability-to-Code Map.

## Responsibility

| Component | Authority and storage |
| --- | --- |
| Coordinator | Shared requests, immutable proposals, exact decisions and durable pending work in Firestore; no private-source credentials |
| Default representative | Owner-local sources, grants, task state, model traces and verified writes; restricted remote worker and disclosure gate |
| Owner app | Authenticated owner controls, CSRF protection, private questions and exact-term confirmations |
| Cloud Tasks and Scheduler | Authenticated bounded execution and recovery; no model or owner authority |
| Nextcloud | Authoritative calendar and note records, separated by account |

## Deployment evidence

The [assignment](assignment/Assignment_4_Description.md) governs topology and persistence requirements. The [technical specification](Agent_Coordination_Technical_Spec.md) owns the architectural contract. [Evaluation](EVALUATION.md) owns executed restart, A2A and approval evidence. Local process tests do not establish Cloud Run deployment, cloud redeployment or owner browser acceptance.
