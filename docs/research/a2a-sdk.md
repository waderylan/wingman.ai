# A2A Python SDK and Protocol

Scope: facts about `a2a-sdk` (Python) and the A2A protocol as of 2026-11-19, from official sources only; no recommendations.

## Versions and install

- PyPI package `a2a-sdk`, latest 1.3.1 (released 2026-11-17); Apache-2.0, author Google LLC. Requires Python >=3.10 (classifiers 3.10-3.14).
- 1.x line: 1.0.0 (2026-04-20), 1.1.0 (2026-05-29), 1.2.0 (2026-09-29), 1.3.0 (2026-10-27). 0.3.x line ended at 0.3.26 (2026-04-09).
- README: SDK implements A2A Protocol Specification 1.0, with a compatibility mode for 0.3 (all three transports).
- Protocol releases (A2A repo): v1.0.0 (2026-03-12), v1.0.1 (2026-05-26; bug fixes only: prefer `application/a2a+json` in HTTP binding, transcoding-related error changes, TaskStatus values wording). Spec page lists latest as 1.0.0; versions are `Major.Minor`, patch does not affect compatibility.
- Core deps: httpx, pydantic, protobuf, google-api-core, json-rpc, googleapis-common-protos.
- Extras: `http-server` (starlette, sse-starlette), `fastapi` (adds fastapi>=0.115.2), `grpc`, `telemetry`, `encryption`, `signing` (PyJWT), `postgresql`, `mysql`, `sqlite`, `sql`, `db-cli` (alembic), `all`.
- Install: `pip install "a2a-sdk[fastapi]"` or `uv add "a2a-sdk[fastapi]"`.
- Module layout (`src/a2a/`): `client`, `server` (`agent_execution`, `request_handlers`, `routes`, `tasks`, `events`, `cluster`), `types`, `helpers`, `auth`, `compat`, `utils`, `plugins`.

## Agent Card (spec 1.0, section 4.4)

- Served at `https://{domain}/.well-known/agent-card.json` (spec 8.2); SDK constant `AGENT_CARD_WELL_KNOWN_PATH`.
- Required: `name`, `description`, `supportedInterfaces`, `version`, `capabilities`, `defaultInputModes`, `defaultOutputModes`, `skills`.
- Optional: `provider` (`url`, `organization`), `documentationUrl`, `securitySchemes`, `securityRequirements`, `signatures`, `iconUrl`.
- `AgentInterface`: required `url`, `protocolBinding` (`JSONRPC`, `HTTP+JSON`, `GRPC`), `protocolVersion`; optional `tenant`.
- `AgentCapabilities` (all optional): `streaming`, `pushNotifications`, `extensions[]` (`uri`, `description`, `required`, `params`), `extendedAgentCard`.
- `AgentSkill`: required `id`, `name`, `description`, `tags`; optional `examples`, `inputModes`, `outputModes`, `securityRequirements`.
- Signing: JWS (RFC 7515) over JCS-canonicalized card (RFC 8785) with `signatures` excluded; protected header needs `alg`, `typ`, `kid`. SDK extra `signing`; sample `samples/agent_card_signing.py`.
- 0.3 to 1.0 changes: top-level `url` replaced by `supported_interfaces`; `supportsAuthenticatedExtendedCard` became `capabilities.extendedAgentCard`; `AgentCapabilities.input_modes/output_modes` removed; `kind` discriminator removed.
- SDK 1.2.0 adds caching headers (weak ETag) on the card endpoint; 1.2.3 logs a warning when a served card misses required fields.
- Card route helper: `create_agent_card_routes(agent_card, card_modifier=None, card_url=..., cache_control=None)`.

## Server side (SDK 1.x)

