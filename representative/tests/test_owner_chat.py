"""The owner write path from chat: busy by default, rules scoped to a group type named by the owner, must-have
changes held for confirmation, and a repeated create that makes one event."""

import asyncio
import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.agent.loop import ToolInputError
from representative.agent.owner_chat import OwnerChat, names_type, owner_says_tentative
from representative.agent.owner_writes import OwnerWrites
from representative.tools import preferences
from representative.tools.nextcloud import describe

ROOT = Path(__file__).resolve().parents[2]
PERSONA = ROOT / "data" / "personas" / "alice"
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}


@pytest.fixture
def prefs(tmp_path) -> Path:
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({"revision": 1, "preferences": json.loads((PERSONA / "preferences.json").read_text())}))
    return path


class Profile:
    def profile(self):
        return json.loads((PERSONA / "profile.json").read_text())


class RecordingCalendar:
    """Stands in for Nextcloud: keeps created events by UID, as a PUT with If-None-Match would."""

    def __init__(self):
        self.events = {}

    def create(self, cal):
        event = cal.events[0]
        self.events.setdefault(str(event["UID"]), event)
        return describe(self.events[str(event["UID"])])


class RecordingNotifier:
    def __init__(self):
        self.calls = 0

    async def context_changed(self):
        self.calls += 1
        return ["Trip · re-checking"]


def writes(prefs, calendar=None, checkpointer=None, notifier=None) -> OwnerWrites:
    return OwnerWrites(calendar, None, prefs, DOMAINS, notifier or RecordingNotifier(),
                       checkpointer or InMemorySaver())


def tools(prefs, said: str, calendar=None, turn="turn-1"):
    changes = []
    chat = OwnerChat(Profile(), writes(prefs, calendar), model=None, transcript_path=None)
    return {t.name: t.run for t in chat.tools(turn, said, changes)}, changes


CAP_300 = {"id": "trip-budget-cap", "kind": "hard", "text": "At most $300 per person.", "domain": "weekend-trip",
           "field": "cost_per_person_usd", "op": "<=", "value": "300", "revision": 1}
RULE = {k: v for k, v in CAP_300.items() if k != "revision"}
WEDDING = {"summary": "Cousin's wedding", "start": "2030-01-19T14:00", "end": "2030-01-19T22:00"}


def test_events_are_busy_unless_the_owner_says_tentative(prefs):
    calendar = RecordingCalendar()
    run, _ = tools(prefs, "Add my cousin's wedding on Saturday 2-10", calendar)
    assert run["create_event"](WEDDING)["saved"]
    assert next(iter(calendar.events.values()))["STATUS"] == "CONFIRMED"
    with pytest.raises(ToolInputError):  # the model cannot mark it tentative on its own
        run["create_event"]({**WEDDING, "summary": "Party", "tentative": True})
    run, _ = tools(prefs, "Maybe a party Saturday 2-10, put it in as tentative", calendar)
    run["create_event"]({**WEDDING, "summary": "Party", "tentative": True})
    party = next(e for e in calendar.events.values() if str(e["SUMMARY"]) == "Party")
    assert describe(party)["tentative"] is True
    assert not owner_says_tentative("Add dentist Tuesday 3 to 4") and owner_says_tentative("tentatively hold it")


def test_a_rule_on_a_field_must_name_the_group_type_the_owner_said(prefs):
    fee = {"id": "study-fee", "kind": "soft", "text": "Under $10", "domain": "study-session",
           "field": "fee_per_person_usd", "op": "<=", "value": 10, "revision": 1}
    run, _ = tools(prefs, "Keep it under $10 per person")
    with pytest.raises(ToolInputError, match="which group type"):
        run["set_rule"](fee)
    run, changes = tools(prefs, "For study sessions, keep the fee under $10 per person")
    with pytest.raises(ToolInputError):  # a study-session fee cannot be filed under a trip
        run["set_rule"]({**fee, "domain": "weekend-trip"})
    assert not run["set_rule"]({**fee, "domain": "study-session", "field": "cost_per_person_usd"})["saved"]
    assert run["set_rule"](fee)["saved"]
    saved = preferences.current(preferences.load(prefs), "study-fee")
    assert (saved["domain"], saved["field"], saved["source"]) == ("study-session", "fee_per_person_usd", "explicit")
    assert [c["saved"] for c in changes] == [False, True]


def test_ambiguous_group_types_are_not_filed_under_either_type(prefs):
    rule = {**CAP_300, "kind": "soft"}
    run, changes = tools(prefs, "For this weekend's study session, keep the fee under $10")
    for domain in ("weekend-trip", "study-session"):
        with pytest.raises(ToolInputError, match="which group type"):
            run["set_rule"]({**rule, "domain": domain})
    assert not changes
    assert not names_type("An example", {"title": "Exams", "keywords": ["exam"]})


def test_calendar_tool_ignores_an_incorrect_model_offset(prefs):
    calendar = RecordingCalendar()
    run, _ = tools(prefs, "Add dentist Saturday from 2 to 10 pm", calendar)
    saved = run["create_event"]({**WEDDING, "start": "2030-01-19T14:00-07:00",
                                "end": "2030-01-19T22:00-07:00"})
    assert describe(calendar.events[saved["uid"]])["start"] == "2030-01-19T14:00:00-08:00"


