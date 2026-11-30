# Google Agent Development Kit (ADK) as an A2A Agent

Scope: facts about ADK Python as an A2A server/client and with non-Gemini (LiteLLM / OpenAI-compatible) models, as of 2026-11-19, from official ADK docs, the `google/adk-python` repo (main branch source), PyPI, and LiteLLM docs; no recommendations.

## Version and install

- PyPI `google-adk` latest is 2.15.0 (uploaded 2026-11-20 UTC; GitHub release `v2.15.0` published 2026-11-19). Recent releases: 2.12.0 (2026-10-13), 2.13.0 (2026-10-23), 2.14.0 (2026-11-07), 2.14.1 (2026-11-12). A parallel 1.x line exists (1.39.1 uploaded 2026-08-27).
- Requires Python >=3.11 (classifiers 3.11-3.15); license Apache-2.0.
- A2A support is an optional extra: `pip install google-adk[a2a]` pulls `a2a-sdk[http-server]>=0.3.4,<2`.
- LiteLLM is not a standalone extra: `litellm>=1.84,<1.106.3` comes with the `extensions`, `all`, and `test` extras; the ADK LiteLLM page says to run `pip install "litellm>=1.84"`.
- `openai>=2,<3` is in the `openai`, `extensions`, and `all` extras.
- Core deps include `fastapi`, `starlette`, `uvicorn`, `httpx`, `pydantic>=2.12`, `google-genai>=2.34`.
- The docs site moved: `google.github.io/adk-docs` returns 301 to `adk.dev`.
- LiteLLM docs note (March 24, 2026) that LiteLLM 1.82.7 and 1.82.8 on PyPI contained unauthorized code; ADK's LiteLLM page advises rotating credentials if those were installed.
- ADK LiteLLM page: on Windows set `PYTHONUTF8=1` to avoid `UnicodeDecodeError`.

## Exposing an ADK agent as an A2A server

- Function: `from google.adk.a2a.utils.agent_to_a2a import to_a2a`; returns a Starlette app run with uvicorn.
- Signature (main): `to_a2a(agent, *, host="localhost", port=8000, protocol="http", rpc_path="", agent_card=None, push_config_store=None, task_store=None, runner=None, lifespan=None, agent_executor_factory=None, security_schemes=None, default_skill_security=None)`. `agent` is a `BaseAgent` or `Workflow`.
- Docs example:

```python
a2a_app = to_a2a(root_agent, port=8001)
# uvicorn module.path:a2a_app --host localhost --port 8001
```

- `port` only builds the URL placed in the card; it does not bind a port, so it must match the uvicorn port.
- Default runner uses in-memory artifact, session, memory, and credential services (`app_name=agent.name or "adk_agent"`); default task store is `InMemoryTaskStore`; default push config store is `InMemoryPushNotificationConfigStore`.
- Optional persistence: pass a `task_store` (docs example in source uses `DatabaseTaskStore`; caller disposes the engine).
- `agent_card` accepts an `AgentCard` object or a JSON file path string; a supplied card is used as-is and its URL is not rewritten when `rpc_path` is set (warning logged). Supplied card plus `security_schemes`/`default_skill_security` drops the latter two with a warning.
- Security schemes populate card metadata only; they are not enforced at runtime.
- Alternative server path: `adk api_server --a2a --port 8001 <agents_dir>` (flag help: "Whether to enable A2A endpoint"). Only agent folders containing an `agent.json` (the card) are exposed; each is mounted under `/a2a/<app_name>` (RPC route and `/a2a/<app_name>/.well-known/agent-card.json`). `--a2a` uses an in-memory task store unless `task_store_uri` is set.

## Agent Card produced (`AgentCardBuilder`)