- Implement `a2a.server.agent_execution.AgentExecutor` with `async execute(context: RequestContext, event_queue: EventQueue)` and `async cancel(context, event_queue)`.
- `RequestContext` carries `message`, `task_id`, `context_id`, `current_task`, `get_user_input()`.
- Helper `a2a.server.tasks.TaskUpdater(event_queue, task_id, context_id)`: `submit`, `start_work`, `update_status`, `add_artifact`, `complete`, `failed`, `reject`, `cancel`, `requires_input`, `requires_auth`, `new_agent_message`.
- `a2a.server.request_handlers.DefaultRequestHandler` (alias of `DefaultRequestHandlerV2`; `LegacyRequestHandler` also exported). Constructor: `agent_executor`, `task_store`, `agent_card` (required in 1.x), plus optional `push_config_store`, `push_sender`, `request_context_builder`, `extended_agent_card`, `extended_card_modifier`, `push_url_validator`, `validate_input_modes`, `interrupted_task_timeout`, `plugins`, `validate_required_extensions`, `event_stream`.
- Task stores: `InMemoryTaskStore`, `DatabaseTaskStore` (SQLAlchemy; extras `postgresql`/`mysql`/`sqlite`); push config stores: in-memory and database variants. Vertex AI task store removed in 1.0.0.
- Event stream rules (1.x, enforced; violations raise `InvalidAgentResponseError`): the executor emits either one `Message`, or a `Task` first followed by `TaskStatusUpdateEvent`/`TaskArtifactUpdateEvent`; no mixing; no update before the initial `Task`.
- `DefaultRequestHandlerV2` ignores `queue_manager` (emits a DeprecationWarning); its event streaming is in-memory per process via `ActiveTaskRegistry`. Its own warning text says multi-replica streaming needs `LegacyRequestHandler` or routing subscriptions to the replica holding the task.
- Multi-replica "cluster mode" (added 1.2.0): `a2a.server.cluster` with `VersionedDatabaseTaskStore` and `DatabaseTaskEventStream`; sample `samples/clustermode` (shared SQLite file or Postgres/MySQL via `A2A_CLUSTER_DSN`; no sticky routing).
- Transports: JSON-RPC, HTTP+JSON/REST, gRPC (`GrpcHandler`, needs `a2a-sdk[grpc]`); v0.3 variants via `enable_v0_3_compat=True` and `CompatGrpcHandler`.
- Starlette/FastAPI wiring (1.x): route factories in `a2a.server.routes`: `create_agent_card_routes`, `create_jsonrpc_routes(request_handler, rpc_url, context_builder=None, enable_v0_3_compat=False, shutdown_grace_period=0)`, `create_rest_routes(request_handler, path_prefix, ...)`, `add_a2a_routes_to_fastapi(app, agent_card_routes=..., jsonrpc_routes=..., rest_routes=...)`.
- Removed in 1.0: `A2AStarletteApplication`, `A2AFastApiApplication`, `A2ARESTFastApiApplication`, `server.build()`.
- SDK 1.1.0 restores FastAPI `/docs` visibility for A2A routes. 1.2.0 serves REST responses as `application/a2a+json`.
- Reference server: `samples/hello_world_agent.py` in a2a-python (FastAPI + uvicorn, JSON-RPC at `/a2a/jsonrpc`, REST at `/a2a/rest`, gRPC 50051).
- Mounting under a path prefix: an app built with the route factories and mounted with Starlette `mount("/a2a/<owner>")` serves its card at `<prefix>/.well-known/agent-card.json` and JSON-RPC at `<prefix>/a2a/jsonrpc`. The card's interface `url` must include the prefix. Middleware in the mounted app sees the full path and the prefix in `scope["root_path"]`; an unmounted prefix returns 404. Verified with `A2ACardResolver` and `create_client` over `httpx.ASGITransport` in `representative/tests/test_accounts.py`.
- Executor docstring in the SDK says unhandled exceptions move the task to `TASK_STATE_ERROR`; the proto `TaskState` enum has no ERROR value (see states below). Unverified which state is actually recorded; changelog 1.3.1 mentions "record executor failures through the event consumer" (1.3.0) and "record FAILED when a task's terminal save fails".

## Client side (SDK 1.x)

