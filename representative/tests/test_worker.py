import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import icalendar
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from representative.a2a_adapter.worker import CoordinationWorker, note_conflict_question
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_writes import OwnerWrites
from representative.agent.context_changes import ContextChanges
from representative.agent.loop import ToolInputError
from representative.disclosure.gate import _busy, release
from representative.disclosure.probing import RequestLedger
from representative.models.client import Completion, ModelError, ToolCall
from representative.tools.persona_files import PersonaFiles
from representative.tools.personal_context import NextcloudContext, read_snapshot

ROOT = Path(__file__).resolve().parents[2]
from schemas.proposals import domains
from schemas.notes import compile_note_check, note_passages
DOMAINS = domains()
FIELDS = DOMAINS["plan"]["proposal_fields"]
OPTIONS = {
    "cedar-lake": {"activity": "Weekend away", "option": "Cedar Lake cabins", "plan": "One night at the supplied cabins.",
                   "start": "2030-01-12T08:00:00-08:00", "end": "2030-01-13T18:00:00-08:00",
                   "spending_scope": "spending_required", "cost_per_person_usd": 350},
    "pine-hollow": {"activity": "Weekend away", "option": "Pine Hollow lodge", "plan": "One night at the supplied lodge.",
                    "start": "2030-01-19T08:00:00-08:00", "end": "2030-01-20T18:00:00-08:00",
                    "spending_scope": "spending_required", "cost_per_person_usd": 380},
    "harbor-point": {"activity": "Weekend away", "option": "Harbor Point", "plan": "One night at the supplied hotel.",
                     "start": "2030-01-19T08:00:00-08:00", "end": "2030-01-20T19:00:00-08:00",
                     "spending_scope": "spending_required", "cost_per_person_usd": 280},
}
TEST_PREFERENCES = {
    "alice": [{"id": "cap", "kind": "hard", "source": "explicit", "text": "Never spend over $400",
               "field": "cost_per_person_usd", "op": "<=", "value": 400}],
    "bob": [{"id": "avoid-harbor", "kind": "hard", "source": "explicit", "text": "Never select Harbor Point",
             "field": "option", "op": "!=", "value": "Harbor Point"},
            {"id": "prefer-under-300", "kind": "soft", "source": "explicit", "text": "Prefer under $300",
             "field": "cost_per_person_usd", "op": "<=", "value": 300}],
}


def request(option: str) -> dict:
    return {"message_id": "m1", "group_id": "g1", "proposal_id": "g1-v1", "proposal_version": 1,
            "purpose": "evaluate", "domain": "plan", "group_purpose": "Trip: Weekend away", "fields": FIELDS,
            "terms": OPTIONS[option]}


class ScriptedModel:
    """Stands in for the provider: returns the given tool calls, one turn at a time."""

    def __init__(self, turns: list[list[tuple[str, dict]]]):
        self.turns = turns

    async def complete(self, messages, tools):
        names = {t["function"]["name"] for t in tools}
        if "submit_evaluation" in names and (not self.turns or all(name == "submit_note_check" for name, _ in self.turns[0])):
            turn = [("submit_evaluation", {"verdict": "acceptable", "reasons": []})]
        elif not self.turns and [t["function"]["name"] for t in tools] == ["submit_note_check"]:
            # Tests of calendar/structured checks use a neutral note-pass stub unless explicitly scripted.
            turn = [("submit_note_check", {"status": "out_of_scope", "owner_question": "", "passage_ids": [], "field": "",
                     "comparison": "No note conflict is supplied by this test"})]
        else:
            turn = self.turns.pop(0)
        if "submit_evaluation" in names:
            terms = json.loads(messages[1]["content"])["terms"]
            turn = [(name, {**args, "spending_assessment": args.get("spending_assessment", {
                "scope": terms["spending_scope"], "complete_total": terms.get("cost_per_person_usd") is not None,
                "reason": "The controlled fixture supplies its monetary commitments."})}) if name == "submit_evaluation" else (name, args)
                for name, args in turn]
        calls = [ToolCall(id=f"c{i}", name=name, arguments=args) for i, (name, args) in enumerate(turn)]
        return Completion(content="", tool_calls=calls, finish_reason="tool_calls", provider="test", model="test",
                          usage={}, seconds=0.0)


def worker(persona: str, turns) -> CoordinationWorker:
    class TestSource(PersonaFiles):
        def preferences(self): return TEST_PREFERENCES[persona]
        def notes(self): return []
    return CoordinationWorker(TestSource(ROOT / "data" / "personas" / persona), ScriptedModel(turns))


def test_coordination_path_offers_only_read_tools():
    names = {t.name for t in worker("alice", []).tools(request("pine-hollow"))}
    assert names == {"get_preferences", "get_calendar", "submit_evaluation"}


