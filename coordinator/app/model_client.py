"""The coordinator's own model client (OpenAI-compatible chat completions, non-streaming).

Follows docs/research/providers.md: routes tried in order with one retry each on a transient error,
NIM paced by rerouting, `finish_reason` checked, and every call recorded. Models with the provider's
structured-outputs feature get a JSON Schema response format; others return the same object through
one tool. Usage and the exact messages sent are written to the Firestore `model_calls`
collection, because Cloud Run keeps no durable files.
"""

import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass

import httpx

from coordinator.app.lifecycle import now

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(65.0, connect=10.0)
NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}
PROVIDERS = {
    "nebius": {"base_url_env": "NEBIUS_BASE_URL", "key_env": "NEBIUS_API_KEY", "requests_per_minute": None},
    "nvidia": {"base_url_env": "NVIDIA_BASE_URL", "key_env": "NVIDIA_API_KEY", "requests_per_minute": 40},
}
MODELS = {
    "Qwen/Qwen3-235B-A22B-Instruct-2507": {"provider": "nebius", "structured": True, "max_tokens": 2048,
                                           "usd_per_million_input": 0.20, "usd_per_million_output": 0.60},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"provider": "nvidia", "structured": False, "max_tokens": 2048,
                                               "extra_body": NO_THINKING,
                                               "usd_per_million_input": 0.0, "usd_per_million_output": 0.0},
}
DEFAULT_ROUTES = "Qwen/Qwen3-235B-A22B-Instruct-2507,nvidia/nemotron-3.5-super-vl-120b-a12b"


class ModelError(Exception):
    def __init__(self, cause: str, retryable: bool):
        super().__init__(cause)
        self.cause = cause
        self.retryable = retryable


@dataclass
class Answer:
    text: str  # the JSON object as the model returned it
    provider: str
    model: str
    seconds: float
    usage: dict


class CoordinatorModel:
    def __init__(self, routes: list[str], db=None, transport: httpx.AsyncBaseTransport | None = None):
        for model in routes:
            if model not in MODELS:
                raise ValueError(f"model {model!r} is not in coordinator/app/model_client.py")
        self.routes = routes
        self.db = db
        self._sent: dict[str, deque] = {}
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    @classmethod
    def from_env(cls, db) -> "CoordinatorModel":
        routes = [r.strip() for r in os.environ.get("COORDINATOR_MODELS", DEFAULT_ROUTES).split(",") if r.strip()]
        return cls(routes, db)

    async def close(self):
        await self._http.aclose()

    def _allow(self, provider: str) -> bool:
        limit = PROVIDERS[provider]["requests_per_minute"]
        if limit is None:
            return True
        window = self._sent.setdefault(provider, deque())
        while window and time.monotonic() - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            return False
        window.append(time.monotonic())
        return True

    async def complete_json(self, messages: list[dict], schema: dict, purpose: dict) -> Answer:
        """Returns the model's JSON object as text; `purpose` (group and operation IDs) goes to the ledger."""
        causes = []
        for model in self.routes:
            provider = MODELS[model]["provider"]
            for attempt in range(2):
                if not self._allow(provider):
                    causes.append(f"{provider}:paced")
                    break
                started = time.monotonic()
                try:
                    answer = await self._call(model, messages, schema)
                except ModelError as exc:
                    causes.append(f"{provider}:{exc.cause}")
                    await self._record(purpose, model, messages, None, time.monotonic() - started, {}, exc.cause)
                    if not exc.retryable:
                        break
                    continue
                await self._record(purpose, model, messages, answer.text, answer.seconds, answer.usage,
                                   ";".join(causes) or None)
                return answer
        raise ModelError("all_routes_failed:" + ",".join(causes), retryable=True)

    async def _call(self, model: str, messages: list[dict], schema: dict) -> Answer:
        spec = MODELS[model]
        provider = PROVIDERS[spec["provider"]]
        base_url = os.environ.get(provider["base_url_env"], "").rstrip("/")
        key = os.environ.get(provider["key_env"], "")
        if not base_url or not key:
            raise ModelError("not_configured", retryable=False)
        body = {"model": model, "messages": messages, "max_tokens": spec["max_tokens"], "temperature": 0.2,
                **spec.get("extra_body", {})}
        if spec["structured"]:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "planner_step", "strict": True, "schema": schema}}
        else:
            body["tools"] = [{"type": "function", "function": {"name": "planner_step", "parameters": schema,
                                                               "description": "Submit the next planning step."}}]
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
        if response.status_code in (401, 403):
            raise ModelError(f"http_{response.status_code}", retryable=False)
        if response.status_code == 429 or response.status_code >= 500:
            raise ModelError(f"http_{response.status_code}", retryable=True)
        if response.status_code != 200:
            raise ModelError(f"http_{response.status_code}", retryable=False)
        try:
            data = response.json()
        except ValueError:
            raise ModelError("bad_json", retryable=True)
        choice = (data.get("choices") or [None])[0] or {}
        message = choice.get("message") or {}
        finish = choice.get("finish_reason") or ""
        if finish not in ("stop", "tool_calls"):
            raise ModelError(f"finish_{finish or 'missing'}", retryable=True)
        calls = message.get("tool_calls") or []
        text = ((calls[0].get("function") or {}).get("arguments") if calls else message.get("content")) or ""
        if not str(text).strip():
            raise ModelError("empty_content", retryable=True)
        return Answer(text=text if isinstance(text, str) else json.dumps(text), provider=spec["provider"],
                      model=model, seconds=seconds, usage=data.get("usage") or {})

    async def _record(self, purpose: dict, model: str, messages: list[dict], output: str | None, seconds: float,
                      usage: dict, cause: str | None):
        entry = {"at": now(), "provider": MODELS[model]["provider"], "model": model, "seconds": round(seconds, 3),
                 "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
                 "cause": cause, **purpose}
        log.info("model call %s", {k: v for k, v in entry.items() if k != "at"})
        if self.db is not None:
            await self.db.collection("model_calls").add({**entry, "messages": json.dumps(messages), "output": output})
