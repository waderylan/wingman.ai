"""The one module that calls model providers (OpenAI-compatible chat completions).

Retries, fallback, pacing, finish-reason checks, and tool-call normalization live here,
so agent code sees a single call. Rules: docs/research/providers.md.
"""

import asyncio
import copy
import hashlib
import json
import logging
import os
import time
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from shared.models.catalog import MODELS, PROVIDERS
from shared.models.tool_calls import ToolCall, normalize_tool_calls

log = logging.getLogger(__name__)

MAX_RETRY_AFTER_SECONDS = 10.0
COOLDOWN_SECONDS = 60
_USAGE_SCOPE: ContextVar[dict] = ContextVar("model_usage_scope", default={})
_OWNER_TURN: ContextVar[dict | None] = ContextVar("owner_turn", default=None)


@contextmanager
def usage_scope(*, group_id: str | None = None, message_id: str | None = None,
                operation: str | None = None, purpose: str | None = None, run_id: str | None = None):
    """Attach metadata to physical model attempts without carrying owner records."""
    metadata = {k: v for k, v in locals().items() if v is not None}
    token = _USAGE_SCOPE.set({**_USAGE_SCOPE.get(), **metadata})
    try:
        yield
    finally:
        _USAGE_SCOPE.reset(token)


@contextmanager
def owner_turn(operation_id: str | None):
    """Marks calls made for one owner-initiated turn. A later turn under the same operation ID is the owner's
    retry, which may pass one cooling route once (ModelClient.complete)."""
    token = _OWNER_TURN.set({"operation": operation_id, "turn": uuid.uuid4().hex} if operation_id else None)
    try:
        yield
    finally:
        _OWNER_TURN.reset(token)


class ModelError(Exception):
    def __init__(self, cause: str, retryable: bool, retry_after: float = 0.0, usage: dict | None = None):
        super().__init__(cause)
        self.cause = cause
        self.retryable = retryable
        self.retry_after = retry_after
        self.usage = usage




@dataclass
class Completion:
    content: str
    tool_calls: list[ToolCall]
    finish_reason: str
    provider: str
    model: str
    usage: dict
    seconds: float
    causes: list[str] = field(default_factory=list)

    def history_message(self) -> dict:
        """Assistant message for the next request. Unparseable arguments are sent as {}."""
        message = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": json.dumps({} if c.parse_error else c.arguments)}}
                for c in self.tool_calls
            ]
        return message


class Pacer:
    """Sliding one-minute request window per provider."""

    def __init__(self):
        self._sent: dict[str, deque] = {}

    def allow(self, provider: str) -> bool:
        limit = PROVIDERS[provider]["requests_per_minute"]
        if limit is None:
            return True
        window = self._sent.setdefault(provider, deque())
        now = time.monotonic()
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            return False
        window.append(now)
        return True




