"""The one module that calls model providers (OpenAI-compatible chat completions).

Retries, fallback, pacing, finish-reason checks, and tool-call normalization live here,
so agent code sees a single call. Rules: docs/research/providers.md.
"""

import asyncio
import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from representative.models.catalog import MODELS, PROVIDERS

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(65.0, connect=10.0)
MAX_RETRY_AFTER_SECONDS = 10.0


class ModelError(Exception):
    def __init__(self, cause: str, retryable: bool, retry_after: float = 0.0):
        super().__init__(cause)
        self.cause = cause
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    parse_error: str | None = None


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


def normalize_tool_calls(raw_calls: list | None) -> list[ToolCall]:
    calls = []
    for i, raw in enumerate(raw_calls or []):
        raw = raw or {}
        function = raw.get("function") or {}
        name = function.get("name") or ""
        text = function.get("arguments")
        call = ToolCall(id=raw.get("id") or f"call_{i}", name=name, arguments={})
        if not name:
            call.parse_error = "tool call has no function name"
        elif isinstance(text, dict):
            call.arguments = text
        elif text in (None, "", "null"):
            call.arguments = {}
        else:
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError) as exc:
                call.parse_error = f"arguments are not valid JSON: {exc}"
            else:
                if isinstance(parsed, dict):
                    call.arguments = parsed
                else:
                    call.parse_error = "arguments must be a JSON object"
        calls.append(call)
    return calls


class ModelClient:
    """Tries routes (model IDs) in order; each route gets one retry on a transient error."""

    def __init__(self, routes: list[str], ledger: Path | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        for model in routes:
            if model not in MODELS:
                raise ValueError(f"model {model!r} is not in representative/models/catalog.py")
        self.routes = routes
        self.ledger = ledger
        self.pacer = Pacer()
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    async def close(self):
        await self._http.aclose()

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        causes: list[str] = []
        for model in self.routes:
            provider = MODELS[model]["provider"]
            for attempt in range(2):
                if not self.pacer.allow(provider):
                    causes.append(f"{provider}:paced")
                    break
                started = time.monotonic()
                try:
                    completion = await self._call(model, messages, tools)
                except ModelError as exc:
                    causes.append(f"{provider}:{exc.cause}")
                    self._record(model, None, time.monotonic() - started, exc.cause)
                    if not exc.retryable:
                        break
                    if attempt == 0 and exc.retry_after:
                        await asyncio.sleep(exc.retry_after)
                    continue
                completion.causes = causes
                self._record(model, completion.usage, completion.seconds, ";".join(causes) or None)
                return completion
        raise ModelError("all_routes_failed:" + ",".join(causes), retryable=True)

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
            body["tool_choice"] = "auto"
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
        if status in (401, 403):
            raise ModelError(f"http_{status}", retryable=False)
        if status == 429 or status >= 500:
            retry_after = response.headers.get("retry-after", "")
            wait = min(float(retry_after), MAX_RETRY_AFTER_SECONDS) if retry_after.isdigit() else 1.0
            raise ModelError(f"http_{status}", retryable=True, retry_after=wait)
        if status != 200:
            raise ModelError(f"http_{status}", retryable=False)
        try:
            data = response.json()
        except ValueError:
            raise ModelError("bad_json", retryable=True)
        choice = (data.get("choices") or [None])[0] or {}
        message = choice.get("message") or {}
        finish = choice.get("finish_reason") or ""
        tool_calls = normalize_tool_calls(message.get("tool_calls"))
        content = message.get("content") or ""
        if finish not in ("stop", "tool_calls"):
            raise ModelError(f"finish_{finish or 'missing'}", retryable=True)
        if not content.strip() and not tool_calls:
            raise ModelError("empty_content", retryable=True)
        return Completion(content=content, tool_calls=tool_calls, finish_reason=finish, provider=spec["provider"],
                          model=model, usage=data.get("usage") or {}, seconds=seconds)

    def _record(self, model: str, usage: dict | None, seconds: float, cause: str | None):
        entry = {"at": time.time(), "provider": MODELS[model]["provider"], "model": model,
                 "seconds": round(seconds, 3), "prompt_tokens": (usage or {}).get("prompt_tokens"),
                 "completion_tokens": (usage or {}).get("completion_tokens"), "cause": cause}
        log.info("model call %s", entry)
        if self.ledger:
            with self.ledger.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
