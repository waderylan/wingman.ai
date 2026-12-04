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
- A reply cut off at the output cap tends to repeat on the same route: on December 1, 2026 a coordinator planning call to Nebius `nvidia/Nemotron-3.5-Super-VL` ended with `finish_reason: length` at 8,192 completion tokens twice in a row (21.0 s and 18.9 s); the next route answered in 2.7 s with 302 completion tokens. Both model clients therefore move to the next route after a length cutoff instead of retrying.
- Coordinator option selection (purpose `research`, reasoning on, about 6,200-7,900 input tokens) spends most of its output on reasoning: in the December 3, 2026 search evaluation, completed selections used 4,044 and 6,793 completion tokens for a JSON answer of a few hundred characters, and five calls on Nebius `nvidia/Nemotron-3.5-Super-VL` ended at the 8,192-token cap while NVIDIA answered HTTP 429. Query preparation with the same settings used 166-736 completion tokens. Sources: `evals/results/search.json` (ws-14, ws-15 planner calls) and the first run's local record.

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

## Conversation probe

A controlled four-turn study setup produces the expected final fields with both Nebius `nvidia/Nemotron-3.5-Super-VL` and `zai-org/GLM-5.3-Flash`. Observed wall time is approximately 7.0 and 74.3 seconds respectively. Each model has one trajectory; this does not establish a general ranking or reliability rate. Raw results and usage are local under `scratch/reliability/model-comparison/`. Configured application routes live in the technical specification.

## Configured model and transport checks

Nemotron 3.5 Super VL uses reasoning for semantic extraction and judgments. Reasoning tokens count against the output limit. A controlled paid-cost correction extracts the supplied total and reconciles public context with reasoning enabled; the same input with reasoning disabled repeats stale context and omits the total. This is one diagnostic trajectory, not a reliability rate. The technical specification owns configured routes and work limits.

