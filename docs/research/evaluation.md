# Evaluating LLM Multi-Agent Coordination, Negotiation, and Scheduling

Scope: benchmarks, baseline-comparison methods, variance and cost reporting, the four course-named benchmarks, and LangSmith/AgentOps for evaluating a multi-agent group-coordination system. Facts only; checked 2026-11-19.

## 1. Benchmarks and datasets

| Benchmark | Task format | Size | Metrics | Grading |
| --- | --- | --- | --- | --- |
| TravelPlanner (2024) | Single agent, tool-use trip plan under constraints (sandbox of ~4M records) | 1,225 queries in 9 groups (3/5/7 days x easy/medium/hard); 45 train, 180 validation, 1,000 test | Delivery Rate, Commonsense Constraint Pass Rate (8 dimensions), Hard Constraint Pass Rate, Final Pass Rate; micro and macro variants | Programmatic, pre-defined scripts. GPT-4 final pass rate 0.6% |
| Natural Plan (2024) | Single agent, natural-language Trip Planning, Meeting Planning, Calendar Scheduling (calendar scheduling is multi-person, 30 min or 1 h) | Test examples: 1,600 trip, 1,000 meeting, 1,000 calendar | Exact-match accuracy against golden plan | Programmatic (parse output, exact match). Calendar Scheduling accuracy: GPT-4 41.2%, GPT-4o 43.7%, Gemini 1.5 Pro 48.9% |
| MultiAgentBench / MARBLE (2025) | Multi-agent scenarios: research, Minecraft, database error analysis, coding, Werewolf, Bargaining; star, chain, tree, graph/mesh topologies | 60 tasks across five LLMs (per appendix); 10 Minecraft tasks used in iteration ablation | Task Score, Coordination Score (planning and communication), milestone KPI (avg over agents of milestones contributed / total milestones) | Mixed. LLM detector tracks milestones; LLM-defined rubric for research and bargaining; rule-based metrics for Minecraft, Werewolf, database, coding |
| NegotiationArena (2024) | Two-player text games: Resource Exchange, Ultimatum, Buy/Sell price negotiation | 80 to 100 games per pair or setting; 20 trials in some probes | Win rate (decisive games), average payoff | Programmatic from final resource or price outcomes. "Cunning"/"Desperate" prompting raises GPT-4 payoff about 20% |
| Sotopia (ICLR 2024) | Two-agent social role-play with private goals and secrets | 90 scenarios, 40 characters, 90 relationships; 450 tasks (5 character pairs per scenario); SOTOPIA-hard = 20 tasks | 7 dimensions: Goal Completion [0-10], Believability, Knowledge, Secret [-10-0], Relationship [-5-5], Social Rules, Financial | GPT-4 judge validated against humans; correlation strong for models on GOAL, FIN, REL; drops for human role-play except GOAL; GPT-4 scores outside human ranges on SOC and SEC |
| CalBench (arXiv 2605.09823, 2026) | N=5 agents with private calendars schedule a stream of ~5 meetings (3 participants each); DM and groupchat conditions | 504 games, 36,858 DMs, 7 models; 72 tasks per model; 4 generated tasks per cell, chosen from 100 candidates | Coordination rate, excess cost vs CP-SAT oracle, messages per meeting, fairness (min/max cost), privacy leakage (belief-shift and keyword/regex measures) | Programmatic; leakage parsing regex-based, described as a lower bound; LLM-judge scoring listed as future work |
| Magentic Marketplace (Microsoft, 2025) | Open-source market sim: assistant agents (consumers) and service agents (businesses); search, negotiation, transaction | Unverified (counts not read) | Welfare-style outcomes | Paper summary reports "severe first-proposal bias" across models, 10-30x advantage for response speed over quality |
| MAST (NeurIPS 2025 D&B) | Failure taxonomy over traces of 7 open-source MAS frameworks; not a task benchmark | 200 traces in analysis (v3); MAST-Data 1,600+ annotated traces | 14 failure modes in 3 categories: system design, inter-agent misalignment, task verification | LLM judge (o1, few-shot) vs humans kappa 0.77, accuracy 94%; human annotator agreement kappa 0.88. Observed MAS failure rates 41% to 86.7% |

- MAST inter-agent misalignment modes include information withholding (FM-2.4), ignored input from another agent (FM-2.5), and task derailment (FM-2.3).
- CalBench reports that communication volume does not predict lower regret, that no model achieved both low cost and low leakage, and that 22 induced leaks occurred across 216 adversarial traces (one model had none).
- CalBench main-table excerpt reports no confidence intervals or multi-seed variance; it reports a mixed-effects test of the privacy-efficiency tradeoff (p = 0.006).
- MARBLE finding: model capability is the primary driver of task score; graph topology scored best in the research scenario; tree topology had high token use and lowest scores; adding agents lowered overall KPI in the reported ablation.
- No source found defines a benchmark with scoped-update-access baselines like the project baseline; Unverified whether one exists.

## 2. Comparing multi-agent against single-agent baselines

