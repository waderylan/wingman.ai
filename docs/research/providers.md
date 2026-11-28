# Model Providers: Nebius and NVIDIA NIM

Facts with evidence for the provider client. The tech spec (§4) governs which providers are used; this file records what they support, what they cost, and how to call them reliably.

## Sources

- Nebius model metadata: `GET https://api.tokenfactory.nebius.com/v1/models?verbose=true` with the project key. Returns context, pricing, per-model limits, and supported features.
- NIM model list: `GET https://integrate.api.nvidia.com/v1/models`. Returns IDs only, so tool support was probed directly (below).
- NIM rate limits: third-party guides and NVIDIA developer forum replies (links at the end). No official NVIDIA page states the numbers.
- Provider pitfalls: HW2 (`../HW2` from the course directory), which called both providers with tool calling and streaming.

## Nebius Token Factory (paid from credits)

Access check on 2026-11-27: the configured account's authenticated model catalog omits `Qwen/Qwen3-235B-A22B-Instruct-2507`, and its completion endpoint returns HTTP 403 with model-access denial for that ID. The catalog and other listed models remain accessible. This is an account-specific observation, not a global retirement claim; configured routes still include the existing NIM fallback. Sources: authenticated `GET /v1/models` and a minimal `POST /v1/chat/completions` against the configured Nebius endpoint; no credentials are retained in the evidence.

Chat models with tool support, sorted by output price. Prices are USD per million tokens. RPM and TPM are per-model request and token limits.