- Served at `/.well-known/agent-card.json` (under the prefix with `api_server --a2a`).
- Fields built: `name` = agent name; `description` = agent description or "An ADK Agent"; `version` = "0.0.1" by default; RPC URL = `{protocol}://{host}:{port}{prefix}/`; `defaultInputModes` and `defaultOutputModes` = `["text/plain"]`; `supportsAuthenticatedExtendedCard` = false.
- `capabilities` default to `AgentCapabilities(streaming=True)`.
- Skills: one primary skill for the agent plus skills derived from its tools, sub-agents, and workflow child nodes. The docs sample card lists the agent plus `roll_die` and `check_prime` tool skills.
- Version-dependent shape (`a2a/_compat.py`, selected at import time by `IS_A2A_V1`): with `a2a-sdk` 0.3.x the card has top-level `url`, `preferredTransport` = JSONRPC, `protocolVersion` "0.3.0"; with 1.x it has `supported_interfaces[0]` with `protocol_binding` JSONRPC and `protocol_version` "1.0". The docs sample card (generated with an older release) shows `protocolVersion` 0.2.6.
- Transport advertised by the built card: JSONRPC only (a single interface). Other card fields (`provider`, `doc_url`, `capabilities`, `agent_version`) are constructor options on `AgentCardBuilder`; `to_a2a` exposes `agent_card` to override the whole card.
- With 1.x, JSON-RPC routes are created with `enable_v0_3_compat=True`, so the server accepts 0.3-style requests as well.

## Server-side message handling (`A2aAgentExecutor`)

- A2A parts convert to genai parts: text to text, file URI/bytes to `file_data`/`inline_data`, function-call/function-response data parts (identified by metadata type) to genai function calls/responses.
- A generic (non-function) A2A `DataPart` is embedded as an inline blob with mime `text/plain`, wrapped in start/end tags (`A2A_DATA_PART_START_TAG`/`END_TAG`), so the LLM sees it as tagged text rather than a structured object.
- `A2aAgentExecutor(force_new_version=True)` forces the newer executor implementation; otherwise the new path is used when the client sends the ADK A2A extension.
- Docs state ADK's A2A integration supports reasoning traces, long-running tools, and file artifacts.

## Consuming remote A2A agents (`RemoteA2aAgent`)

- Import: `from google.adk.agents.remote_a2a_agent import RemoteA2aAgent, AGENT_CARD_WELL_KNOWN_PATH` (re-exports from `google.adk.a2a.agent._remote_a2a_agent`).
- Required args: `name`, `agent_card`; `description` optional (default empty). `agent_card` may be an `AgentCard` object, a URL, or a local card file path.
- Used as a sub-agent: `sub_agents=[roll_agent, prime_agent]`.
- `use_legacy` defaults to `True`; `use_legacy=False` uses the newer integration that sends the ADK A2A extension to the remote. Custom converters and request interceptors go through `A2aRemoteAgentConfig` and apply only to responses from the new executor.
- Client defaults: transports `[JSONRPC, HTTP+JSON]`; `streaming=False`, `polling=False` on 0.3.x. Default timeout `DEFAULT_TIMEOUT = 600.0` seconds.
- Remote server for samples: `adk api_server --a2a --port 8001 <remote_dir>`; use a port different from the consumer's `adk web` (8000).

## Using non-Gemini models

