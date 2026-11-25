# Deployment Topology

> Context for Rylan Wade (course-staff alignment). Not instructions for implementing agents; the tech spec governs implementation.

Rylan Wade, CSCI 599 Assignment 4 (Capstone). Status: local prototype; cloud deployment is configured and unverified.

This document explains why the capstone uses an alternative deployment topology instead of one of the four named paths, and how that topology meets the assignment's deployment and persistence requirements. Citations refer to `docs/assignment/Assignment_4_Description.md`.

## The project in one paragraph

Personal Agent Coordination: each participant in a group has a personal agent (a representative) that holds that person's calendar, notes, and preferences, and answers a group coordinator's questions only within the permissions the person granted. Anyone starts a group from their own app; the coordinator's planner drafts plans and revises them from the members' answers (proposals, evaluations, revisions, owner approvals) until the group reaches an explicitly approved outcome or "No plan found" with its main reason. Any agent that speaks A2A and implements the participant message contract can join a group.

## Topology

| Component | Runs on | Technology | State |
| --- | --- | --- | --- |
| Coordinator | Local process; configured for Google Cloud Run | Custom Python/FastAPI JSON API with a planner that drafts and revises plans; Cloud Logging in the cloud configuration | Firestore (emulator locally) for groups and requests, proposal versions, approvals, task history, planner model-call ledger; local queue or Cloud Tasks for retries and follow-ups |
| Each person's app | Served by that person's representative | React | None of its own |
| Personal representatives | Local machine, one process per participant | One custom Python program (LangGraph agent loop, A2A Python SDK) run as N copies, each with its own identity, credentials, and data directory | Per-copy SQLite on persistent local disk; LangGraph approvals use a durable SQLite checkpointer |
| Personal data sources | Local machine | Nextcloud (calendar and notes), one account per participant | Persistent Docker volume |
| Example plug-in agent | Local machine | Google ADK agent implementing the same A2A contract | Its own local state |
| Agent-to-coordinator link | Internet | A2A over authenticated HTTPS through local tunnels | — |
| Models | Hosted | Provider-agnostic; Nebius Token Factory primary, NVIDIA NIM fallback. Representatives send their owner's selected context; the coordinator's planner sends shared group information only (the request, verdicts, reason categories, and items members share) | — |

## Why none of the four named paths applies

- Path 1 is "Cloud-hosted deployment using OpenClaw or Hermes, with Google Cloud Logging / Monitoring for observability" (Section 4, Path 1). The coordinator is configured for Cloud Run with Cloud Logging, but it is not an OpenClaw or Hermes agent.
- Paths 2, 3, and 4 are local deployments of NemoClaw/OpenShell, OpenClaw, or Hermes (Section 4, Paths 2-4). The representatives run locally, but on a custom LangGraph program rather than those platforms.
- The system has two tiers with different requirements, a shared cloud service and per-person local agents, so no single named path describes it.

The assignment allows this: "Other deployment topologies are acceptable when technically justified, documented in the technical presentation and README, and supported by the submitted demo video and source code" (Section 4, Alternative deployment topologies). It also states that "Your application may run locally or on Google Cloud, provided the deployment topology is technically appropriate and its operation can be demonstrated" (Section 4).

## Technical justification

**Why the coordinator is in the cloud.** Every participant's agent must reach the same group state, and that state must survive restarts and redeployment. Cloud Run with Firestore satisfies "Long-term state must survive instance replacement, restarts, and redeployment. Use Firestore or an equivalent external durable store" (Section 4, Path 1). No in-process store is used as the system of record, consistent with "LangGraph MemorySaver, a module-level dictionary, and other in-process stores may serve as caches, but not as the persistent system of record" (Section 4, Path 1).

**Why the representatives are local and separate.** The product's privacy boundary is that raw personal records stay with each person's own agent and the coordinator receives only authorized answers. Running each representative as a separate process with its own credentials and data makes that boundary architectural, not a prompt instruction. The coordinator never holds participants' calendar or notes credentials. The design keeps the path open to moving any representative to a different machine without changing the coordination workflow.

**Why a custom representative instead of OpenClaw, NanoClaw, or Hermes.**
- The key guardrail is that every answer leaving a representative passes through a disclosure gate, and the coordination path has no tools that write the owner's data. Owning the agent loop makes that gate and the restricted coordination worker plain, inspectable code, matching "Safety guardrails must be implemented as enforceable code or architectural boundaries" (Section 6, Hard Caps).
- The coordination role is small: evaluate a proposal, answer within permissions, ask the owner. A full personal-assistant runtime per participant adds surface without adding coordination capability.
- The representative is provider-agnostic, so it runs on the course-listed free or credit-funded providers (Section 3) without a paid Anthropic API key, which NanoClaw's Claude Agent SDK runtime would require.
- LangGraph and Google ADK are both course-listed frameworks: "Pick per capstone topology" (Section 3, Agent frameworks).

**Why the coordinator is not OpenClaw.** The coordinator is a multi-user service: authentication for many participants, versioned proposals, atomic approval checks, and durable retry queues. OpenClaw is designed as a single person's assistant gateway, and using it here would not fit the coordinator's job.

**Why this topology fits this problem.** The rubric asks that the "Architecture rationale in the technical presentation explains WHY this topology fits THIS problem" (Section 8, Originality and Design). The two-tier split follows directly from the problem: shared decisions need one durable shared authority, and private context needs to stay with each person's own agent.

## How the requirements are met

| Requirement (assignment section) | How the topology meets it |
| --- | --- |
| "If you claim multi-agent A2A, the A2A wire protocol is actually in play" (Section 8, Technical Implementation) | Coordinator and representatives are separate processes, in the cloud and on a local machine, communicating over the A2A wire protocol through the A2A Python SDK; an independent Google ADK agent joins through the same protocol |
| "If you claim long-term memory, state survives restart through a durable persistence mechanism" (Section 8) | Firestore for coordinator state; persistent local disk for each representative and for Nextcloud; restart and redeploy recovery are demonstrated |
| "Ephemeral or in-process state alone is not sufficient for a persistent-memory claim under Google Cloud Run Instances" (Section 8) | Cloud Run holds no authoritative in-memory or local-filesystem state |
| "Choose the topology appropriate to your application" (Section 4) | Cloud for shared state, local for private context |
| "TAs will not access a live deployment endpoint or issue requests to your running application" (Section 4, Video-based grading) | The demo video shows the cloud coordinator and local representatives running; source code and deployment configuration are in the repository |
| Documented in "the technical presentation and README" (Section 4, Alternative deployment topologies) | The README includes this rationale and the Capability-to-Code Map's deployment row; the presentation includes an architecture slide covering it |

## Questions for course staff

1. Is a custom Cloud Run service (not OpenClaw or Hermes) for the coordinator, with custom LangGraph representatives running locally, acceptable as an alternative topology under Section 4?
2. Is the justification above sufficient, or should the README and presentation cover anything else?
3. For the local tier, is a single development machine running all representatives acceptable for the demo, given that each runs as a separate process with separate credentials and storage?