- Factory: `from a2a.client import create_client, ClientConfig, A2ACardResolver, ClientFactory`; `client = await create_client(agent_url_or_card, client_config=..., interceptors=[...], signature_verifier=...)`.
- `ClientConfig` fields: `streaming=True`, `polling=False`, `httpx_client`, `grpc_channel_factory`, `supported_protocol_bindings`, `use_client_preference`, `accepted_output_modes`, `push_notification_config` (single value).
- `Client` methods: `send_message`, `get_task`, `list_tasks`, `cancel_task`, `create_task_push_notification_config`, `get_task_push_notification_config`, `list_task_push_notification_configs`, `delete_task_push_notification_config`, `subscribe`, `get_extended_agent_card`, `add_interceptor`, `close`. Supports `async with`.
- `send_message(SendMessageRequest)` is an async generator yielding `StreamResponse`; check `HasField('task' | 'message' | 'status_update' | 'artifact_update')`.
- Sample snippet (from `samples/cli.py`):
```python
request = SendMessageRequest(message=Message(role=Role.ROLE_USER, message_id=str(uuid.uuid4()),
    parts=[Part(text=text)], task_id=current_task_id, context_id=current_context_id))
async for event in client.send_message(request): ...
```
- Types are protobuf (`a2a.types`); enums `TaskState.TASK_STATE_*`, `Role.ROLE_USER`/`ROLE_AGENT`; `Part(text=...)`, `Part(raw=...)`, `Part(url=...)`, `Part(data=...)`.
- Helpers in `a2a.helpers`: `new_text_message`, `new_task_from_user_message`, `new_text_artifact`, `new_text_status_update_event`, `get_message_text`, `get_artifact_text`, etc.
- `SendMessageConfiguration` (proto): `accepted_output_modes`, `task_push_notification_config`, `history_length`, `return_immediately` (default false = block until terminal or interrupted state; true = return once task created).
- Spec operations: SendMessage, SendStreamingMessage, GetTask (`historyLength`), ListTasks (cursor pagination, newest first; SDK page size default 50, max 100), CancelTask, SubscribeToTask (SSE, starts with current Task, rejected for terminal tasks), push config Create/Get/List/Delete, GetExtendedAgentCard.
- Push notifications: webhook receives HTTP POST, `Content-Type: application/a2a+json`, `Authorization: {scheme} {credentials}` from `AuthenticationInfo`, body is a `StreamResponse`; receiver returns 2xx, handles idempotently; server delivers at least once, may retry with backoff, 10-30 s timeout; SSRF validation of URLs recommended (spec 13.2). SDK 1.2.0 sends `authentication` as `Authorization` header; 1.2.3 rejects push URLs in shared address space; 1.2.3 isolates push failures from the task lifecycle. Config persists until task completion or explicit delete.
- Capability gate: push config calls on a server without `pushNotifications` raise `PushNotificationNotSupportedError`.

## Task states, task and context IDs

- States (proto/spec): `TASK_STATE_SUBMITTED`, `WORKING`, `COMPLETED`, `FAILED`, `CANCELED`, `INPUT_REQUIRED`, `REJECTED`, `AUTH_REQUIRED` (plus `UNSPECIFIED`).
- Terminal: COMPLETED, FAILED, CANCELED, REJECTED. Interrupted: INPUT_REQUIRED, AUTH_REQUIRED. SDK constants `TERMINAL_TASK_STATES`, `INTERRUPTED_TASK_STATES`.
- Terminal tasks reject new messages with `UnsupportedOperationError` (SDK 1.2.0 enforces).
- `Task`: `id`, `contextId`, `status` (`state`, `message`, `timestamp`), `artifacts`, `history`, `metadata`. `Message`: `messageId`, `role`, `parts` required; `contextId`, `taskId`, `referenceTaskIds`, `metadata`, `extensions` optional. `Artifact`: `artifactId`, `parts` required.
- `taskId` is server-generated for new tasks; a client-supplied `taskId` must reference an existing task, else `TaskNotFoundError`.
- `contextId` groups related tasks and messages; may be server-generated or client-provided; if an agent generates one it returns it. Both given must match (mismatch rejected); only `taskId` given: server infers `contextId` (SDK 1.3.1 fix). `cli.py` sample sets a client-generated `context_id` per session and a `task_id` per task.
- INPUT_REQUIRED flow: client replies with the same `taskId` and `contextId`. Follow-up work on a finished task is a new task in the same context, optionally with `referenceTaskIds`.
- SDK ID generation: `UUIDGenerator` (`uuid4`) behind `IDGenerator`.
- `interrupted_task_timeout` (1.3.0) releases in-memory state of tasks idle in input/auth-required; a follow-up recreates it from the store.
- Streams close at terminal or interrupted states.

