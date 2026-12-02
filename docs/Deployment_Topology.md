# Deployment topology

## Runtime

The coordinator is a FastAPI JSON service with Firestore and a durable outbox. Its Cloud Run configuration uses Cloud Tasks for bounded execution and an authenticated Cloud Scheduler recovery request every minute. Cloud deployment is not running; deployment and redeployment acceptance remain pending.

One representative service process hosts every account. Each account has its own runtime with separate owner credentials and state directory; a hosted account also has a Nextcloud account and an A2A path, and a connected account relays to its own agent's URL instead; the runtimes share the process, the model clients and one scheduler. The service listens on two ports: the owner app at `http://localhost:9200`, bound to localhost, and A2A at `http://127.0.0.1:9100/a2a/<owner id>`, one path per owner with that owner's coordinator token. Each owner's LangGraph checkpoints, operation journals, permissions, setup draft and private evidence live on persistent local disk in `infra/local/state/<owner id>/`; the account store (`accounts.sqlite`) and the session signing secret are in `infra/local/state/`. Dave's Google ADK plug-in and Erin's text-only plug-in are separate processes reached only over A2A; their owners use the main app as connected accounts. `infra/local/tunnels.ps1` exposes the hosted A2A port and each plug-in's A2A port through separate Cloudflare Quick Tunnels. Their generated HTTPS configurations stay in `scratch/tunnels/`; the owner app remains local.

One React app is served at the app origin. The session cookie names the owner and the service passes each request to that owner's runtime; isolation between accounts is enforced in that code, inside one process. Sign-up and the seed script create an account by creating its Nextcloud user, calling the coordinator's enrollment endpoint with the enrollment credential (`ENROLLMENT_TOKEN`; Secret Manager supplies it to Cloud Run), and writing its state directory. The coordinator receives authenticated group operations and scoped A2A responses, never the owner's raw calendar, notes, private chat or source credentials. Hosted model inference can receive permitted private context; the shared host administrator is outside the isolation claim.

```mermaid
flowchart LR
    Owner[Authenticated owner app] --> Rep[Personal representative]
    Rep --> Private[Owner's Nextcloud and local state]
    Rep -->|Reviewed public request and decisions| Coord[Coordinator]
    Coord --> Shared[Firestore and durable outbox]
    Coord <-->|Authenticated A2A| Worker[Restricted participant worker]
    Worker --> Gate[Disclosure gate]
    Rep -->|Public task only| MCP[Official Tavily MCP]
    Coord -->|Approved public criteria only| MCP
```

The shared `shared/web_search.py` client uses the official Python MCP SDK and Tavily's hosted Streamable HTTP server. It is a tool client inside the existing processes, with no separately deployed research agent or custom MCP service. Owner-local caches/attempt journals remain on persistent local disk; coordinator research records remain in Firestore. Each caller rechecks its current authority before an external dispatch.

## Local execution

`infra/local/compose.yaml` runs Nextcloud with a persistent volume and a Firestore emulator restricted to one configured project. `infra/local/firestore.Dockerfile` packages the snapshot wrapper and normalizes shell line endings; the emulator mounts only its named state volume, without host script mounts. `infra/local/firestore.py` imports a verified snapshot, snapshots every 30 seconds, and saves before normal shutdown. An abrupt host failure can lose writes since the last snapshot. The production shared store is Firestore, rather than emulator snapshots.

`infra/local/seed.py` creates missing simulated accounts, with each persona's password equal to its id, and the friendships among them, without clearing existing groups or records. The coordinator must be running before it creates a new account. Personas with a plug-in config are connected through the same connect provisioning as a connected sign-up. `infra/local/run.ps1` manages the coordinator, the representative service and the plug-ins, verifies project processes before stopping them, and checks loaded source identities. [README](../README.md) owns setup commands, URLs and the Capability-to-Code Map.

## Responsibility

| Component | Authority and storage |
| --- | --- |
| Coordinator | Shared requests, immutable proposals, exact decisions and durable pending work in Firestore; no private-source credentials |
| Representative service | Each account's owner-local sources, grants, task state, setup draft, model traces and verified writes; restricted remote worker and disclosure gate; account store, sessions and sign-up |
| Owner app | Authenticated owner controls, CSRF protection, private questions and exact-term confirmations |
| Cloud Tasks and Scheduler | Authenticated bounded execution and recovery; no model or owner authority |
| Nextcloud | Authoritative calendar and note records, separated by account |
| Tavily MCP | Public search/extraction under the caller's permission and bounded query; source text conveys no owner or coordinator authority |

Local keys live in ignored `.env`; the Cloud Run deployment mounts model and Tavily keys from Secret Manager. The MCP API key uses a bearer header rather than a query string and is excluded from stored source/attempt evidence. Representative source credentials remain owner-local.

## Deployment evidence

The [assignment](assignment/Assignment_4_Description.md) governs topology and persistence requirements. The [technical specification](Agent_Coordination_Technical_Spec.md) owns the architectural contract. [Evaluation](EVALUATION.md) owns executed restart, A2A and approval evidence. Local process tests do not establish Cloud Run deployment, cloud redeployment or owner browser acceptance.
