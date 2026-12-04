"""The plug-in's side of the participant contract, over its real A2A app, with no model calls.

    plugins/adk-agent/.venv/Scripts/python -m pytest plugins/adk-agent/tests
"""

import asyncio
import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, new_data_part
from a2a.types import Message, Role, SendMessageConfiguration, SendMessageRequest, TaskState

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path.insert(0, str(PLUGIN))

import main  # noqa: E402
from evaluator import OwnerRecords, reconcile  # noqa: E402

from schemas.proposals import domains
from schemas.preferences import judgment_key
FIELDS = domains()["plan"]["proposal_fields"]
BASE = {"activity": "Study together", "start": "2030-01-08T18:00:00-08:00", "end": "2030-01-08T20:00:00-08:00",
        "spending_scope": "spending_required", "cost_per_person_usd": 20}
OPTIONS = {"tue-video": {**BASE, "option": "Video call", "plan": "Study by video call."},
           "tue-in-person": {**BASE, "option": "Campus room", "plan": "Study together on campus."},
           "tue-in-person-tutor": {**BASE, "option": "Campus room", "plan": "Study on campus with a tutor.", "cost_per_person_usd": 30}}
PREFERENCES = [{"id": "remote-only", "kind": "hard", "source": "explicit", "text": "Do not select Campus room",
                "field": "option", "op": "!=", "value": "Campus room"},
               {"id": "fee-limit", "kind": "hard", "source": "explicit", "text": "At most $25 per person",
                "field": "cost_per_person_usd", "op": "<=", "value": 25}]


@pytest.fixture(autouse=True)
def no_chat_model(monkeypatch):
    monkeypatch.setattr(main, "build_model", lambda config: "unused-chat-model")


@pytest.fixture
def state(tmp_path) -> Path:
    persona = ROOT / "data" / "personas" / "dave"
    shutil.copy(persona / "profile.json", tmp_path)
    shutil.copy(persona / "calendar.ics", tmp_path)  # anchor week, like the scenario's options
    (tmp_path / "preferences.json").write_text(json.dumps(
        {"revision": 1, "preferences": PREFERENCES}))
    (tmp_path / "credentials.json").write_text(json.dumps({"coordinator_token": "token", "chat_token": "chat"}))
    return tmp_path


def evaluate(option: str) -> dict:
    return {"schema_version": "1", "message_id": "m1", "group_id": "g1", "type": "EvaluateProposal",
            "correlation_id": "m1", "proposal_id": "g1-v1", "proposal_version": 1, "purpose": "evaluate",
            "domain": "plan", "group_purpose": "Study", "fields": FIELDS, "terms": OPTIONS[option]}