- Wrapper: `from google.adk.models.lite_llm import LiteLlm`; pass `LiteLlm(model="<litellm model string>", **kwargs)` as `LlmAgent(model=...)`. `kwargs` are forwarded to LiteLLM `acompletion`/`completion` (`messages`, `tools`, `stream` are managed internally and stripped; `drop_params` is honored).
- Auth is via the provider's environment variable(s) or explicit kwargs.
- OpenAI-compatible endpoint (LiteLLM docs): prefix the model with `openai/` and pass `api_base` (base URL, no path suffix such as `/embedding`) and `api_key` (or `OPENAI_API_KEY`).
- ADK vLLM page example: `LiteLlm(model="hosted_vllm/<model>", api_base="https://host/v1", api_key="...", extra_body={...}, extra_headers={...})`.
- LiteLLM native provider prefixes: `nebius/<model>` with `NEBIUS_API_KEY` (LiteLLM page describes Nebius AI Studio; no base-URL variable listed); `nvidia_nim/<model>` with `NVIDIA_NIM_API_KEY` and optional `NVIDIA_NIM_API_BASE` (default `https://integrate.api.nvidia.com/v1/`). Unverified: that the `nebius/` prefix targets the Token Factory endpoint.
- Tool calling: ADK vLLM page states the serving stack must support OpenAI-compatible tool/function calling (vLLM may need `--enable-auto-tool-choice` and a model-specific `--tool-call-parser`). ADK translates function declarations to LiteLLM `tools`; per-model reliability is not documented by ADK (Unverified for Nebius/NIM models).
- `LiteLlm.capabilities` reports `output_schema_and_tools=True` only when LiteLLM's `supports_response_schema` is true for the model/provider (or the provider is a native OpenAI/Azure-type provider whose model is missing from LiteLLM's map); Claude routes and Gemini-via-LiteLLM (non-Vertex) report False.
- ADK model docs list model connectors: Apigee, LiteLLM, Ollama, vLLM, LiteRT-LM.

## Tools and structured output

