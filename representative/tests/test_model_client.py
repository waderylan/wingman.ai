import asyncio
import json

import httpx
import pytest

from representative.models.client import ModelClient, ModelError, normalize_tool_calls, owner_turn

PRIMARY, FALLBACK = "nvidia/Nemotron-3_5-Lightning", "nvidia/nemotron-3.5-lightning-30b-a3b"


class AllowedQuota:
    """Isolated transport checks do not contact the running quota authority."""
    async def allow(self, provider):
        return True


@pytest.fixture(autouse=True)
def provider_env(monkeypatch):
    for name in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(f"{name}_BASE_URL", f"https://{name.lower()}.test/v1")
        monkeypatch.setenv(f"{name}_API_KEY", "test-key")


def reply(finish="stop", content="ok", tool_calls=None, status=200):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return httpx.Response(status, json={"choices": [{"message": message, "finish_reason": finish}],
                                        "usage": {"prompt_tokens": 5, "completion_tokens": 2}})


def run(handler, routes=(PRIMARY, FALLBACK)):
    calls = []

    def record(request: httpx.Request):
        calls.append(json.loads(request.content)["model"])
        return handler(request, len(calls))

    client = ModelClient(list(routes), transport=httpx.MockTransport(record), quota=AllowedQuota())
    try:
        return asyncio.run(client.complete([{"role": "user", "content": "hi"}], [])), calls
    finally:
        asyncio.run(client.close())


def test_length_finish_moves_straight_to_the_next_route():
    completion, calls = run(lambda req, n: reply(finish="length", content="") if n == 1 else reply())
    assert calls == [PRIMARY, FALLBACK]
    assert completion.model == FALLBACK
    assert completion.causes == ["nebius:finish_length"]


def test_unauthorized_is_not_retried():
    _, calls = run(lambda req, n: httpx.Response(401, json={}) if n == 1 else reply())
    assert calls == [PRIMARY, FALLBACK]


def test_empty_content_without_tool_calls_fails_every_route():
    with pytest.raises(ModelError):
        run(lambda req, n: reply(content=""))


def test_cache_identity_tracks_effective_model_settings(monkeypatch):
    from shared.models.catalog import MODELS
    client = ModelClient([PRIMARY])
    try:
        initial = client.cache_identity
        client.purpose = "intake"
        assert client.cache_identity != initial
        client.purpose = "owner"
        monkeypatch.setitem(MODELS[PRIMARY], "extra_body", {"chat_template_kwargs": {"enable_thinking": True}})
        assert client.cache_identity != initial
        updated = client.cache_identity
        monkeypatch.setenv("NEBIUS_BASE_URL", "https://other-provider.invalid/v1")
        assert client.cache_identity != updated
    finally:
        asyncio.run(client.close())


def test_intake_role_uses_its_own_route_timeout_and_usage_without_changing_private_models(tmp_path):
    from shared.models.catalog import MODELS
    routes = []
    def response(request):
        body = json.loads(request.content)
        routes.append((body, request.extensions["timeout"]["read"]))
        return reply()

    async def exercise():
        private = ModelClient(["nvidia/nemotron-3.5-super-vl-120b-a12b"], transport=httpx.MockTransport(response),
                               quota=AllowedQuota())
        intake = ModelClient(["MiniMaxAI/MiniMax-M3.1-Flash"], ledger=tmp_path / "calls.jsonl",
                             transport=httpx.MockTransport(response), purpose="intake", timeout_seconds=15.0)
        try:
            assert private.cache_identity != intake.cache_identity
            await private.complete([{"role": "user", "content": "Check private requirements"}], [])
            await intake.complete([{"role": "user", "content": "Plan an activity"}], [])
        finally:
            await private.close()
            await intake.close()
    asyncio.run(exercise())
    assert routes[0][0]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert routes[0][0]["chat_template_kwargs"]["enable_thinking"] is True
    assert routes[0][1] == 65.0
    assert routes[1][0]["model"] == "MiniMaxAI/MiniMax-M3.1-Flash" and routes[1][1] == 15.0
    assert "chat_template_kwargs" not in routes[1][0]
    assert MODELS["nvidia/nemotron-3.5-super-vl-120b-a12b"]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is True
    records = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert len(records) == 2 and all(record["purpose"] == "intake" for record in records)


def test_service_model_clients_close_when_startup_fails(monkeypatch, tmp_path):
    from representative import __main__ as entry
    closed = []
    async def close(client):
        closed.append(client.purpose)
        await original_close(client)
    async def fail(service):
        raise RuntimeError("controlled startup failure")
    original_close = ModelClient.close
    monkeypatch.setattr(ModelClient, "close", close)
    monkeypatch.setattr(entry.Provisioner, "from_environment", lambda *args: None)
    monkeypatch.setattr(entry.Service, "start_all", fail)
    config = {"state_dir": str(tmp_path), "app_url": "http://localhost:9200", "coordinator_url": "http://127.0.0.1:8010",
              "a2a": {"host": "127.0.0.1", "port": 9100, "public_url": "http://127.0.0.1:9100"},
              "models": [PRIMARY], "intake_models": ["MiniMaxAI/MiniMax-M3.1-Flash"]}
    with pytest.raises(RuntimeError, match="controlled startup failure"):
        asyncio.run(entry.run(config))
    assert closed == ["intake", "owner"]
    closed.clear()
    config["intake_models"] = ["unregistered-model"]
    with pytest.raises(ValueError, match="not in"):
        asyncio.run(entry.run(config))
    assert closed == ["owner"]


