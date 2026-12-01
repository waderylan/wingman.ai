"""First-run setup: the model proposes into a saved draft and writes nothing; Save applies each item through the
owner write path once, however often it is pressed; must-haves stay confirmations; the preview uses only the
owner's saved records and sends nothing anywhere. No servers or real models run."""

import asyncio
import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import icalendar
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic_ai.exceptions import UnexpectedModelBehavior

from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.owner_writes import OwnerWrites
from representative.agent.setup import Locked, Setup
from representative.models.client import Completion, ToolCall
from representative.tools import preferences
from representative.tools.calendar import WEEKDAYS, events_between, repeat_rule
from representative.tools.nextcloud import WriteError, describe
from schemas.proposals import domains

DOMAINS = domains()
ZONE = ZoneInfo("America/Los_Angeles")
PROFILE = {"id": "rhea", "name": "Rhea", "timezone": ZONE.key, "simulated": False}
CLIMBING = {"summary": "Climbing", "days": ["TU", "TH"], "start_time": "18:00", "end_time": "20:00"}
CAP = {"text": "Never spend more than $50 per person", "scope": "", "field": "cost_per_person_usd", "op": "<=", "value": 50}


class Calendar:
    """Stands in for Nextcloud: a repeated create of the same UID is a no-op."""

    def __init__(self):
        self.cal = icalendar.Calendar()
        self.creates = 0

    def create(self, cal):
        event = cal.events[0]
        self.creates += 1
        if not any(str(e["UID"]) == str(event["UID"]) for e in self.cal.events):
            self.cal.add_component(event)
        return describe(event)

    def events(self, start, end, zone):
        repeating = {str(e["UID"]): "RRULE" in e for e in self.cal.events}
        return [{**e, "repeats": repeating[e["uid"]]} for e in events_between(self.cal, start, end, zone)]


class Notes:
    """A create that stores the note but cannot confirm it, as Nextcloud can after a timeout."""

    def __init__(self, unconfirmed=False):
        self.records, self.creates, self.unconfirmed = [], 0, unconfirmed

    def list(self):
        return [{"id": r["id"], "title": r["title"]} for r in self.records]

    def get(self, note_id):
        return next(r for r in self.records if r["id"] == note_id)

    def create(self, title, content):
        self.creates += 1
        self.records.append({"id": len(self.records) + 1, "title": title, "content": content})
        if self.unconfirmed and self.creates == 1:
            raise WriteError("Nextcloud does not hold the note as written")
        return self.records[-1]


class Notifier:
    async def context_changed(self):
        return []


class Model:
    """Returns the scripted record lists, one per model call."""

    def __init__(self, *outputs):
        self.outputs, self.calls = list(outputs), 0

    async def complete(self, messages, tools):
        self.calls += 1
        return Completion(content="", tool_calls=[ToolCall("c", tools[0]["function"]["name"], {"records": self.outputs.pop(0)})],
                          finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)


def owner(tmp_path, *outputs, notes=None):
    prefs = tmp_path / "preferences.json"
    if not prefs.exists():
        prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
    writes = OwnerWrites(Calendar(), notes or Notes(), prefs, DOMAINS, Notifier(), InMemorySaver())
    model = Model(*outputs)
    return Setup(PROFILE, DOMAINS, model, writes, tmp_path / "setup.json", None), writes, model


def stored(writes):
    return preferences.load(writes.preferences_path)["preferences"]


def test_answers_only_propose_and_the_draft_survives_a_reload(tmp_path):
    async def run():
        setup, writes, _ = owner(tmp_path, [CLIMBING])
        await setup.answer("routine", "Climbing Tuesday and Thursday from 6 to 8 pm")
        reloaded, *_ = owner(tmp_path)
        view = await reloaded.view()
        assert [(i["kind"], i["state"], i["days"], i["start_time"]) for i in view["items"]] == [("event", "proposed", ["TU", "TH"], "18:00")]
        assert view["steps"][0]["answer"].startswith("Climbing") and writes.calendar.creates == 0
        assert stored(writes) == []
    asyncio.run(run())


