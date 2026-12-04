"""Baseline costs retain provider failures, fallback and interrupted attempts."""

import asyncio
import json

import httpx
import pytest

from coordinator.app.model_client import CoordinatorModel
from evals.baselines import single_planner as baseline


ROUTES = ["nvidia/Nemotron-3.5-Super-VL", "nvidia/nemotron-3.5-super-vl-120b-a12b"]
GROUP = {"request": {"timezone": "America/Los_Angeles"}}


class AllowedQuota:
    async def allow(self, provider):
        return True


@pytest.fixture
def step(monkeypatch):
    for provider in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(provider + "_BASE_URL", "https://model.invalid/v1")
        monkeypatch.setenv(provider + "_API_KEY", "simulated-test-key")
    monkeypatch.setattr(baseline, "messages", lambda *args: [])
    monkeypatch.setattr(baseline.planner, "output_schema", lambda group: {"type": "object"})
    monkeypatch.setattr(baseline.planner, "unasked_busy", lambda *args: [])
    monkeypatch.setattr(baseline.planner, "open_times", lambda *args: [])
    monkeypatch.setattr(baseline.planner, "output_errors", lambda *args: [])


def response(finish, usage):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {
        "content": '{"action":"stop","reason":"done"}'}}], "usage": usage})


def test_failed_fallback_attempts_are_counted_and_persisted(step, tmp_path):
    replies = iter([response("length", {"prompt_tokens": 10, "completion_tokens": 8192}),
                    response("stop", {"prompt_tokens": 20, "completion_tokens": 10})])

    async def run():
        model = baseline.Metered(CoordinatorModel(ROUTES, transport=httpx.MockTransport(lambda request: next(replies)),
                                                  quota=AllowedQuota()),
                                 tmp_path / "calls.jsonl")
        try:
            result = await baseline.one_step(model, GROUP, [], [])
            assert result["calls"] == 2
            assert result["tokens"] == 8232
            assert result["unknown_usage_calls"] == 0
            assert len(result["seconds"]) == 2
            assert result["wall_seconds"] >= sum(result["seconds"])
            assert [call["status"] for call in model.calls] == ["failed", "completed"]
            assert model.calls[0]["error"] == "finish_length"
            saved = [json.loads(line) for line in model.ledger.read_text().splitlines()]
            assert [row["event"] for row in saved] == ["intent", "outcome", "intent", "outcome"]
            assert saved[0]["attempt_id"] == saved[1]["attempt_id"]
            assert saved[2]["attempt_id"] == saved[3]["attempt_id"]
            assert saved[1]["completion_tokens"] == 8192
        finally:
            await model.model.close()

    asyncio.run(run())


def test_failed_operation_keeps_partial_and_unknown_usage(step, tmp_path):
    replies = iter([response("length", {"prompt_tokens": 1000}), httpx.Response(401)])

    async def run():
        model = baseline.Metered(CoordinatorModel(ROUTES, transport=httpx.MockTransport(lambda request: next(replies)),
                                                  quota=AllowedQuota()),
                                 tmp_path / "calls.jsonl")
        try:
            result = await baseline.one_step(model, GROUP, [], [])
            assert result["calls"] == 2
            assert result["tokens"] == 1000
            assert result["unknown_usage_calls"] == 2
            assert "all_routes_failed" in result["cause"]
            assert [call["status"] for call in model.calls] == ["failed", "failed"]
        finally:
            await model.model.close()

    asyncio.run(run())


def test_cancelled_attempt_remains_unknown_in_durable_ledger(step, tmp_path):
    async def run():
        dispatched = asyncio.Event()

        async def pending(request):
            dispatched.set()
            await asyncio.Event().wait()

        model = baseline.Metered(CoordinatorModel(ROUTES, transport=httpx.MockTransport(pending), quota=AllowedQuota()),
                                 tmp_path / "calls.jsonl")
        try:
            task = asyncio.create_task(baseline.one_step(model, GROUP, [], []))
            await dispatched.wait()
            intent = json.loads(model.ledger.read_text().strip())
            assert intent["event"] == "intent"
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            saved = [json.loads(line) for line in model.ledger.read_text().splitlines()]
            assert len(saved) == 2
            assert saved[-1]["status"] == "unknown"
            assert saved[-1]["error"] == "cancelled"
            assert saved[-1]["prompt_tokens"] is None
            assert saved[-1]["attempt_id"] == intent["attempt_id"]
            assert len(model.calls) == 1
        finally:
            await model.model.close()

    asyncio.run(run())
