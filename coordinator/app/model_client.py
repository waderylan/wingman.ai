"""The coordinator's own model client (OpenAI-compatible chat completions, non-streaming).

Follows docs/research/providers.md: routes tried in order with one retry each on a transient error (a reply cut off at the output cap
moves straight to the next route),
NIM paced by rerouting, `finish_reason` checked, and every call recorded. Models with the provider's
structured-outputs feature get a JSON Schema response format; others return the same object through
one tool. Usage and the exact messages sent are written to the Firestore `model_calls`
collection, because Cloud Run keeps no durable files.
"""

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass, replace

import httpx
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.lifecycle import now
from schemas.model_output import without_placeholders

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(65.0, connect=10.0)
REASONING = {"chat_template_kwargs": {"enable_thinking": True}}
PROVIDERS = {
    "nebius": {"base_url_env": "NEBIUS_BASE_URL", "key_env": "NEBIUS_API_KEY", "requests_per_minute": None},
    "nvidia": {"base_url_env": "NVIDIA_BASE_URL", "key_env": "NVIDIA_API_KEY", "requests_per_minute": 40},
}
MODELS = {
    "nvidia/Nemotron-3.5-Super-VL": {"provider": "nebius", "structured": False, "max_tokens": 8192,
                                      "extra_body": REASONING,
                                      "usd_per_million_input": 0.30, "usd_per_million_output": 0.90},
    "Qwen/Qwen3-235B-A22B-Instruct-2507": {"provider": "nebius", "structured": True, "max_tokens": 2048,
                                           "usd_per_million_input": 0.20, "usd_per_million_output": 0.60},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"provider": "nvidia", "structured": True, "max_tokens": 8192,
                                               "extra_body": REASONING,
                                               "purpose_extra_body": {"synthesis": {"chat_template_kwargs": {"enable_thinking": False}}},
                                               "unsupported_schema_keywords": ("uniqueItems",),
                                               "usd_per_million_input": 0.0, "usd_per_million_output": 0.0},
}
DEFAULT_ROUTES = "nvidia/Nemotron-3.5-Super-VL,nvidia/nemotron-3.5-super-vl-120b-a12b"