class ModelClient:
    """Tries routes (model IDs) in order; each route gets one retry on a transient error, except a reply cut off
    at the output cap, which moves straight to the next route. A provider that timed out is skipped for
    COOLDOWN_SECONDS, except for one attempt by an owner's retry when every route is cooling."""

    def __init__(self, routes: list[str], ledger: Path | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, *, purpose: str = "owner",
                 timeout_seconds: float = 65.0):
        for model in routes:
            if model not in MODELS:
                raise ValueError(f"model {model!r} is not in shared/models/catalog.py")
        self.routes = routes
        self.purpose = purpose
        self.ledger = ledger
        self.owner_id: str | None = None
        self.pacer = Pacer()
        self._unavailable_until: dict[str, float] = {}
        self._failed_owner_turns: dict[str, str] = {}  # operation ID -> the owner turn whose call failed
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=min(10.0, timeout_seconds)),
                                      transport=transport)

    def for_owner(self, owner_id: str, ledger: Path) -> "ModelClient":
        """A view that shares this client's connections, pacing, and cooldowns, and records each call with the
        owner id in that owner's ledger."""
        view = copy.copy(self)
        view.owner_id = owner_id
        view.ledger = ledger
        return view

    async def close(self):
        await self._http.aclose()

    @property
    def cache_identity(self) -> str:
        settings = [{"model": model, "settings": MODELS[model], "provider": PROVIDERS[MODELS[model]["provider"]],
                     "base_url": os.environ.get(PROVIDERS[MODELS[model]["provider"]]["base_url_env"], "")}
                    for model in self.routes]
        return hashlib.sha256(json.dumps({"purpose": self.purpose, "routes": settings}, sort_keys=True).encode()).hexdigest()

    def _owner_retry(self) -> bool:
        """True once for a later owner turn under an operation ID whose earlier turn failed."""
        turn = _OWNER_TURN.get()
        if not turn or self._failed_owner_turns.get(turn["operation"]) in (None, turn["turn"]):
            return False
        del self._failed_owner_turns[turn["operation"]]
        return True

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        causes: list[str] = []
        recoverable: list[str] = []  # providers that could answer a later call
        def cooling(model):
            return time.monotonic() < self._unavailable_until.get(MODELS[model]["provider"], 0)

        passed = self.routes[0] if all(map(cooling, self.routes)) and self._owner_retry() else None
        for model in self.routes:
            provider = MODELS[model]["provider"]
            if model != passed and cooling(model):
                causes.append(f"{provider}:temporarily_unavailable")
                recoverable.append(provider)
                continue
            for attempt in range(1 if model == passed else 2):
                if not self.pacer.allow(provider):
                    causes.append(f"{provider}:paced")
                    recoverable.append(provider)
                    break
                started = time.monotonic()
                attempt_id = str(uuid.uuid4())
                self._record(model, None, 0, None, attempt_id=attempt_id, event="intent",
                             attempt=attempt + 1, route=self.routes.index(model))
                try:
                    completion = await self._call(model, messages, tools)
                except ModelError as exc:
                    causes.append(f"{provider}:{exc.cause}")
                    if exc.retryable:
                        recoverable.append(provider)
                    self._record(model, exc.usage, time.monotonic() - started, exc.cause,
                                 attempt_id=attempt_id, event="outcome", outcome="failed",
                                 dispatched=exc.cause != "not_configured")
                    if exc.cause in ("timeout", "transport"):
                        self._unavailable_until[provider] = time.monotonic() + COOLDOWN_SECONDS
                        break
                    if not exc.retryable or exc.cause == "finish_length":
                        break
                    if attempt == 0 and exc.retry_after:
                        await asyncio.sleep(exc.retry_after)
                    continue
                except BaseException as exc:
                    self._record(model, None, time.monotonic() - started,
                                 "cancelled" if isinstance(exc, asyncio.CancelledError) else "client_error",
                                 attempt_id=attempt_id, event="outcome", outcome="unknown", dispatched=None)
                    raise
                completion.causes = causes
                self._unavailable_until.pop(provider, None)
                self._record(model, completion.usage, completion.seconds, ";".join(causes) or None,
                             attempt_id=attempt_id, event="outcome", outcome="completed", dispatched=True)
                return completion
        free_at = min((self._unavailable_until.get(provider, 0) for provider in recoverable), default=0)
        turn = _OWNER_TURN.get()
        if turn:
            self._failed_owner_turns[turn["operation"]] = turn["turn"]
        raise ModelError("all_routes_failed:" + ",".join(causes), retryable=bool(recoverable),
                         retry_after=max(0.0, free_at - time.monotonic()))

    async def _call(self, model: str, messages: list[dict], tools: list[dict]) -> Completion:
        spec = MODELS[model]
        provider = PROVIDERS[spec["provider"]]
        base_url = os.environ.get(provider["base_url_env"], "").rstrip("/")
        key = os.environ.get(provider["key_env"], "")
        if not base_url or not key:
            raise ModelError("not_configured", retryable=False)
        body = {"model": model, "messages": messages, "max_tokens": spec["max_tokens"], "temperature": 0.2,
                **spec.get("extra_body", {})}
        if tools:
            body["tools"] = tools
            if len(tools) == 1:
                body["parallel_tool_calls"] = False
            body["tool_choice"] = ({"type": "function", "function": {"name": tools[0]["function"]["name"]}}
                                   if len(tools) == 1 and provider["force_single_tool"] else "auto")
        started = time.monotonic()
        try:
            response = await self._http.post(f"{base_url}/chat/completions", json=body,
                                              headers={"Authorization": f"Bearer {key}"})
        except httpx.TimeoutException:
            raise ModelError("timeout", retryable=True)
        except httpx.TransportError:
            raise ModelError("transport", retryable=True)
        seconds = time.monotonic() - started
        status = response.status_code
        try:
            data = response.json()
        except ValueError:
            data = None
        usage = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), dict) else None
        if status in (401, 403):
            raise ModelError(f"http_{status}", retryable=False, usage=usage)
        if status == 429 or status >= 500:
            retry_after = response.headers.get("retry-after", "")
            wait = min(float(retry_after), MAX_RETRY_AFTER_SECONDS) if retry_after.isdigit() else 1.0
            raise ModelError(f"http_{status}", retryable=True, retry_after=wait, usage=usage)
        if status != 200:
            raise ModelError(f"http_{status}", retryable=False, usage=usage)
        if not isinstance(data, dict):
            raise ModelError("bad_json", retryable=True)
        choice = (data.get("choices") or [None])[0] or {}
        message = choice.get("message") or {}
        finish = choice.get("finish_reason") or ""
        tool_calls = normalize_tool_calls(message.get("tool_calls"))
        content = message.get("content") or ""
        if finish not in ("stop", "tool_calls"):
            raise ModelError(f"finish_{finish or 'missing'}", retryable=True, usage=usage)
        if not content.strip() and not tool_calls:
            raise ModelError("empty_content", retryable=True, usage=usage)
        return Completion(content=content, tool_calls=tool_calls, finish_reason=finish, provider=spec["provider"],
                          model=model, usage=usage or {}, seconds=seconds)

    def _record(self, model: str, usage: dict | None, seconds: float, cause: str | None, **metadata):
        usage = usage if isinstance(usage, dict) else {}

        def count(name, details=None):
            values = usage.get(details) if details else usage
            value = values.get(name) if isinstance(values, dict) else None
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

        entry = {"at": time.time(), "provider": MODELS[model]["provider"], "model": model,
                 "seconds": round(seconds, 3), "prompt_tokens": count("prompt_tokens"),
                 "completion_tokens": count("completion_tokens"), "total_tokens": count("total_tokens"),
                 "cached_tokens": count("cached_tokens", "prompt_tokens_details"),
                 "reasoning_tokens": count("reasoning_tokens", "completion_tokens_details"),
                 "cause": cause, "purpose": self.purpose, **({"owner_id": self.owner_id} if self.owner_id else {}),
                 **_USAGE_SCOPE.get(), **metadata}
        log.info("model call %s", entry)
        if self.ledger:
            with self.ledger.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
