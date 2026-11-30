# Planning and external feedback

Scope: primary papers and official engineering guidance checked through 2026-11-27. This focused review identifies mechanisms and failure cases; it does not establish a universally best architecture or transfer benchmark scores to private group coordination.

| Source | Finding and limit |
| --- | --- |
| [ReAct, v3](https://arxiv.org/html/2210.03629v3), §2–4 | Interleaved actions and environment observations support plan updates in the reported question-answering and simulated-decision tasks. The tasks and models differ from private group coordination. |
| [Reflexion, v4](https://arxiv.org/html/2303.11366v4), §3 and §5 | Feedback and episodic reflection influence later trials without weight updates. Evaluator quality and environment feedback matter; coding/game results are task-specific. |
| [Self-Refine, v2](https://arxiv.org/html/2303.17651v2), §3–4 | Iterative self-feedback improves several reported generation tasks, with task-dependent gains. Feedback quality affects results. |
| [Large Language Models Cannot Self-Correct Reasoning Yet, v2](https://arxiv.org/html/2310.01798v2), §3 and §5 | Intrinsic correction without external feedback can fail or degrade answers in the tested reasoning settings. This does not establish how every newer model behaves. |
| [Hell or High Water, v1](https://arxiv.org/html/2508.11027v1), §3–5; [COLM proceedings](https://openreview.net/attachment?id=Zk224WPT42&name=pdf) | SQL-derived tool tasks contain alternative valid paths, yet agents struggle after external tool failures. Tool search and chaining are separate failure sources; the tool bank differs from a bounded coordination action set. |
| [Agent Planning Benchmark, v4](https://arxiv.org/html/2606.04874v4), §3, §5.3, limitations and appendices C.8/C.10 | Tests holistic/step-wise planning, broken tools and unsolvable tasks. Refinement effects vary and some step-wise self-refinement degrades. Much diagnosis uses model judges; controlled executable checks do not establish deployment reliability. |
| [Building effective agents](https://www.anthropic.com/research/building-effective-agents), workflows/agents distinction | Engineering guidance distinguishes predefined routing from models directing action selection and recommends small composable systems. This is experience-based guidance, not a controlled result for this product. |

Externally checked expectations differ from a model declaring its own output successful. A useful unchanged policy can execute another untried action without constituting a strategy change. Whether saved strategy constraints improve outcomes enough to justify their latency and cost is an empirical question.

Framework persistence and replay facts live in [LangGraph](langgraph-interrupts.md) and [GCP services](gcp-services.md). Structured-output libraries and conversation repair live in [conversations](conversations.md). Evaluation methods and research benchmarks live in [evaluation](evaluation.md). Application execution and acceptance requirements live in the technical specification.
