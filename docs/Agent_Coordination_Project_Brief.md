# Personal Agent Coordination — Project Brief

## Purpose

Build a configurable system where people’s personal AI agents work together toward a shared decision. Anyone can create a coordination space for a purpose, invite participants, and let their representatives exchange proposals and resolve questions within each person’s permissions.

The project is a CSCI 599 final capstone and a consumer-product prototype. The priorities are a strong, demonstrably working submission, a useful outcome, and an interesting engineering problem. This brief captures product direction and scope for later planning; it is not an implementation specification. The user stories are proposed requirements, not completed capabilities.

## Product goal and division of responsibility

People describe what they want to do together in ordinary language. They can write freely or start from broad actions for planning with friends, finding ideas and checking their plans. The product supports unfamiliar activities through one planning conversation and one coordination process, without asking people to select a technical domain or define a specification. The model reasons about relevant details, retains corrections and uses public search when useful. A ready setup presents a concise review directly in the conversation. The organizer can create the group with its action or an ordinary confirmation of that unchanged review; changed facts require a fresh review. A concrete reviewed plan states its timing, arrangements and spending scope. A plan with no required spending is free: nobody has to pay anything for it, which differs from an unknown required cost and makes no claim about market prices.

The coordinator manages the group’s process. Each personal agent represents one person’s interests.

| Role | Responsibility | Boundary |
| --- | --- | --- |
| Organizer | Defines the purpose, invites participants, and reviews the group’s setup. | Cannot override another participant’s requirements or permissions. |
| Coordinator | Tracks the goal, asks useful questions, collects responses, proposes revisions, identifies blockers, and records decisions. | Cannot assume private access, invent approval, or silently change someone’s requirements. |
| Personal agent | Consults its owner’s permitted context, evaluates proposals, shares authorized answers, and asks its owner when needed. | Cannot act beyond its authority or commit another participant. |
| Participant | Configures context and permissions, answers consequential questions, and makes decisions reserved for them. | Joining authorizes a defined scope, not unrestricted disclosure. |

The intended deployment direction is a cloud coordinator on Cloud Run and independently running personal agents. Initially, several representatives can run on one development machine. The design should allow them to move to separate machines without changing the product workflow. Detailed infrastructure choices remain for implementation planning.

## Decisions to preserve

### General coordination, bounded responsibility

People describe a group's purpose, requirements and participants. One planning contract records the concrete timing, arrangements and spending scope for review, and every required member approves the exact terms. Supporting arbitrary topics does not mean automatically supporting every tool, external action, or activity-specific verification task.

Groups evaluate participant-supplied options and, when web search is switched on, public options found through it. Web search is optional and off by default; planning works without it. Search uses the organizer's stated criteria, retains sources and keeps estimates distinct from verified facts. Different proposal fields use the same coordination process.

### A default personal agent

Provide a usable default representative. Participants customize its information sources, preferences, and authority rather than needing to write prompts or build an agent themselves.

People who already run their own agent can connect it instead. Sign-up offers both paths as equals: set one up here, or connect my own by its address. Both lead to the same account, groups and approvals, and a connected person can later switch to one set up here. Guarantees about what is disclosed apply to the default representative; a connected agent's disclosure is governed by that agent and its owner.

Start with explicit preferences and selected current information. Separate firm requirements from flexible preferences. Inferences from notes or history should remain tentative and should not silently become instructions.

### Permissions for each group

When joining, participants choose what their agent may share with that specific group. Access to a source and permission to disclose information from it are separate decisions.

For example, an agent may consult calendar events but share only acceptable time windows. Permission to coordinate dinner does not imply permission to disclose unrelated notes or financial details. Within an approved scope, agents should answer automatically; unnecessary approval prompts defeat the purpose.

The privacy claim is limited: raw records stay with the personal agent, and disclosed information is restricted to the authorized purpose. Availability, budget thresholds, and even refusals can reveal personal information. Repeated questions can reveal more than a single answer. Do not describe this as zero disclosure or absolute privacy.

### Purposeful rounds

Each round should resolve an uncertainty: establish feasible options, evaluate a concrete proposal, address objections, or request a decision. The coordinator should follow up on pending work and stop when further rounds are not useful.

Valid outcomes are an approved proposal, a specific unresolved question, or an honest explanation that current requirements conflict. Endless discussion and fabricated consensus are failures.

### Explicit, durable decisions

Distinguish an agent’s recommendation from its owner’s approval. Approval must apply to the exact terms reviewed. Changed requirements or materially revised terms require affected decisions to be reconsidered.