## Security

- Spec security scheme types (exactly one per scheme): `apiKeySecurityScheme` (`location` query/header/cookie, `name`), `httpAuthSecurityScheme` (`scheme`, `bearerFormat`), `oauth2SecurityScheme` (`flows`: authorizationCode with optional `pkceRequired`, clientCredentials, deviceCode; implicit and password deprecated; `oauth2MetadataUrl`), `openIdConnectSecurityScheme` (`openIdConnectUrl`), `mtlsSecurityScheme`.
- Declared in the card as `securitySchemes` (map name to scheme) plus `securityRequirements` (list of scheme-name sets); skills may carry their own `securityRequirements`.
- Spec section 7: production must use HTTPS/TLS (1.3+ recommended); credentials are obtained out-of-band and sent on every request; servers MUST authenticate every request; authorization is implementation-specific; extended card operation must require authentication.
- In-task authorization: agent sets `TASK_STATE_AUTH_REQUIRED` with explanatory status message; entering that state is not itself authorization (7.6).
- SDK server side: no built-in authenticator found; `DefaultServerCallContextBuilder` builds `ServerCallContext` with `user` (wrapping Starlette `request.user` via `StarletteUser`, else `UnauthenticatedUser`), `state['auth']`, `state['headers']`. Authentication is expected from Starlette/FastAPI middleware or a custom `ServerCallContextBuilder`.
- SDK client side: `AuthInterceptor(CredentialService)` reads the card's `security_requirements`/`security_schemes` and sets `Authorization: Bearer ...` for HTTP bearer, OAuth2, OIDC, and header-located API keys. `InMemoryContextCredentialStore` provided. Handling of cookie/query API keys and mTLS in the interceptor: Unverified (source read was truncated).
- gRPC channel credentials are supplied via `ClientConfig.grpc_channel_factory`; sample uses `grpc.aio.insecure_channel`.

## Official samples

- a2a-python `samples/`: `hello_world_agent.py` (server, all transports), `cli.py` (client), `agent_card_signing.py`, `clustermode/` (multi-replica).
- a2a-samples (`samples/python/agents/`): helloworld, langgraph, airbnb_planner_multiagent, a2a_mcp, adk_cloud_run, headless_agent_auth, multitenancy, dice_agent_rest/grpc, sign_and_verify_agent_card, number_guessing_game, crewai, others; `samples/python/hosts/` has multiagent hosts, CLI, GUI.
- LangGraph sample (`agents/langgraph`, currency agent; ReAct agent; multi-turn via input-required; streaming; push notifications): the code imports `a2a.server.apps.A2AStarletteApplication`, `TextPart`, `new_agent_text_message` (0.3-era API); its `uv.lock` pins `a2a-sdk` 0.3.0 although `pyproject.toml` says `>=0.3.0`. Last commit 2026-11-13 ("restore currency agent sample").
- `agents/helloworld` in a2a-samples imports `a2a.server.routes` (1.x API).
- `airbnb_planner_multiagent`: host agent (Google ADK) delegates to remote Airbnb and Weather agents (LangGraph + MCP) over A2A; README states Python 3.13 and demo-only; pyproject `a2a-sdk>=0.3.0`.
- `headless_agent_auth`: pyproject pins `a2a-sdk[http-server]>=0.3.0,<1.0.0`; shows OAuth2 client-credentials plus Auth0 CIBA.
- Whether the multi-agent samples run unchanged on SDK 1.x: Unverified.

