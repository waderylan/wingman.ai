import asyncio
import json
from pathlib import Path

import icalendar
from langgraph.checkpoint.memory import InMemorySaver

from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_writes import OwnerWrites
from representative.models.client import Completion, ToolCall
from representative.tools.persona_files import PersonaFiles
from representative.tools.personal_context import NextcloudContext

ROOT = Path(__file__).resolve().parents[2]
FIELDS = json.loads((ROOT / "domains" / "weekend-trip.json").read_text())["proposal_fields"]
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}
OPTIONS = {o["id"]: o["terms"] for o in json.loads(
    (ROOT / "evals" / "scenarios" / "weekend-trip-calendar-conflict.json").read_text())["cases"]}


def request(option: str) -> dict:
    return {"message_id": "m1", "group_id": "g1", "proposal_id": "g1-v1", "proposal_version": 1,
            "purpose": "evaluate", "domain": "weekend-trip", "group_purpose": "Trip: Weekend away", "fields": FIELDS,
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
    names = {t.name for t in worker("alice", []).tools(request("pine-hollow"))}
    assert names == {"get_preferences", "check_requirements", "get_calendar", "submit_evaluation"}


def test_owner_write_tool_calls_are_refused_and_change_nothing():
    prefs = ROOT / "data" / "personas" / "bob" / "preferences.json"
    before = prefs.read_bytes()
    w = worker("bob", [
        [("update_preference", {"id": "no-flying", "kind": "soft"}), ("submit_owner_decision", {"decision": "approve"})],
        [("submit_evaluation", {"verdict": "acceptable", "reasons": []})],
    ])
    draft = asyncio.run(w.evaluate(request("pine-hollow")))
    assert {"refused_tools": ["update_preference", "submit_owner_decision"]} in draft["trace"]
    assert prefs.read_bytes() == before


def test_calendar_conflict_forces_objection_over_model_verdict():
    w = worker("alice", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(w.evaluate(request("cedar-lake")))
    assert draft["verdict"] == "objection"
    assert draft["reasons"] == [{"category": "schedule_conflict"}]


def test_objection_contradicted_by_checks_becomes_acceptable():
    w = worker("bob", [[("submit_evaluation", {
        "verdict": "objection",
        "reasons": [{"category": "hard_requirement", "field": "travel_mode"},
                    {"category": "hard_requirement", "field": "cost_per_person_usd"},
                    {"category": "soft_preference", "field": "cost_per_person_usd"}]})]])
    draft = asyncio.run(w.evaluate(request("pine-hollow")))
    assert draft["verdict"] == "acceptable"
    assert draft["reasons"] == [{"category": "soft_preference", "field": "cost_per_person_usd"}]


def test_a_tentative_event_is_a_soft_conflict_not_an_objection():
    sunday = {**OPTIONS["cedar-lake"], "start": "2030-01-13T09:30:00-08:00", "end": "2030-01-13T10:30:00-08:00"}
    w = worker("alice", [[("submit_evaluation", {"verdict": "objection",
                                                 "reasons": [{"category": "schedule_conflict"}]})]])
    draft = asyncio.run(w.evaluate({**request("cedar-lake"), "terms": sunday}))  # Sunday call, marked tentative
    assert draft["verdict"] == "acceptable" and draft["reasons"] == [{"category": "tentative_conflict"}]


def test_rules_of_another_group_type_are_not_applied():
    dinner = DOMAINS["dinner"]["proposal_fields"]
    terms = {"venue": "Ember Grill", "start": "2030-01-11T18:00:00-08:00", "end": "2030-01-11T19:30:00-08:00",
             "cost_per_person_usd": 450}
    dinner_request = {**request("cedar-lake"), "domain": "dinner", "fields": dinner, "terms": terms}
    alice = worker("alice", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    assert asyncio.run(alice.evaluate(dinner_request))["verdict"] == "acceptable"  # her $400 cap is for trips
    bob = worker("bob", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(bob.evaluate(dinner_request))  # his $40 dinner cap applies
    assert draft["verdict"] == "objection" and draft["reasons"] == [{"category": "hard_requirement",
                                                                     "field": "cost_per_person_usd"}]


def test_failed_hard_requirement_forces_objection():
    w = worker("bob", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(w.evaluate(request("harbor-point")))
    assert draft["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "travel_mode"} in draft["reasons"]


class PersonaCalendar:
    """Stands in for the Nextcloud calendar reader with the persona's own calendar."""

    def __init__(self, persona: str):
        self.ics = icalendar.Calendar.from_ical((ROOT / "data" / "personas" / persona / "calendar.ics").read_bytes())

    def calendar(self):
        return self.ics

    def ctag(self):
        return "ctag-1"


def owner_write_tools(context) -> set[str]:
    writes = OwnerWrites(calendar=None, notes=None, preferences_path=None, domains=DOMAINS, notifier=None,
                         checkpointer=InMemorySaver())
    chat = OwnerChat(context, writes, model=None, transcript_path=None)
    return {t.name for t in chat.tools("turn", "", [])} - {"get_calendar", "get_rules", "list_notes", "read_note"}


def test_worker_on_nextcloud_context_cannot_reach_owner_write_tools(tmp_path):
    prefs = tmp_path / "preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": json.loads(
        (ROOT / "data" / "personas" / "bob" / "preferences.json").read_text())}))
    profile = json.loads((ROOT / "data" / "personas" / "bob" / "profile.json").read_text())
    context = NextcloudContext(profile, PersonaCalendar("bob"), prefs)
    writes = owner_write_tools(context)
    assert writes == {"create_event", "update_event", "delete_event", "create_note", "update_note", "set_rule"}
    assert not any(hasattr(context, name) for name in ("create", "update", "save", "notes"))

    before = prefs.read_bytes()
    w = CoordinationWorker(context, ScriptedModel([
        [(name, {"id": "no-flying", "kind": "soft", "text": "x", "revision": 1, "summary": "x",
                 "start": "2030-01-19T09:00", "end": "2030-01-19T10:00", "uid": "bob-brunch@personas.example",
                 "note_id": 1, "title": "x", "content": "x"}) for name in sorted(writes)],
        [("submit_evaluation", {"verdict": "acceptable", "reasons": []})],
    ]))
    assert not writes & {t.name for t in w.tools(request("pine-hollow"))}
    draft = asyncio.run(w.evaluate(request("harbor-point")))
    assert {"refused_tools": sorted(writes)} in draft["trace"]
    assert prefs.read_bytes() == before
    assert draft["verdict"] == "objection"