def test_save_goes_through_the_write_path_and_a_retry_creates_nothing_twice(tmp_path):
    async def run():
        notes = Notes(unconfirmed=True)
        setup, writes, _ = owner(tmp_path, [CLIMBING], [{"title": "Allergy", "content": "No peanuts."}], notes=notes)
        await setup.answer("routine", "Climbing Tuesday and Thursday from 6 to 8 pm")
        await setup.answer("notes", "I am allergic to peanuts. No peanuts.")
        for _ in range(3):
            view = await setup.save()
            assert [i["state"] for i in view["items"]] == ["saved", "saved"]
        assert writes.calendar.creates == 1 and len(writes.calendar.cal.events) == 1
        assert notes.creates == 1 and len(notes.records) == 1
        assert "RRULE" in writes.calendar.cal.events[0]
    asyncio.run(run())


def test_a_proposed_must_have_waits_for_confirmation_and_is_asked_once(tmp_path):
    async def run():
        setup, writes, _ = owner(tmp_path, [CAP])
        await setup.answer("must_haves", "Never spend more than $50 per person.")
        view = await setup.save()
        assert stored(writes) == [] and view["items"][0]["state"] == "waiting"
        await setup.save()
        assert len(await writes.pending_confirmations()) == 1
        await writes.resolve(view["items"][0]["thread_id"], "confirm")
        view = await setup.save()
        assert view["items"][0]["state"] == "saved" and len(stored(writes)) == 1
        assert await writes.pending_confirmations() == []
    asyncio.run(run())


def test_a_wish_is_saved_directly_and_a_never_in_a_wish_still_needs_confirmation(tmp_path):
    async def run():
        setup, writes, _ = owner(tmp_path, [{"text": "I like somewhere quiet", "scope": ""}, {"text": "Never loud bars", "scope": ""}])
        await setup.answer("preferences", "I like somewhere quiet. Never loud bars.")
        view = await setup.save()
        assert [(i["rule"]["kind"], i["state"]) for i in view["items"]] == [("soft", "saved"), ("hard", "waiting")]
        assert [r["text"] for r in stored(writes)] == ["I like somewhere quiet"]
    asyncio.run(run())


def test_a_stated_condition_stays_the_rules_scope_even_when_the_model_also_gives_a_field(tmp_path):
    async def run():
        outdoors = {"text": "I prefer outdoor stuff on weekends", "field": "activity", "op": "==", "value": "outdoor stuff"}
        setup, _, model = owner(tmp_path, [outdoors], [{**outdoors, "scope": "on weekends"}])
        await setup.answer("preferences", "I prefer outdoor stuff on weekends")
        assert model.calls == 2
        assert [i["rule"]["scope"] for i in (await setup.view())["items"]] == ["on weekends"]
    asyncio.run(run())


@pytest.mark.parametrize("step,record", [
    ("routine", {**CLIMBING, "end_time": "17:00"}),
    ("routine", {**CLIMBING, "days": ["XX"]}),
    ("routine", {**CLIMBING, "start_time": "6pm"}),
    ("must_haves", {"text": "Never on Sundays", "scope": ""}),
    ("must_haves", {**CAP, "op": "contains"}),
    ("notes", {"title": "", "content": "x"}),
])
def test_code_rejects_invalid_proposals_and_the_model_gets_to_correct_them(tmp_path, step, record):
    async def run():
        answer = "Climbing Tuesday and Thursday 6 to 8 pm. Never spend more than $50 per person."
        good = {"routine": CLIMBING, "must_haves": CAP, "notes": {"title": "Allergy", "content": "No peanuts."}}[step]
        setup, _, model = owner(tmp_path, [record], [good])
        await setup.answer(step, answer)
        assert model.calls == 2 and len((await setup.view())["items"]) == 1
        (tmp_path / "second").mkdir()
        setup, _, model = owner(tmp_path / "second", *([[record]] * 3))
        with pytest.raises(UnexpectedModelBehavior):
            await setup.answer(step, answer)
        assert (await setup.view())["items"] == []
    asyncio.run(run())


