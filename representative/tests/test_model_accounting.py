"""Physical attempts, including discarded replies, remain visible without owner content."""

import asyncio
import json

import httpx
import pytest

from representative.models.client import ModelClient, usage_scope
from representative.tests.test_model_client import AllowedQuota, PRIMARY, FALLBACK, reply


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    for provider in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(f"{provider}_BASE_URL", "https://provider.test/v1")
        monkeypatch.setenv(f"{provider}_API_KEY", "PRIVATE KEY")


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_usage_includes_intents_failed_retries_fallback_and_unknown_tokens(tmp_path):
    path = tmp_path / "calls.jsonl"
    calls = []

    def respond(request):
        pending = rows(path)[-1]
        assert pending["event"] == "intent"
        calls.append(pending["attempt_id"])
        if len(calls) == 1:
            return httpx.Response(503, headers={"retry-after": "0"}, text="PRIVATE ERROR")
        if len(calls) == 2:
            return reply(finish="length", content="PRIVATE REPLY")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 10,
                                                  "total_tokens": 30, "prompt_tokens_details": {"cached_tokens": 4},
                                                  "completion_tokens_details": {"reasoning_tokens": 3},
                                                  "private": "PRIVATE USAGE"}})

    async def scenario():
        client = ModelClient([PRIMARY, FALLBACK], ledger=path, transport=httpx.MockTransport(respond), quota=AllowedQuota())
        try:
            with usage_scope(group_id="group", message_id="message", operation="EvaluateProposal",
                             purpose="coordination", run_id="run"):
                return await client.complete([{"role": "user", "content": "PRIVATE PROMPT"}], [])
        finally:
            await client.close()

    assert asyncio.run(scenario()).model == FALLBACK
    entries = rows(path)
    assert len(entries) == 6
    outcomes = [entry for entry in entries if entry["event"] == "outcome"]
    assert [entry["outcome"] for entry in outcomes] == ["failed", "failed", "completed"]
    assert [entry["attempt_id"] for entry in outcomes] == calls
    assert [entry["prompt_tokens"] for entry in outcomes] == [None, 5, 20]
    assert outcomes[-1]["cached_tokens"] == 4 and outcomes[-1]["reasoning_tokens"] == 3
    assert all(entry["group_id"] == "group" and entry["message_id"] == "message" and
               entry["run_id"] == "run" and entry["purpose"] == "coordination" for entry in entries)
    assert "PRIVATE" not in path.read_text()


def test_cancellation_records_unknown_usage_and_scope_restores_for_owner_calls(tmp_path):
    path = tmp_path / "calls.jsonl"
    calls = 0

    async def respond(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise asyncio.CancelledError()
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    async def scenario():
        client = ModelClient([PRIMARY], ledger=path, transport=httpx.MockTransport(respond))
        try:
            with usage_scope(group_id="cancelled-group", purpose="coordination"):
                with pytest.raises(asyncio.CancelledError):
                    await client.complete([], [])
            await client.complete([], [])
        finally:
            await client.close()

    asyncio.run(scenario())
    entries = rows(path)
    assert entries[1]["outcome"] == "unknown" and entries[1]["prompt_tokens"] is None
    assert "group_id" not in entries[-1] and entries[-1]["purpose"] == "owner"
    assert entries[-1]["total_tokens"] is None


def test_concurrent_requests_keep_usage_scopes_separate(tmp_path):
    path = tmp_path / "calls.jsonl"

    async def respond(request):
        await asyncio.sleep(0)
        return reply()

    async def scenario():
        client = ModelClient([PRIMARY], ledger=path, transport=httpx.MockTransport(respond))

        async def one(group):
            with usage_scope(group_id=group, message_id=f"{group}-message", purpose="coordination"):
                await client.complete([], [])

        try:
            await asyncio.gather(one("first"), one("second"))
        finally:
            await client.close()

    asyncio.run(scenario())
    entries = rows(path)
    by_attempt = {entry["attempt_id"]: entry["group_id"] for entry in entries if entry["event"] == "intent"}
    assert len(by_attempt) == 2
    assert all(by_attempt[entry["attempt_id"]] == entry["group_id"] for entry in entries)
