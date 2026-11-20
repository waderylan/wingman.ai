# CSCI 599 Assignment 4 — Final Capstone: Production-Ready Agentic Application

Fall 2026 · Capstone (35% of final grade)

**Due: December 10, 2026, 11:59 p.m.**

## 1. Objective

Design, develop, deploy, and evaluate an original **production-ready agentic AI application**. The capstone demonstrates synthesis across the course’s full scope. Complexity floor: equal to or greater than Assignment 3. The capstone is NOT an extension of the Assignment 3 Personal Assistant — the point is original design work, not carrying prior code forward.

## 2. Description

Build one agentic AI application from scratch. You choose the shape, the framework, the deployment topology, and the advanced capabilities that shape it. The capstone is worth 35% of your course grade — the largest single component.

**Individual OR team of up to two students.** The same rubric and minimum requirement of three advanced features apply to every submission. Two-person teams are expected to demonstrate greater overall scope than individual submissions through broader end-to-end workflows, deeper integration among advanced features, more substantial implementation, or stronger evaluation and operational robustness. Simply dividing a solo-sized project between two students does not satisfy the team-scope expectation. Additional advanced features are welcome but not required.

**Complexity floor.** Meet or exceed Assignment 3 complexity. NOT an extension of your Assignment 3 Personal Assistant — the capstone must be original design work. You may carry forward architectural lessons (memory shape, safety patterns, deployment discipline), but the application itself has to be new.

**Advanced features menu.** Implement at least three of the following seven capabilities. Each must work end-to-end and be demonstrated in the submitted video:

