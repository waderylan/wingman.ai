# LangGraph Human-in-the-Loop with Durable Persistence

Scope: LangGraph (Python) interrupt/resume API, durable checkpointers, tool-calling loops, OpenAI-compatible model wiring, and documented pitfalls, as of 2026-11-19.

## Versions and packages

| Package | Version (PyPI) | Python | Notes |
|---|---|---|---|
| `langgraph` | 1.2.24 | >=3.10 | Requires `langgraph-checkpoint>=4.3.0`, `langgraph-prebuilt>=1.1.3`, `langchain-core>=1.4.7` |
| `langgraph-checkpoint-sqlite` | 3.1.3 (2026-10-30) | >=3.10 | `SqliteSaver`, `AsyncSqliteSaver`; depends on `aiosqlite`, `sqlite-vec` |
| `langgraph-checkpoint-postgres` | 3.2.1 (2026-11-14) | >=3.10 | `PostgresSaver`, `AsyncPostgresSaver`; depends on `psycopg`, `psycopg-pool`, `orjson` |
| `langchain` | 1.5.2 | >=3.11 | Provides `create_agent`, `init_chat_model`, middleware |
| `langchain-openai` | 1.8.5 | >=3.11 | Provides `ChatOpenAI` |

- `langgraph-checkpoint` (installed with `langgraph`) provides `BaseCheckpointSaver`, the serializer protocol, and `InMemorySaver`.
- Other documented checkpointer packages: `langgraph-checkpoint-mongodb`, `langgraph-checkpoint-aws`, `langgraph-checkpoint-redis` (third-party), `langchain-azure-cosmosdb`, `langchain-cockroachdb`.
- Verified locally (Python 3.12, uv venv): `langgraph 1.2.24` + `langgraph-checkpoint-sqlite 3.1.3` install and run.

## interrupt() and Command(resume=...)

- Import: `from langgraph.types import interrupt, Command`.
- Signature: `interrupt(value, *, response_schema=None)`; `value` must be JSON-serializable.
- Requirements: a checkpointer compiled into the graph, a `thread_id` in config, and a call to `interrupt()` inside a node.
- Pause: first `interrupt()` call raises `GraphInterrupt`; state is saved; the payload is returned to the caller.
- Payload location: `result["__interrupt__"]` with `invoke()`; `stream.interrupts` / `stream.interrupted` with `graph.stream_events(..., version="v3")` (docs call this the recommended driver).
- Each `Interrupt` has `value`, `id` (derived from checkpoint namespace and interrupt index), and `response_schema`.
- Resume: invoke again with `Command(resume=<value>)` and the same `thread_id`; the value becomes the return of `interrupt()`.
- `Command(resume=...)` is the only `Command` form intended as graph input; do not pass `Command(update=...)` to continue a conversation.
- Pause on a thread waits indefinitely; no timeout is documented.

```python
config = {"configurable": {"thread_id": "thread-1"}}
result = graph.invoke({"input": "data"}, config)      # result["__interrupt__"] holds Interrupt(value=..., id=...)
result = graph.invoke(Command(resume={"approved": True}), config)
```

### Identifying a paused graph

- Identity is `thread_id` (persistent cursor) plus the latest checkpoint; `checkpoint_id` optionally selects a specific checkpoint.
- `graph.get_state(config)` returns a `StateSnapshot`: `values`, `next` (non-empty when paused), `tasks` (each with `id`, `name`, `error`, `interrupts`), `config`, `metadata`, `created_at`.
- `graph.get_state_history(config)` lists all checkpoints for a thread.
- `checkpointer.list(None)` lists checkpoints across all threads (pass `None`, not `{}`; `SqliteSaver` treats a non-`None` config as a thread filter and raises without `thread_id`).
- A new `thread_id` starts an empty thread; reusing one resumes the stored state.
- Postgres: keep `thread_id` under 255 characters.

### Multiple interrupts

- Several `interrupt()` calls in one node: resume values are matched strictly by index in call order; resume once per interrupt.
- Parallel branches interrupting at once: resume all in one call with a dict keyed by interrupt id, e.g. `Command(resume={i.id: value for i in stream.interrupts})`.
- Resuming with different values (docs-supported): approve/reject booleans routed with `Command(goto=...)`, edited content replacing a state field, and dict resume values such as `{"action": "approve", ...}` consumed by a tool.
- `response_schema` (>=1.2.12): Pydantic model, `TypedDict`, or dataclass validates the resume value; invalid input raises `pydantic.ValidationError` and nothing is saved, so the same thread can be resumed again. A JSON Schema `dict` is surfaced but not validated.

### Re-execution on resume