def test_timeout_falls_back_and_temporarily_skips_the_unavailable_provider(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("representative.models.client.time.monotonic", lambda: clock[0])
    sent = []
    def response(request):
        model = json.loads(request.content)["model"]
        sent.append(model)
        if model == PRIMARY and len(sent) == 1:
            raise httpx.ReadTimeout("provider did not respond", request=request)
        return reply()
    async def exercise():
        client = ModelClient([PRIMARY, FALLBACK], transport=httpx.MockTransport(response), quota=AllowedQuota())
        try:
            first = await client.complete([{"role": "user", "content": "Check"}], [])
            second = await client.complete([{"role": "user", "content": "Continue"}], [])
            clock[0] += 61
            third = await client.complete([{"role": "user", "content": "Check again"}], [])
            assert first.model == second.model == FALLBACK and third.model == PRIMARY
        finally:
            await client.close()
    asyncio.run(exercise())
    assert sent == [PRIMARY, FALLBACK, FALLBACK, PRIMARY]


def test_only_an_owner_retry_passes_a_cooling_route_and_only_once(monkeypatch):
    monkeypatch.setattr("representative.models.client.time.monotonic", lambda: 100.0)
    sent = []
    def response(request):
        sent.append(json.loads(request.content)["model"])
        if len(sent) <= 2:
            raise httpx.ReadTimeout("provider did not respond", request=request)
        return reply()
    async def call(client):
        return await client.complete([{"role": "user", "content": "Plan"}], [])
    async def exercise():
        client = ModelClient([PRIMARY, FALLBACK], transport=httpx.MockTransport(response), quota=AllowedQuota())
        try:
            with owner_turn("message-1"):
                with pytest.raises(ModelError):
                    await call(client)  # both providers time out and start cooling
                with pytest.raises(ModelError):
                    await call(client)  # a second call in the same turn is not a retry
            with pytest.raises(ModelError):
                await call(client)  # automatic traffic keeps the cooldown
            with owner_turn("message-2"):
                with pytest.raises(ModelError):
                    await call(client)  # a different message's first turn is not a retry
            with owner_turn("message-1"):
                assert (await call(client)).model == PRIMARY
            with owner_turn("message-1"):
                await call(client)  # the cooldown cleared on success
        finally:
            await client.close()
    asyncio.run(exercise())
    assert sent == [PRIMARY, FALLBACK, PRIMARY, PRIMARY]


@pytest.mark.parametrize("route,forced", [(PRIMARY, False), (FALLBACK, True)])
def test_a_single_tool_is_forced_only_where_the_provider_answers_a_forced_choice(route, forced):
    bodies = []

    def response(request):
        bodies.append(json.loads(request.content))
        return reply()

    async def exercise():
        client = ModelClient([route], transport=httpx.MockTransport(response), quota=AllowedQuota())
        try:
            await client.complete([{"role": "user", "content": "Check"}],
                                  [{"type": "function", "function": {"name": "submit", "parameters": {}}}])
        finally:
            await client.close()

    asyncio.run(exercise())
    assert bodies[0]["tool_choice"] == ({"type": "function", "function": {"name": "submit"}} if forced else "auto")


@pytest.mark.parametrize("status,retryable", [(401, False), (503, True)])
def test_only_a_failure_that_could_clear_is_reported_as_retryable(status, retryable):
    with pytest.raises(ModelError) as failure:
        run(lambda req, n: httpx.Response(status, json={}, headers={"retry-after": "0"}))
    assert failure.value.retryable is retryable and failure.value.retry_after == 0


def test_when_every_route_is_skipped_the_error_reports_when_one_is_free(monkeypatch):
    monkeypatch.setattr("representative.models.client.time.monotonic", lambda: 100.0)

    def timeout(request, n):
        raise httpx.ReadTimeout("provider did not respond", request=request)

    with pytest.raises(ModelError) as failure:
        run(timeout)
    assert failure.value.retryable and failure.value.retry_after == 60

    def refused_then_timeout(request, n):
        if n == 1:
            return httpx.Response(401, json={})
        raise httpx.ReadTimeout("provider did not respond", request=request)

    # The refused route cannot answer later, so the wait is the other route's cooldown.
    with pytest.raises(ModelError) as failure:
        run(refused_then_timeout)
    assert failure.value.retryable and failure.value.retry_after == 60


def test_malformed_tool_arguments_are_not_echoed_into_history():
    [bad, null, good] = normalize_tool_calls([
        {"id": "a", "function": {"name": "get_calendar", "arguments": "{start: 1"}},
        {"id": "b", "function": {"name": "get_preferences", "arguments": "null"}},
        {"id": "c", "function": {"name": "check_requirements", "arguments": "{\"x\": 1}"}},
    ])
    assert bad.parse_error and null.arguments == {} and good.arguments == {"x": 1}
    completion, _ = run(lambda req, n: reply(finish="tool_calls", content="", tool_calls=[
        {"id": "a", "type": "function", "function": {"name": "get_calendar", "arguments": "{start: 1"}}]))
    assert completion.history_message()["tool_calls"][0]["function"]["arguments"] == "{}"
