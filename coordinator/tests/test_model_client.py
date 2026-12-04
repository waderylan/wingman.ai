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


class AllowedQuota:
    async def allow(self, provider):
        return True


def test_native_schema_keeps_canonical_validation_and_scopes_reasoning(monkeypatch):
    monkeypatch.setenv("NVIDIA_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NVIDIA_API_KEY", "test")
    route = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    schema = {"type": "object", "required": ["steps"], "properties": {
        "steps": {"type": "array", "uniqueItems": True, "items": {"type": "integer"}}}}
    requests = []
    def response(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body["chat_template_kwargs"]["enable_thinking"] is False
        wire = body["response_format"]["json_schema"]["schema"]
        assert "uniqueItems" not in wire["properties"]["steps"]
        output = {"steps": [0, 0] if len(requests) == 1 else [0, 1]}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(output)}}]})
    async def run():
        client = CoordinatorModel([route], transport=httpx.MockTransport(response), quota=AllowedQuota())
        try:
            answer = await client.complete_json([], schema, {"purpose": "synthesis"})
            assert json.loads(answer.text) == {"steps": [0, 1]}
        finally:
            await client.close()
    asyncio.run(run())
    assert len(requests) == 2
    assert schema["properties"]["steps"]["uniqueItems"] is True
    assert CoordinatorModel._body(route, [], schema, purpose="binding")["chat_template_kwargs"]["enable_thinking"] is True
    assert CoordinatorModel._body(route, [], schema, purpose="group_request_correction")["chat_template_kwargs"]["enable_thinking"] is True


def test_placeholder_text_is_empty_only_where_the_schema_allows_nothing(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    nullable = {"anyOf": [{"type": "string"}, {"type": "null"}]}
    schema = {"type": "object", "required": ["kind", "name", "rows"], "$defs": {"row": {"type": "object",
              "properties": {"ask": {"type": "null"}, "note": {"type": "string"}}}}, "properties": {
        "kind": {"type": "string", "enum": ["none", "window"]}, "name": {"type": "string"},
        "question": nullable, "preferences": {"type": "string"},
        "rows": {"type": "array", "items": {"$ref": "#/$defs/row"}}}}
    output = {"kind": "none", "name": "None", "question": "None", "preferences": "null",
              "rows": [{"ask": "None", "note": "None of these"}]}
    def response(request):
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(output)}}]})
    async def run():
        model = CoordinatorModel(["nvidia/Nemotron-3.5-Super-VL"], transport=httpx.MockTransport(response))
        try:
            return await model.complete_json([{"role": "user", "content": "Check"}], schema, {})
        finally:
            await model.close()
    assert json.loads(asyncio.run(run()).text) == {"kind": "none", "name": "None", "question": None,
        "rows": [{"ask": None, "note": "None of these"}]}


def test_timeout_routes_the_next_step_away_from_a_temporarily_unavailable_provider(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("coordinator.app.model_client.time.monotonic", lambda: clock[0])
    for provider in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(provider + "_BASE_URL", "https://model.invalid/v1")
        monkeypatch.setenv(provider + "_API_KEY", "test")
    fallback = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    sent = []
    def response(request):
        model = json.loads(request.content)["model"]
        sent.append(model)
        if model == MODEL and len(sent) == 1:
            raise httpx.ReadTimeout("provider did not respond", request=request)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}]})
    async def exercise():
        client = CoordinatorModel([MODEL, fallback], transport=httpx.MockTransport(response), quota=AllowedQuota())
        try:
            for _ in range(2):
                await client.complete_json([{"role": "user", "content": "Check"}], SCHEMA, {})
            clock[0] += 61
            await client.complete_json([{"role": "user", "content": "Check again"}], SCHEMA, {})
        finally:
            await client.close()
    asyncio.run(exercise())
    assert sent == [MODEL, fallback, fallback, MODEL]