The process should survive disconnections and restarts. Silence is never approval. Agreeing on a plan does not authorize purchases, bookings, contracts, or other external actions.

## What would make the agents useful?

The strongest candidate benefit is answering follow-up questions from personal context without repeatedly interrupting people or collecting all their records centrally.

For example, a person may be free Friday evening but have a rule against late events before an early flight. Their representative can check both the calendar and the rule, then say Friday is unsuitable without sharing the flight details. It can evaluate a different proposal in a later round without another intake form.

This does not require an LLM for every step. Straightforward checks should use reliable rules where appropriate. Model reasoning is useful for interpreting varied context and questions that cannot be fully anticipated.

Compare the system with a shared preference form plus one planning AI. Give the baseline a fair opportunity to obtain updates. Distinguish improvements caused by fresher information from improvements caused by personal-agent reasoning. Measure valid outcomes, human interventions, disclosure, latency, and cost. Real user approval must be distinguished from model-predicted acceptability.

## Excluded or deferred scope

| Direction | Decision and reason |
| --- | --- |
| A trip-only or roommate-only product | Rejected as the product definition. These are examples for testing generality. |
| A new agent communication protocol | Out of scope. Apply an existing protocol; the contribution is the coordination product. |
| Multiple personas repeating static profiles | Insufficient. Representatives must do useful work with their own context and authority. |
| Unrestricted sharing upon joining | Rejected. Participation grants group-specific permissions. |
| A central store of everyone’s unrestricted raw personal records | Outside the intended information boundary. The coordinator receives authorized responses. |
| Endless agent debate | Rejected. Rounds need a purpose and a stopping condition. |
| Autonomous relaxation of firm requirements | Rejected without owner authorization. |
| Public web research | Optional, off by default, switched on by a globe button beside each message box; in a group only the organizer switches it. Supported within the request's public criteria through the existing agents' Tavily MCP tools. Search finds options and checks sources; bookings, payments and unrestricted source access remain excluded. |
| Purchases, bookings, payments, and signing agreements | Deferred. Proposal approval does not authorize these actions. |
| Arbitrary third-party agent integrations | Agents that meet the participant contract connect as a person's representative. Support work for agents beyond that contract remains deferred. |
| Discovery of strangers or a roommate marketplace | Outside the first workflow. Initial groups contain invited participants who are the organizer's accepted friends; this does not solve finding people in the first place. |
| Extra AI features added only for grading | Avoid. Reliability, evaluation, and depth take priority over a longer feature list. |
| Automatically turning a clarification into a lasting preference | Deferred. A one-plan judgment does not create a general rule; lasting must-haves use the owner's explicit confirmation. |

## User stories

The stories describe three roles: the organizer who creates a group, the participant represented by a personal agent, and the person configuring that agent. They describe useful behavior that can be demonstrated and may be revised as the prototype teaches us what works.

### Creating and joining a group

| ID | User story | What “working” looks like |
| --- | --- | --- |
| **1. Create a coordinator for my purpose** | As an organizer, I want to describe what my group needs to accomplish so I can use the system for my own topic. | I enter a goal. The system proposes what needs to be decided, what information is needed, and how agreement will be determined. I review and edit that setup. |
| **2. Invite participants** | As an organizer, I want to invite people so their agents can participate in the decision. | I invite people from my friends, whom I added by username and who accepted. Any member can add their own accepted friends to an existing group; the organizer can remove people and is identified in the group. An invitation lets someone join with the default personal agent or the agent they connected. The group shows who has joined and whose representative is available. |
| **3. Choose permissions for this group** | As a participant, I want to control what my agent can share so joining one group doesn’t expose unrelated information. | Before joining, I review the requested scope. I can allow availability but exclude event details, for example. Requests outside my permissions are blocked or brought to me for approval. |

### Setting up my personal agent

| ID | User story | What “working” looks like |
| --- | --- | --- |
| **4. Give my agent useful context** | As a participant, I want to provide preferences and selected information sources so my agent can represent me without repeatedly asking basic questions. | After signing up with a username and password, a short setup asks about my weekly routine, firm requirements, preferences and notes. I review the proposed records, edit or remove any, and save them together. The agent can consult them, and I can inspect, correct, or remove what it uses. |
| **5. Set its authority** | As a participant, I want to distinguish firm requirements, flexible preferences, and decisions requiring approval so my agent knows when to act and when to ask. | “Never exceed $500” is treated differently from “prefer under $400.” The agent cannot relax a firm requirement without authorization. Inferred preferences are not silently treated as instructions. |