- The node restarts from its first line on resume; code before `interrupt()` runs again.
- Subgraph called as a function: both the parent node and the subgraph node restart from their beginnings.
- Side effects before `interrupt()` must be idempotent (upserts), or be placed after the interrupt or in a separate node.
- Docs also warn that a node failing after committing a side effect can repeat it on retry; use idempotency or deduplication in the external system.

## Durable checkpointers

- Setup:

```python
# sync SQLite (local/dev per docs); conn string is a file path
from langgraph.checkpoint.sqlite import SqliteSaver
with SqliteSaver.from_conn_string("checkpoint.db") as checkpointer:
    graph = builder.compile(checkpointer=checkpointer)

# Postgres: setup() MUST be called by the user the first time
from langgraph.checkpoint.postgres import PostgresSaver
with PostgresSaver.from_conn_string("postgresql://...") as checkpointer:
    checkpointer.setup()
```

- `SqliteSaver.setup()` is called automatically (source docstring); `from_conn_string` opens with `check_same_thread=False` and the saver uses a lock; the schema enables `PRAGMA journal_mode=WAL`.
- `SqliteSaver` docstring: for lightweight synchronous use (demos, small projects); does not scale to multiple threads.
- `AsyncSqliteSaver` docstring: requires `aiosqlite`; "not recommended for production workloads" because of SQLite write performance; close the connection after use.
- `PostgresSaver.from_conn_string` opens with `autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`; optional `pipeline=True`.
- `AsyncPostgresSaver` is the documented production example in the HITL guide; the docs page shows no async usage code.
- Docs: `InMemorySaver`/`MemorySaver` store checkpoints in RAM and all are lost on process restart; `PostgresSaver` recommended for production, `SqliteSaver` for local development.
- Default serializer `JsonPlusSerializer`; optional `pickle_fallback=True`; `EncryptedSerializer.from_pycryptodome_aes()` reads `LANGGRAPH_AES_KEY`.
- Checkpoints are written per super-step; per-task writes are stored separately so completed nodes in a failed super-step are not re-run on resume (pending writes).

### Interrupt survival across a process restart

- Docs state a durable (database-backed) checkpointer is required in production and the pause "waits indefinitely"; the pages reviewed do not include an explicit restart walkthrough for `SqliteSaver`.
- Local test, verified: process 1 ran `invoke()` on a graph with `SqliteSaver("ck.db")` and stopped at `interrupt()`; a separate new Python process opened the same file, `get_state` returned `next=('n',)` and the same `Interrupt` id, then `invoke(Command(resume="yes"), cfg)` completed the run. The node's pre-interrupt print ran again on resume.
- The graph must be rebuilt (same node names and structure) in the new process and given the same `thread_id`.

### Durability modes

- Passed per call: `graph.stream({...}, durability="sync")`; accepted on any execution method.
- Default is `"async"` (source: `Pregel` docstring, "defaults to `"async"`").
- `"exit"`: persists only when execution exits (success, error, or HITL interrupt); a mid-run crash loses intermediate state.
- `"async"`: persists in the background while the next step runs; small risk of losing the latest checkpoint on a crash.
- `"sync"`: persists before the next step starts; highest durability, some overhead.
- New thread: in every mode, a crash before the first checkpoint is durable makes the thread look never-invoked (`get_tuple()` returns `None`; `invoke(None, config)` raises `EmptyInputError`). Docs suggest recording admission in your own store (outbox row) before calling `invoke`.
- `durability` has no effect without a checkpointer (source emits a warning).

## Tool-calling agent loops

- `langgraph.prebuilt.create_react_agent` is deprecated; its source message says it moved to `from langchain.agents import create_agent`.
- `create_agent(model=..., tools=[...], system_prompt=..., checkpointer=..., middleware=[...])` runs on LangGraph; `model` accepts a provider-prefixed string or a model instance.
- `ToolNode` (in `langgraph.prebuilt`) runs tool calls from the last `AIMessage`; it accepts `handle_tool_errors`.
- Manual loop (LangGraph workflows page): `llm.bind_tools(tools)`, a tool node, a `should_continue` conditional edge returning the tool node or `END`, and an edge from the tool node back to the model node.
- Restricting tools per execution path:
  - Build a separate `ToolNode`/`create_agent` per path with its own tool list.
  - Or in `create_agent`, register all tools and filter per model call with middleware: `@wrap_model_call` and `handler(request.override(tools=relevant_tools))`; docs list "permission control" as a use.
- Built-in approval middleware: `HumanInTheLoopMiddleware(interrupt_on={"tool": True | {"allowed_decisions": [...]} })`; decisions are `approve`, `edit`, `reject`, `respond`; default `"batched"` mode raises one interrupt per model turn, per-call mode raises one per tool call; requires a checkpointer. An optional `when` predicate gates by call and must return the same result on resume.
- Interrupt inside a tool: place `interrupt()` in a `@tool` function and resume with a dict.