## Breaking changes and limitations

- 0.3 to 1.0 (guide: `docs/migrations/v1_0/README.md`): Pydantic types to protobuf; enum names `SCREAMING_SNAKE_CASE`; Part wrappers removed; `ClientFactory().create_client` to `await create_client(...)`; `send_message` yields `StreamResponse`; `ClientConfig.push_notification_configs` list to `push_notification_config`; `DefaultRequestHandler(agent_card=...)` required; Application wrappers removed in favor of route factories; helpers consolidated under `a2a.helpers`; whole numbers in data Parts return as floats.
- DB migration needed for stores (adds `protocol_version`, `owner`, `last_updated` columns; Protobuf JSON serialization); separate simple and zero-downtime guides.
- Spec 0.3 to 1.0: `kind` discriminator removed; renames such as `MessageSendParams` to `SendMessageRequest`; spec gives `A2A-Version` header (empty treated as 0.3) and `A2A-Extensions` header.
- v0.3 compat: opt-in (`enable_v0_3_compat=True`); migration page notes known limitations in SDK issue #742 (content not read: Unverified). Many 1.x changelog entries are v0.3-compat bug fixes (e.g. `ListTasks` removed from v0.3 REST adapter in 1.1.0).
- JSON-RPC error codes: -32001 TaskNotFound, -32002 TaskNotCancelable, -32003 PushNotificationNotSupported, -32004 UnsupportedOperation, -32005 ContentTypeNotSupported, -32006 InvalidAgentResponse, -32007 ExtendedAgentCardNotConfigured, -32008 ExtensionSupportRequired, -32009 VersionNotSupported; `error.data` entries carry `@type`.
- 1.0.3 caps protobuf below 7; 1.1.5 supports protobuf 7.
- Cloud Run specifics (scale-to-zero, multi-instance, request timeouts with SSE): not covered by SDK docs read; Unverified.

## Sources

- [a2a-sdk on PyPI](https://pypi.org/project/a2a-sdk/)
- [a2a-python repository](https://github.com/a2aproject/a2a-python)
- [a2a-python README](https://github.com/a2aproject/a2a-python/blob/main/README.md)
- [a2a-python CHANGELOG](https://github.com/a2aproject/a2a-python/blob/main/CHANGELOG.md)
- [a2a-python pyproject.toml](https://github.com/a2aproject/a2a-python/blob/main/pyproject.toml)
- [v0.3 to v1.0 migration guide](https://github.com/a2aproject/a2a-python/blob/main/docs/migrations/v1_0/README.md)
- [Database migration guide](https://github.com/a2aproject/a2a-python/blob/main/docs/migrations/v1_0/database/README.md)
- [a2a-python samples](https://github.com/a2aproject/a2a-python/tree/main/samples)
- [AgentExecutor source](https://github.com/a2aproject/a2a-python/blob/main/src/a2a/server/agent_execution/agent_executor.py)
- [DefaultRequestHandlerV2 source](https://github.com/a2aproject/a2a-python/blob/main/src/a2a/server/request_handlers/default_request_handler_v2.py)
- [Client source](https://github.com/a2aproject/a2a-python/tree/main/src/a2a/client)
- [A2A specification](https://a2a-protocol.org/latest/specification/)
- [a2a.proto](https://github.com/a2aproject/A2A/blob/main/specification/a2a.proto)
- [A2A protocol releases](https://github.com/a2aproject/A2A/releases)
- [a2a-samples](https://github.com/a2aproject/a2a-samples)
- [a2a-samples LangGraph agent](https://github.com/a2aproject/a2a-samples/tree/main/samples/python/agents/langgraph)