The NVIDIA hosted Super VL endpoint supports native `response_format: json_schema` and a per-request reasoning switch. Its grammar rejects `uniqueItems` with HTTP 400; a wire schema without that keyword accepts the same strategy schema. Complete canonical validation remains an application responsibility, including uniqueness. Sources: [NVIDIA chat API](https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3_5-super-vl-120b-a12b-infer), [NVIDIA reasoning controls](https://docs.nvidia.com/nim/large-language-models/2.0.13/get-started/advanced/get-started-nemotron-3.5-super-vl), authenticated schema probe under `scratch/generic/strategy-mode-probe/`. A saved real replanning input produces a semantically valid strategy in 2.22 seconds and 273 output tokens with native schema and reasoning disabled. This diagnostic does not establish a reliability rate.

Single-tool structured outputs send `parallel_tool_calls: false`. NVIDIA documents this parameter; authenticated minimal calls to both configured Nebius and NVIDIA endpoints return HTTP 200 with one tool result. Application checks still reject conflicting terminal outputs before mutating validation. Sources: [NVIDIA chat API](https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3_5-super-vl-120b-a12b-infer), [Nebius function calling](https://docs.tokenfactory.nebius.com/ai-models-inference/function-calling.md). Local diagnostic artifacts contain response metadata without credentials.

The configured clients advance directly to the next route after a transport failure or timeout and skip that provider for 60 seconds in that client. Other retryable failures retain one bounded retry; authentication failures are not retried. Both clients honor a `Retry-After` of at most 10 seconds once; the coordinator skips a provider whose 429 asks for longer, or refuses the retry, for that wait or 60 seconds, whichever is longer. The cooldown is process-local. When every route is cooling, the representative lets the owner's retry of a failed turn under the same operation ID make one attempt on the first route. In the December 3, 2026 search evaluation, a setup turn found Nebius cooling from another account's timeout, timed out on NVIDIA after 15 seconds, and the owner's immediate retry then failed in 0.3 seconds without a model call. Sources: [representative client](../../representative/models/client.py), [coordinator client](../../coordinator/app/model_client.py), [transport regression checks](../../representative/tests/test_model_client.py).

Effective model settings and endpoint identity participate in result-cache keys, so a reasoning/configuration or endpoint change cannot reuse a result based only on an unchanged model name. Sources: [representative cache identity](../../representative/models/client.py), [coordinator input identity](../../coordinator/app/model_client.py), [private-note key](../../schemas/notes.py). Application permissions, task budgets, replay and exact approval rules live in the [technical specification](../Agent_Coordination_Technical_Spec.md).

## Tool choice on Nebius

Measured November 30, 2026 with the representative's private-note request on fictional input (`schemas/notes.py`; its tool schema uses `minLength`, `maxLength`, `maxItems`, `uniqueItems` and `enum`), one offered tool, configured model settings and a 65-second read timeout. "Forced" names the tool in `tool_choice`; "auto" sends `tool_choice: "auto"`.

| Route | Schema | Forced | Auto |
| --- | --- | --- | --- |
| Nebius `nvidia/Nemotron-3.5-Super-VL` | full | 0 of 4, all timeouts | 4 of 4, 30.5-30.9 s |
| same | without `uniqueItems` | 0 of 4, all timeouts | not run |
| same | without `maxItems` and `uniqueItems` | 0 of 2, all timeouts | 2 of 2, 31.4 and 35.4 s |
| same | without `enum` | 0 of 2, all timeouts | 2 of 2, 4.1 and 33.3 s |
| same | without `minLength` and `maxLength` | 2 of 2, 3.1 and 17.1 s | 2 of 2, 7.8 and 9.8 s |
| Nebius `MiniMaxAI/MiniMax-M3.1-Flash` | full | 0 of 3, HTTP 400 | 3 of 3, 2.4-2.5 s |
| Nebius `nvidia/Nemotron-3_5-Lightning` | full | 0 of 3: one timeout, two `finish_reason: length` after 38-51 s | 3 of 3, 1.7-8.5 s |
| NVIDIA `nvidia/nemotron-3.5-super-vl-120b-a12b` | full | 3 of 3, 6.7-12.3 s | 3 of 3, 4.8-5.6 s |

- The MiniMax HTTP 400 reads `Failed to compile structural_tag grammar` and requires `min_length == 0 && max_length == -1`.
- Forced choice on Nebius Super VL answers a minimal one-number tool (3 of 3, 1.2-1.4 s) and the coordinator's planner schema (3 of 3, 3.3-4.3 s). The coordinator's local ledger holds 28 completed Nebius calls across planning, correction, consistency, research and conversation, with no failure. The coordinator client keeps forced choice.
- The representative client sends "auto" on Nebius and names the tool on NVIDIA (`force_single_tool` in `shared/models/catalog.py`). Under "auto" a plain-text reply is possible; the tool loop asks for the finish call and validates the result in code.
- The ADK plug-in sends no `tool_choice`.
- In an isolated run the same day, 19 completed representative coordination calls on Nebius Super VL under "auto" take 1.4-4.7 s, with no timeout or plain-text reply.
- Nine setup turns with a simulated owner on the Nebius MiniMax route alone under "auto" each produce a ready draft in 1.5-5.9 s (12 completed calls). One forced setup turn on that route also completes, so the HTTP 400 depends on the tool schema.

These small samples show the behaviour of these requests on that date, not a reliability rate.

## Conversational latency measurements

MiniMax M3.1 Flash is listed by both authenticated provider model APIs. The Nebius metadata reports the same prices and limits as its table row above; the NVIDIA endpoint lists `minimaxai/minimax-m3.1-flash`. Default tool calls execute without a model-specific reasoning override. Sources: [NVIDIA model card](https://build.nvidia.com/minimaxai/minimax-m3.1-flash/modelcard), authenticated metadata in `scratch/chat-speed/minimax-availability.json`.

Current registered MiniMax setup replays preserve people, the time window, activity duration, arrangements, separate-payment obligations, caps versus prices, and unchanged-review submission across the tested inputs. A four-turn postcard replay takes 5.308, 3.158, 2.317 and 2.401 seconds. Its five completed physical calls use 26,608 input and 2,468 output tokens; physical model durations are distinct from whole-turn latency. Source snapshot `684f1b684384` and raw readbacks live under `scratch/chat-speed/minimax-nebius-intake-1796022708/`. These exposed direct-component checks do not establish general reliability or end-to-end browser performance.

`scratch/chat-speed/intake-role-probe-summary.json` deduplicates 72 physical attempts across six controlled snapshots: 67 completed transports, two failed rate-limit calls and three unknown cancellations. Five attempts have unknown or partial usage. Known input/output totals are 347,205/26,589 tokens. Faster Lightning and reasoning-disabled Super outputs omit or change facts; NVIDIA MiniMax rate-limit failures remain inconclusive. These direct scratch ledgers are additional experiments outside the selected-project usage aggregate and are not free work or provider invoices.


Controlled setup replays on November 29, 2026 use the configured Super VL model with reasoning enabled and authoritative draft readbacks. NVIDIA-hosted dinner turns take 6.378, 9.722 and 13.373 seconds in one three-turn trajectory; a richer ideas turn takes 32.284 seconds and a supplied-price turn takes 40.946 seconds. These are narrow observed application turn durations, not a latency guarantee or a model ranking. Raw outputs and physical attempt journals live under scratch/chat-speed/nim-high-sparse-actions-*.

The corresponding Nebius sparse-update probes include transport timeouts and long output-limit retries. Native JSON Schema probes also exhibit whitespace generation to the output cap, with and without reasoning; that transport experiment does not establish useful completion. Low-effort and Lightning probes do not establish a consistently faster correct setup path. Failed outputs remain in scratch/chat-speed/. Changing the request mode or disabling reasoning alone does not establish a speed or quality improvement.

NVIDIA documents `reasoning_effort` low/medium as shorter reasoning modes and warns that `thinking_token_budget` can leave content empty at the output limit. A deployed endpoint must be probed separately from a container guide; accepting an option does not establish its effectiveness. Source: [NVIDIA Super VL reasoning controls](https://docs.nvidia.com/nim/large-language-models/2.0.13/get-started/advanced/get-started-nemotron-3.5-super-vl#control-reasoning).

## Links

- [NVIDIA developer forum: rate limit increase request (40 RPM)](https://forums.developer.nvidia.com/t/request-for-nvidia-build-api-rate-limit-increase-40-rpm-200-rpm/378450)
- [NVIDIA NIM free tier summary](https://mvalentsev.github.io/awesome-free-ai-coding/providers/nvidia-nim/)
- [NVIDIA NIM free tier: limits and changes](https://agentdeals.dev/vendor/nvidia-nim)
- [NVIDIA NIM free tier: credits and keys](https://klymentiev.com/blog/nvidia-nim-free-credits)

## Shared quota admission

Trusted bundled clients reserve limited-provider requests through one enrollment-authenticated coordinator authority. `coordinator/app/provider_quota.py` uses exact Firestore document commit timestamps and a provider/credential digest for a sliding request window. Historical rounded timestamps receive a one-time conservative millisecond upper bound; equality at expiry remains reserved. `shared/models/quota.py` supplies remote admission and physical SDK transport checks; aliased variables use the actual outgoing bearer credential. Model and endpoint metadata resolve provider identity; unknown or conflicting configuration prevents dispatch. ADK retries reserve distinct slots through its supplied OpenAI HTTP client. Isolated stacks retain `MODEL_QUOTA_COORDINATOR_URL`; standalone clients require that URL or `COORDINATOR_URL`. Quota requests contain no prompts, private records or raw provider credentials. Transport cooldowns remain client-local. Independent external agents and older unconfigured callers remain outside this allowance. Sources: implementation paths above and quota regression tests.