## OpenAI-compatible providers and model selection

- `ChatOpenAI(model=..., base_url=..., api_key=...)` accepts `base_url`; resolution order: explicit `base_url`/`openai_api_base`, then `OPENAI_API_BASE`, then `OPENAI_BASE_URL`.
- When `OPENAI_BASE_URL` is set, `stream_usage` default is left off because many non-OpenAI endpoints lack streaming token usage.
- `ChatOpenAI` "targets official OpenAI API specifications only"; non-standard fields from third-party providers (`reasoning_content`, `reasoning`, `reasoning_details`) are not extracted or preserved.
- `use_responses_api=True` selects the Responses API; otherwise Chat Completions is used (Responses is auto-selected when a Responses-only feature is used).
- `init_chat_model("provider:model", **kwargs)` forwards kwargs (`temperature`, `timeout`, `max_tokens`, `max_retries`) to the integration; `ChatOpenAI` default `max_retries` is 2.
- Docs do not show `init_chat_model` with `base_url` for OpenAI-compatible endpoints. Unverified: kwarg forwarding of `base_url` via `init_chat_model(..., model_provider="openai")`.
- Per-call model selection:
  - Runtime-configurable model: `init_chat_model(temperature=0)` then `invoke(..., config={"configurable": {"model": "..."}})`; `configurable_fields` and `config_prefix` restrict and namespace fields.
  - In `create_agent`: `@wrap_model_call` with `handler(request.override(model=model))`.

## Documented pitfalls

- Do not wrap `interrupt()` in a bare `try/except`; it works by raising an exception.
- Do not reorder, conditionally skip, or loop `interrupt()` calls whose count can change between runs; matching is index-based. Use a conditional edge for re-prompt loops instead of `while True` in a node.
- Do not pass functions or class instances as the interrupt value.
- Replay from a prior `checkpoint_id` re-triggers interrupts and re-runs LLM/API calls after that checkpoint.
- `MemorySaver`/`InMemorySaver` lose all state on restart.
- `get_tuple()` ambiguity for lost-first-checkpoint threads (see durability modes).
- Static `interrupt_before`/`interrupt_after` are documented as for debugging, not HITL; resume with `invoke(None, config)`.
- Do not use `Command(update=...)` as graph input.
- Time-travel/pruning: with `DeltaChannel`, custom `prune`/`delete_for_runs` implementations must not delete ancestor writes (custom-checkpointer section).

## Sources

- [LangGraph interrupts (docs)](https://docs.langchain.com/oss/python/langgraph/interrupts.md)
- [LangGraph checkpointers (docs)](https://docs.langchain.com/oss/python/langgraph/checkpointers.md)
- [LangGraph persistence (docs)](https://docs.langchain.com/oss/python/langgraph/persistence.md)
- [LangGraph v1 release notes](https://docs.langchain.com/oss/python/releases/langgraph-v1)
- [LangGraph workflows and agents](https://docs.langchain.com/oss/python/langgraph/workflows-agents)
- [Checkpointer integrations](https://docs.langchain.com/oss/python/integrations/checkpointers/index.md)
- [LangChain human-in-the-loop middleware](https://docs.langchain.com/oss/python/langchain/human-in-the-loop.md)
- [LangChain agents](https://docs.langchain.com/oss/python/langchain/agents.md)
- [Custom middleware (dynamic model/tools)](https://docs.langchain.com/oss/python/langchain/middleware/custom.md)
- [LangChain models (init_chat_model)](https://docs.langchain.com/oss/python/langchain/models.md)
- [ChatOpenAI integration](https://docs.langchain.com/oss/python/integrations/chat/openai.md)
- [langgraph on PyPI](https://pypi.org/project/langgraph/)
- [langgraph-checkpoint-sqlite on PyPI](https://pypi.org/project/langgraph-checkpoint-sqlite/)
- [langgraph-checkpoint-postgres on PyPI](https://pypi.org/project/langgraph-checkpoint-postgres/)
- [langchain on PyPI](https://pypi.org/project/langchain/)
- [langchain-openai on PyPI](https://pypi.org/project/langchain-openai/)
- [langchain-ai/langgraph source: types.py (interrupt, Interrupt, Command)](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/types.py)
- [langchain-ai/langgraph source: pregel/main.py (durability default)](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/pregel/main.py)
- [langchain-ai/langgraph source: SqliteSaver](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/__init__.py)
- [langchain-ai/langgraph source: AsyncSqliteSaver](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/aio.py)
- [langchain-ai/langgraph source: PostgresSaver](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/__init__.py)
- [langchain-ai/langgraph source: create_react_agent deprecation](https://github.com/langchain-ai/langgraph/blob/main/libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py)