### Coordinating toward an outcome

| ID | User story | What “working” looks like |
| --- | --- | --- |
| **6. Have my agent answer follow-up questions** | As a participant, I want my agent to evaluate new proposals using my context so I don’t have to fill out a new form for every option. | The coordinator asks a specific question. My agent consults permitted sources and returns a scoped answer. If it cannot determine the answer, it says so or asks me. |
| **7. Understand and resolve disagreement** | As an organizer, I want the coordinator to identify what prevents agreement and suggest a useful next step so the group makes progress. | It shows unresolved objections using authorized information, revises a proposal or asks a targeted question, and stops if further rounds aren’t helping. |
| **8. Answer only consequential questions** | As a participant, I want clear requests when my input is necessary so I can respond quickly. | I see the exact question or proposed action, why my answer is needed, and what approval permits. Rejecting it prevents that action. |
| **9. See the group’s actual status** | As a participant, I want to see the current proposal and outstanding decisions so I know what has—and hasn’t—been agreed. | The interface shows the proposal version, objections, pending responses, and confirmed decisions. An agent’s recommendation is visibly different from its owner’s approval. |
| **10. Handle changed circumstances** | As a participant, I want to update my requirements so the group doesn’t proceed using outdated information. | A change triggers reevaluation of affected decisions. Approval for an old proposal cannot authorize materially changed terms. |
| **11. Pause and return** | As a participant, I want coordination to survive disconnections so I don’t have to restart the process. | An offline agent appears as unavailable. Pending work remains saved and resumes after reconnection. Silence is never counted as agreement. |
| **12. Leave or revoke access** | As a participant, I want to withdraw so my agent stops participating when I choose. | Future requests are denied and the group is told participation has changed. The interface explains that information already shared cannot be made unseen. |

### One complete story to build first

Use a weekend trip as a test case, while keeping the coordinator configurable:

1. An organizer creates a group to choose dates and a destination.
2. Three people join, each selecting what their representative may share.
3. Each supplies explicit preferences and a separate calendar source.
4. The organizer supplies several candidate trips.
5. The coordinator requests evaluations; representatives check their own information.
6. A conflict emerges. The coordinator proposes a revision, and one representative asks its owner a targeted question.
7. The owner answers. Everyone reviews the resulting proposal.
8. One agent disconnects and reconnects; the process resumes.
9. The group reaches an explicitly approved outcome—or a clear explanation of the remaining blocker.

Public research supports finding and comparing options. Purchases and arbitrary third-party integrations remain deferred. A second topic uses the same setup and coordination flow.

The pivotal story is **#6**: if the personal agent cannot answer useful follow-up questions from its own context, the system risks collapsing back into a shared form with extra steps.

## Capstone goals and evidence

A good grade is a primary constraint. The application must be original, built separately from Assignment 3, and at least as complex. The attached assignment remains authoritative.

The three core advanced features are real A2A collaboration, cross-session persistent memory, and human approval that controls an actual consequential action or disclosure. Planning with self-correction is a possible fourth feature only if the coordinator genuinely verifies and changes its strategy; repeated counterproposals alone are not enough.

Prioritize evidence of changed requirements, recovery after interruption, permissions being enforced, and the same engine working across two topics. These deepen the core product rather than expanding its scope.

Evaluation should include feasible and incompatible requirements, stale approvals, offline agents, and at least three real prompt-injection attempts with execution traces and mitigations. Simulated participants and data are acceptable for controlled tests, but agents, communication, persistence, and permission checks should actually run. Label simulated human responses and do not present them as real user validation.

Required deliverables are source code and a README with a Capability-to-Code Map; a 5–10 minute demo; a technical presentation of at least 10 slides covering architecture, capabilities and limitations, safety, evaluation, and future improvements; a quantitative evaluation report including costs; and an individual 200–300 word process log. Guardrails must be enforceable beyond prompts.

## Open questions for planning

- Which limited information sources should the default agent support first, and which can initially use controlled test data?
- What permission controls are understandable to a participant and realistically enforceable, including against repeated probing?
- Which unfamiliar activities expose missing conversational or planning behavior?
- What determines when to ask a person, attempt another round, or stop?
- How will the evaluation distinguish agent reasoning from benefits supplied by fresh data or ordinary rules?
- Which independent cases best measure useful coordination beyond exposed examples?

Preserve the generic product goal while making the first workflow concrete. Do not turn provisional examples into permanent domain restrictions, and do not treat unproven benefits as established facts.
