"""The text-only plug-in over its real A2A app, with a fake model and no network.

    plugins/text-agent/.venv/Scripts/python -m pytest plugins/text-agent/tests
"""

import asyncio
import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_text_parts, new_data_part, new_text_part
from a2a.types import Message, Role, SendMessageConfiguration, SendMessageRequest, TaskState

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path.insert(0, str(PLUGIN))

import main  # noqa: E402

GROUPS, CHAT = "groups-key", "chat-key"
FIELDS = [{"name": "start", "type": "datetime", "description": "Start", "role": "window_start"},
          {"name": "end", "type": "datetime", "description": "End", "role": "window_end"},
          {"name": "option", "type": "string", "description": "Place"}]
EVALUATE = {"schema_version": "1", "message_id": "m1", "group_id": "g1", "type": "EvaluateProposal",
            "correlation_id": "m1", "proposal_id": "g1-v1", "proposal_version": 1, "purpose": "evaluate",
            "domain": "plan", "group_purpose": "Dinner", "fields": FIELDS,
            "terms": {"start": "2030-01-11T19:00:00-08:00", "end": "2030-01-11T21:00:00-08:00",
                      "option": "Steakhouse"}}
ANSWER = 'Erin cannot eat there. {"verdict": "objection", "reasons": [{"category": "hard_requirement", "field": "option"}]}'


@pytest.fixture
def state(tmp_path) -> Path:
    persona = ROOT / "data" / "personas" / "erin"
    shutil.copy(persona / "profile.json", tmp_path)
    shutil.copy(persona / "calendar.ics", tmp_path)
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": json.loads(
        (persona / "preferences.json").read_text(encoding="utf-8"))}))
    (tmp_path / "credentials.json").write_text(json.dumps({"coordinator_token": GROUPS, "chat_token": CHAT}))
    return tmp_path


class FakeModel:
    def __init__(self, reply: str = ANSWER):
        self.reply, self.calls = reply, []

    async def __call__(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        return self.reply


def make_app(state, model=None):
    return main.build_app({"persona": "erin", "data_dir": str(state), "a2a": {"public_url": "http://agent.test"},
                           "model": {}}, ask=model or FakeModel())


@pytest.mark.parametrize("key_env", ["NVIDIA_API_KEY", "ALT_NVIDIA_KEY"])
def test_text_model_reserves_shared_capacity_before_each_provider_send(monkeypatch, key_env):
    from shared.models.quota import QuotaTransport
    monkeypatch.setenv("ALT_MODEL_BASE", "https://integrate.api.nvidia.com/v1")
    monkeypatch.setenv("NVIDIA_API_KEY", "different-canonical-key")
    monkeypatch.setenv(key_env, "simulated-provider-key")

    class Quota:
        calls = 0

        async def allow(self, provider, *, credential=None):
            assert provider == "nvidia"
            assert credential == "simulated-provider-key"
            self.calls += 1
            return self.calls == 1

    quota, sent = Quota(), []

    def provider(request):
        sent.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Ready."}}]})

    monkeypatch.setattr(main, "RemoteQuota", lambda: quota)
    monkeypatch.setattr(main, "QuotaTransport", lambda name, admission:
        QuotaTransport(name, admission, httpx.MockTransport(provider)))

    async def scenario():
        ask = main.model_ask({"name": "openai/nvidia/model", "base_url_env": "ALT_MODEL_BASE", "key_env": key_env})
        assert await ask([{"role": "user", "content": "Check"}]) == "Ready."
        with pytest.raises(httpx.HTTPStatusError):
            await ask([{"role": "user", "content": "Check again"}])
    asyncio.run(scenario())
    assert quota.calls == 2 and len(sent) == 1


def test_alias_credential_cannot_dispatch_when_shared_quota_denies_every_call(monkeypatch):
    from shared.models.quota import QuotaTransport, quota_identity
    monkeypatch.setenv("ALT_MODEL_BASE", "https://integrate.api.nvidia.com/v1")
    monkeypatch.setenv("ALT_NVIDIA_KEY", "aliased-provider-key")
    identities, sent = [], []

    class Denied:
        async def allow(self, provider, *, credential=None):
            identities.append((provider, quota_identity(provider, credential)))
            return False

    def provider(request):
        sent.append(request)
        raise AssertionError("A denied request cannot reach the provider")

    monkeypatch.setattr(main, "RemoteQuota", Denied)
    monkeypatch.setattr(main, "QuotaTransport", lambda name, admission:
        QuotaTransport(name, admission, httpx.MockTransport(provider)))

    async def scenario():
        ask = main.model_ask({"name": "openai/unregistered-model", "base_url_env": "ALT_MODEL_BASE", "key_env": "ALT_NVIDIA_KEY"})
        with pytest.raises(httpx.HTTPStatusError):
            await ask([{"role": "user", "content": "Check"}])
    asyncio.run(scenario())
    assert identities == [("nvidia", quota_identity("nvidia", "aliased-provider-key"))] and sent == []


def http_client(app, key=None):
    headers = {"A2A-Version": "1.0", **({"Authorization": f"Bearer {key}"} if key else {})}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent.test", headers=headers)


async def send(app, key: str, parts, message_id="m1", context_id=None):
    async with http_client(app, key) as http:
        card = await A2ACardResolver(http, "http://agent.test").get_agent_card()
        async with await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http)) as client:
            message = Message(role=Role.ROLE_USER, message_id=message_id, parts=parts, context_id=context_id)
            async for event in client.send_message(SendMessageRequest(
                    message=message, configuration=SendMessageConfiguration(return_immediately=False))):
                if event.HasField("task"):
                    return event.task


