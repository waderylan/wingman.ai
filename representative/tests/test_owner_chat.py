import json
from pathlib import Path

import pytest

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


def tools(prefs, calendar=None, turn="turn-1"):
    chat = OwnerChat(Profile(), calendar, None, prefs, FIELDS, None, None)
    saved = []
    return {t.name: t.run for t in chat.tools(turn, saved)}, saved


def test_preference_change_is_saved_with_a_new_revision_and_a_numeric_value(prefs):
    run, saved = tools(prefs)
    result = run["set_preference"]({"id": "trip-budget-cap", "kind": "hard", "text": "At most $300 per person.",
                                    "field": "cost_per_person_usd", "op": "<=", "value": "300", "revision": 1})
    assert result["saved"] and result["revision"] == 2
    store = preferences.load(prefs)
    cap = next(p for p in store["preferences"] if p["id"] == "trip-budget-cap")
    assert (cap["value"], cap["source"], store["revision"]) == (300, "explicit", 2)
    assert len(store["preferences"]) == 4 and [c["saved"] for c in saved] == [True]


def test_stale_or_unchecked_preference_writes_are_rejected(prefs):
    run, saved = tools(prefs)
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
    run, saved = tools(prefs, calendar)
    args = {"summary": "Cousin's wedding", "start": "2030-01-19T14:00", "end": "2030-01-19T22:00"}
    first, second = run["create_event"](args), run["create_event"](args)
    assert len(calendar.events) == 1 and first["uid"] == second["uid"]
    assert first["start"] == "2030-01-19T14:00:00-08:00"  # read in the owner's timezone
    run_next_turn, _ = tools(prefs, calendar, turn="turn-2")
    run_next_turn["create_event"](args)
    assert len(calendar.events) == 2
