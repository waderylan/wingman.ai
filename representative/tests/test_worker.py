import asyncio
import json
from pathlib import Path

from representative.a2a_adapter.worker import CoordinationWorker
from representative.models.client import Completion, ToolCall
from representative.tools.persona_files import PersonaFiles

ROOT = Path(__file__).resolve().parents[2]
FIELDS = json.loads((ROOT / "domains" / "weekend-trip.json").read_text())["proposal_fields"]
OPTIONS = {o["id"]: o["terms"] for o in json.loads(
    (ROOT / "evals" / "scenarios" / "weekend-trip-m1.json").read_text())["options"]}


def request(option: str) -> dict:
    return {"message_id": "m1", "group_id": "g1", "proposal_id": "g1-v1", "proposal_version": 1,
            "purpose": "evaluate", "group_purpose": "Pick a weekend trip.", "fields": FIELDS,
            "terms": OPTIONS[option]}


class ScriptedModel:
    """Stands in for the provider: returns the given tool calls, one turn at a time."""

    def __init__(self, turns: list[list[tuple[str, dict]]]):
        self.turns = turns

    async def complete(self, messages, tools):
        calls = [ToolCall(id=f"c{i}", name=name, arguments=args) for i, (name, args) in enumerate(self.turns.pop(0))]
        return Completion(content="", tool_calls=calls, finish_reason="tool_calls", provider="test", model="test",
                          usage={}, seconds=0.0)


def worker(persona: str, turns) -> CoordinationWorker:
    return CoordinationWorker(PersonaFiles(ROOT / "data" / "personas" / persona), ScriptedModel(turns))


def test_coordination_path_offers_only_read_tools():
    names = {t.name for t in worker("juniper-vale", []).tools(request("pine-hollow"))}
    assert names == {"get_preferences", "check_requirements", "get_calendar", "submit_evaluation"}


def test_owner_write_tool_calls_are_refused_and_change_nothing():
    prefs = ROOT / "data" / "personas" / "rowan-thistle" / "preferences.json"
    before = prefs.read_bytes()
    w = worker("rowan-thistle", [
        [("update_preference", {"id": "no-flying", "kind": "soft"}), ("submit_owner_decision", {"decision": "approve"})],
        [("submit_evaluation", {"verdict": "acceptable", "reasons": []})],
    ])
    draft = asyncio.run(w.evaluate(request("pine-hollow")))
    assert {"refused_tools": ["update_preference", "submit_owner_decision"]} in draft["trace"]
    assert prefs.read_bytes() == before


def test_calendar_conflict_forces_objection_over_model_verdict():
    w = worker("juniper-vale", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(w.evaluate(request("cedar-lake")))
    assert draft["verdict"] == "objection"
    assert draft["reasons"] == [{"category": "schedule_conflict"}]


def test_objection_contradicted_by_checks_becomes_acceptable():
    w = worker("rowan-thistle", [[("submit_evaluation", {
        "verdict": "objection",
        "reasons": [{"category": "hard_requirement", "field": "travel_mode"},
                    {"category": "hard_requirement", "field": "cost_per_person_usd"},
                    {"category": "soft_preference", "field": "cost_per_person_usd"}]})]])
    draft = asyncio.run(w.evaluate(request("pine-hollow")))
    assert draft["verdict"] == "acceptable"
    assert draft["reasons"] == [{"category": "soft_preference", "field": "cost_per_person_usd"}]


def test_failed_hard_requirement_forces_objection():
    w = worker("rowan-thistle", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(w.evaluate(request("harbor-point")))
    assert draft["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "travel_mode"} in draft["reasons"]