def rpc(method: str, params: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def test_card_is_public_and_text_only(state):
    async def scenario():
        async with http_client(make_app(state)) as http:
            return await http.get("/.well-known/agent-card.json")

    response = asyncio.run(scenario())
    card = response.json()
    assert response.status_code == 200
    assert card["defaultInputModes"] == ["text/plain"] and card["defaultOutputModes"] == ["text/plain"]
    assert {s["id"] for s in card["skills"]} == {"check-plans", "chat"}


def test_wrong_or_missing_key_is_refused(state):
    async def scenario():
        out = []
        for key in (None, "wrong", GROUPS + "x"):
            async with http_client(make_app(state), key) as http:
                out.append((await http.post(main.RPC_PATH, json=rpc("GetTask", {"id": "nope"}))).status_code)
        return out

    assert asyncio.run(scenario()) == [401, 401, 401]


def test_get_task_for_a_missing_id_is_task_not_found_for_each_key(state):
    async def scenario():
        out = []
        for key in (GROUPS, CHAT):
            async with http_client(make_app(state), key) as http:
                response = await http.post(main.RPC_PATH, json=rpc("GetTask", {"id": "nope"}))
                out.append((response.status_code, response.json()))
        return out

    for status, body in asyncio.run(scenario()):
        assert status == 200 and body["error"]["code"] == -32001  # TaskNotFoundError


def test_groups_key_answers_evaluate_proposal_with_text_only(state):
    model = FakeModel()
    app = make_app(state, model)
    task = asyncio.run(send(app, GROUPS, [new_data_part(EVALUATE), new_text_part("Reply with a JSON object.")]))
    assert task.status.state == TaskState.TASK_STATE_COMPLETED
    [artifact] = task.artifacts
    assert get_data_parts(artifact.parts) == []
    answer = main.last_json_object(" ".join(get_text_parts(artifact.parts)))
    assert answer == {"verdict": "objection", "reasons": [{"category": "hard_requirement", "field": "option"}]}
    [call] = model.calls
    assert "Steakhouse" in call[1]["content"] and "Work" in call[0]["content"]  # terms and calendar near the window


def test_unreadable_model_reply_is_corrected_twice_then_fails_the_task(state):
    model = FakeModel("I think it is fine.")
    task = asyncio.run(send(make_app(state, model), GROUPS, [new_data_part(EVALUATE)]))
    assert task.status.state == TaskState.TASK_STATE_FAILED and not task.artifacts
    assert len(model.calls) == 3
    assert model.calls[1][2] == {"role": "assistant", "content": "I think it is fine."}
    assert "no valid JSON object" in model.calls[1][3]["content"] and len(model.calls[2]) == 4


@pytest.mark.parametrize("reply", [
    'Fine. {"verdict": "acceptable", "reasons": []}',
    'An unrelated requirement applies. {"verdict": "objection", "reasons": '
    '[{"category": "hard_requirement", "field": "option"}]}',
    'Both. {"verdict": "objection", "reasons": [{"category": "schedule_conflict", "field": "start"}, '
    '{"category": "hard_requirement", "field": "option"}]}',
])
def test_a_busy_event_in_the_window_is_an_objection_whatever_the_model_says(state, reply):
    monday_class = {**EVALUATE, "terms": {"start": "2030-01-07T18:30:00-08:00", "end": "2030-01-07T20:30:00-08:00",
                                          "option": "Green Table"}}
    model = FakeModel(reply)
    task = asyncio.run(send(make_app(state, model), GROUPS, [new_data_part(monday_class)]))
    answer = main.last_json_object(" ".join(get_text_parts(task.artifacts[0].parts)))
    assert answer == {"verdict": "objection", "reasons": [{"category": "schedule_conflict", "field": "start"}]}
    assert "Monday 2030-01-07 18:30" in model.calls[0][1]["content"]


def test_groups_key_refuses_chat_and_other_messages(state):
    model = FakeModel()
    app = make_app(state, model)
    chat = asyncio.run(send(app, GROUPS, [new_text_part("What is on my calendar?")]))
    context = asyncio.run(send(app, GROUPS, [new_data_part({
        "schema_version": "1", "message_id": "q1", "group_id": "g1", "type": "RequestContext",
        "correlation_id": "q1", "item": "limit", "field": "option"})]))
    assert chat.status.state == context.status.state == TaskState.TASK_STATE_REJECTED
    assert model.calls == []


def test_chat_key_replies_in_text_keeps_one_history_per_context_and_refuses_data(state):
    model = FakeModel("You work Tuesday to Saturday.")
    app = make_app(state, model)
    first = asyncio.run(send(app, CHAT, [new_text_part("When do I work?")], "c1", "ctx-a"))
    asyncio.run(send(app, CHAT, [new_text_part("And Sunday?")], "c2", "ctx-a"))
    asyncio.run(send(app, CHAT, [new_text_part("Hello")], "c3", "ctx-b"))
    retry = asyncio.run(send(app, CHAT, [new_text_part("When do I work?")], "c1", "ctx-a"))
    assert first.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_text_parts(first.artifacts[0].parts) == ["You work Tuesday to Saturday."]
    assert [len(call) for call in model.calls] == [2, 4, 2]  # a retry of c1 makes no new model call
    assert retry.status.state == TaskState.TASK_STATE_COMPLETED
    evaluate = asyncio.run(send(app, CHAT, [new_data_part(EVALUATE)], "c4"))
    assert evaluate.status.state == TaskState.TASK_STATE_REJECTED and len(model.calls) == 3


def test_a_chat_task_is_invisible_to_the_groups_key(state):
    app = make_app(state)
    task = asyncio.run(send(app, CHAT, [new_text_part("Hi")]))

    async def fetch(key):
        async with http_client(app, key) as http:
            return (await http.post(main.RPC_PATH, json=rpc("GetTask", {"id": task.id}))).json()

    assert "result" in asyncio.run(fetch(CHAT))
    assert asyncio.run(fetch(GROUPS))["error"]["code"] == -32001


def plan_agreed(group_id: str, version: int, start: str, end: str) -> dict:
    return {"schema_version": "1", "message_id": f"n-{group_id}-{version}", "group_id": group_id, "type": "PlanAgreed",
            "correlation_id": f"n-{group_id}-{version}", "proposal_id": f"{group_id}-v{version}",
            "proposal_version": version, "title": "Brunch", "fields": FIELDS,
            "terms": {"start": start, "end": end, "option": "Cafe"}}


def test_an_agreed_plan_is_busy_for_other_groups_but_not_its_own(state):
    model = FakeModel('Fine. {"verdict": "acceptable", "reasons": []}')
    app = make_app(state, model)
    start, end = EVALUATE["terms"]["start"], EVALUATE["terms"]["end"]

    def answer(task):
        return main.last_json_object(" ".join(get_text_parts(task.artifacts[0].parts)))

    recorded = asyncio.run(send(app, GROUPS, [new_data_part(plan_agreed("g2", 1, start, end))], "n1"))
    other = asyncio.run(send(app, GROUPS, [new_data_part(EVALUATE)], "m1"))
    own = asyncio.run(send(app, GROUPS, [new_data_part({**EVALUATE, "group_id": "g2", "message_id": "m2"})], "m2"))
    assert recorded.status.state == TaskState.TASK_STATE_COMPLETED
    assert answer(other) == {"verdict": "objection", "reasons": [{"category": "schedule_conflict", "field": "start"}]}
    assert "Brunch (agreed plan)" in model.calls[0][0]["content"]
    assert answer(own) == {"verdict": "acceptable", "reasons": []}
    assert "Brunch" not in model.calls[1][0]["content"]
    moved = asyncio.run(send(app, GROUPS, [new_data_part(plan_agreed("g2", 2, "2030-01-12T09:00:00-08:00",
                                                                         "2030-01-12T10:00:00-08:00"))], "n2"))
    again = asyncio.run(send(app, GROUPS, [new_data_part({**EVALUATE, "message_id": "m3"})], "m3"))
    assert moved.status.state == TaskState.TASK_STATE_COMPLETED
    assert answer(again) == {"verdict": "acceptable", "reasons": []}  # the later agreement replaced the earlier time
