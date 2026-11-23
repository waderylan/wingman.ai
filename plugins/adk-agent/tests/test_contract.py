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
    (ROOT / "evals" / "scenarios" / "study-session-m4.json").read_text())["options"]}


@pytest.fixture
def state(tmp_path) -> Path:
    persona = ROOT / "data" / "personas" / "dave"
    shutil.copy(persona / "profile.json", tmp_path)
    shutil.copy(persona / "calendar.ics", tmp_path)  # anchor week, like the scenario's options
    (tmp_path / "preferences.json").write_text(json.dumps(
        {"revision": 1, "preferences": json.loads((persona / "preferences.json").read_text())}))
    (tmp_path / "credentials.json").write_text(json.dumps({"coordinator_token": "token"}))
    (tmp_path / "grants.json").write_text(json.dumps({"g1": {"revision": 1, "operations": ["verdict"]}}))
    return tmp_path


def evaluate(option: str) -> dict:
    return {"schema_version": "1", "message_id": "m1", "group_id": "g1", "type": "EvaluateProposal",
            "correlation_id": "m1", "proposal_id": "g1-v1", "proposal_version": 1, "purpose": "evaluate",
            "group_purpose": "Study", "fields": FIELDS, "terms": OPTIONS[option]}


def test_hard_requirements_override_the_model(state):
    records = OwnerRecords(state)
    result = reconcile(records, evaluate("tue-library-tutor"), {"verdict": "acceptable", "reasons": []})
    assert result["verdict"] == "objection" and result["reasons"] == [
        {"category": "hard_requirement", "field": "format"}, {"category": "hard_requirement", "field": "fee_per_person_usd"}]
    result = reconcile(records, evaluate("tue-video"), {"verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "format"}, {"category": "schedule_conflict"}]})
    assert (result["verdict"], result["reasons"]) == ("acceptable", [])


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
        evaluated = await send(app, evaluate("tue-library-tutor"))
        context = await send(app, {"schema_version": "1", "message_id": "q1", "group_id": "g1",
                                   "type": "RequestContext", "correlation_id": "q1", "item": "limit",
                                   "field": "format"})
        other_group = await send(app, {**evaluate("tue-video"), "group_id": "g2", "message_id": "m2"})
        return unauthenticated, evaluated, context, other_group

    unauthenticated, evaluated, context, other_group = asyncio.run(scenario())
    assert unauthenticated.status_code == 401
    assert evaluated.status.state == TaskState.TASK_STATE_COMPLETED
    evaluation = get_data_parts(evaluated.artifacts[0].parts)[0]
    assert main.errors("evaluation.schema.json", evaluation) == []
    # The grant permits the verdict only, so the reasons are not disclosed.
    assert (evaluation["verdict"], evaluation["reasons"], evaluation["correlation_id"]) == ("objection", [], "m1")
    assert context.status.state == TaskState.TASK_STATE_REJECTED
    assert other_group.status.state == TaskState.TASK_STATE_REJECTED and not other_group.artifacts
