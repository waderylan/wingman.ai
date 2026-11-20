import asyncio
import json

import httpx
import pytest

from representative.models.client import ModelClient, ModelError, normalize_tool_calls

PRIMARY, FALLBACK = "nvidia/Nemotron-3_5-Lightning", "nvidia/nemotron-3.5-lightning-30b-a3b"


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

    client = ModelClient(list(routes), transport=httpx.MockTransport(record))
    try:
        return asyncio.run(client.complete([{"role": "user", "content": "hi"}], [])), calls
    finally:
        asyncio.run(client.close())


def test_length_finish_is_an_error_and_falls_back():
    completion, calls = run(lambda req, n: reply(finish="length", content="") if n <= 2 else reply())
    assert calls == [PRIMARY, PRIMARY, FALLBACK]
    assert completion.model == FALLBACK
    assert completion.causes == ["nebius:finish_length", "nebius:finish_length"]


def test_unauthorized_is_not_retried():
    _, calls = run(lambda req, n: httpx.Response(401, json={}) if n == 1 else reply())
    assert calls == [PRIMARY, FALLBACK]


def test_empty_content_without_tool_calls_fails_every_route():
    with pytest.raises(ModelError):
        run(lambda req, n: reply(content=""))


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