| Model | Input | Output | Cached input | Context | Structured outputs | Reasoning | RPM | TPM |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B` | 0.06 | 0.24 | 0.012 | 262,144 | no | yes | 100 | 800,000 |
| `nvidia/Nemotron-3_5-Lightning` | 0.06 | 0.24 | 0.030 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `google/gemma-3-27b-it` | 0.10 | 0.30 | 0.040 | 110,000 | no | no | 600 | 400,000 |
| `Qwen/Qwen3-30B-A3B-Instruct-2507` | 0.10 | 0.30 | 0.100 | 262,144 | yes | no | 600 | 400,000 |
| `zai-org/GLM-5.3-Flash` | 0.15 | 0.50 | 0.030 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `Qwen/Qwen3-235B-A22B-Instruct-2507` | 0.20 | 0.60 | 0.050 | 262,144 | yes | no | 600 | 400,000 |
| `openai/gpt-oss-120b` | 0.15 | 0.60 | 0.100 | 131,072 | yes | yes | 600 | 500,000 |
| `MiniMaxAI/MiniMax-M3.1-Flash` | 0.15 | 0.60 | 0.015 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `nvidia/nemotron-3-super-120b-a12b` | 0.30 | 0.90 | 0.060 | 262,144 | no | yes | 1000 | 1,000,000 |
| `nvidia/Nemotron-3.5-Super-VL` | 0.30 | 0.90 | 0.060 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `thinkingmachines/Inkling-2-Small` | 0.30 | 1.00 | 0.060 | 1,048,576 | yes | yes | 1000 | 2,000,000 |
| `reflection/beam` | 0.25 | 1.00 | 0.050 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `MiniMaxAI/MiniMax-M3` | 0.30 | 1.20 | 0.060 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 0.30 | 1.20 | 0.006 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `NousResearch/Hermes-4-405B` | 1.00 | 3.00 | 0.200 | 131,072 | yes | yes | 120 | 200,000 |
| `Qwen/Qwen3.8-27B` | 0.45 | 3.00 | 0.100 | 1,000,000 | no | yes | 1000 | 1,000,000 |
| `nvidia/Nemotron-3-Ultra-550b-a55b` | 1.00 | 3.00 | 0.120 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `deepseek-ai/DeepSeek-V4-Pro-0813` | 1.32 | 3.96 | 0.040 | 1,048,576 | no | yes | 1000 | 1,000,000 |
| `meta-models/muse-spark-open` | 1.25 | 4.25 | 0.150 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `zai-org/GLM-5.2` | 1.40 | 4.40 | 0.140 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `zai-org/GLM-5.3` | 1.40 | 4.40 | 0.260 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `moonshotai/Kimi-K3.1-Pro` | 2.00 | 10.00 | 0.200 | 1,048,576 | no | yes | 1000 | 2,000,000 |
| `moonshotai/Kimi-K3` | 3.00 | 15.00 | 0.300 | 1,048,576 | no | yes | 1000 | 2,000,000 |

- "Structured outputs" is the provider's `structured_outputs` feature flag. Models without it can still return JSON through tool calls.
- Reasoning tokens are billed as output tokens.
- `Qwen/Qwen3-Embedding-8B` is also available for embeddings ($0.01/M input).

## NVIDIA NIM (free, rate-limited)

- No per-token charge. Usage is rate-limited instead of credit-based.
- Limit: about 40 requests per minute per account. One source also reports 10,000 requests per day. Limits can vary by model and under shared load, and there is no official way to raise them on the free tier.
- The key works for every hosted model in the catalog. Some catalog IDs have no hosted endpoint and return 404.

Tool-call probe: one request per chat model with one tool (`check_budget`, required number argument) and `max_tokens: 2048`. A single probe shows basic support only, not reliability.

| Model | Result | Valid tool call | Reasoning on by default | Total tokens | Seconds |
| --- | --- | --- | --- | --- | --- |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | 200 | yes | yes | 340 | 0.5 |
| `nvidia/nemotron-3.5-bolt-e4b` | 200 | yes | no | 99 | 0.5 |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | 200 | yes | yes | 381 | 0.7 |
| `poolside/laguna-xs-2.1` | 200 | yes | no | 201 | 0.7 |
| `minimaxai/minimax-m3.1-flash` | 200 | yes | yes | 478 | 1.1 |
| `nvidia/nemotron-3-ultra-550b-a55b` | 200 | yes | yes | 358 | 1.3 |
| `mistralai/mistral-large-4-1t-a52b` | 200 | yes | yes | 149 | 3.2 |
| `google/gemma-4-31b-it` | 200 | yes | no | 103 | 6.2 |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | 200 | yes | yes | 401 | 9.4 |
| `moonshotai/kimi-k3.1-pro` | 200 | yes | yes | 277 | 12.3 |
| `meta/muse-glimmer-30b` | 200 | yes | yes | 556 | 19.7 |
| `stepfun-ai/step-5-preview` | timeout (90 s) | — | — | — | — |
| `z-ai/glm-5.3-flash` | timeout (90 s) | — | — | — | — |
| `google/gemma-3-12b-it`, `google/gemma-3-4b-it`, `nvidia/cosmos-reason2-8b` | 404, no hosted endpoint | — | — | — | — |

Non-chat models in the catalog (embeddings, safety, translation, PII, video detection, CLIP, code completion) were not probed.

## Reasoning models

- Reasoning tokens count against `max_tokens`. With `max_tokens: 20`, `nvidia/nemotron-3.5-lightning-30b-a3b` returned HTTP 200 with empty content; with 400 it answered "OK" using 148 total tokens.
- Nemotron accepts `chat_template_kwargs: {"enable_thinking": false}`. With it, the same request answered "OK" in 23 total tokens with no reasoning output (about 6x fewer).
- Nemotron 3.5 Lightning accepts the same switch on Nebius too: in 225 E1 tool-calling requests the median completion was 83 tokens on Nebius and 50 on NIM, with no `finish_reason: length`.
- HW2 set output caps of 16,384 tokens for planning and 32,768 otherwise on DeepSeek to avoid `finish_reason: length` (`HW2/src/provider_models.py:35-38`); measured calls peaked at 3,882 completion tokens.

## Models on both providers

The same model on both providers makes fallback behave consistently.

| Model | Nebius ID | NIM ID | NIM probe |
| --- | --- | --- | --- |
| Nemotron 3.5 Lightning | `nvidia/Nemotron-3_5-Lightning` | `nvidia/nemotron-3.5-lightning-30b-a3b` | valid tool call, 0.5 s |
| Nemotron 3.5 Super VL | `nvidia/Nemotron-3.5-Super-VL` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | valid tool call, 0.7 s |
| Nemotron 3 Ultra | `nvidia/Nemotron-3-Ultra-550b-a55b` | `nvidia/nemotron-3-ultra-550b-a55b` | valid tool call, 1.3 s |
| MiniMax M3.1 Flash | `MiniMaxAI/MiniMax-M3.1-Flash` | `minimaxai/minimax-m3.1-flash` | valid tool call, 1.1 s |
| Kimi K3.1 Pro | `moonshotai/Kimi-K3.1-Pro` | `moonshotai/kimi-k3.1-pro` | valid tool call, 12.3 s |
| GLM 5.3 Flash | `zai-org/GLM-5.3-Flash` | `z-ai/glm-5.3-flash` | timed out |

## Candidates for E1

Inference from the tables above. Repeated multi-turn runs of the representative candidate are recorded in the tech spec, section 16:

- Representative: Nemotron 3.5 Lightning. It is the cheapest tool-capable model on Nebius ($0.06/$0.24), the fastest NIM tool caller in the probe, available on both providers, and its reasoning can be turned off.
- Coordinator (structured proposals and revisions): `Qwen/Qwen3-235B-A22B-Instruct-2507` or `openai/gpt-oss-120b`, both with Nebius structured outputs; Nemotron 3.5 Super VL as the shared-provider alternative.
- Non-reasoning fallback for fast deterministic steps: `Qwen/Qwen3-30B-A3B-Instruct-2507` (Nebius) or `nvidia/nemotron-3.5-bolt-e4b` (NIM).

## Provider client rules

Each rule comes from a failure HW2 hit or from the checks above. HW2 paths are relative to `HW2/`.

| Rule | Evidence |
| --- | --- |
| One client module owns every model call; retries and fallback happen inside it, so agent and graph code see one call. | HW2 kept provider fixes in shared code after per-agent patches failed (`src/provider_client.py`, `src/generation.py`) |
| A per-model capability table holds ID, context, output cap, reasoning switch, and price. A model ID change is one line; docs and tests do not hard-code IDs. | Nebius deprecated `DeepSeek-V4-Flash-0731`; the switch was commit `822405f`, and HW2 docs went stale |
| Reasoning tokens count against `max_tokens`: disable thinking where possible, otherwise leave headroom. | "Reasoning models" above; `src/provider_models.py:35-38` |
| `finish_reason` must be `stop` or `tool_calls`; `length` or `content_filter` is an error, never an empty answer. | `src/provider_client.py` `complete`; `tests/test_providers.py` |
| Reasoning output is never shown to users or replayed in history. | DeepSeek `delta.reasoning_content` is ignored in HW2 |
| The stream parser tolerates null `choices`, `delta`, `tool_calls`, and `function`, assembles tool calls by `index`, and requires `[DONE]`. | DeepSeek null deltas crashed every call in about 1 of 3-6 full runs; fix commit `0d80493`, test `tests/test_providers.py:175` |
| Unparseable tool arguments are never echoed into history: send `{}` in the assistant message and the parse error as the tool result. | Nebius returned HTTP 400 on the next request until fixed; `src/generation_tools.py:22`, test line 381 |
| Normalize tool arguments against the schema (including the string `"null"`), with at most two corrective turns. | `src/tool_arguments.py` `normalize()`; commits `0d80493`, `be15431` |
| Retry once on 429, 5xx, or transport errors honoring `Retry-After`, then fall back. 401/403 are not retried. Fall back only before user-visible output; keep completed tool results. | `src/provider_client.py:35-39`; `docs/milestones/provider-routing/README.md`; test line 242 |
| Errors carry a fixed cause code and retryable flag; provider error bodies and keys are never logged. | `ProviderError` causes such as `finish_length`, `missing_done`; test line 221 |
| Check context size before dispatch and page large tool results. | Commit `cc9b06b` halved `risk_pairs` pages after a request reached about 1.03 MB of context |
| Pace NIM by rerouting rather than waiting. No code-enforced spend stops; record usage in a ledger. | `src/provider_limits.py` (40 requests per 60 s, 2 concurrent); spend stops removed in `5ccc038` after they failed requests |
| Do not depend on streamed tool arguments. | NVIDIA returns tool arguments in one piece; Nebius streams them (`docs/architecture.md:91`) |
| Set connect and overall timeouts, and a first-token deadline for NIM. | HW2 used 65 s overall, 10 s connect, 20 s NIM first-token after live HTTP 500s and read timeouts; the NIM probe above saw two 90 s timeouts |
| Every call records provider, model, retry or fallback cause, latency, and tokens; evaluation cost figures come from these records. | Usage arrives in the final stream chunk with `stream_options.include_usage` |
| Accept a model only after repeated full multi-turn tool-calling runs. | HW2's intermittent failures passed short probes and appeared only in full runs (`AI_TRANSCRIPT.md:2456-2470`) |

## Links

- [NVIDIA developer forum: rate limit increase request (40 RPM)](https://forums.developer.nvidia.com/t/request-for-nvidia-build-api-rate-limit-increase-40-rpm-200-rpm/378450)
- [NVIDIA NIM free tier summary](https://mvalentsev.github.io/awesome-free-ai-coding/providers/nvidia-nim/)
- [NVIDIA NIM free tier: limits and changes](https://agentdeals.dev/vendor/nvidia-nim)
- [NVIDIA NIM free tier: credits and keys](https://klymentiev.com/blog/nvidia-nim-free-credits)
