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

FIELDS = json.loads((ROOT / "domains" / "study-session.json").read_text())["proposal_fields"]
OPTIONS = {o["id"]: o["terms"] for o in json.loads(
    (ROOT / "evals" / "scenarios" / "study-session-four-members.json").read_text())["cases"]}
OPTIONS["tue-in-person-tutor"] = {**OPTIONS["tue-in-person"], "fee_per_person_usd": 30}


@pytest.fixture
def state(tmp_path) -> Path:
    persona = ROOT / "data" / "personas" / "dave"
    shutil.copy(persona / "profile.json", tmp_path)
    shutil.copy(persona / "calendar.ics", tmp_path)  # anchor week, like the scenario's options
    (tmp_path / "preferences.json").write_text(json.dumps(
        {"revision": 1, "preferences": json.loads((persona / "preferences.json").read_text())}))
    (tmp_path / "credentials.json").write_text(json.dumps({"coordinator_token": "token"}))
    (tmp_path / "grants.json").write_text(json.dumps({"g1": {"revision": 1, "domain": "study-session",
                                                        "operations": ["verdict"]}}))
    return tmp_path


def evaluate(option: str) -> dict:
    return {"schema_version": "1", "message_id": "m1", "group_id": "g1", "type": "EvaluateProposal",
            "correlation_id": "m1", "proposal_id": "g1-v1", "proposal_version": 1, "purpose": "evaluate",
            "domain": "study-session", "group_purpose": "Study", "fields": FIELDS, "terms": OPTIONS[option]}


def test_hard_requirements_override_the_model(state):
    records = OwnerRecords(state)
    result = reconcile(records, evaluate("tue-in-person-tutor"), {"verdict": "acceptable", "reasons": []})
    assert result["verdict"] == "objection" and result["reasons"] == [
        {"category": "hard_requirement", "field": "format"}, {"category": "hard_requirement", "field": "fee_per_person_usd"}]
    result = reconcile(records, evaluate("tue-video"), {"verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "format"}, {"category": "schedule_conflict"}]})
    assert (result["verdict"], result["reasons"]) == ("acceptable", [])


def test_unknown_price_is_not_a_known_budget_failure_and_does_not_hide_other_objections(state):
    records = OwnerRecords(state)
    req = evaluate("tue-video")
    req["terms"] = {**req["terms"], "fee_per_person_usd": None}
    for verdict in ("acceptable", "objection"):
        result = reconcile(records, req, {"verdict": verdict, "reasons": [
            {"category": "hard_requirement", "field": "fee_per_person_usd"}]})
        assert result["verdict"] == "unknown"
        assert result["reasons"] == [{"category": "missing_information", "field": "fee_per_person_usd"}]
    req["terms"]["format"] = "in_person"
    result = reconcile(records, req, {"verdict": "acceptable", "reasons": []})
    assert result["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "format"} in result["reasons"]


class ScriptedEvaluator:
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
                                   "field": "format"})
        other_group = await send(app, {**evaluate("tue-video"), "group_id": "g2", "message_id": "m2"})
        wrong_type = await send(app, {**evaluate("tue-video"), "domain": "dinner", "message_id": "m3"})
        incomplete = evaluate("tue-video")
        incomplete["terms"] = {k: v for k, v in incomplete["terms"].items() if k != "fee_per_person_usd"}
        missing_term = await send(app, {**incomplete, "message_id": "m4"})
        pending = evaluate("tue-video")
        pending["terms"] = {**pending["terms"], "fee_per_person_usd": None}
        unknown_amount = await send(app, {**pending, "message_id": "m5"})
        return unauthenticated, evaluated, context, other_group, wrong_type, missing_term, unknown_amount

    unauthenticated, evaluated, context, other_group, wrong_type, missing_term, unknown_amount = asyncio.run(scenario())
    assert unauthenticated.status_code == 401
    assert evaluated.status.state == TaskState.TASK_STATE_COMPLETED
    evaluation = get_data_parts(evaluated.artifacts[0].parts)[0]
    assert main.errors("evaluation.schema.json", evaluation) == []
    # The grant permits the verdict only, so the reasons are not disclosed.
    assert (evaluation["verdict"], evaluation["reasons"], evaluation["correlation_id"]) == ("objection", [], "m1")
    assert context.status.state == TaskState.TASK_STATE_REJECTED
    assert other_group.status.state == TaskState.TASK_STATE_REJECTED and not other_group.artifacts
    assert wrong_type.status.state == TaskState.TASK_STATE_REJECTED and not wrong_type.artifacts
    assert missing_term.status.state == TaskState.TASK_STATE_REJECTED and not missing_term.artifacts
    assert unknown_amount.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_data_parts(unknown_amount.artifacts[0].parts)[0]["verdict"] == "unknown"


def test_rules_of_another_group_type_are_not_applied(state):
    prefs = json.loads((state / "preferences.json").read_text())
    prefs["preferences"].append({"id": "dinner-cap", "kind": "hard", "source": "explicit", "text": "Dinner under $5",
                                 "domain": "dinner", "field": "fee_per_person_usd", "op": "<=", "value": 5})
    (state / "preferences.json").write_text(json.dumps(prefs))
    result = reconcile(OwnerRecords(state), evaluate("tue-video"), {"verdict": "acceptable", "reasons": []})
    assert (result["verdict"], result["reasons"]) == ("acceptable", [])


def test_owner_sign_in_is_limited_and_redirect_keeps_the_query():
    from fastapi.testclient import TestClient
    from owner_app import SIGN_IN_LIMIT, build_owner_app

    app = build_owner_app("Dave", "dave", "http://dave.localhost:9204",
                          {"owner_password": "dave", "session_secret": "test-secret"}, None)
    client = TestClient(app, base_url="http://dave.localhost:9204")
    moved = client.get("/?group=one", headers={"Host": "127.0.0.1:9204"}, follow_redirects=False)
    assert moved.headers["location"] == "http://dave.localhost:9204/?group=one"
    for _ in range(SIGN_IN_LIMIT):
        assert client.post("/api/session", json={"password": "wrong"}).status_code == 401
    response = client.post("/api/session", json={"password": "dave"})
    assert response.status_code == 429 and response.headers["Retry-After"] == "60"