class ModelError(Exception):
    def __init__(self, cause: str, retryable: bool, usage: dict | None = None):
        super().__init__(cause)
        self.cause = cause
        self.retryable = retryable
        self.usage = usage or {}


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
        self._unavailable_until: dict[str, float] = {}
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)
        self._admit_attempt = None
        self._finish_attempt = None

    def set_attempt_accounting(self, admit, finish):
        self._admit_attempt, self._finish_attempt = admit, finish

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
        schema_digest = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
        settings = [{"body": self._body(route, [], schema, purpose=purpose.get("purpose")),
                     "base_url": os.environ.get(PROVIDERS[MODELS[route]["provider"]]["base_url_env"], "")}
                    for route in self.routes]
        input_digest = hashlib.sha256(json.dumps({"messages": messages, "settings": settings}, sort_keys=True).encode()).hexdigest()
        validator = Draft202012Validator(schema)

        def checked(text: str) -> str:
            """The output callers receive; the ledger keeps what the model wrote."""
            output = json.loads(text)
            cleaned = without_placeholders(output, schema)
            validator.validate(cleaned)
            return text if cleaned == output else json.dumps(cleaned)

        saved = await self._completed_attempt(purpose, schema_digest, input_digest)
        if saved:
            try:
                usable = checked(saved["output"])
            except (ValueError, ValidationError):
                saved = None
        if saved:
            if not saved.get("budget_finished"):
                await self._finish_attempt(saved["id"], {"status": "completed", "usage": saved.get("usage") or {},
                                                         "seconds": saved.get("seconds", 0)})
            await self.db.collection("model_calls").document(saved["id"]).set(
                {"reused_at": now(), "reused_by_claim_generation": purpose.get("claim_generation")}, merge=True)
            return Answer(usable, saved["provider"], saved["model"], 0, saved.get("usage") or {})
        causes = []
        active_messages = list(messages)
        for model in self.routes:
            provider = MODELS[model]["provider"]
            if time.monotonic() < self._unavailable_until.get(provider, 0):
                causes.append(f"{provider}:temporarily_unavailable")
                continue
            config = PROVIDERS[provider]
            if not os.environ.get(config["base_url_env"]) or not os.environ.get(config["key_env"]):
                causes.append(f"{provider}:not_configured")
                continue
            for attempt in range(2):
                if not self._allow(provider):
                    causes.append(f"{provider}:paced")
                    break
                accounted = self._admit_attempt is not None and bool(purpose.get("op_id"))
                sent_messages = list(active_messages)
                body = self._body(model, sent_messages, schema, purpose=purpose.get("purpose"))
                request_bytes = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
                if accounted and request_bytes > 32768:
                    raise ModelError("planning_input_too_large", retryable=False)
                metadata = {"provider": provider, "model": model, "request_bytes": request_bytes,
                            "schema_digest": schema_digest,
                            "input_digest": input_digest,
                            "output_cap": body["max_tokens"],
                            "reservation_tokens": request_bytes + 8192 + body["max_tokens"]}
                # Admission failures are final for this operation, not provider failures to retry.
                attempt_id = (await self._admit_attempt(purpose, metadata) if accounted else uuid.uuid4().hex)
                if not accounted and self.db is not None:
                    await self.db.collection("model_calls").document(attempt_id).set(
                        {"at": now(), **purpose, **metadata, "status": "intent"})
                started = time.monotonic()
                answer = None
                try:
                    answer = await self._call(model, sent_messages, schema, body=body)
                    try:
                        usable = checked(answer.text)
                    except (ValueError, ValidationError) as exc:
                        location = exc.json_path if isinstance(exc, ValidationError) else "$"
                        expected = str(exc.validator_value)[:120] if isinstance(exc, ValidationError) else "JSON object"
                        detail = exc.message[:600] if isinstance(exc, ValidationError) else "The response must be valid JSON"
                        active_messages = [*active_messages, {"role": "assistant", "content": answer.text},
                            {"role": "user", "content": f"Invalid structured output at {location}: {detail}. Required format: {expected}. Correct the identified property and preserve the other facts. Return the declared JSON types, not encoded JSON strings."}]
                        raise ModelError("invalid_structured_output", retryable=True, usage=answer.usage) from None
                except ModelError as exc:
                    causes.append(f"{provider}:{exc.cause}")
                    seconds = time.monotonic() - started
                    status = "unknown" if exc.cause in ("timeout", "transport") else "failed"
                    await self._record(purpose, model, sent_messages, answer.text if answer else None, seconds, exc.usage, exc.cause,
                                       attempt_id=attempt_id, status=status)
                    if accounted:
                        await self._finish_attempt(attempt_id, {"status": status, "usage": exc.usage,
                                                               "seconds": seconds, "error": exc.cause})
                    if exc.cause in ("timeout", "transport"):
                        self._unavailable_until[provider] = time.monotonic() + 60
                        break
                    if not exc.retryable or exc.cause == "finish_length":
                        break
                    continue
                except asyncio.CancelledError:
                    async def interrupted():
                        seconds = time.monotonic() - started
                        await self._record(purpose, model, sent_messages, None, seconds, {}, "cancelled",
                                           attempt_id=attempt_id, status="unknown")
                        if accounted:
                            await self._finish_attempt(attempt_id, {"status": "unknown", "usage": {},
                                                                   "seconds": seconds, "error": "cancelled"})
                    await asyncio.shield(interrupted())
                    raise
                await self._record(purpose, model, sent_messages, answer.text, answer.seconds, answer.usage,
                                   ";".join(causes) or None, attempt_id=attempt_id, status="completed")
                self._unavailable_until.pop(provider, None)
                if accounted:
                    await self._finish_attempt(attempt_id, {"status": "completed", "usage": answer.usage,
                                                           "seconds": answer.seconds})
                return replace(answer, text=usable)
        raise ModelError("all_routes_failed:" + ",".join(causes), retryable=True)

    async def _completed_attempt(self, purpose, schema_digest, input_digest):
        if self.db is None or self._finish_attempt is None or not purpose.get("op_id"):
            return None
        snapshots = await self.db.collection("model_calls").where(
            filter=FieldFilter("op_id", "==", purpose["op_id"])).get()
        keys = ("group_id", "op_id", "request_revision", "planning_revision", "purpose", "strategy_id", "step_id",
                "correction_turn")
        candidates = []
        for snapshot in snapshots:
            record = snapshot.to_dict()
            if (record.get("status") == "completed" and isinstance(record.get("output"), str)
                    and record.get("schema_digest") == schema_digest
                    and record.get("input_digest") == input_digest
                    and record.get("model") in self.routes
                    and all(record.get(key) == purpose.get(key) for key in keys)):
                candidates.append({**record, "id": snapshot.id})
        return max(candidates, key=lambda record: str(record.get("at", record.get("started_at", "")))) if candidates else None

    @staticmethod
    def _body(model: str, messages: list[dict], schema: dict, *, purpose: str | None = None) -> dict:
        spec = MODELS[model]
        body = {"model": model, "messages": messages, "max_tokens": spec["max_tokens"], "temperature": 0.2,
                **spec.get("extra_body", {}), **spec.get("purpose_extra_body", {}).get(purpose, {})}
        if spec["structured"]:
            def wire_schema(value):
                if isinstance(value, dict):
                    return {key: wire_schema(item) for key, item in value.items()
                            if key not in spec.get("unsupported_schema_keywords", ())}
                if isinstance(value, list):
                    return [wire_schema(item) for item in value]
                return value
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "planner_step", "strict": True, "schema": wire_schema(schema)}}
        else:
            body["tools"] = [{"type": "function", "function": {"name": "planner_step", "parameters": schema,
                                                               "description": "Submit the next planning step."}}]
            body["tool_choice"] = {"type": "function", "function": {"name": "planner_step"}}
            body["parallel_tool_calls"] = False
        return body

    async def _call(self, model: str, messages: list[dict], schema: dict, *, body: dict | None = None) -> Answer:
        spec = MODELS[model]
        provider = PROVIDERS[spec["provider"]]
        base_url = os.environ.get(provider["base_url_env"], "").rstrip("/")
        key = os.environ.get(provider["key_env"], "")
        if not base_url or not key:
            raise ModelError("not_configured", retryable=False)
        body = body or self._body(model, messages, schema)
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
        if not isinstance(data, dict):
            raise ModelError("bad_json", retryable=True)
        choice = (data.get("choices") or [None])[0] or {}
        message = choice.get("message") or {}
        finish = choice.get("finish_reason") or ""
        if finish not in ("stop", "tool_calls"):
            raise ModelError(f"finish_{finish or 'missing'}", retryable=True, usage=data.get("usage"))
        calls = message.get("tool_calls") or []
        if calls:
            try:
                outputs = [json.loads(call["function"]["arguments"]) if isinstance(call["function"]["arguments"], str)
                           else call["function"]["arguments"] for call in calls]
                if any(call["function"]["name"] != "planner_step" for call in calls) or any(
                        output != outputs[0] for output in outputs[1:]):
                    raise ValueError("conflicting terminal results")
            except (KeyError, TypeError, ValueError):
                raise ModelError("ambiguous_structured_output", retryable=True, usage=data.get("usage")) from None
        text = ((calls[0].get("function") or {}).get("arguments") if calls else message.get("content")) or ""
        if not str(text).strip():
            raise ModelError("empty_content", retryable=True, usage=data.get("usage"))
        return Answer(text=text if isinstance(text, str) else json.dumps(text), provider=spec["provider"],
                      model=model, seconds=seconds, usage=data.get("usage") or {})

    async def _record(self, purpose: dict, model: str, messages: list[dict], output: str | None, seconds: float,
                      usage: dict, cause: str | None, *, attempt_id: str | None = None, status: str = "completed"):
        entry = {"at": now(), "provider": MODELS[model]["provider"], "model": model, "seconds": round(seconds, 3),
                 "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
                 "cause": cause, "status": status, "usage": usage, **purpose}
        log.info("model call %s", {k: v for k, v in entry.items() if k != "at"})
        if self.db is not None:
            await self.db.collection("model_calls").document(attempt_id or uuid.uuid4().hex).set(
                {**entry, "messages": json.dumps(messages), "output": output}, merge=True)
