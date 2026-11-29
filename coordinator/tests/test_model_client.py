"""Physical model attempts are admitted before network I/O, including retries."""

import asyncio
import json

import httpx
import pytest

from coordinator.app.model_client import CoordinatorModel, ModelError

MODEL = "Qwen/Qwen3-235B-A22B-Instruct-2507"
PURPOSE = {"group_id": "g", "op_id": "op", "request_revision": 1,
           "claim_generation": 1, "planning_revision": 1}
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def test_every_retry_is_admitted_and_failed_usage_is_not_zeroed(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    events = []

    async def admit(purpose, metadata):
        events.append(("admit", metadata))
        return f"attempt-{len(events)}"

    async def finish(attempt_id, result):
        events.append(("finish", result))

    def response(request):
        events.append(("network", json.loads(request.content)))
        if sum(e[0] == "network" for e in events) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 4}})

    async def run():
        model = CoordinatorModel([MODEL], transport=httpx.MockTransport(response))
        model.set_attempt_accounting(admit, finish)
        try:
            result = await model.complete_json([{"role": "user", "content": "check"}], SCHEMA, PURPOSE)
            assert result.text == '{"ok":true}'
        finally:
            await model.close()

    asyncio.run(run())
    assert [e[0] for e in events] == ["admit", "network", "finish", "admit", "network", "finish"]
    assert events[0][1]["reservation_tokens"] > events[0][1]["request_bytes"] + 4096
    assert events[1][1]["max_tokens"] == 4096
    assert events[2][1]["usage"] == {}
    assert events[-1][1]["usage"]["prompt_tokens"] == 20


def test_denied_admission_does_not_call_or_retry_provider(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")

    async def admit(*args):
        raise RuntimeError("budget denied")

    async def finish(*args):
        pytest.fail("unadmitted attempt cannot finish")

    def response(request):
        pytest.fail("unadmitted attempt cannot call provider")

    async def run():
        model = CoordinatorModel([MODEL], transport=httpx.MockTransport(response))
        model.set_attempt_accounting(admit, finish)
        try:
            with pytest.raises(RuntimeError, match="budget denied"):
                await model.complete_json([], SCHEMA, PURPOSE)
        finally:
            await model.close()

    asyncio.run(run())


def test_truncated_provider_response_retains_reported_billed_tokens(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    results = []

    async def admit(*args):
        return "attempt"

    async def finish(attempt_id, result):
        results.append(result)

    def response(request):
        return httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": "{"}}],
                                        "usage": {"prompt_tokens": 10, "completion_tokens": 4096}})

    async def run():
        model = CoordinatorModel([MODEL], transport=httpx.MockTransport(response))
        model.set_attempt_accounting(admit, finish)
        try:
            with pytest.raises(ModelError):
                await model.complete_json([], SCHEMA, PURPOSE)
        finally:
            await model.close()

    asyncio.run(run())
    assert len(results) == 2
    assert all(r["usage"]["completion_tokens"] == 4096 for r in results)


def test_oversized_input_is_rejected_before_budget_or_network(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")

    async def forbidden(*args):
        pytest.fail("oversized request cannot be admitted")

    async def run():
        model = CoordinatorModel([MODEL])
        model.set_attempt_accounting(forbidden, forbidden)
        try:
            with pytest.raises(ModelError, match="planning_input_too_large"):
                await model.complete_json([{"role": "user", "content": "x" * 40000}], SCHEMA, PURPOSE)
        finally:
            await model.close()

    asyncio.run(run())