def test_hard_requirements_override_the_model(state):
    records = OwnerRecords(state)
    result = reconcile(records, evaluate("tue-in-person-tutor"), {"verdict": "acceptable", "reasons": []})
    assert result["verdict"] == "objection" and result["reasons"] == [
        {"category": "hard_requirement", "field": "option"}, {"category": "hard_requirement", "field": "cost_per_person_usd"}]
    result = reconcile(records, evaluate("tue-video"), {"verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "option"}, {"category": "schedule_conflict"}]})
    assert (result["verdict"], result["reasons"]) == ("acceptable", [])


def test_unknown_price_is_not_a_known_budget_failure_and_does_not_hide_other_objections(state):
    records = OwnerRecords(state)
    req = evaluate("tue-video")
    req["terms"] = {**req["terms"], "cost_per_person_usd": None}
    for verdict in ("acceptable", "objection"):
        result = reconcile(records, req, {"verdict": verdict, "reasons": [
            {"category": "hard_requirement", "field": "cost_per_person_usd"}]})
        assert result["verdict"] == "unknown"
        assert result["reasons"] == [{"category": "missing_information", "field": "cost_per_person_usd"}]
    req["terms"]["option"] = "Campus room"
    result = reconcile(records, req, {"verdict": "acceptable", "reasons": []})
    assert result["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "option"} in result["reasons"]


class ScriptedEvaluator:
    model = None
    def __init__(self, records):
        self.records = records

    async def evaluate(self, request):
        return {**reconcile(self.records, request, {"verdict": "acceptable", "reasons": []}), "model_calls": 0,
                "tokens": 0}


async def send(app, payload: dict, token: str = "token"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://plugin.test",
                                 headers={"Authorization": f"Bearer {token}"}) as http:
        card = await A2ACardResolver(http, "http://plugin.test").get_agent_card()
        async with await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http)) as client:
            message = Message(role=Role.ROLE_USER, message_id=payload["message_id"], parts=[new_data_part(payload)])
            async for event in client.send_message(SendMessageRequest(
                    message=message, configuration=SendMessageConfiguration(return_immediately=False))):
                if event.HasField("task"):
                    return event.task


def test_a2a_boundary_follows_the_contract(state, monkeypatch):
    monkeypatch.setattr(main, "Evaluator", lambda records, model: ScriptedEvaluator(records))
    app = main.build_app({"data_dir": str(state), "a2a": {"public_url": "http://plugin.test"}, "model": {}})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://plugin.test") as http:
            unauthenticated = await http.post(main.RPC_PATH, json={})
        evaluated = await send(app, evaluate("tue-in-person-tutor"))
        context = await send(app, {"schema_version": "1", "message_id": "q1", "group_id": "g1",
                                   "type": "RequestContext", "correlation_id": "q1", "item": "limit",
                                   "field": "option"})
        other_group = await send(app, {**evaluate("tue-video"), "group_id": "g2", "message_id": "m2"})
        wrong_type = await send(app, {**evaluate("tue-video"), "domain": "dinner", "message_id": "m3"})
        incomplete = evaluate("tue-video")
        incomplete["terms"] = {k: v for k, v in incomplete["terms"].items() if k != "cost_per_person_usd"}
        missing_term = await send(app, {**incomplete, "message_id": "m4"})
        pending = evaluate("tue-video")
        pending["terms"] = {**pending["terms"], "cost_per_person_usd": None}
        unknown_amount = await send(app, {**pending, "message_id": "m5"})
        return unauthenticated, evaluated, context, other_group, wrong_type, missing_term, unknown_amount

    unauthenticated, evaluated, context, other_group, wrong_type, missing_term, unknown_amount = asyncio.run(scenario())
    assert unauthenticated.status_code == 401
    assert evaluated.status.state == TaskState.TASK_STATE_COMPLETED
    evaluation = get_data_parts(evaluated.artifacts[0].parts)[0]
    assert main.errors("evaluation.schema.json", evaluation) == []
    assert (evaluation["verdict"], evaluation["correlation_id"]) == ("objection", "m1")
    assert {r["category"] for r in evaluation["reasons"]} == {"hard_requirement"}
    assert context.status.state == TaskState.TASK_STATE_REJECTED
    assert other_group.status.state == TaskState.TASK_STATE_COMPLETED
    assert wrong_type.status.state == TaskState.TASK_STATE_REJECTED and not wrong_type.artifacts
    assert missing_term.status.state == TaskState.TASK_STATE_REJECTED and not missing_term.artifacts
    assert unknown_amount.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_data_parts(unknown_amount.artifacts[0].parts)[0]["verdict"] == "unknown"


def test_scoped_rule_does_not_apply_without_a_checked_private_judgment(state):
    rule = {"id": "special-cap", "kind": "hard", "source": "explicit", "text": "Pool games under $5",
            "scope": "Playing pool", "field": "cost_per_person_usd", "op": "<=", "value": 5}
    (state / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": [rule]}))
    records, request = OwnerRecords(state), evaluate("tue-video")
    assert reconcile(records, request, {"verdict": "acceptable", "reasons": []})["verdict"] == "unknown"
    answer = {"verdict": "acceptable", "reasons": [], "_rule_judgment_key": judgment_key([rule], request),
              "_rule_assessments": [{"preference_id": "special-cap", "applies": False, "resolution": "checked",
                "violates": False, "comparison": "This is a study session rather than a game of pool", "owner_question": "", "field": "cost_per_person_usd"}]}
    assert reconcile(records, request, answer)["verdict"] == "acceptable"
    answer["_rule_assessments"][0]["applies"] = True
    assert reconcile(records, request, answer)["verdict"] == "objection"


def test_numeric_probes_ignore_generated_prose_and_survive_restart(state, monkeypatch):
    calls = []

    class CountingEvaluator(ScriptedEvaluator):
        async def evaluate(self, request):
            calls.append(request["message_id"])
            return await super().evaluate(request)

    monkeypatch.setattr(main, "Evaluator", lambda records, model: CountingEvaluator(records))
    config = {"data_dir": str(state), "a2a": {"public_url": "http://plugin.test"}, "model": {}}
    app = main.build_app(config)

    async def scenario():
        for price in (10, 20, 30):
            request = evaluate("tue-video")
            request.update(message_id=f"price-{price}", correlation_id=f"price-{price}")
            request["terms"] = {**request["terms"], "cost_per_person_usd": price, "plan": f"Study arrangement {price}"}
            assert (await send(app, request)).status.state == TaskState.TASK_STATE_COMPLETED
        restarted = main.build_app(config)
        request = evaluate("tue-video")
        request.update(message_id="price-40", correlation_id="price-40")
        request["terms"] = {**request["terms"], "cost_per_person_usd": 40, "plan": "A fresh description"}
        assert (await send(restarted, request)).status.state == TaskState.TASK_STATE_REJECTED
        request = evaluate("tue-video")
        request.update(message_id="price-20", correlation_id="price-20")
        request["terms"] = {**request["terms"], "cost_per_person_usd": 20, "plan": "Study arrangement 20"}
        assert (await send(restarted, request)).status.state == TaskState.TASK_STATE_COMPLETED
        request["terms"]["cost_per_person_usd"] = 21
        assert (await send(restarted, request)).status.state == TaskState.TASK_STATE_REJECTED

    asyncio.run(scenario())
    assert calls == ["price-10", "price-20", "price-30"]


def test_changed_context_and_sharing_fail_stale_transport_replays(state, monkeypatch):
    calls = []

    class CountingEvaluator(ScriptedEvaluator):
        async def evaluate(self, request):
            calls.append(request["message_id"])
            return await super().evaluate(request)

    monkeypatch.setattr(main, "Evaluator", lambda records, model: CountingEvaluator(records))
    app = main.build_app({"data_dir": str(state), "a2a": {"public_url": "http://plugin.test"}, "model": {}})

    async def scenario():
        request = evaluate("tue-video")
        assert (await send(app, request)).status.state == TaskState.TASK_STATE_COMPLETED
        preferences = json.loads((state / "preferences.json").read_text())
        (state / "preferences.json").write_text(json.dumps({**preferences, "revision": 2}))
        assert (await send(app, request)).status.state == TaskState.TASK_STATE_FAILED
        request = {**request, "message_id": "fresh-2", "correlation_id": "fresh-2"}
        assert (await send(app, request)).status.state == TaskState.TASK_STATE_COMPLETED

    asyncio.run(scenario())
    assert calls == ["m1", "fresh-2"]


def test_a_free_plan_has_no_missing_cost(state):
    records = OwnerRecords(state)
    request = evaluate("tue-video")
    request["terms"] = {**request["terms"], "spending_scope": "no_required_spending", "cost_per_person_usd": 0}
    result = reconcile(records, request, {"verdict": "unknown", "reasons": [
        {"category": "missing_information", "field": "cost_per_person_usd"}]})
    assert not any(r.get("field") == "cost_per_person_usd" for r in result["reasons"])
    assert [c["status"] for c in result["rule_checks"] if c["preference_id"] == "fee-limit"] == ["met"]



def plan_agreed(group_id: str, version: int, terms: dict) -> dict:
    return {"schema_version": "1", "message_id": f"n-{group_id}-{version}", "group_id": group_id, "type": "PlanAgreed",
            "correlation_id": f"n-{group_id}-{version}", "proposal_id": f"{group_id}-v{version}",
            "proposal_version": version, "title": "Study night", "fields": FIELDS, "terms": terms}


def test_an_agreed_plan_is_busy_for_other_groups_but_not_its_own(state, monkeypatch):
    monkeypatch.setattr(main, "Evaluator", lambda records, model: ScriptedEvaluator(records))
    app = main.build_app({"data_dir": str(state), "a2a": {"public_url": "http://plugin.test"}, "model": {}})

    def verdict(task):
        return get_data_parts(task.artifacts[0].parts)[0]

    async def scenario():
        recorded = await send(app, plan_agreed("g2", 1, OPTIONS["tue-video"]))
        other = await send(app, evaluate("tue-video"))
        own = await send(app, {**evaluate("tue-video"), "group_id": "g2", "message_id": "m2", "correlation_id": "m2"})
        moved = {**OPTIONS["tue-video"], "start": "2030-01-09T18:00:00-08:00", "end": "2030-01-09T20:00:00-08:00"}
        replaced = await send(app, plan_agreed("g2", 2, moved))
        again = await send(app, {**evaluate("tue-video"), "message_id": "m3", "correlation_id": "m3"})
        return recorded, other, own, replaced, again

    recorded, other, own, replaced, again = asyncio.run(scenario())
    assert recorded.status.state == replaced.status.state == TaskState.TASK_STATE_COMPLETED
    assert (verdict(other)["verdict"], verdict(other)["reasons"]) == ("objection", [{"category": "schedule_conflict"}])
    assert verdict(own)["verdict"] == "acceptable"
    assert verdict(again)["verdict"] == "acceptable"  # the later agreement for g2 replaced the earlier time
    assert list(json.loads((state / "agreed_plans.json").read_text())) == ["g2"]
