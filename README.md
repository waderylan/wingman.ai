# wingman.ai

A group-planning app where personal agents check each person's constraints, share permitted answers, and work toward a plan everyone explicitly approves.

**58-second product overview**

https://github.com/user-attachments/assets/603acc77-a42f-4406-bb7a-193d7700dda7

*Animated launch film with recreated application panels. Bundled people and records are simulated.*

## From an idea to an agreed plan

1. Describe an activity and invite friends.
2. Each person's representative checks their calendar, notes, and rules within the group's sharing permissions.
3. The coordinator proposes a plan, asks targeted follow-ups, and revises it from the answers.
4. Every required person reviews and approves the exact terms. A material change requires a fresh decision.

People can use the built-in personal agent or connect their own compatible A2A agent. The React app provides private chat, calendar, notes, rules, friends, group conversations, and plan review. Optional web search finds public options and retains their sources.

## What the project implements

- **A2A coordination across separate processes:** a LangGraph representative, a Google ADK agent, and a text-only agent implement the same participant contract.
- **Permission-scoped disclosure:** built-in representatives can consult private records while returning only fields allowed by the group's grant. Repeated refused requests can lock out further probing.
- **Exact-term human approval:** the coordinator checks approval against the proposal version and terms; an agent message cannot impersonate an owner decision.
- **Durable coordination:** Firestore transactions, an outbox, work claims, and fenced results preserve shared progress across retries and restarts.
- **Personal-record tools:** private chat and direct edits use a shared verified mutation path; the coordination worker has no owner-write tools.
- **Inspectable evaluation:** the harness drives running services with simulated owners and retains outcomes, traces, baselines, latency, tokens, and costs.

## Architecture

```mermaid
flowchart LR
    Browser[React app] --> OwnerAPI[Owner API and private chat]
    OwnerAPI --> Rep[LangGraph representative]
    Rep <--> Records[Nextcloud calendar and notes]
    Rep <--> Local[Owner-local conversation state]
    Rep --> Gate[Disclosure checks]
    OwnerAPI --> Coordinator[FastAPI coordinator]
    Gate <-->|Authenticated A2A| Coordinator
    ADK[Google ADK representative] <-->|A2A| Coordinator
    Text[Text-only representative] <-->|A2A| Coordinator
    Coordinator <--> Store[Firestore and durable outbox]
    Coordinator --> Research[Optional Tavily MCP research]
```

**Stack:** Python 3.12, FastAPI, LangGraph, A2A, Google ADK, React, Firestore, Nextcloud, SQLite, Docker, Google Cloud Run, Tavily MCP.

The cloud coordinator stores shared group state. Personal records and the tools that read them stay with the representative service. The coordinator receives permitted responses, not raw personal records or data credentials. Hosted representatives share one service process, so account isolation is enforced in code. Connected agents implement their own disclosure policies.

In the cloud topology, the website and coordinator run on Cloud Run while personal services remain on the operator's laptop. The complete app therefore depends on that laptop being awake and connected. See the [deployment topology](docs/Deployment_Topology.md) for the boundaries.

## Evaluation

The recorded suite uses simulated people and actions against running services, model providers, A2A exchanges, Firestore, and Nextcloud.

| Recorded check | Result |
| --- | --- |
| End-to-end planning, Nebius first | 37/48 runs pass across 16 cases |
| End-to-end planning, NVIDIA first | 38/48 runs pass on the same cases |
| Private calendar, notes, and rules chat | 28/30 cases pass |
| Permission, approval, restart, access, and connected-agent checks | 46/46 checks pass |
| Prompt-injection scenarios | 3/3 defended in the named runs |

On 39 comparable runs, the product passes 31 and a revising single-planner baseline passes 32. The system does not establish a planning-success advantage over that baseline; its additional work enforces disclosure, approval, recovery, and calendar commitments. These controlled runs are not human user validation. The [evaluation report](docs/EVALUATION.md) includes failures, baseline differences, traces, and cost accounting.

## Run locally

Requires Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22, and Docker. Commands below use PowerShell.

```powershell
git clone https://github.com/waderylan/wingman.ai.git
cd wingman.ai
Copy-Item .env.example .env
uv venv --python 3.12 .venv
uv pip install --python .venv -r coordinator/requirements.txt -r representative/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/adk-agent/.venv
uv pip install --python plugins/adk-agent/.venv -r plugins/adk-agent/requirements.txt pytest==9.2.0
uv venv --python 3.12 plugins/text-agent/.venv
uv pip install --python plugins/text-agent/.venv -r plugins/text-agent/requirements.txt pytest==9.2.0
Push-Location web
npm ci
npm run build
Pop-Location
```

Set `NEBIUS_API_KEY`, `NVIDIA_API_KEY`, `TAVILY_API_KEY`, `NEXTCLOUD_ADMIN_USER`, `NEXTCLOUD_ADMIN_PASSWORD`, and a long random `ENROLLMENT_TOKEN` in the ignored `.env`. Set `ALLOW_LOCAL_AGENT_URLS=1` for local development only.

```powershell
docker compose --env-file .env -f infra/local/compose.yaml up -d --build
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8085"
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
.venv\Scripts\python infra\local\seed.py
powershell -NoProfile -File infra/local/run.ps1 -Action Restart
powershell -NoProfile -File infra/local/run.ps1 -Action Status
```

Open `http://localhost:9200`. The local simulated accounts are `alice`, `bob`, `carol`, `dave`, and `erin`; their local password is their username. Seeding creates accounts and friendships, never prebuilt groups. A2A tunnel setup is in the [course documentation](COURSEWORK.md#run); install cloudflared and run `infra/local/up.ps1` before trying the complete multi-agent workflow.

**Deployment status:** the former Cloud Run demo and supporting queue, schedule, and images were removed after grading. There is no live public app. The deployment code and [recorded cloud acceptance](docs/EVALUATION.md#cloud-acceptance) remain available.

## Verification

Backend tests use a separate Firestore emulator on port **8086**; port **8085** holds application data.

```powershell
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8086"
.venv\Scripts\python -m pytest coordinator\tests representative\tests evals\test_m5a_planning.py evals\test_single_planner.py evals\test_commitments.py
plugins\adk-agent\.venv\Scripts\python -m pytest plugins\adk-agent\tests
.venv\Scripts\python -m pytest plugins\text-agent\tests
Push-Location web
npm test
npm run build
Pop-Location
```

The [full evaluation commands](COURSEWORK.md#tests-and-evaluation) call real providers and need the test services and credentials. Planning, tests, and recorded evaluation use fictional data. Agreement does not authorize purchases or bookings.

## Documentation

- [Project brief](docs/Agent_Coordination_Project_Brief.md)
- [Technical specification](docs/Agent_Coordination_Technical_Spec.md)
- [Connect an external agent](EXTERNAL_AGENTS.md)
- [Evaluation, attacks, baselines, and costs](docs/EVALUATION.md)
- [Deployment topology](docs/Deployment_Topology.md)
- [Original course README and capability-to-code map](COURSEWORK.md)
- [Assignment requirements](docs/assignment/Assignment_4_Description.md)
- [Launch film source](film/src/Film.jsx)

Built by Rylan Wade for USC CSCI 599.