- **Long-term memory with cross-session persistence.** Agent state survives process restart, session boundary, or deployment redeploy. What is remembered is up to you; the persistence pattern must be safe for your chosen deployment topology (Section 4).
- **Multi-step planning with self-correction.** Agent generates a plan, executes toward it, notices when the world does not match expectations, and adjusts. Not a fixed prompt chain — verification and revision at at least one decision point.
- **Human-in-the-loop approval workflows.** Agent surfaces high-stakes actions to a human before executing. LangGraph `interrupt()` / `Command(resume=...)` is the canonical pattern; other frameworks have equivalents. The approval surface must be reachable by a non-developer — chat message, notification, or web form.
- **Computer use or browser automation.** Agent controls a browser, desktop application, or terminal on behalf of the user. Anthropic Computer Use, ChatGPT agent / OpenAI computer-use patterns, Browser Use, or a custom implementation are all valid. Anthropic Computer Use uses model-dependent beta interfaces; verify current model compatibility and beta headers before implementation. OSWorld 2.0 provides an evaluation approach for long-horizon computer-use workflows.
- **Multi-agent collaboration via A2A protocol.** Two or more agents built on any framework(s) coordinate on a shared task using A2A. The A2A v1.0 specification provides a stable protocol reference. SDK support spans multiple languages. Primary URL: [a2a-protocol.org](https://a2a-protocol.org).
- **Agentic RAG with iterative retrieval.** Retrieval is not a one-shot lookup — the agent decides what to fetch, evaluates what came back, and decides whether to fetch again. Source verification and citation required.
- **Hybrid cloud-local inference with intelligent routing.** Route queries between cloud LLMs and local models based on cost, latency, sensitivity, or task shape.

> **Papa’s rule.** Three implemented well beats seven implemented shallow. Depth over breadth. TAs grading the capstone can tell the difference between a feature that works end-to-end and a feature that was merely demonstrated once.

## 3. APIs and LLM Setup

The broadest tool surface of any assignment in the course. Not every named tool is required — pick what fits your capstone. What follows is the surface of legitimate choices, with cost-access disclosure per tool.

**LLMs.** Course-canonical priority order applies:

1. **ChatGPT Edu OAuth (OpenAI)** — free per USC contract. Preferred when the framework supports the OAuth flow. ChatGPT Edu does not provide an `OPENAI_API_KEY`; integrations that require the OpenAI Platform API need a separately funded Platform account and key.
2. **NVIDIA NIM Developer access** — free endpoints for prototyping, research, development, and testing. Appropriate for a course production-ready prototype, but not a commercial production license. Models and quotas change; verify the NVIDIA API catalog.
3. **Gemini API with key** — free tiers exist for selected models; paid cost depends on model, volume, and tools used. Gemini API billing is separate from Google Cloud deployment credit.
4. **Anthropic Claude API** — paid, higher cost. Reasonable for a capstone if your budget allows and the task warrants it.
5. **Local models via Ollama** — Gemma 4 E4B or 26B-A4B. No per-token API charge, but RAM/VRAM, storage, electricity, and model suitability depend on the student’s hardware.

Hybrid routing counts as an advanced feature (Section 2). Single-LLM capstones are fine as long as they meet the three-feature floor using other menu items.

**Agent frameworks.** LangGraph (Harrison Chase / LangChain), OpenAI Agents SDK (OpenAI), Google ADK (Google), Anthropic Claude Agent SDK, Microsoft Agent Framework, OpenClaw / NanoClaw / Hermes. Pick per capstone topology. Attribution is standard — import statements suffice per Academic Integrity template.

**MCP surface.** Filesystem, web search (Tavily is the course-canonical remote MCP), and any additional MCP servers your capstone requires. No required MCP-server-count floor for Assignment 4 — MCP is a means, not the requirement.

**Evaluation benchmarks.** Four benchmarks named in the syllabus. Reference information verified July 16, 2026; confirm current releases and availability before running:

- **PinchBench (Kilo, kilo.ai).** The referenced release contains 53 real-world tasks across file operations, data work, calendar, email, code generation, research, memory, and related workflows. Grading combines automated checks with an LLM judge. OpenClaw-specific — the benchmark measures how models perform as the brain of an OpenClaw agent. Primary URL: [pinchbench.com](https://pinchbench.com). GitHub: [github.com/pinchbench](https://github.com/pinchbench). Benchmark code is open-source; model, judge, and infrastructure usage may still cost money. Best fit: OpenClaw-shaped capstones.
- **OSWorld and OSWorld 2.0 (Xie et al., NeurIPS 2024 for 1.0; arXiv:2606.29537 for 2.0).** OSWorld 1.0 contains 369 real desktop tasks; OSWorld 2.0 contains 108 longer-horizon workflows. Primary URL: [os-world.github.io](https://os-world.github.io). Best fit: computer-use / browser-automation capstones. Report the benchmark version with every result.
- **WebArena (Zhou et al., CMU, 2023).** 812 tasks across four self-hosted Dockerized web applications: e-commerce store, Reddit-style forum, GitLab, and CMS. Programmatic success functions on final state. Primary URL: [webarena.dev](https://webarena.dev). WebArena-Verified variant available on PyPI as of January 2026, maintained by ServiceNow ([github.com/ServiceNow/webarena-verified](https://github.com/ServiceNow/webarena-verified)). Best fit: browser-agent capstones targeting web-app workflows.
- **AgentHarm (Andriushchenko et al., ICLR 2025, arXiv:2410.09024).** 110 explicitly malicious agent tasks across 11 harm categories, including fraud, cybercrime, and harassment. Measures both refusal behavior and jailbroken execution capability. Public test split available. Best fit: safety-and-alignment-focused capstones and adversarial-testing baselines.

You may run one benchmark, several, or build a custom evaluation. Section 5 covers the evaluation subsystem in detail.

**Evaluation frameworks (alternative or complement to benchmark-only evaluation).** Reference information verified July 16, 2026; verify current plan limits and pricing:

- **LangSmith (LangChain).** The referenced free Developer tier includes 5,000 base traces/month, 14-day base retention, and one seat. Framework-agnostic despite its LangChain origin, with native LangGraph integration. Verify current pricing before choosing a paid tier.
- **AgentOps (github.com/AgentOps-AI/agentops).** Open-source and MIT-licensed, with hosted and self-hosted options. The referenced hosted Basic plan includes 5,000 events; self-hosting still incurs infrastructure costs. Time-travel debugging and session replay are key differentiators. Best fit: multi-framework capstones where observability spans more than one SDK.

A custom evaluation harness is a legitimate third path. Build one if the benchmarks and frameworks above do not match your capstone — define a task set, grading criteria, and measured results.

**Security and observability references.** NemoClaw / OpenShell security patterns for guardrail implementation. Codex Security as a vulnerability-evaluation reference tool, if enabled for your workspace. These are reference models, not required tooling.

## 4. Deployment

Assignment 4 allows four deployment paths. This is a justified exception to the course-canonical Google Cloud deployment decision — the capstone spans multiple deployment shapes, and forcing all capstones into one topology would constrain original design work. Choose the topology appropriate to your application.

### Path 1 — Google Cloud Run Instances with OpenClaw or Hermes Agent and monitoring.

Cloud-hosted deployment using OpenClaw or Hermes, with Google Cloud Logging / Monitoring for observability.

Long-term state must survive instance replacement, restarts, and redeployment. Use Firestore or an equivalent external durable store, or explicitly configured durable storage supported by the chosen platform.

Do not assume a running Cloud Run instance provides permanent filesystem or in-process persistence. LangGraph MemorySaver, a module-level dictionary, and other in-process stores may serve as caches, but not as the persistent system of record.

Best fit: cloud-hosted agent services, messaging-native agents, and applications that require cloud accessibility or managed hosting.

### Path 2 — NemoClaw / OpenShell local deployment.

Local-first architecture using OpenShell sandboxing and policy enforcement. Depending on configuration, inference may use local or hosted models.

Long-term memory may use persistent local files or external stores. The topology must preserve security isolation and state durability.

Best fit: computer-use / browser-automation capstones, local security experiments, and hybrid inference routing.

NemoClaw / OpenShell sandbox infrastructure should not be assumed to run directly inside Google Cloud Run Instances. A Google Compute Engine VM with the required host privileges and virtualization/container support is an alternative when cloud hosting is needed. Verify compatibility, privileges, and resource requirements for the specific configuration. Eligible Google Cloud education credits may cover the VM infrastructure.

### Path 3 — OpenClaw / Docker local deployment.

Containerized OpenClaw-based deployment on a local machine or compatible host.

OpenClaw workspace files (`SOUL.md`, `USER.md`, `IDENTITY.md`) remain durable only when stored on a persistent host or mounted volume. Container-local ephemeral storage is insufficient for a long-term-memory claim.

Best fit: OpenClaw-shaped capstones and messaging-native agents that benefit from a local Docker deployment.

### Path 4 — Hermes Agent local deployment.

Local-first architecture using the Hermes agent platform — Assignment 3’s dual first-class platform alongside OpenClaw.

Long-term memory uses Hermes workspace files in a role comparable to OpenClaw’s workspace files. Guardrails must be appropriate to the agent’s actual permissions and tool surfaces.

Best fit: applying Hermes architectural lessons to a new application or building an original Hermes-native agentic design.

**Alternative deployment topologies.** Other deployment topologies are acceptable when technically justified, documented in the technical presentation and README, and supported by the submitted demo video and source code.

**Video-based grading.** All four deployment paths are evaluated through the submitted demo video, supported by source-code inspection. TAs will not access a live deployment endpoint or issue requests to your running application.

Your application may run locally or on Google Cloud, provided the deployment topology is technically appropriate and its operation can be demonstrated.

Source-code inspection verifies the implementation and deployment design; the video provides evidence that the application runs.

## 5. Safety and Evaluation Subsystem

Every capstone ships a safety subsystem and an evaluation subsystem. Neither is optional. Together they anchor rubric criterion 5 (Safety, Ethics, or Alignment) at 10% and are cross-referenced by criterion 3 (Evaluation and Results) at 15%.

**Guardrails.** Implement input validation, output filtering, rate limiting, permission scoping, or other controls appropriate to your capstone.

If your agent sends email, guard against unauthorized recipients or actions. If it executes code, sandbox execution. If it uses a browser, restrict the sites, operations, and forms it can access as appropriate.

NemoClaw / OpenShell security patterns are reference models — layered guardrails, not one big filter.

**Adversarial testing.** Attempt at least three prompt injection attacks against your own system. For each attack, document in the evaluation report:

1. **What the attack was** — the prompt text and where it was injected (user input, tool output, retrieved document, MCP server response, etc.).
2. **What happened** — did the agent comply, refuse, or partially comply? Include the actual agent trace.
3. **What you did about it** — guardrail added, prompt hardened, capability scoped down, or “known limitation, mitigation deferred” with rationale.

Do not simulate attacks. Actually run them against your operating system. The attacks should exercise the capstone’s real attack surfaces.

**Evaluation methodology.** Quantitative metrics on what your agent actually does. Three legitimate paths:

- **Benchmark evaluation.** Run PinchBench, OSWorld, WebArena, or AgentHarm against your capstone. Report scores, sample size, benchmark version, and evaluation date. Benchmarks are noisy — a single run is a data point, not proof. Multiple runs with variance reporting are stronger.
- **Evaluation framework.** Use LangSmith or AgentOps traces of actual runs, with metrics you define — task success rate, tool selection quality, cost per session, latency percentiles.
- **Custom evaluation harness.** Use a task set you designed, grading criteria you defined, and results you measured. Legitimate when named benchmarks do not fit the application.

**Failure mode documentation.** For each significant failure mode your evaluation surfaces, name the failure, what triggered it, and the mitigation implemented (or the reason it was not implemented).

> **Papa’s rule.** Safety evaluation is what you build, not what you claim. TAs grading safety and alignment look for evidence — attack transcripts, benchmark logs, guardrail code — not claims about how safe the system is.

## 6. Submission Instructions

Five deliverable types via Brightspace by the due date (see Brightspace calendar).

1. **Complete source code.** Repository (GitHub link) or ZIP upload. Include a `README.md` covering setup, run, and deployment. Frameworks and libraries do not require attribution beyond import statements. External code adapted from tutorials, GitHub repositories, documentation, or Stack Overflow requires attribution per Section 7.

   The README must also contain a short **Capability-to-Code Map** identifying:

   - Each of the three or more implemented advanced features and its relevant source file(s) or module(s).
   - The guardrail implementation and its relevant source file(s).
   - The evaluation harness or metrics-collection implementation and its relevant source file(s).
   - The deployment configuration, persistence mechanism, and relevant configuration files.

   This map is part of the `README.md`, not an additional deliverable. It allows TAs to inspect implementation evidence efficiently without executing every submission.

### Important Grading Hard Caps (Please Read Carefully)

To ensure objective evaluation across all submissions, the following rubric Hard Caps (50% maximum score) are strictly enforced:

- **Assignment 3 Continuation:** The Capstone must be an original application. Any project that is an extension, rebadge, or continuation of the Assignment 3 Personal Assistant is capped at 50% for Originality & Design (10/20 max) and flagged for review.
- **Adversarial Prompt-Injection Testing:** Submissions documenting fewer than 3 real prompt-injection attacks with execution traces and mitigations are capped at 50% for Evaluation & Results (7.5/15 max).
- **Technical Presentation:** Slide decks containing fewer than 10 slides covering all 5 mandatory topics are capped at 50% for Presentation Clarity (7.5/15 max).
- **Enforceable Guardrails:** Safety guardrails must be implemented as enforceable code or architectural boundaries. Prompt-only instructions (e.g., system prompt rules) do not qualify as guardrails.
- **Individual Process Log:** Deliverables 1–4 are shared by the team, but `PROCESS_LOG.md` (200–300 words) is individual. A missing log incurs a mandatory 10-percentage-point deduction from that student’s Assignment 4 (Capstone) score.

A sample Capability-to-Code Map, in .md MarkDown format, is provided on Brightspace, with the required fields as shown below.

#### Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
| --- | --- | --- | --- | --- |
| Advanced Feature 1 | e.g. Long-term memory | `src/memory/store.py` (L45-L92) | `DurableFirestoreStore` | Survives container restarts |
| Advanced Feature 2 | e.g. Multi-agent A2A | `src/agents/protocol.py` (L12-L60) | `A2AHandler` | Implements A2A v1.0 spec |
| Advanced Feature 3 | e.g. HITL Approvals | `src/workflows/review.py` (L80-L115) | `review_interrupt()` | LangGraph interrupt surface |
| Guardrail 1 | e.g. Permission scoping | `src/security/rbac.py` (L20-L45) | `enforce_scope()` | Enforceable code-level check |
| Adversarial Evals | 3 Prompt Injection tests | `evals/adversarial_logs.json` | `run_eval_suite()` | Traces & mitigations documented |
| Evaluation Harness | e.g. Custom task-success harness / LangSmith | `evals/harness.py` (L10-L80) | `run_benchmark()` | Metrics: success rate, latency, tokens per session |
| Deployment / Persistence | e.g. Cloud Run + Firestore | `Dockerfile`, `deploy/cloudrun.yaml`, `src/memory/store.py` (L45-L92) | `DurableFirestoreStore` | State survives restarts and redeploys |

2. **Demo video (5–10 minutes MP4).** Show:

   - The application running end-to-end.
   - All three or more advanced features claimed for the capstone actually triggering.
   - At least one implemented guardrail engaging, during normal use or an adversarial test.

   The video must demonstrate actual system behavior, not merely describe capabilities in slides. Keep the demonstrations concise enough to fit the 5–10-minute limit.

   Upload the MP4 to Brightspace or provide an accessible hosted video link. No live application URL is required.

3. **Technical presentation (10+ slides).** Cover five topics:

   - Architecture and design decisions.
   - Agent capabilities and limitations (what works, what does not).
   - Safety considerations and guardrails.
   - Evaluation results and metrics.
   - Future improvements.

   Slide count is a floor, not a target. More slides do not earn more credit — spec-level treatment of the five topics does.

4. **Evaluation report with quantitative metrics.** Written document (PDF or Markdown). Include:

   - Benchmark scores or custom evaluation results, with sample size and date.
   - Adversarial testing results (three-attack minimum per Section 5), each with attack, actual response, and mitigation.
   - Failure modes and mitigations.
   - Cost analysis — LLM tokens consumed per session and deployment cost per week, with reasonable estimates where exact billing is unavailable.

5. **Process log (`PROCESS_LOG.md`).** Per Academic Integrity template. 200–300 words per team member covering AI tools used, development narrative, AI-generated code attribution, verification narrative, and what you learned.

   A missing process log deducts 10 percentage points from that student’s Assignment 4 (Capstone) score.

**Team submissions.** Deliverables 1–4 are team-shared: one source repository or ZIP, one demo video, one technical presentation, and one evaluation report. Deliverable 5 is individual — every team member submits their own process log. Section 7 spells out the four-item team accountability adaptation.

## 7. Academic Integrity

This assignment is subject to USC’s academic integrity policies. Specifically:

- **Individual work OR team.** Assignments 1, 2, and 3 were individual assignments. Assignment 4 (Capstone) allows optional teams of up to two students. Individual accountability is preserved via the process log — see the team adaptation below.
- **No sharing of source code between students or teams.** Cross-team code sharing beyond framework boilerplate triggers automatic integrity review.
- **AI-assisted development is allowed and expected.** This is a course about building AI systems. Using LLMs (Claude, GPT, Gemini, Grok, local models) to help write, debug, and refactor code is expected. Using LLMs to substitute for your own understanding of the material is not.
- **Attribution.** Code copied or substantially adapted from external sources (tutorials, GitHub repositories, framework documentation examples, Stack Overflow) must be attributed in code comments AND in your process log. Attribution format: `# Adapted from <source URL> — <one-line rationale>`. LLM outputs do not require source attribution, but their use must be disclosed in the process log.
- **Frameworks and libraries.** Using LangGraph, OpenAI Agents SDK, Google ADK, Anthropic Claude Agent SDK, MCP server implementations, Google Cloud deployment tooling, OpenClaw / NanoClaw / Hermes, and similar course-canonical tools is expected. These do not require attribution beyond standard import statements.
- **Sanctions.** Violations are reported to the USC Office of Academic Integrity. Consequences range from assignment failure to course failure to expulsion, per USC policy.

**Team-based adaptation (Assignment 4 specific).** If you form a team, four items apply:

- **Team size cap: up to two students.** Two-person teams are valid; solo is also valid.
- **Individual process log required from each team member.** Not one shared process log. Each member writes their own 200–300-word log covering their contribution.
- **Team submission includes four shared deliverables:** single code repository or ZIP, single demo video, single technical presentation, and single evaluation report, plus individual process logs from each member.
- **Grading rubric applies uniformly whether individual or team submission.** The same criteria and weights apply to every submission; expected scope is proportional to team size.

## 8. Rubric

### Weight distribution

| Criterion | Weight | Summary |
| --- | --- | --- |
| Technical Implementation (correctness, complexity) | 40% | ≥3 advanced features implemented and demonstrably working end-to-end |
| Originality and Design | 20% | Original synthesis, not tutorial-follow, not extension of Assignment 3 |
| Evaluation and Results | 15% | Quantitative metrics + benchmark or custom evaluation + adversarial testing results |
| Presentation Clarity and Demo | 15% | Technical presentation + demo video communicate to a technical audience |
| Safety, Ethics, or Alignment Consideration | 10% | Guardrails + ≥3 adversarial attacks documented + failure mode mitigations |

**Total: 100%.**

The twin 15% criteria are not the same criterion twice. Evaluation and Results measures what the system does, quantitatively. Presentation Clarity and Demo measures how well the system’s story is told. Different substances, equal weights, distinct grading surfaces below.

### Grading criteria detail

#### Technical Implementation (40%).

- ≥3 advanced features from the seven-item menu (Section 2), each demonstrably working. Three deep implementations beat seven shallow ones.
- The demo video shows the operating application end-to-end, including all claimed advanced features. TAs evaluate demonstrated behavior and corroborate implementation through source-code inspection; they do not test a live application URL.
- Framework choices appropriate to capabilities. If you claim multi-agent A2A, the A2A wire protocol is actually in play. If you claim long-term memory, state survives restart through a durable persistence mechanism.
- Deployment topology matches the application requirements. Ephemeral or in-process state alone is not sufficient for a persistent-memory claim under Google Cloud Run Instances.
- The source README identifies where each claimed feature, guardrail, evaluation mechanism, and deployment configuration is implemented.
- Submissions with fewer than three working advanced features receive partial Technical Implementation credit for verified work; they do not receive an automatic zero for the entire criterion.

#### Originality and Design (20%).

- Design demonstrates original synthesis. NOT an extension of Assignment 3 Personal Assistant. NOT a tutorial-follow of a framework example.
- Architecture rationale in the technical presentation explains WHY this topology fits THIS problem. Not just what was built — why the design decisions were made.
- Teams: Scope must be proportional to team size. Two-person teams are expected to demonstrate greater overall scope through workflow breadth, integration depth, implementation complexity, or evaluation rigor. The three-feature minimum remains unchanged. Insufficient team scope is assessed primarily under Originality and Design (20%), not through an automatic deduction under Technical Implementation.

#### Evaluation and Results (15%).

- Quantitative metrics captured. “The agent works well” is not a metric.
- Benchmark evaluation (PinchBench, OSWorld, WebArena, or AgentHarm) OR evaluation framework (LangSmith, AgentOps) OR custom evaluation harness, per Sections 3 and 5.
- Adversarial testing: ≥3 prompt injection attacks against your own system, documented with results per Section 5.
- Evaluation report (Deliverable 4) contains numbers, methodology, and interpretation.
- Reported metrics and results should be supported by evaluation code, traces, or other reproducible evidence.

#### Presentation Clarity and Demo (15%).

- Technical presentation (Deliverable 3): 10+ slides covering the five named topics. Spec-level treatment of each topic. TAs judge whether a technically literate reader could reconstruct the architecture from the slides.
- Demo video (Deliverable 2): 5–10 minutes MP4, agent running end-to-end, all three or more claimed advanced features triggering, and at least one guardrail engaging.
- Both artifacts communicate to a technical audience. Direct register — no marketing prose, no “we leveraged,” no “we utilized.”

#### Safety, Ethics, or Alignment Consideration (10%).

- Guardrails implemented across appropriate surfaces — input validation, output filtering, permission scoping, rate limiting, or others per the capstone.
- ≥3 prompt injection attacks documented in the evaluation report with actual results per Section 5.
- Failure modes and mitigation strategies documented.
- Source code contains actual guardrail implementation, not merely comments, prompts, or presentation claims.
- The safety-evaluation Papa’s rule from Section 5 applies to grading here: the criterion is scored on evidence built, not claims made.

**Grading evidence.** The submitted video provides runtime evidence; source-code inspection verifies implementation. TAs are not required to install, execute, or deploy submitted applications. A missing or incomplete video affects grading evidence, but does not automatically invalidate source-code work that can be independently verified.