- `after_model_callback(callback_context, llm_response)` runs before the response is processed into tool execution. It can inspect function calls and return a replacement `LlmResponse`. Sources: [callback types](https://adk.dev/callbacks/types-of-callbacks/), installed ADK 2.15.0 callback finalizer.

- Function tools: plain Python functions in `LlmAgent(tools=[...])` are wrapped as `FunctionTool`. Schema comes from name, docstring (whole docstring is the description), parameter names, type hints, defaults.
- A parameter with no default is required; `Optional[...]` alone does not make it optional. Supported: simple types, Pydantic `BaseModel` (and lists/optionals/unions of them); `*args`/`**kwargs` ignored.
- Return a dict (recommended with a `"status"` key); other return types are wrapped as `{"result": ...}`.
- `ToolContext` parameter (detected by type) gives session state, `transfer_to_agent`, artifacts. `LongRunningFunctionTool(func=...)` pauses the run until the client returns a result.
- `LlmAgent.output_schema` accepts a Pydantic model, list of primitives, `dict`, or `google.genai.types.Schema`; final response must be JSON matching it; Python validates via Pydantic. `output_key` stores the parsed result in session state. `input_schema` applies when the agent is called as a tool (`AgentTool`).
- Python allows `output_schema` and `tools` together. For models without native support, ADK adds a `set_model_response` tool for the final answer; docs warn this "may not work reliably" and suggest a separate formatting sub-agent.
- Setting `output_schema` makes ADK raise `ValueError` if `generate_content_config` sets `tools`, `system_instruction`, `response_schema`, or `http_options.base_url`.
- For OpenAI-compatible models ADK sends `response_format` `{"type": "json_schema", "json_schema": {"name", "strict": true, "schema"}}` with the schema normalized for strict mode.

## Verified locally (Python 3.12.10, Windows 11)

- `google-adk` 2.15.0, `a2a-sdk` 1.3.1, and `litellm` installed together in one venv without conflicts.
- `litellm` 1.106.2: every `acompletion` call with tools imports `litellm.proxy._experimental.mcp_server.catalog`, which imports `mcp.types`; without the `mcp` package, each call fails with `APIConnectionError: No module named 'mcp'`. `litellm` 1.105.7 does not do this.
- `LiteLlm(model="openai/nvidia/Nemotron-3_5-Lightning", api_base=<Nebius base URL>, api_key=..., extra_body={"chat_template_kwargs": {"enable_thinking": False}})` with four function tools completed tool-calling evaluations; a plain function with a `ToolContext` parameter set `tool_context.actions.skip_summarization = True` and the run ended after that tool's response, without another model call.
- The first call in a new process took about 23 s; later evaluations took about 2 s.

## Limitations and caveats

- `adk-python` defines an `a2a_experimental` decorator (env `ADK_SUPPRESS_A2A_EXPERIMENTAL_FEATURE_WARNINGS`) whose message says ADK's A2A implementation (A2aAgentExecutor, RemoteA2aAgent, supporting components) is experimental and subject to breaking changes, while A2A and its SDK are not. I did not find the decorator applied in `to_a2a`, `A2aAgentExecutor`, or `RemoteA2aAgent` on main; whether 2.15.0 emits the warning is Unverified.
- The A2A overview page says A2A support is experimental in ADK Go, Java, and Kotlin; it does not mark Python experimental.
- Docs: `a2a-sdk` 0.3.x works in compatibility mode; new integrations should target 1.x; code using `a2a-sdk` types directly may need migration. Latest `a2a-sdk` is 1.3.1 (spec 1.0, 0.3 compat); ADK allows `>=0.3.4,<2`, so the installed SDK version changes the card shape (see above).
- Card/security: security schemes are metadata only; the server enforces no auth on its own.
- `to_a2a` default runner uses in-memory session/memory/task stores; state is lost on restart unless stores are supplied.
- `to_a2a` default card version "0.0.1" and `text/plain` default modes; custom cards must be supplied to change them.
- Generic structured `DataPart` input reaches the model as tagged text, not as a typed object (see executor section).
- `adk api_server --a2a` requires a hand-written `agent.json` per agent; the card is not auto-generated on that path.
- `RemoteA2aAgent` default `use_legacy=True` does not send the ADK A2A extension.

## Sources

- [ADK A2A overview](https://adk.dev/a2a/)
- [ADK A2A intro](https://adk.dev/a2a/intro/)
- [ADK quickstart: exposing an agent (Python)](https://adk.dev/a2a/quickstart-exposing/)
- [ADK quickstart: consuming a remote agent (Python)](https://adk.dev/a2a/quickstart-consuming/)
- [ADK models overview](https://adk.dev/agents/models/)
- [ADK LiteLLM integration](https://adk.dev/agents/models/litellm/)
- [ADK vLLM integration](https://adk.dev/agents/models/vllm/)
- [ADK function tools](https://adk.dev/tools-custom/function-tools/)
- [ADK LLM agents (structured output)](https://adk.dev/agents/llm-agents/)
- [PyPI google-adk JSON metadata](https://pypi.org/pypi/google-adk/json)
- [GitHub google/adk-python releases](https://github.com/google/adk-python/releases)
- [adk-python `agent_to_a2a.py`](https://github.com/google/adk-python/blob/main/src/google/adk/a2a/utils/agent_to_a2a.py)
- [adk-python `agent_card_builder.py`](https://github.com/google/adk-python/blob/main/src/google/adk/a2a/utils/agent_card_builder.py)
- [adk-python `_compat.py`](https://github.com/google/adk-python/blob/main/src/google/adk/a2a/_compat.py)
- [adk-python `experimental.py`](https://github.com/google/adk-python/blob/main/src/google/adk/a2a/experimental.py)
- [adk-python `part_converter.py`](https://github.com/google/adk-python/blob/main/src/google/adk/a2a/converters/part_converter.py)
- [adk-python `lite_llm.py`](https://github.com/google/adk-python/blob/main/src/google/adk/models/lite_llm.py)
- [adk-python `fast_api.py`](https://github.com/google/adk-python/blob/main/src/google/adk/cli/fast_api.py)
- [PyPI a2a-sdk](https://pypi.org/project/a2a-sdk/)
- [LiteLLM OpenAI-compatible endpoints](https://docs.litellm.ai/docs/providers/openai_compatible)
- [LiteLLM Nebius](https://docs.litellm.ai/docs/providers/nebius)
- [LiteLLM NVIDIA NIM](https://docs.litellm.ai/docs/providers/nvidia_nim)