def test_an_earlier_message_does_not_authorize_tentative(prefs, tmp_path):
    from representative.tests.test_worker import ScriptedModel

    path = tmp_path / "chat.jsonl"
    path.write_text(json.dumps({"role": "owner", "text": "Tentative dinner next week"}) + "\n")
    model = ScriptedModel([[("create_event", {**WEDDING, "tentative": True})], []])
    calendar = RecordingCalendar()
    chat = OwnerChat(Profile(), writes(prefs, calendar), model, path)
    asyncio.run(chat.reply("Add the wedding"))
    assert calendar.events == {}
    assert not owner_says_tentative("Maybe coffee; I might go")


@pytest.mark.parametrize("change", [CAP_300,
                                    {**CAP_300, "kind": "soft", "text": "Ideally under $400.", "value": 400},
                                    {"id": "no-red-eye", "kind": "hard", "text": "No red-eye travel.", "revision": 1}])
def test_creating_or_modifying_a_must_have_waits_for_the_owner(prefs, change):
    before = prefs.read_bytes()
    run, changes = tools(prefs, "Change my weekend trip budget")
    result = run["set_rule"](change)
    assert not result["saved"] and result["waiting_for_owner_confirmation"]
    assert prefs.read_bytes() == before and changes[0]["pending"] and changes[0]["confirm"]["preference"]


def test_confirmation_survives_a_restart_and_saves_only_when_confirmed(prefs, tmp_path):
    async def scenario():
        db = str(tmp_path / "confirmations.sqlite")
        async with AsyncSqliteSaver.from_conn_string(db) as saver:
            pending = writes(prefs, checkpointer=saver).set_rule(RULE, 1)
            thread = await writes(prefs, checkpointer=saver).ask(pending)
        assert preferences.load(prefs)["revision"] == 1
        notifier = RecordingNotifier()
        async with AsyncSqliteSaver.from_conn_string(db) as saver:  # a new process opens the same file
            restarted = writes(prefs, checkpointer=saver, notifier=notifier)
            waiting = await restarted.pending_confirmations()
            assert [p["thread_id"] for p in waiting] == [thread] and waiting[0]["before"]["value"] == 400
            assert await restarted.resolve(thread, "approve") is None
            outcome = await restarted.resolve(thread, "confirm")
            assert outcome["saved"] and await restarted.after([outcome]) and notifier.calls == 1
            assert await restarted.resolve(thread, "confirm") is None
        cap = preferences.current(preferences.load(prefs), "trip-budget-cap")
        assert (cap["kind"], cap["value"]) == ("hard", 300)
    asyncio.run(scenario())


def test_cancel_removal_or_a_change_made_meanwhile_saves_nothing(prefs):
    async def scenario():
        w = writes(prefs)
        first = await w.ask(w.set_rule(RULE, 1))
        second = await w.ask(w.set_rule({**RULE, "value": 350}, 1))
        removal = w.remove_rule("trip-budget-cap", 1)
        assert removal["pending"] and preferences.current(preferences.load(prefs), "trip-budget-cap")
        assert (await w.resolve(first, "cancel"))["action"] == "cancelled"
        store = preferences.load(prefs)
        preferences.save(prefs, {**preferences.current(store, "trip-budget-cap"), "value": 200}, 1, DOMAINS)
        stale = await w.resolve(second, "confirm")
        assert not stale["saved"] and stale["error"] == "changed after you were asked"
        assert preferences.current(preferences.load(prefs), "trip-budget-cap")["value"] == 200
        soft = w.remove_rule("prefer-ground-travel", 2)
        assert soft["saved"] and not preferences.current(preferences.load(prefs), "prefer-ground-travel")
    asyncio.run(scenario())


def test_repeated_create_in_one_turn_makes_one_event(prefs):
    calendar = RecordingCalendar()
    run, _ = tools(prefs, "Add the wedding", calendar)
    first, second = run["create_event"](WEDDING), run["create_event"](WEDDING)
    assert len(calendar.events) == 1 and first["uid"] == second["uid"]
    assert describe(calendar.events[first["uid"]])["start"] == "2030-01-19T14:00:00-08:00"  # owner's timezone
    run_next_turn, _ = tools(prefs, "Add the wedding", calendar, turn="turn-2")
    run_next_turn["create_event"](WEDDING)
    assert len(calendar.events) == 2


class Claims:
    """A model that says it saved something without calling any tool."""

    def __init__(self):
        self.calls = 0

    async def complete(self, messages, tools):
        from representative.models.client import Completion
        self.calls += 1
        return Completion(content="Got it. I've saved the rule.", tool_calls=[], finish_reason="stop", provider="test",
                          model="test", usage={}, seconds=0.0)


def test_a_claimed_write_without_a_tool_call_is_not_shown_as_saved(prefs, tmp_path):
    model = Claims()
    chat = OwnerChat(Profile(), writes(prefs), model=model, transcript_path=tmp_path / "t.jsonl")
    entry = asyncio.run(chat.reply("For study sessions, never more than $10 per person; a must-have"))
    assert entry["text"] == "Nothing was saved. Try again." and entry["changes"] == [] and model.calls == 2