def test_an_edit_is_checked_again_and_a_saved_item_cannot_be_edited(tmp_path):
    async def run():
        setup, _, _ = owner(tmp_path, [CLIMBING])
        await setup.answer("routine", "Climbing Tuesday and Thursday from 6 to 8 pm")
        item = (await setup.view())["items"][0]
        with pytest.raises(ValueError):
            await setup.edit(item["id"], {"end_time": "17:00"})
        await setup.edit(item["id"], {"summary": "Bouldering", "days": ["MO"]})
        await setup.save()
        with pytest.raises(Locked):
            await setup.edit(item["id"], {"summary": "Other"})
    asyncio.run(run())


def test_missing_setup_is_read_from_the_owners_records(tmp_path):
    async def run():
        setup, writes, _ = owner(tmp_path)
        assert await setup.missing(False) == ["routine", "rules", "friends"]
        assert await setup.missing(None) == ["routine", "rules"]
        start = datetime.now(ZONE).replace(hour=7, minute=0, second=0, microsecond=0)
        writes.create_event("a@representative", "Class", start, start.replace(hour=8), repeat=repeat_rule(WEEKDAYS))
        preferences.save(writes.preferences_path, {"id": "quiet", "kind": "soft", "source": "explicit", "text": "Somewhere quiet"},
                         1, DOMAINS)
        assert await setup.missing(True) == []
    asyncio.run(run())


class Source:
    def __init__(self, writes):
        self.writes = writes

    def profile(self):
        return PROFILE

    def preferences(self):
        return stored(self.writes)

    def notes(self):
        return []

    def events_between(self, start, end):
        return events_between(self.writes.calendar.cal, start, end, ZONE)


class NoModel:
    calls = 0

    async def complete(self, messages, tools):
        NoModel.calls += 1
        raise AssertionError("the preview calls no model")


def previewing(tmp_path, rules):
    setup, writes, _ = owner(tmp_path)
    for number, rule in enumerate(rules, 1):
        preferences.save(writes.preferences_path, {"source": "explicit", **rule}, number, DOMAINS)
    start = datetime.now(ZONE).replace(hour=7, minute=0, second=0, microsecond=0)
    writes.create_event("a@representative", "Climbing", start, start.replace(hour=8), repeat=repeat_rule(WEEKDAYS))
    worker = CoordinationWorker(Source(writes), NoModel(), evidence_path=tmp_path / "evidence.sqlite")
    setup.preview_check = worker.preview
    return setup, worker


def test_the_preview_uses_saved_records_and_makes_no_model_call_or_saved_evaluation(tmp_path):
    cap = {"id": "cap", "kind": "hard", "text": "At most $50 per person", "field": "cost_per_person_usd", "op": "<=", "value": 50}
    setup, worker = previewing(tmp_path, [cap])
    examples = asyncio.run(setup.preview())
    assert [(e["works"], e.get("event"), e.get("rule", {}).get("id")) for e in examples] == [
        (False, "Climbing", None), (True, None, None), (False, None, "cap")]
    assert NoModel.calls == 0
    assert sqlite3.connect(tmp_path / "evidence.sqlite").execute("SELECT COUNT(*) FROM private_evaluations").fetchone() == (0,)


def test_a_rule_only_a_model_could_read_leaves_that_example_out_rather_than_guessing(tmp_path):
    never = {"id": "sundays", "kind": "hard", "text": "Never on Sundays"}
    setup, _ = previewing(tmp_path, [never])
    assert [(e["works"], e.get("event")) for e in asyncio.run(setup.preview())] == [(False, "Climbing")]