def test_conflicting_tool_results_retry_without_selecting_an_arbitrary_result(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    requests = []
    def response(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body["parallel_tool_calls"] is False
        assert body["tool_choice"]["function"]["name"] == "planner_step"
        outputs = [False, True] if len(requests) == 1 else [True]
        calls = [{"id": str(i), "function": {"name": "planner_step", "arguments": json.dumps({"ok": value})}}
                 for i, value in enumerate(outputs)]
        return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": calls}}]})
    async def run():
        model = CoordinatorModel(["nvidia/Nemotron-3.5-Super-VL"], transport=httpx.MockTransport(response))
        try:
            result = await model.complete_json([{"role": "user", "content": "Check the plan"}], SCHEMA, {})
            assert json.loads(result.text) == {"ok": True}
        finally:
            await model.close()
    asyncio.run(run())
    assert len(requests) == 2


def test_encoded_container_is_corrected_before_the_result_can_complete(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    requests, outcomes = [], []
    schema={"type":"object","required":["options"],"properties":{"options":{"type":"array","items":{"type":"string"}}}}
    def response(request):
        requests.append(json.loads(request.content))
        content=json.dumps({"options":'["A"]'} if len(requests)==1 else {"options":["A"]})
        return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":content}}],
                                       "usage":{"prompt_tokens":20,"completion_tokens":10}})
    async def run():
        model=CoordinatorModel([MODEL],transport=httpx.MockTransport(response))
        async def admit(*args):return str(len(requests))
        async def finish(_,result):outcomes.append(result)
        model.set_attempt_accounting(admit,finish)
        try:
            result=await model.complete_json([{"role":"user","content":"Find supported options"}],schema,PURPOSE)
            assert json.loads(result.text)=={"options":["A"]}
        finally:await model.close()
    asyncio.run(run())
    assert len(requests)==2 and "$.options" in requests[1]["messages"][-1]["content"]
    assert outcomes[0]["status"]=="failed" and outcomes[0]["usage"]["completion_tokens"]==10
    assert outcomes[1]["status"]=="completed"


def test_structural_feedback_identifies_misplaced_fields(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    schema = {"type": "object", "additionalProperties": False, "required": ["values"], "properties": {
        "values": {"type": "object", "additionalProperties": False, "properties": {"activity": {"type": "string"}}},
        "details": {"type": "string"}}}
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        output = {"values": {"activity": "Practice", "details": "Use our equipment"}} if len(requests) == 1 else {
            "values": {"activity": "Practice"}, "details": "Use our equipment"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}]})
    async def run():
        model = CoordinatorModel([MODEL], transport=httpx.MockTransport(response))
        try:
            result = await model.complete_json([{"role": "user", "content": "Use our equipment"}], schema, {})
            assert json.loads(result.text)["details"] == "Use our equipment"
        finally:
            await model.close()
    asyncio.run(run())
    feedback = requests[1]["messages"][-1]["content"]
    assert "$.values" in feedback and "'details' was unexpected" in feedback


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
    from coordinator.app.model_client import MODELS
    assert events[0][1]["reservation_tokens"] > events[0][1]["request_bytes"] + MODELS[MODEL]["max_tokens"]
    assert events[1][1]["max_tokens"] == MODELS[MODEL]["max_tokens"]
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
    assert len(results) == 1 and results[0]["usage"]["completion_tokens"] == 4096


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


def test_rate_limit_waits_a_short_retry_after_and_cools_down_a_provider_asking_for_longer(monkeypatch):
    for provider in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(provider + "_BASE_URL", "https://model.invalid/v1")
        monkeypatch.setenv(provider + "_API_KEY", "test")
    fallback = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    sent, waits, finished = [], [], []
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr("coordinator.app.model_client.asyncio.sleep", sleep)

    def response(request):
        model = json.loads(request.content)["model"]
        sent.append(model)
        if model == MODEL and len(sent) <= 2:
            return httpx.Response(429, headers={"Retry-After": "3" if len(sent) == 1 else "120"})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 4}})

    async def run():
        client = CoordinatorModel([MODEL, fallback], transport=httpx.MockTransport(response), quota=AllowedQuota())

        async def admit(*args):
            return str(len(sent))

        async def finish(_, result):
            finished.append(result)

        client.set_attempt_accounting(admit, finish)
        try:
            await client.complete_json([{"role": "user", "content": "Check"}], SCHEMA, PURPOSE)
            await client.complete_json([{"role": "user", "content": "Check again"}], SCHEMA, PURPOSE)
        finally:
            await client.close()

    asyncio.run(run())
    assert waits == [3.0]
    assert sent == [MODEL, MODEL, fallback, fallback]
    refusals = [r for r in finished if r["status"] == "failed"]
    assert len(refusals) == 2 and all(r["refused"] and r["error"] == "http_429" and r["usage"] == {} for r in refusals)


def test_timeout_and_server_error_are_not_refusals(monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    finished = []

    def response(request):
        if not finished:
            return httpx.Response(503)
        raise httpx.ReadTimeout("provider did not respond", request=request)

    async def run():
        client = CoordinatorModel([MODEL], transport=httpx.MockTransport(response))

        async def admit(*args):
            return "attempt"

        async def finish(_, result):
            finished.append(result)

        client.set_attempt_accounting(admit, finish)
        try:
            with pytest.raises(ModelError):
                await client.complete_json([], SCHEMA, PURPOSE)
        finally:
            await client.close()

    asyncio.run(run())
    assert [(r["error"], r["status"], r["refused"]) for r in finished] == [
        ("http_503", "failed", False), ("timeout", "unknown", False)]