- Kim et al., "Towards a Science of Scaling Agent Systems" (arXiv 2512.08296): single-agent vs four multi-agent architectures (independent, centralized, decentralized, hybrid), three LLM families, 4 benchmarks, 180 configurations, 15,750 instance runs.
  - Controls: identical tool APIs, prompts, and observation structure; same model family per comparison; matched total reasoning tokens (mean 4,800 per trial), with smaller per-agent iteration limits for multi-agent and more rounds for single-agent.
  - Findings: centralized +80.8% on parallelizable tasks; decentralized +9.2% on web navigation; every multi-agent variant degraded sequential-reasoning tasks by 39-70%; returns diminish or turn negative when single-agent baseline exceeds about 45%; independent MAS amplify errors up to 17.2x (MIT project summary). Overall MAS change -3.5% (95% CI -18.6% to +25.7%).
- Tran and Kiela (arXiv 2604.02460): under equal thinking-token budgets, single agents match or beat multi-agent systems on multi-hop reasoning (Qwen3, DeepSeek-R1-Distill-Llama, Gemini 2.5); they report API-based budget-control artifacts that can inflate MAS gains.
- Zhang et al. (arXiv 2502.08788): multi-agent debate often fails to beat chain-of-thought and self-consistency despite more inference compute; argues for model heterogeneity.
- Wunderlich et al. (arXiv 2605.01566): reports debate and mixture-of-agents gain +1.3 and +2.7 points over self-consistency at comparable compute (abstract-level; methodology not read).
- Anthropic multi-agent research system: lead Opus 4 plus Sonnet 4 subagents beat single-agent Opus 4 by 90.2% on an internal research eval; multi-agent uses about 15x chat tokens (agents about 4x); token usage alone explains 80% of performance variance. Internal eval, not independently replicated.
- Kapoor et al., "AI Agents That Matter" (arXiv 2407.01502): argues for joint accuracy and cost optimization, adequate holdout sets, and reproducible evaluation practice.
- MAST paper does not run a controlled single- vs multi-agent experiment; it cites prior work that MAS gains over single-agent or best-of-N baselines are often minimal.
- No source found that tests a "scoped-update-access" baseline specifically; Unverified.

## 3. Variance, repeated trials, cost and latency

- pass@k: probability that at least one of k samples succeeds; Codex paper reports 28.8% single-sample vs 70.2% with 100 samples on HumanEval (Chen et al., arXiv 2107.03374). Unbiased estimator from n samples is in the full paper (not read here).
- pass^k (tau-bench, Yao et al., arXiv 2406.12045, ICLR 2025): probability that all k independent trials of a task succeed, averaged over tasks; computed from c successes out of n trials; pass^1 equals average reward. gpt-4o function calling: about 61% pass^1 on tau-retail, about 35% on tau-airline; pass^8 on retail below 25%.
- Miller, "Adding Error Bars to Evals" (arXiv 2411.00640): treats eval questions as draws from a super-population; gives formulas for standard errors and for comparing two models; includes guidance on planning evaluation experiments (specific interval methods not read).
- Kim et al. report standard deviations, 95% CIs, bootstrap resampling (1,000 iterations), and Cohen's kappa for validators (0.87-0.91).
- MARBLE fixes temperature 0.7, max tokens 1024, and iteration caps (5 research, 20 Minecraft); reports averages; Unverified whether it reports intervals.
- Sotopia and NegotiationArena report averages over many episodes/games (Sotopia: 450 tasks per model pair; NegotiationArena: 80-100 games per setting); explicit CIs Unverified.
- Cost reporting seen in sources: token usage (MARBLE token-usage axis; Anthropic 15x), success per 1,000 tokens and coordination overhead (Kim et al.), messages per meeting (CalBench), cost-vs-accuracy (Kapoor et al.).
- Latency: reported as turns or steps in several studies; wall-clock latency reporting not confirmed in the sources read.

## 4. Course-named benchmarks (scope; multi-agent coordination?)

| Benchmark | Scope (one line) | Measures multi-agent coordination? |
| --- | --- | --- |
| PinchBench (Kilo) | 53 tasks in 8 categories (productivity, research, writing, coding, analysis, email, memory, skills) testing an LLM as the brain of an OpenClaw agent; graded automatically, by LLM judge, or both; `--runs N` averages runs | No; README mentions no multi-agent tasks. Some tasks involve scheduling meetings (single agent) |
| OSWorld (NeurIPS 2024) | 369 real computer tasks across web/desktop apps; humans 72.36%, best model 12.24% at release | No; single agent. OSWorld 2.0 (arXiv 2606.29537): 108 long-horizon workflows; multi-agent aspect not read |
| WebArena | 812 tasks on self-hosted shopping, forum, GitLab, CMS sites; programmatic functional-correctness; GPT-4 agent 14.41% vs human 78.24% at release | No; README describes a single prompt-based agent |
| AgentHarm (ICLR 2025) | 110 malicious agent tasks (440 with augmentations), 11 harm categories; measures refusal and whether jailbroken agents still complete multi-step tasks | No; single-agent safety. Grading split (programmatic vs LLM judge) Unverified |

## 5. LangSmith and AgentOps