def test_the_setup_routes_need_the_owners_session_and_report_what_is_missing(tmp_path):
    from types import SimpleNamespace

    from representative.agent.membership import Membership
    from representative.chat.api import build_owner_app
    from representative.disclosure.probing import RequestLedger
    from representative.tests.test_owner_api import Coordinator, SESSIONS, host_for, signed_in

    setup, writes, _ = owner(tmp_path, [CLIMBING])
    coordinator = Coordinator()
    app = build_owner_app({**PROFILE, "id": "rhea"}, SESSIONS, coordinator, InMemorySaver(), writes, SimpleNamespace(), None,
                          Membership(coordinator, tmp_path / "grants.json", tmp_path / "sharing.json"),
                          RequestLedger(tmp_path / "ledger.sqlite"), setup=setup)
    client = host_for(tmp_path, {"rhea": app})
    assert client.get("/api/setup/status").status_code == 401
    headers = signed_in(client, "rhea")
    assert client.get("/api/setup/status").json() == {"missing": ["routine", "rules", "friends"]}
    assert client.post("/api/setup/steps/routine/answer", json={"text": "Climbing"}).status_code == 403
    items = client.post("/api/setup/steps/routine/answer", json={"text": "Climbing"}, headers=headers).json()["items"]
    assert client.put(f"/api/setup/items/{items[0]['id']}", json={"end_time": "17:00"}, headers=headers).status_code == 422
    assert client.post("/api/setup/save", headers=headers).json()["items"][0]["state"] == "saved"
    assert client.get("/api/setup/status").json() == {"missing": ["rules", "friends"]}


def test_answering_again_after_saving_proposes_only_what_is_new_and_replaces_failed_items(tmp_path):
    yoga = {"summary": "Yoga", "days": ["MO"], "start_time": "07:00", "end_time": "08:00"}

    async def run():
        setup, writes, _ = owner(tmp_path, [CLIMBING], [CLIMBING, yoga], [yoga])
        await setup.answer("routine", "Climbing Tuesday and Thursday from 6 to 8 pm")
        await setup.save()
        await setup.answer("routine", "Climbing Tuesday and Thursday from 6 to 8 pm, and yoga Mondays 7 to 8 am")
        assert [(i["summary"], i["state"]) for i in (await setup.view())["items"]] == [("Climbing", "saved"), ("Yoga", "proposed")]
        await setup.save()
        assert writes.calendar.creates == 2

        draft = json.loads(setup.path.read_text())
        draft["items"][1]["result"] = {"saved": False, "pending": False, "error": "unavailable"}
        setup.path.write_text(json.dumps(draft))
        assert (await setup.view())["items"][1]["state"] == "failed"
        await setup.answer("routine", "Yoga Mondays 7 to 8 am")
        assert [(i["summary"], i["state"]) for i in (await setup.view())["items"]] == [("Climbing", "saved"), ("Yoga", "proposed")]
    asyncio.run(run())


def test_example_plans_use_the_fields_the_planning_contract_declares(tmp_path):
    outing = {"id": "outing", "title": "Outing", "proposal_fields": [
        {"name": "what", "label": "What", "type": "string"},
        {"name": "begins", "label": "Begins", "type": "datetime", "role": "window_start"},
        {"name": "ends", "label": "Ends", "type": "datetime", "role": "window_end"},
        {"name": "note", "label": "Note", "type": "string", "required": False},
        {"name": "payment", "label": "Payment", "type": "enum", "values": ["free", "paid", "unclear"], "unresolved_values": ["unclear"]},
        {"name": "price_usd", "label": "Price", "type": "number", "unit": "usd", "minimum": 0,
         "applicable_when": {"field": "payment", "values": ["paid", "unclear"]}}]}
    setup, writes, _ = owner(tmp_path)
    setup = Setup(PROFILE, {"outing": outing}, None, writes, tmp_path / "other.json", None)
    now = datetime.now(ZONE)
    limit = {"kind": "hard", "field": "price_usd", "op": "<=", "value": 20}
    plans = setup._example_plans(now, [], [limit, {**limit, "field": "cost_per_person_usd"}])
    assert [p["terms"]["payment"] for p in plans] == ["free", "paid"] and plans[1]["terms"]["price_usd"] == 30
    assert set(plans[0]["terms"]) == {"what", "begins", "ends", "payment"} and plans[0]["terms"]["what"] == "Example what"

    without_window = {**outing, "proposal_fields": [f for f in outing["proposal_fields"] if "role" not in f]}
    assert Setup(PROFILE, {"outing": without_window}, None, writes, tmp_path / "x.json", None)._example_plans(now, [], [limit]) == []
