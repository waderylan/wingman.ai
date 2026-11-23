import asyncio
import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.agent.owner_chat import OwnerChat
from representative.tools import preferences
from representative.tools.nextcloud import describe

ROOT = Path(__file__).resolve().parents[2]
PERSONA = ROOT / "data" / "personas" / "juniper-vale"
FIELDS = json.loads((ROOT / "domains" / "weekend-trip.json").read_text())["proposal_fields"]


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
        return ["Group g: told that your evaluation inputs changed."]


def chat(prefs, calendar=None, checkpointer=None, notifier=None, transcript=None):
    return OwnerChat(Profile(), calendar, None, prefs, FIELDS, None, transcript, checkpointer or InMemorySaver(),
                     notifier)


def tools(prefs, calendar=None, turn="turn-1"):
    saved, to_confirm = [], []
    run = {t.name: t.run for t in chat(prefs, calendar).tools(turn, saved, to_confirm)}
    return run, saved, to_confirm


CAP_300 = {"id": "trip-budget-cap", "kind": "hard", "text": "At most $300 per person.",
           "field": "cost_per_person_usd", "op": "<=", "value": "300", "revision": 1}


def test_soft_preference_is_saved_at_once_with_a_new_revision_and_a_numeric_value(prefs):
    run, saved, to_confirm = tools(prefs)
    result = run["set_preference"]({"id": "prefer-under-250", "kind": "soft", "text": "Prefers under $250.",
                                    "field": "cost_per_person_usd", "op": "<=", "value": "250", "revision": 1})
    assert result["saved"] and result["revision"] == 2 and to_confirm == []
    store = preferences.load(prefs)
    new = next(p for p in store["preferences"] if p["id"] == "prefer-under-250")
    assert (new["value"], new["source"], store["revision"]) == (250, "explicit", 2)
    assert len(store["preferences"]) == 5 and [c["saved"] for c in saved] == [True]


@pytest.mark.parametrize("change", [CAP_300, {"id": "trip-budget-cap", "kind": "soft", "text": "Ideally under $400.",
                                              "field": "cost_per_person_usd", "op": "<=", "value": 400, "revision": 1},
                                    {"id": "no-red-eye", "kind": "hard", "text": "No red-eye travel.", "revision": 1}])
def test_creating_or_modifying_a_hard_requirement_waits_for_the_owner(prefs, change):
    before = prefs.read_bytes()
    run, saved, to_confirm = tools(prefs)
    result = run["set_preference"](change)
    assert not result["saved"] and result["waiting_for_owner_confirmation"]
    assert prefs.read_bytes() == before and len(to_confirm) == 1 and saved[0]["pending"]


def test_confirmation_survives_a_restart_and_saves_only_when_confirmed(prefs, tmp_path):
    async def scenario():
        run, _, to_confirm = tools(prefs)
        run["set_preference"](CAP_300)
        db = str(tmp_path / "confirmations.sqlite")
        async with AsyncSqliteSaver.from_conn_string(db) as saver:
            await chat(prefs, checkpointer=saver).confirmations.ainvoke(
                {"change": to_confirm[0]}, {"configurable": {"thread_id": "t1"}})
        assert preferences.load(prefs)["revision"] == 1
        notifier = RecordingNotifier()
        async with AsyncSqliteSaver.from_conn_string(db) as saver:  # a new process opens the same file
            restarted = chat(prefs, checkpointer=saver, notifier=notifier, transcript=tmp_path / "t.jsonl")
            pending = await restarted.pending_confirmations()
            assert [p["thread_id"] for p in pending] == ["t1"] and pending[0]["before"]["value"] == 400
            assert await restarted.resolve("t1", "approve") is None
            entry = await restarted.resolve("t1", "confirm")
            assert entry["changes"][0]["saved"] and entry["notices"] and notifier.calls == 1
            assert await restarted.resolve("t1", "confirm") is None
        cap = preferences.current(preferences.load(prefs), "trip-budget-cap")
        assert (cap["kind"], cap["value"]) == ("hard", 300)
    asyncio.run(scenario())


def test_cancel_or_a_change_made_meanwhile_saves_nothing(prefs, tmp_path):
    async def scenario():
        run, _, to_confirm = tools(prefs)
        run["set_preference"](CAP_300)
        run["set_preference"]({**CAP_300, "value": 350})
        owner = chat(prefs, notifier=RecordingNotifier(), transcript=tmp_path / "t.jsonl")
        for i, change in enumerate(to_confirm):
            await owner.confirmations.ainvoke({"change": change}, {"configurable": {"thread_id": f"t{i}"}})
        assert not (await owner.resolve("t0", "cancel"))["changes"][0]["saved"]
        store = preferences.load(prefs)
        preferences.save(prefs, {**to_confirm[0]["preference"], "value": 200}, store["revision"], FIELDS)
        stale = await owner.resolve("t1", "confirm")
        assert not stale["changes"][0]["saved"] and "changed after you were asked" in stale["changes"][0]["text"]
        assert preferences.current(preferences.load(prefs), "trip-budget-cap")["value"] == 200
    asyncio.run(scenario())


def test_stale_or_unchecked_preference_writes_are_rejected(prefs):
    run, saved, _ = tools(prefs)
    before = prefs.read_bytes()
    stale = run["set_preference"]({"id": "new-limit", "kind": "soft", "text": "x", "revision": 0})
    bad_field = run["set_preference"]({"id": "new-limit", "kind": "hard", "text": "x", "field": "hotel_stars",
                                       "op": ">=", "value": 3, "revision": 1})
    bad_value = run["set_preference"]({"id": "new-limit", "kind": "hard", "text": "x", "field": "travel_mode",
                                       "op": "in", "value": ["boat"], "revision": 1})
    assert not stale["saved"] and not bad_field["saved"] and not bad_value["saved"]
    assert prefs.read_bytes() == before and not any(c["saved"] for c in saved)


def test_repeated_create_in_one_turn_makes_one_event(prefs):
    calendar = RecordingCalendar()
    run, saved, _ = tools(prefs, calendar)
    args = {"summary": "Cousin's wedding", "start": "2030-01-19T14:00", "end": "2030-01-19T22:00"}
    first, second = run["create_event"](args), run["create_event"](args)
    assert len(calendar.events) == 1 and first["uid"] == second["uid"]
    assert first["start"] == "2030-01-19T14:00:00-08:00"  # read in the owner's timezone
    run_next_turn, _, _ = tools(prefs, calendar, turn="turn-2")
    run_next_turn["create_event"](args)
    assert len(calendar.events) == 2