@pytest.mark.parametrize("scope,amount,field", [
    ("no_required_spending", None, "spending_scope"),
    ("spending_required", 15, "cost_per_person_usd"),
])
def test_participant_spending_cannot_be_waived_by_acceptable_verdict_or_individual_payment(tmp_path, scope, amount, field):
    source = source_with_a_rule(tmp_path)
    req = dinner_request()
    req["terms"].update(plan="Each participant orders and pays individually; there is no shared booking.",
                        spending_scope=scope, cost_per_person_usd=amount)
    model = ScriptedModel([[("submit_evaluation", {"verdict": "acceptable", "reasons": [], "spending_assessment": {
        "scope": "spending_required", "complete_total": False, "reason": "Individual purchases remain required and their total is unknown."}})]])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(req))
    assert result["verdict"] == "unknown"
    assert {"category": "missing_information", "field": field} in result["reasons"]


def test_an_organizer_supplied_total_is_not_missing_despite_an_incomplete_assessment(tmp_path):
    source = source_with_a_rule(tmp_path)
    req = dinner_request()
    req["terms"].update(spending_scope="spending_required", cost_per_person_usd=18)
    req["supplied_amounts"] = ["cost_per_person_usd"]
    model = ScriptedModel([[("submit_evaluation", {"verdict": "acceptable", "reasons": [], "spending_assessment": {
        "scope": "spending_required", "complete_total": False, "reason": "Details call the fee unconfirmed."}})]])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(req))
    assert {"category": "missing_information", "field": "cost_per_person_usd"} not in result["reasons"]
    assert result["verdict"] == "acceptable"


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
        "reasons": [{"category": "hard_requirement", "field": "option"},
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


def test_failed_hard_requirement_forces_objection():
    w = worker("bob", [[("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    draft = asyncio.run(w.evaluate(request("harbor-point")))
    assert draft["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "option"} in draft["reasons"]


class PersonaCalendar:
    """Stands in for the Nextcloud calendar reader with the persona's own calendar."""

    def __init__(self, persona: str):
        self.ics = icalendar.Calendar.from_ical((ROOT / "data" / "personas" / persona / "calendar.ics").read_bytes())

    def calendar(self):
        return self.ics

    def ctag(self):
        return "ctag-1"


def owner_write_tools(context, preferences_path) -> set[str]:
    writes = OwnerWrites(calendar=None, notes=None, preferences_path=preferences_path, domains=DOMAINS, notifier=None,
                         checkpointer=InMemorySaver())
    chat = OwnerChat(context, writes, model=None, transcript_path=None)
    return {t.name for t in chat.tools("turn", "", [])} - {"get_calendar", "get_rules", "list_notes", "read_note"}


def test_worker_on_nextcloud_context_cannot_reach_owner_write_tools(tmp_path):
    prefs = tmp_path / "preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": [{"id": "fee-preference", "kind": "soft",
        "source": "explicit", "text": "Prefer under $500", "field": "cost_per_person_usd", "op": "<=", "value": 500}]}))
    profile = json.loads((ROOT / "data" / "personas" / "bob" / "profile.json").read_text())
    context = NextcloudContext(profile, PersonaCalendar("bob"), prefs)
    writes = owner_write_tools(context, prefs)
    assert writes == {"create_event", "update_event", "delete_event", "create_note", "update_note", "delete_note", "set_rule", "remove_rule"}
    assert not any(hasattr(context, name) for name in ("create", "update", "save", "create_note", "update_note"))

    before = prefs.read_bytes()
    w = CoordinationWorker(context, ScriptedModel([
        [(name, {"id": "no-flying", "kind": "soft", "text": "x", "revision": 1, "summary": "x",
                 "start": "2030-01-19T09:00", "end": "2030-01-19T10:00", "uid": "bob-brunch@personas.example",
                 "note_id": 1, "title": "x", "content": "x"}) for name in sorted(writes)],
        [("submit_evaluation", {"verdict": "acceptable", "reasons": []})],
    ]))
    assert not writes & {t.name for t in w.tools(request("pine-hollow"))}
    draft = asyncio.run(w.evaluate(request("pine-hollow")))
    assert {"refused_tools": sorted(writes)} in draft["trace"]
    assert prefs.read_bytes() == before
    assert draft["verdict"] == "acceptable"


def note_source(tmp_path):
    (tmp_path / "profile.json").write_text(json.dumps({"id": "bob", "name": "Bob", "timezone": "UTC"}))
    (tmp_path / "preferences.json").write_text("[]")
    (tmp_path / "calendar.ics").write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "food.md").write_text("I don't like Mexican food.", encoding="utf-8")
    return PersonaFiles(tmp_path)


def dinner_request():
    return {**request("pine-hollow"), "type": "EvaluateProposal", "domain": "plan",
            "fields": FIELDS, "group_purpose": "Dinner with Alice",
            "terms": {"activity": "Dinner", "option": "Tacos", "plan": "Dinner at Tacos with Mexican food.",
                      "spending_scope": "spending_required", "start": "2030-01-11T18:00:00+00:00",
                      "end": "2030-01-11T19:00:00+00:00", "cost_per_person_usd": 15}}


def source_with_a_rule(tmp_path):
    """No notes and one soft rule, so the model's evaluation runs."""
    source = note_source(tmp_path)
    source.notes = lambda: []
    (tmp_path / "preferences.json").write_text(json.dumps([{"id": "cap", "kind": "soft", "source": "explicit",
        "text": "Prefer under $50", "field": "cost_per_person_usd", "op": "<=", "value": 50}]))
    return source


def test_note_conflict_blocks_the_proposal_without_saving_or_disclosing_the_note(tmp_path):
    source = note_source(tmp_path)
    quote = source.notes()[0]["content"]
    evidence = [{"note_id": "food", "passage_id": note_passages(source.notes()[0])[0][0]["id"], "quote": quote, "field": "option",
                 "firmness": "firm"}]

    class InspectModel(ScriptedModel):
        async def complete(self, messages, tools):
            private_input = json.loads(messages[1]["content"])
            if tools[0]["function"]["name"] == "submit_note_check":
                assert private_input["note"]["passages"][0]["quote"] == source.notes()[0]["content"]
            else:
                assert "owner_notes" not in private_input
                assert "note_evidence" not in tools[-1]["function"]["parameters"]["properties"]
            return await super().complete(messages, tools)

    model = InspectModel([[("submit_note_check", {"status": "conflict", "firmness": "firm", "owner_question": "",
            "comparison": "The known venue chooses the owner's explicitly disliked food",
            "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option"})]])
    before = (tmp_path / "preferences.json").read_bytes()
    draft = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert draft["verdict"] == "objection"
    assert draft["reasons"] == [{"category": "hard_requirement", "field": "option"}]
    assert draft["note_evidence"] == evidence
    assert (tmp_path / "preferences.json").read_bytes() == before

    grant = {"revision": 1, "operations": ["verdict", "reason_categories"], "revoked": False}
    shared = release(dinner_request(), draft, grant, source.context_revision())
    assert shared["verdict"] == "objection" and shared["reasons"] == draft["reasons"]
    assert "note_evidence" not in shared and quote not in json.dumps(shared)
    assert "food" not in json.dumps(shared)
    assert release(dinner_request(), draft, {**grant, "operations": ["verdict"]},
                   source.context_revision())["reasons"] == []


def test_primary_evaluation_has_no_quote_copying_path_and_forged_evidence_cannot_object(tmp_path):
    source = note_source(tmp_path)
    worker = CoordinationWorker(source, None)
    submit = next(t for t in worker.tools(dinner_request()) if t.name == "submit_evaluation")
    assert "note_evidence" not in submit.parameters["properties"] and submit.parameters["additionalProperties"] is False
    forged = [{"note_id": "food", "quote": source.notes()[0]["content"], "field": "option"}]
    draft = worker._reconcile(dinner_request(), {"verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "option"}], "note_evidence": forged})
    assert draft["verdict"] == "unknown" and draft["reasons"] == [{"category": "missing_information"}]


def test_note_writes_change_the_fingerprint_and_notify_the_existing_group(tmp_path):
    class MemoryNotes:
        def __init__(self):
            self.items = {}

        def list(self):
            return list(self.items.values())

        def get(self, note_id):
            return self.items[note_id]

        def create(self, title, content):
            note = {"id": 1, "title": title, "content": content}
            self.items[1] = note
            return note

    class Coordinator:
        def __init__(self):
            self.messages = []

        async def context_changed(self, message):
            self.messages.append(message)
            return {"reevaluating": True, "group_title": "Dinner"}

    prefs = tmp_path / "preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
    notes = MemoryNotes()
    context = NextcloudContext({"name": "Bob", "timezone": "UTC"}, PersonaCalendar("bob"), prefs, notes)
    w = CoordinationWorker(context, None)
    req = dinner_request()
    before, revision = w.inputs_fingerprint(req), context.context_revision()
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    ledger.record(req, "released", fingerprint=before)
    grants_path = tmp_path / "grants.json"
    grant = {"g1": {"revision": 1, "operations": ["verdict"], "revoked": False, "domain": "plan"}}
    grants_path.write_text(json.dumps(grant))
    coordinator = Coordinator()
    notifier = ContextChanges(w, ledger, grants_path, coordinator, tmp_path / "pending.json")
    writes = OwnerWrites(None, notes, prefs, DOMAINS, notifier, InMemorySaver())
    quote = "I don't like Mexican food."
    saved = writes.create_note("Food", quote)
    assert saved["saved"] and saved["evaluation_input"]
    assert w.inputs_fingerprint(req) != before and context.context_revision() != revision
    assert asyncio.run(writes.after([saved])) == ["Dinner · re-checking"]
    assert len(coordinator.messages) == 1 and coordinator.messages[0]["type"] == "ContextChanged"
    assert quote not in json.dumps(coordinator.messages) and "Food" not in json.dumps(coordinator.messages)
    assert json.loads(grants_path.read_text()) == grant and json.loads(prefs.read_text())["preferences"] == []


def test_unknown_price_is_neither_a_budget_failure_nor_missing_information(tmp_path):
    req = dinner_request()
    req["terms"]["cost_per_person_usd"] = None
    source = note_source(tmp_path)
    source.notes = lambda: []
    (tmp_path / "preferences.json").write_text(json.dumps([{"id": "budget", "kind": "hard", "source": "explicit",
        "domain": "plan", "text": "Dinner at most $40", "field": "cost_per_person_usd", "op": "<=", "value": 40}]))
    w = CoordinationWorker(source, None)
    for verdict in ("acceptable", "objection"):
        draft = w._reconcile(req, {"verdict": verdict, "reasons": [
            {"category": "hard_requirement", "field": "cost_per_person_usd"}]})
        assert draft["verdict"] == "acceptable" and draft["reasons"] == []
    req["terms"]["cost_per_person_usd"] = 55  # a known price over the cap still objects
    draft = w._reconcile(req, {"verdict": "acceptable", "reasons": []})
    assert draft["verdict"] == "objection"
    assert draft["reasons"] == [{"category": "hard_requirement", "field": "cost_per_person_usd"}]


def test_unknown_price_does_not_override_a_grounded_objection_to_a_known_term(tmp_path):
    source = note_source(tmp_path)
    req = dinner_request()
    req["terms"]["cost_per_person_usd"] = None
    draft = CoordinationWorker(source, None)._reconcile(req, {"verdict": "acceptable", "reasons": [],
        "_note_checks": [compile_note_check(source.notes()[0], req, {"status": "conflict", "firmness": "firm", "comparison": "The proposed food conflicts with the stated dislike",
            "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option", "owner_question": ""})]})
    assert draft["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "option"} in draft["reasons"]
    assert draft["reasons"] == [{"category": "hard_requirement", "field": "option"}]


def test_independent_note_pass_finds_a_preference_the_initial_evaluation_omits(tmp_path):
    source = note_source(tmp_path)
    quote = source.notes()[0]["content"]
    model = ScriptedModel([
        [("submit_note_check", {"status": "conflict", "firmness": "firm", "owner_question": "",
            "comparison": "The proposal chooses the owner's explicitly disliked food",
            "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option"})],
    ])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert result["verdict"] == "objection"
    assert result["note_evidence"] == [{"note_id": "food", "passage_id": note_passages(source.notes()[0])[0][0]["id"], "quote": quote, "field": "option",
                                         "firmness": "firm"}]
    assert [t for entry in result["trace"] for t in entry.get("tool_calls", [])] == ["submit_note_check"]


@pytest.mark.parametrize("status", ["satisfied", "out_of_scope", "unrelated"])
def test_a_genuine_but_nonconflicting_note_citation_cannot_force_an_objection(tmp_path, status):
    source = note_source(tmp_path)
    citation = {"note_id": "food", "quote": source.notes()[0]["content"], "field": "option"}
    model = ScriptedModel([
        [("submit_note_check", {"status": "satisfied" if status == "satisfied" else "out_of_scope", "owner_question": "",
                                  "comparison": "The known proposal does not violate this passage",
                                  "passage_ids": [], "field": "option"})],
    ])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert result["verdict"] == "acceptable" and result["reasons"] == [] and result["note_evidence"] == []


def test_uncertain_note_check_does_not_become_acceptance(tmp_path):
    source = note_source(tmp_path)
    model = ScriptedModel([
        [("submit_note_check", {"status": "missing_information", "owner_question": "", "passage_ids": [], "field": "",
            "comparison": "A needed property of the proposed venue is unknown"})],
    ])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert result["verdict"] == "unknown" and result["reasons"] == [{"category": "missing_information"}]


def test_private_judgment_requires_an_actionable_owner_question(tmp_path):
    source = note_source(tmp_path)
    model = ScriptedModel([
        [("submit_note_check", {"status": "owner_input",
            "owner_question": "Does this venue work for this dinner?", "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option",
            "comparison": "Only the owner can settle this judgment"})],
    ])
    worker = CoordinationWorker(source, model, tmp_path / "questions.sqlite")
    result = asyncio.run(worker.evaluate(dinner_request()))
    assert result["verdict"] == "owner_input_required"
    question = worker.evidence.questions()[0]
    assert question["field"] == "option" and question["question"] == "Does this venue work for this dinner?"


def activity_conflict(tmp_path, activity, statement, firmness):
    source = note_source(tmp_path)
    note = {"id": "n", "title": "About me", "content": statement}
    source.notes = lambda: [note]
    req = dinner_request()
    req["group_purpose"] = json.dumps({"title": activity, "values": {"activity": activity}})
    req["terms"].update(activity=activity, spending_scope="no_required_spending", cost_per_person_usd=None)
    conflict = [("submit_note_check", {"status": "conflict", "owner_question": "", "field": "activity",
        "firmness": firmness, "comparison": "The activity is the disliked one",
        "passage_ids": [note_passages(note)[0][0]["id"]]})]
    assessment = {"scope": "no_required_spending", "complete_total": False, "reason": "Nothing is bought"}
    submit = [("submit_evaluation", {"verdict": "acceptable", "reasons": [], "spending_assessment": assessment})]
    return source, req, conflict, submit


def test_a_firm_note_against_the_activity_is_an_objection_without_asking_its_owner(tmp_path):
    statement = "I never hike after dark."
    source, req, conflict, submit = activity_conflict(tmp_path, "Night hike", statement, "firm")
    worker = CoordinationWorker(source, ScriptedModel([submit, conflict]), tmp_path / "evidence.sqlite")
    result = asyncio.run(worker.evaluate(req))
    assert result["verdict"] == "objection"
    assert result["reasons"] == [{"category": "hard_requirement", "field": "activity"}]
    assert worker.evidence.questions() == []
    grant = {"revision": 1, "operations": ["verdict", "reason_categories"], "revoked": False}
    assert statement not in json.dumps(release(req, result, grant, source.context_revision()))


@pytest.mark.parametrize("choice,verdict", [("allow", "acceptable"), ("keep", "objection")])
def test_a_flexible_note_against_the_activity_asks_its_owner_before_it_decides(tmp_path, choice, verdict):
    activity, dislike = "Pottery workshop", "I do not enjoy pottery."
    source, req, conflict, submit = activity_conflict(tmp_path, activity, dislike, "flexible")
    path = tmp_path / "evidence.sqlite"
    asked = asyncio.run(CoordinationWorker(source, ScriptedModel([submit, conflict]), path).evaluate(req))
    assert asked["verdict"] == "owner_input_required" and asked["reasons"] == []
    worker = CoordinationWorker(source, ScriptedModel([submit]), path)
    [question] = worker.evidence.questions()
    assert question["kind"] == "note_conflict" and dislike in question["question"] and activity in question["question"]
    before = worker.inputs_fingerprint(req)
    worker.evidence.answer(question["id"], choice)
    assert worker.inputs_fingerprint(req) != before
    # A later version at another time keeps the owner's choice.
    later = {**req, "message_id": "m2", "proposal_id": "g1-v2", "proposal_version": 2}
    worker.model = ScriptedModel([submit, conflict])
    result = asyncio.run(worker.evaluate(later))
    assert result["verdict"] == verdict and worker.evidence.questions() == []
    assert ({"category": "hard_requirement", "field": "activity"} in result["reasons"]) == (choice == "keep")


def test_an_open_note_question_is_withdrawn_when_a_later_check_no_longer_asks(tmp_path):
    source, req, conflict, submit = activity_conflict(tmp_path, "Pottery workshop", "I do not enjoy pottery.", "flexible")
    path = tmp_path / "evidence.sqlite"
    worker = CoordinationWorker(source, ScriptedModel([submit, conflict]), path)
    assert asyncio.run(worker.evaluate(req))["verdict"] == "owner_input_required"
    assert len(worker.evidence.questions()) == 1
    # The owner then edits the note to an absolute statement, so the same plan is an objection.
    edited = {"id": "n", "title": "About me", "content": "I never do pottery."}
    source.notes = lambda: [edited]
    firm = [("submit_note_check", {**conflict[0][1], "firmness": "firm", "passage_ids": [note_passages(edited)[0][0]["id"]]})]
    worker.model = ScriptedModel([submit, firm])
    assert asyncio.run(worker.evaluate(req))["verdict"] == "objection"
    assert worker.evidence.questions() == []


def test_a_group_has_one_open_note_question_at_a_time(tmp_path):
    worker = CoordinationWorker(note_source(tmp_path), ScriptedModel([]), tmp_path / "evidence.sqlite")
    req = dinner_request()
    worker.evidence.ask_choice(req, "first", "Is the activity OK?", "activity")
    worker.evidence.ask_choice(req, "second", "Is the time OK?", "start")
    assert [q["id"] for q in worker.evidence.questions(req["group_id"])] == ["second"]


def test_unrelated_note_does_not_create_a_missing_information_block(tmp_path):
    source = note_source(tmp_path)
    model = ScriptedModel([
        [("submit_note_check", {"status": "out_of_scope",
            "owner_question": "", "passage_ids": [], "field": "",
            "comparison": "This note supplies no preference relevant to the proposed activity"})],
    ])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert result["verdict"] == "acceptable" and not result["reasons"]


def test_note_pass_never_uses_an_unrecognized_passage(tmp_path):
    source = note_source(tmp_path)
    invalid = [("submit_note_check", {"status": "conflict", "firmness": "firm", "owner_question": "",
                                       "comparison": "A claim without a genuine passage",
                                       "field": "option", "passage_ids": ["invented"]})]
    model = ScriptedModel([invalid] * 4)  # two turns in each of the step's two attempts
    with pytest.raises(RuntimeError, match="did not produce a valid result"):
        asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))


def test_a_calendar_conflict_reports_nothing_it_did_not_check(tmp_path):
    source = note_source(tmp_path)
    (tmp_path / "preferences.json").write_text(json.dumps([
        {"id": "trip-cap", "kind": "hard", "source": "explicit", "text": "Never over $400 on a trip",
         "scope": "Weekend trips", "field": "cost_per_person_usd", "op": "<=", "value": 400},
        {"id": "no-flying", "kind": "hard", "source": "explicit", "text": "No flights", "scope": "Weekend trips"}]))
    (tmp_path / "calendar.ics").write_text("\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:brunch", "SUMMARY:Brunch",
        "DTSTART:20300111T180000Z", "DTEND:20300111T190000Z", "END:VEVENT", "END:VCALENDAR", ""]))
    source.notes = lambda: []
    req = dinner_request()
    req["terms"].update(spending_scope="spending_required", cost_per_person_usd=15)
    result = asyncio.run(CoordinationWorker(source, ScriptedModel([])).evaluate(req))
    assert result["verdict"] == "objection"
    assert result["reasons"] == [{"category": "schedule_conflict"}]


def busy_dinner(tmp_path):
    source = note_source(tmp_path)
    (tmp_path / "calendar.ics").write_text("\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:brunch", "SUMMARY:Brunch",
        "DTSTART:20300111T180000Z", "DTEND:20300111T190000Z", "END:VEVENT", "END:VCALENDAR", ""]))
    return source