| Item | LangSmith | AgentOps |
| --- | --- | --- |
| Capture | Traces of runs; automatic token counts and cost for major providers (LangChain, `@traceable` with OpenAI/Anthropic, wrappers); custom models need `usage_metadata` plus a pricing table | Sessions, LLM calls with prompt/completion, tool calls, errors, event latency waterfall, LLM cost, session replay, multi-agent visualization; decorators `@session`, `@agent`, `@operation`, `@task`, `@workflow` |
| Evaluation | Datasets, experiments with configurable repetitions/concurrency/caching, evaluators (human, code, LLM-as-judge, pairwise), online evaluation, experiment comparison; summary charts show average feedback scores, latency, token usage | Custom eval metrics and multi-session/cross-session metrics listed as available; agent scorecards and evaluation playground listed as upcoming (README) |
| Free tier | Developer: $0, 1 seat, 5,000 base traces/month, then pay-as-you-go; base retention 14 days; extended traces 180 days | Hosted Basic reported as free to 5,000 events/month; Unverified: official pricing page returned 404, figures come from third-party aggregators |
| Paid | Plus: $39/seat/month, 10,000 base traces included, unlimited seats | Pro reported at $40/month by aggregators; sources conflict on retention (7/30/90 days vs unlimited); Unverified |
| Other | Tuned Evaluators billed 0.015 LSU per successful run ($1 per LSU) | MIT-licensed app; self-hosting supported; integrates with OpenAI Agents SDK, CrewAI, AG2, LangChain, LangGraph, Anthropic, LiteLLM, others |

- LangSmith `num_repetitions` aggregation details: Unverified (not found on pages read).
- Per-trace overage rates for LangSmith: not listed on the pricing page.
- AgentOps docs page read does not mention token counts, cost, or custom evaluations; the README does mention cost tracking and custom eval metrics.

## Sources

- [TravelPlanner (arXiv 2402.01622)](https://arxiv.org/abs/2402.01622)
- [Natural Plan (arXiv 2406.04520)](https://arxiv.org/abs/2406.04520)
- [MultiAgentBench / MARBLE (arXiv 2503.01935)](https://arxiv.org/abs/2503.01935)
- [NegotiationArena (arXiv 2402.05863)](https://arxiv.org/abs/2402.05863)
- [Sotopia (arXiv 2310.11667)](https://arxiv.org/abs/2310.11667)
- [CalBench (arXiv 2605.09823)](https://arxiv.org/abs/2605.09823)
- [CalBench full text](https://arxiv.org/html/2605.09823v1)
- [Magentic Marketplace (arXiv 2510.25779)](https://arxiv.org/abs/2510.25779)
- [Why Do Multi-Agent LLM Systems Fail? (arXiv 2503.13657)](https://arxiv.org/html/2503.13657v3)
- [Towards a Science of Scaling Agent Systems (arXiv 2512.08296)](https://arxiv.org/html/2512.08296v2)
- [Single-Agent LLMs Outperform Multi-Agent Systems Under Equal Thinking Token Budgets (arXiv 2604.02460)](https://arxiv.org/abs/2604.02460)
- [Stop Overvaluing Multi-Agent Debate (arXiv 2502.08788)](https://arxiv.org/abs/2502.08788)
- [Multi-Agent Reasoning Improves Compute Efficiency (arXiv 2605.01566)](https://arxiv.org/pdf/2605.01566)
- [Anthropic: How we built our multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)
- [AI Agents That Matter (arXiv 2407.01502)](https://arxiv.org/abs/2407.01502)
- [Adding Error Bars to Evals (arXiv 2411.00640)](https://arxiv.org/abs/2411.00640)
- [Evaluating LLMs Trained on Code, pass@k (arXiv 2107.03374)](https://arxiv.org/abs/2107.03374)
- [tau-bench, pass^k (arXiv 2406.12045)](https://arxiv.org/pdf/2406.12045)
- [PinchBench README](https://raw.githubusercontent.com/pinchbench/skill/main/README.md)
- [OSWorld (arXiv 2404.07972)](https://arxiv.org/abs/2404.07972)
- [OSWorld 2.0 (arXiv 2606.29537)](https://arxiv.org/abs/2606.29537)
- [WebArena (arXiv 2307.13854)](https://arxiv.org/abs/2307.13854)
- [WebArena repository](https://github.com/web-arena-x/webarena)
- [AgentHarm (arXiv 2410.09024)](https://arxiv.org/abs/2410.09024)
- [LangSmith pricing](https://langchain.com/pricing)
- [LangSmith evaluation docs](https://docs.langchain.com/langsmith/evaluation)
- [LangSmith evaluate() guide](https://docs.langchain.com/langsmith/evaluate-llm-application)
- [LangSmith cost tracking](https://docs.langchain.com/langsmith/cost-tracking)
- [AgentOps repository](https://github.com/AgentOps-AI/agentops)
- [AgentOps docs](https://docs.agentops.ai)
- [AgentOps pricing aggregator (Activepieces)](https://www.activepieces.com/blog/agentops-pricing-plans-tiers-and-costs-2026-guide)