def test_a_busy_calendar_and_a_firm_note_are_both_reported_in_one_round(tmp_path):
    source = busy_dinner(tmp_path)
    conflict = [("submit_note_check", {"status": "conflict", "owner_question": "", "field": "option",
        "firmness": "firm", "comparison": "The chosen food is the disliked one",
        "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]]})]
    result = asyncio.run(CoordinationWorker(source, ScriptedModel([conflict])).evaluate(dinner_request()))
    assert result["verdict"] == "objection"
    assert result["reasons"] == [{"category": "schedule_conflict"}, {"category": "hard_requirement", "field": "option"}]


def test_a_busy_calendar_still_objects_when_the_note_checks_fail(tmp_path):
    class DownModel:
        calls = 0

        async def complete(self, messages, tools):
            self.calls += 1
            raise ModelError("provider down", retryable=True)

    model = DownModel()
    result = asyncio.run(CoordinationWorker(busy_dinner(tmp_path), model).evaluate(dinner_request()))
    assert model.calls and result["verdict"] == "objection" and result["reasons"] == [{"category": "schedule_conflict"}]


def test_a_free_plan_has_no_missing_cost(tmp_path):
    source = note_source(tmp_path)
    source.notes = lambda: []
    req = dinner_request()
    req["terms"].update(spending_scope="no_required_spending", cost_per_person_usd=0)
    model = ScriptedModel([[("submit_evaluation", {"verdict": "unknown",
        "reasons": [{"category": "missing_information", "field": "cost_per_person_usd"}],
        "spending_assessment": {"scope": "no_required_spending", "complete_total": True, "reason": "Nothing is bought"}})]])
    result = asyncio.run(CoordinationWorker(source, model).evaluate(req))
    assert result["verdict"] == "acceptable" and result["reasons"] == []


@pytest.mark.parametrize("choice,later_firmness,verdict", [("allow", "firm", "acceptable"), ("keep", "flexible", "objection")])
def test_the_owners_answer_stands_when_a_later_check_judges_the_note_differently(tmp_path, choice, later_firmness, verdict):
    statement = "I do not enjoy pottery."
    source, req, conflict, submit = activity_conflict(tmp_path, "Pottery workshop", statement, "flexible")
    path = tmp_path / "evidence.sqlite"
    asyncio.run(CoordinationWorker(source, ScriptedModel([submit, conflict]), path).evaluate(req))
    worker = CoordinationWorker(source, None, path)
    [question] = worker.evidence.questions()
    worker.evidence.answer(question["id"], choice)
    differently = [(name, {**arguments, "firmness": later_firmness}) for name, arguments in conflict]
    worker.model = ScriptedModel([submit, differently])
    result = asyncio.run(worker.evaluate({**req, "message_id": "m2", "proposal_id": "g1-v2", "proposal_version": 2}))
    assert result["verdict"] == verdict and worker.evidence.questions() == []


def test_a_flexible_commitment_at_the_proposed_time_asks_with_the_time_in_the_owners_zone(tmp_path):
    source = note_source(tmp_path)
    note = {"id": "calls", "title": "Calls", "content": "My calls are flexible and can be moved"}
    source.notes = lambda: [note]
    profile = source.profile()
    source.profile = lambda: {**profile, "timezone": "America/Los_Angeles"}
    conflict = [("submit_note_check", {"status": "conflict", "owner_question": "", "field": "start",
        "firmness": "flexible", "comparison": "A movable call overlaps the proposed time",
        "passage_ids": [note_passages(note)[0][0]["id"]]})]
    path = tmp_path / "evidence.sqlite"
    asked = asyncio.run(CoordinationWorker(source, ScriptedModel([conflict]), path).evaluate(dinner_request()))
    assert asked["verdict"] == "owner_input_required"
    [question] = CoordinationWorker(source, None, path).evidence.questions()
    assert question["question"] == ("Your private note “Calls” says “My calls are flexible and can be moved.” "
                                    "The plan's start time is Fri, Jan 11, 10:00 AM. Is that OK this time?")


def test_the_question_names_a_value_the_plan_does_not_have_yet_as_still_open(tmp_path):
    source = note_source(tmp_path)
    note = {"id": "n", "title": "Food", "content": "I don't like tacos"}
    request = {**dinner_request(), "terms": {k: v for k, v in dinner_request()["terms"].items() if k != "option"}}
    request["terms"]["cost_per_person_usd"] = None
    passage = note_passages(note)[0][0]
    for field in ("option", "cost_per_person_usd"):
        question = note_conflict_question(request, note, {"passage_id": passage["id"], "quote": passage["quote"],
                                                           "field": field}, "America/Los_Angeles")["question"]
        label = next(f["label"] for f in request["fields"] if f["name"] == field).lower()
        assert question == (f"Your private note “Food” says “I don't like tacos.” "
                            f"The plan's {label} is still open. Is that OK this time?")


def test_a_note_clashing_with_the_proposed_time_is_a_schedule_conflict(tmp_path):
    source = note_source(tmp_path)
    note = {"id": "class", "title": "Class", "content": "My class runs during that evening."}
    source.notes = lambda: [note]
    conflict = [("submit_note_check", {"status": "conflict", "firmness": "firm", "owner_question": "", "field": "start",
        "comparison": "The class overlaps the proposed time", "passage_ids": [note_passages(note)[0][0]["id"]]})]
    result = asyncio.run(CoordinationWorker(source, ScriptedModel([conflict])).evaluate(dinner_request()))
    assert result["verdict"] == "objection"
    assert result["reasons"] == [{"category": "schedule_conflict"}]



class CountingNextcloud:
    """Counts the Nextcloud reads a context makes: the notes list, each note, the calendar and its tag."""

    def __init__(self, persona="bob"):
        self.reads = {"list": 0, "get": 0, "calendar": 0, "ctag": 0}
        self.content = "I like tacos."
        calendar = PersonaCalendar(persona)
        counter = self.reads

        class Calendar:
            def calendar(self):
                counter["calendar"] += 1
                return calendar.calendar()

            def ctag(self):
                counter["ctag"] += 1
                return "ctag-1"

        outer = self

        class Notes:
            def list(self):
                counter["list"] += 1
                return [{"id": 1, "title": "Food", "etag": f"etag-{len(outer.content)}"}]

            def get(self, note_id):
                counter["get"] += 1
                return {"id": 1, "title": "Food", "content": outer.content, "etag": f"etag-{len(outer.content)}"}

        self.calendar, self.notes = Calendar(), Notes()

    def context(self, tmp_path):
        prefs = tmp_path / "preferences.json"
        prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
        return NextcloudContext({"name": "Bob", "timezone": "UTC"}, self.calendar, prefs, self.notes)


def test_a_snapshot_reads_each_record_set_once_and_gives_the_fingerprint_of_a_plain_read(tmp_path):
    nextcloud = CountingNextcloud()
    context = nextcloud.context(tmp_path)
    worker_ = CoordinationWorker(context, None)
    request_ = dinner_request()
    plain = worker_.inputs_fingerprint(request_)
    plain_revision = context.context_revision()
    nextcloud.reads.update(list=0, get=0, calendar=0, ctag=0)
    with read_snapshot():
        shared = [worker_.inputs_fingerprint(request_) for _ in range(4)]
        shared_revision = [context.context_revision() for _ in range(4)]
    assert shared == [plain] * 4 and shared_revision == [plain_revision] * 4
    assert nextcloud.reads == {"list": 1, "get": 0, "calendar": 0, "ctag": 1}
    nextcloud.content = "I don't like tacos at all."
    after = worker_.inputs_fingerprint(request_)  # the snapshot ended: a later read sees the change
    assert after != plain and nextcloud.reads["calendar"] == 0 and nextcloud.reads["get"] == 1


def test_a_snapshot_is_seen_only_by_the_task_that_opened_it(tmp_path):
    nextcloud = CountingNextcloud()
    context = nextcloud.context(tmp_path)

    async def scenario():
        inside, other_done = asyncio.Event(), asyncio.Event()

        async def checking():
            with read_snapshot():
                await asyncio.to_thread(context.notes)
                inside.set()
                await other_done.wait()
                await asyncio.to_thread(context.notes)
                return nextcloud.reads["list"]

        task = asyncio.create_task(checking())
        await inside.wait()
        nextcloud.content = "Changed while the check runs."
        fresh = await asyncio.to_thread(context.notes)  # an evaluation in another task
        other_done.set()
        return fresh, await task

    fresh, lists_in_snapshot = asyncio.run(scenario())
    assert fresh[0]["content"] == "Changed while the check runs."
    assert lists_in_snapshot == 2  # one read for the snapshot, one for the other task


class ScriptedChecks(ContextChanges):
    """ContextChanges whose group check is a script, to observe how requests are scheduled."""

    def __init__(self, tmp_path, outcomes):
        super().__init__(None, None, tmp_path / "grants.json", None, tmp_path / "pending.json")
        self.outcomes = list(outcomes)
        self.started = 0

    async def context_changed(self):
        self.started += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, asyncio.Event):
            await outcome.wait()
        elif outcome:
            raise outcome
        return []


def test_check_requests_return_at_once_and_a_burst_shares_one_more_run(tmp_path):
    async def scenario():
        gate = asyncio.Event()
        checks = ScriptedChecks(tmp_path, [gate])
        checks.request_check()
        await asyncio.sleep(0)  # the first check has started and waits
        for _ in range(4):
            checks.request_check()
        during = checks.started
        gate.set()
        await checks._runner
        return during, checks.started

    assert asyncio.run(scenario()) == (1, 2)  # five requests: the run in progress, then one more


def test_a_failed_check_is_logged_and_does_not_block_the_next_request(tmp_path, caplog):
    async def scenario():
        checks = ScriptedChecks(tmp_path, [RuntimeError("Nextcloud is down")])
        checks.request_check()
        await checks._runner
        checks.request_check()
        await checks._runner
        return checks.started

    assert asyncio.run(scenario()) == 2
    assert "could not check the groups" in caplog.text


def test_stopping_cancels_a_check_in_progress(tmp_path):
    async def scenario():
        checks = ScriptedChecks(tmp_path, [asyncio.Event()])
        checks.request_check()
        await asyncio.sleep(0)
        await checks.stop()
        return checks._runner.cancelled()

    assert asyncio.run(scenario())


def test_a_note_change_is_checked_in_the_background_and_reaches_the_group_after_a_restart(tmp_path):
    """The check runs after the save returns; a service stopped before it finishes still notifies on its first poll."""
    class Coordinator:
        def __init__(self):
            self.messages = []

        async def context_changed(self, message):
            self.messages.append(message)
            return {"reevaluating": True, "group_title": "Dinner"}

    nextcloud = CountingNextcloud()
    context = nextcloud.context(tmp_path)
    worker_ = CoordinationWorker(context, None)
    request_ = dinner_request()
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    ledger.record(request_, "released", fingerprint=worker_.inputs_fingerprint(request_))
    grants_path = tmp_path / "grants.json"
    grants_path.write_text(json.dumps({"g1": {"revision": 1, "operations": ["verdict"], "revoked": False, "domain": "plan"}}))

    def notifier(coordinator):
        return ContextChanges(worker_, ledger, grants_path, coordinator, tmp_path / "pending_notices.json")

    async def scenario():
        first, second = Coordinator(), Coordinator()
        checks = notifier(first)
        nextcloud.content = "I don't like tacos at all."
        checks.request_check()
        await checks.stop()  # stopped before the check reached the group
        assert first.messages == []
        restarted = notifier(second)
        await restarted.context_changed()  # the first poll of a restarted service
        return second.messages

    messages = asyncio.run(scenario())
    assert [m["type"] for m in messages] == ["ContextChanged"] and "tacos" not in json.dumps(messages)


@pytest.mark.parametrize("lines,verdict,reasons", [
    (["DTSTART:20300111T180000Z", "DTEND:20300111T190000Z"], "objection", [{"category": "schedule_conflict"}]),
    (["DTSTART:20300111T180000Z", "DTEND:20300111T190000Z", "TRANSP:TRANSPARENT"], "acceptable", []),
    (["DTSTART;VALUE=DATE:20300111", "DTEND;VALUE=DATE:20300112"], "acceptable", [{"category": "tentative_conflict"}]),
    (["DTSTART;VALUE=DATE:20300111", "DTEND;VALUE=DATE:20300112", "TRANSP:TRANSPARENT"], "acceptable", []),
    (["DTSTART;VALUE=DATE:20300111", "DTEND;VALUE=DATE:20300112", "TRANSP:OPAQUE"], "objection",
     [{"category": "schedule_conflict"}]),
])
def test_free_and_unmarked_all_day_events_never_object(tmp_path, lines, verdict, reasons):
    source = note_source(tmp_path)
    source.notes = lambda: []
    (tmp_path / "calendar.ics").write_text("\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT",
        "UID:e@personas.example", "SUMMARY:Event", *lines, "END:VEVENT", "END:VCALENDAR", ""]), newline="")
    draft = asyncio.run(CoordinationWorker(source, None).evaluate(dinner_request()))
    assert draft["verdict"] == verdict and draft["reasons"] == reasons
    assert bool(_busy(source.events_between(datetime(2030, 1, 11, tzinfo=timezone.utc),
                                            datetime(2030, 1, 12, tzinfo=timezone.utc)))) == (verdict == "objection")
