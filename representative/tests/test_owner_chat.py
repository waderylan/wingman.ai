"""The owner write path from chat: busy by default, rules scoped to the owner's applicability condition, must-have
changes held for confirmation, and a repeated create that makes one event."""

import asyncio
import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.agent.loop import ToolInputError
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_inputs import owner_says_tentative
from representative.agent.owner_writes import OwnerWrites
from representative.tools import preferences
from representative.tools.nextcloud import describe

ROOT = Path(__file__).resolve().parents[2]
PERSONA = ROOT / "data" / "personas" / "alice"
from schemas.proposals import domains
DOMAINS = domains()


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


CAP_300 = {"id": "trip-budget-cap", "kind": "hard", "text": "At most $300 per person.", "domain": "plan",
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


def test_a_numeric_rule_needs_no_technical_type_and_retains_arbitrary_scope(prefs):
    fee = {"id": "activity-fee", "kind": "soft", "text": "When playing pool, prefer under $10 per person",
           "scope": "Playing pool", "field": "cost_per_person_usd", "op": "<=", "value": 10, "revision": 1}
    run, changes = tools(prefs, fee["text"])
    assert run["set_rule"]({**fee, "subject": "owner"})["saved"]
    saved = preferences.current(preferences.load(prefs), "activity-fee")
    assert (saved["domain"], saved["scope"], saved["value"]) == ("plan", "Playing pool", 10)
    assert len(changes) == 1


def test_an_unsupported_condition_remains_the_complete_owner_text(prefs):
    said = "When helping at the shelter I prefer to walk small dogs after lunch."
    run, _ = tools(prefs, said)
    assert run["set_rule"]({"id": "dog-walks", "subject": "owner", "kind": "soft", "text": said, "scope": "Helping at the shelter",
                            "revision": 1})["saved"]
    saved = preferences.current(preferences.load(prefs), "dog-walks")
    assert saved["text"] == said and "field" not in saved and saved["scope"] == "Helping at the shelter"


def test_calendar_tool_ignores_an_incorrect_model_offset(prefs):
    calendar = RecordingCalendar()
    run, _ = tools(prefs, "Add dentist Saturday from 2 to 10 pm", calendar)
    saved = run["create_event"]({**WEDDING, "start": "2030-01-19T14:00-07:00",
                                "end": "2030-01-19T22:00-07:00"})
    assert describe(calendar.events[saved["uid"]])["start"] == "2030-01-19T14:00:00-08:00"


@pytest.mark.parametrize("owner_message,title,body", [
    ("Save a note titled Dinner ideas: Cedar Cafe has a quiet patio. Ask for a table outside if the weather is nice.",
     "Dinner ideas", "Cedar Cafe has a quiet patio. Ask for a table outside if the weather is nice."),
    ('Please create a note called "Packing: weekend": Bring a coat.\nCheck the forecast first.',
     "Packing: weekend", "Bring a coat.\nCheck the forecast first."),
    ("Add a note named 'Reading list' with the books we discussed.", "Reading list", "Model-selected body"),
    ("Save a note about next week's supplies", "Inferred title", "Model-selected body"),
])
def test_note_creation_preserves_explicit_owner_title_and_full_body(prefs, owner_message, title, body):
    class Notes:
        def list(self):
            return [self.record] if hasattr(self, "record") else []

        def create(self, title, content):
            self.record = {"id": 42, "title": title, "content": content}
            return self.record

    owner_writes = writes(prefs)
    owner_writes.notes = notes = Notes()
    chat = OwnerChat(Profile(), owner_writes, None, None)
    changes = []
    create = next(t.run for t in chat.tools("note-turn", owner_message, changes) if t.name == "create_note")
    assert create({"title": "Inferred title", "content": "Model-selected body"}) == {"saved": True, "id": 42}
    assert notes.record == {"id": 42, "title": title, "content": body}
    assert changes[0]["record"] == notes.record and changes[0]["title"] == title


@pytest.mark.parametrize("fails", [False, True])
def test_complete_named_note_writes_once_despite_earlier_done_reply(prefs, tmp_path, fails):
    from representative.tools.nextcloud import WriteError

    class Notes:
        calls = 0

        def list(self):
            return [self.record] if hasattr(self, "record") else []

        def get(self, note_id):
            return self.record

        def create(self, title, content):
            self.calls += 1
            if fails:
                raise WriteError("Nextcloud does not hold the note as written")
            self.record = {"id": 42, "title": title, "content": content}
            return self.record

    class UnusedModel:
        async def complete(self, messages, tools):
            pytest.fail("A complete named-note write does not depend on a model acknowledgment")

    class UnusedCoordinator:
        async def home(self):
            pytest.fail("Private note creation does not read group records")

    title, body = "Dinner ideas", "I must ask for a table outside. Check the weather first."
    prompt = f"Save a note titled {title}: {body}"
    notifier = RecordingNotifier()
    owner_writes = writes(prefs, notifier=notifier)
    owner_writes.notes = notes = Notes()
    chat = OwnerChat(Profile(), owner_writes, UnusedModel(), tmp_path / "notes.jsonl")
    chat.coordinator = UnusedCoordinator()
    chat._append({"role": "owner", "text": prompt})
    chat._append({"role": "representative", "text": "Done.", "changes": []})
    entry = asyncio.run(chat.reply(prompt))
    assert notes.calls == 1 and len(entry["changes"]) == 1
    change = entry["changes"][0]
    assert change["kind"] == "note" and change["saved"] is not fails
    assert "Done" not in entry["text"]
    if fails:
        assert change["error"] == "Could not save this change" and "record" not in change
        assert notifier.calls == 0
    else:
        assert change["record"] == {"id": 42, "title": title, "content": body}
        assert entry["text"] == "" and notifier.calls == 1
    assert entry["notices"] == ([] if fails else ["Trip · re-checking"])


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
    result = run["set_rule"]({**change, "subject": "owner"})
    assert not result["saved"] and result["waiting_for_owner_confirmation"]
    assert prefs.read_bytes() == before and changes[0]["pending"] and changes[0]["confirm"]["preference"]


@pytest.mark.parametrize("said,kind", [
    ("Save a preference, not a must-have: I like morning plans better when possible.", "soft"),
    ("I never take red-eye flights.", "hard")])
def test_firm_words_ask_for_confirmation_but_the_typed_kind_decides_must_have(prefs, said, kind):
    before = prefs.read_bytes()
    run, changes = tools(prefs, said)
    result = run["set_rule"]({"id": "owner-rule", "subject": "owner", "kind": kind, "text": said, "revision": 1})
    assert result["waiting_for_owner_confirmation"] and prefs.read_bytes() == before
    assert changes[0]["confirm"]["preference"]["kind"] == kind


def test_a_rule_about_someone_else_is_not_offered_to_the_owner(prefs):
    before = prefs.read_bytes()
    said = "Carol told me she never stays out past 9pm."
    run, changes = tools(prefs, said)
    with pytest.raises(ToolInputError):
        run["set_rule"]({"id": "carol-curfew", "subject": "someone_else", "kind": "hard", "text": said, "revision": 1})
    assert changes == [] and prefs.read_bytes() == before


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
        assert not stale["saved"] and stale["error"] == "It changed after you were asked"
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


def test_a_repeating_create_makes_one_busy_series_and_rejects_a_bad_repeat(prefs):
    calendar = RecordingCalendar()
    run, _ = tools(prefs, "Add work every weekday 9 to 6", calendar)
    work = {"summary": "Work", "start": "2030-01-07T09:00", "end": "2030-01-07T18:00",
            "repeat": {"days": ["MO", "TU", "WE", "TH", "FR"]}}
    first, second = run["create_event"](work), run["create_event"](work)
    assert len(calendar.events) == 1 and first["uid"] == second["uid"]
    saved = describe(calendar.events[first["uid"]])
    assert saved["repeat"] == {"days": ["MO", "TU", "WE", "TH", "FR"], "until": None} and saved["tentative"] is False
    with pytest.raises(ToolInputError):
        run["create_event"]({**work, "summary": "Gym", "repeat": {"days": ["FUNDAY"]}})


class Claims:
    """A model that says it saved something without calling any tool."""

    def __init__(self, content="Got it. I've saved the rule."):
        self.calls = 0
        self.content = content

    async def complete(self, messages, tools):
        from representative.models.client import Completion
        self.calls += 1
        return Completion(content=self.content, tool_calls=[], finish_reason="stop", provider="test",
                          model="test", usage={}, seconds=0.0)


def test_a_claimed_write_without_a_tool_call_is_not_shown_as_saved(prefs, tmp_path):
    model = Claims()
    chat = OwnerChat(Profile(), writes(prefs), model=model, transcript_path=tmp_path / "t.jsonl")
    entry = asyncio.run(chat.reply("For study sessions, never more than $10 per person; a must-have"))
    assert entry["text"] == "Nothing was saved. Try again." and entry["changes"] == [] and model.calls == 2


def test_bare_done_without_a_write_retries_then_reports_nothing_saved(prefs, tmp_path):
    model = Claims("Done.")
    chat = OwnerChat(Profile(), writes(prefs), model, tmp_path / "done.jsonl")
    entry = asyncio.run(chat.reply("Save a note about bringing my library card on Friday."))
    assert model.calls == 2 and entry["changes"] == []
    assert entry["text"] == "Nothing was saved. Try again."


def test_private_group_tools_are_member_scoped_read_only_and_return_links(prefs):
    class Coordinator:
        async def home(self):
            return {"groups": [{"id": "mine", "title": "Dinner"}]}

        async def group(self, group_id):
            assert group_id == "mine"
            return {"group": {"id": "mine", "title": "Dinner", "current_proposal_id": "p1"}}

    chat = OwnerChat(Profile(), writes(prefs), None, None)
    chat.coordinator = Coordinator()
    chat.private_evaluation = lambda gid, pid: {"sources": [{"title": "Private note"}]}
    links = []
    tools = {t.name: t.run for t in asyncio.run(chat.group_tools(links))}
    assert set(tools) == {"list_groups", "read_group"}
    assert tools["list_groups"]({})["groups"][0]["id"] == "mine"
    assert asyncio.run(tools["read_group"]({"group_id": "mine"}))["private_evidence"]["sources"][0]["title"] == "Private note"
    assert links == [{"group_id": "mine", "title": "Dinner"}]
    with pytest.raises(ToolInputError):
        asyncio.run(tools["read_group"]({"group_id": "someone-elses"}))


def test_check_plans_reads_current_groups_without_model_writes_or_changing_pending_task(prefs, tmp_path):
    from representative.agent.intake import STARTERS
    class Coordinator:
        def __init__(self): self.reads = []
        async def home(self):
            self.reads.append("home")
            return {"groups": [{"id": "mine", "title": "Workshop"}]}
        async def group(self, gid):
            self.reads.append(gid)
            return {"group": {"id": gid, "title": "Workshop", "state": "AwaitingOwners", "current_proposal_id": "p1",
                "members": [{"owner_id": "alice", "name": "Alice"}, {"owner_id": "bob", "name": "Bob"}]},
                "proposals": [{"id": "p1", "terms": {}, "decisions": [{"owner_id": "alice", "decision": "approve"}]}]}
    chat = OwnerChat(Profile(), writes(prefs), None, tmp_path / "private.jsonl")
    chat.coordinator = coordinator = Coordinator()
    pending = {"pending_rule": {"thread_id": "confirm-1"}, "pending_question": "Confirm this rule?", "statement": "Keep my existing rule"}
    chat.task = pending.copy()
    chat.state.put("private", pending)
    chat.tools = lambda *args: pytest.fail("Check plans cannot construct write tools")
    chat.private_evaluation = lambda *args: pytest.fail("Checking status cannot read private evidence")
    chat.writes.after = lambda *args: pytest.fail("Check plans cannot invoke write notifications")
    result = asyncio.run(chat.reply(STARTERS["check"], "check-plans-01", read_only=True))
    assert coordinator.reads == ["home", "mine"]
    assert "waiting for Bob to approve" in result["text"]
    assert result["changes"] == [] and result["links"] == [{"group_id": "mine", "title": "Workshop"}]
    assert chat.task == pending and chat.state.get("private") == pending
    assert asyncio.run(chat.reply(STARTERS["check"], "check-plans-01", read_only=True)) == result
    assert coordinator.reads == ["home", "mine"]
    with pytest.raises(ValueError):
        asyncio.run(chat.reply(STARTERS["check"], "check-plans-01"))


def test_check_plans_does_not_claim_empty_groups_when_coordinator_is_unavailable(prefs, tmp_path):
    class Coordinator:
        async def home(self): raise RuntimeError("offline")
    chat = OwnerChat(Profile(), writes(prefs), None, tmp_path / "private.jsonl")
    chat.coordinator = Coordinator()
    with pytest.raises(ToolInputError, match="unavailable"):
        asyncio.run(chat.reply("Check my plans", "check-offline-01", read_only=True))
    asyncio.run(chat.recover_pending())
    assert chat.state.pending_turns() == ["check-offline-01"]
    assert len(chat.transcript()) == 1
    assert all(e["role"] == "owner" for e in chat.transcript())


def test_private_pending_status_routes_once_filters_current_records_and_never_reads_private_evidence(prefs, tmp_path):
    from representative.models.client import Completion, ToolCall

    class Coordinator:
        def __init__(self): self.homes, self.reads, self.decided = 0, [], False
        async def home(self):
            self.homes += 1
            groups = [{"id": str(i), "title": f"Workshop {i}"} for i in range(30)]
            if self.homes > 1:
                groups.append({"id": "new", "title": "New workshop"})
            pending = ([] if self.decided else [{"group_id": "3", "proposal_id": "p-3"}])
            if self.homes > 1:
                pending.append({"group_id": "new", "proposal_id": "p-new"})
            return {"groups": groups, "pending": pending}
        async def group(self, gid):
            self.reads.append(gid)
            return {"group": {"id": gid, "title": f"Workshop {gid}", "state": "AwaitingOwners",
                "current_proposal_id": f"p-{gid}", "members": [
                    {"owner_id": "alice", "name": "Alice"}, {"owner_id": "bob", "name": "Bob"}]},
                "proposals": [{"id": f"p-{gid}", "terms": {}, "decisions": []}],
                "private_evidence": {"raw": "PRIVATE_RECORD_SENTINEL" * 10000}}

    class Model:
        def __init__(self): self.calls, self.selected = 0, False
        async def complete(self, messages, tools):
            self.calls += 1
            assert tools[0]["function"]["name"] == "route_owner_message"
            assert len(json.dumps(messages)) < 15000 and "PRIVATE_RECORD_SENTINEL" not in json.dumps(messages)
            return Completion(content="", tool_calls=[ToolCall("route", "route_owner_message", {
                "group_ids": ["3"], "access": "group_status", "status_scope": "selected" if self.selected else "all", "only_needing_decision": True})],
                finish_reason="tool_calls", provider="simulated", model="simulated", usage={}, seconds=0)

    model = Model()
    chat = OwnerChat(Profile(), writes(prefs), model, tmp_path / "status.jsonl")
    chat.coordinator = coordinator = Coordinator()
    chat.private_evaluation = lambda *args: pytest.fail("A status request cannot read private evidence")
    chat.tools = lambda *args: pytest.fail("A status request cannot construct owner-write tools")
    chat.writes.after = lambda *args: pytest.fail("A status request cannot send write notices")
    chat.task = {"records": {"private": "PRIVATE_RECORD_SENTINEL" * 10000}}
    chat._append({"role": "representative", "text": "A note is saved.", "changes": [{
        "saved": True, "kind": "note", "record": {"content": "PRIVATE_RECORD_SENTINEL" * 10000}}]})
    first = asyncio.run(chat.reply("Which of my existing plans still needs a decision from me?", "pending-status-01"))
    assert model.calls == 1 and coordinator.reads == ["3", "new"]
    assert {link["group_id"] for link in first["links"]} == {"3", "new"}
    assert first["text"] == "2 plans need your approval." and first["changes"] == []
    coordinator.decided = True
    coordinator.reads.clear()
    second = asyncio.run(chat.reply("Which of my existing plans still needs a decision from me?", "pending-status-02"))
    assert model.calls == 2 and coordinator.reads == ["new"]
    assert [link["group_id"] for link in second["links"]] == ["new"]
    model.selected = True
    coordinator.reads.clear()
    scoped = asyncio.run(chat.reply("Does that one still need my decision?", "pending-status-03"))
    assert model.calls == 3 and coordinator.reads == [] and scoped["links"] == []


def test_private_status_retries_read_current_state_without_reclassifying_or_blocking_recovery(prefs, tmp_path):
    from representative.models.client import Completion, ToolCall

    class Coordinator:
        def __init__(self): self.calls, self.available = 0, False
        async def home(self):
            self.calls += 1
            if self.calls > 1 and not self.available:
                raise RuntimeError("controlled coordinator interruption")
            return {"groups": [], "pending": []}
    class Model:
        def __init__(self): self.calls = 0
        async def complete(self, messages, tools):
            self.calls += 1
            return Completion(content="", tool_calls=[ToolCall("route", "route_owner_message", {
                "group_ids": [], "access": "group_status", "only_needing_decision": True})],
                finish_reason="tool_calls", provider="simulated", model="simulated", usage={}, seconds=0)
    model = Model()
    chat = OwnerChat(Profile(), writes(prefs), model, tmp_path / "status.jsonl")
    chat.coordinator = coordinator = Coordinator()
    with pytest.raises(ToolInputError, match="unavailable"):
        asyncio.run(chat.reply("Do any plans need my approval?", "pending-status-retry"))
    asyncio.run(chat.recover_pending())
    assert model.calls == 1 and chat.state.pending_turns() == ["pending-status-retry"]
    coordinator.available = True
    result = asyncio.run(chat.reply("Do any plans need my approval?", "pending-status-retry"))
    assert result["text"] == "No plans currently need your approval." and model.calls == 1
    assert len([entry for entry in chat.transcript() if entry["role"] == "owner"]) == 1


def test_a_skipped_answer_is_reported_as_skipped_not_as_the_owners_own_objection(prefs, tmp_path):
    class Coordinator:
        async def home(self):
            return {"groups": [{"id": "mine", "title": "Workshop"}], "reopen": []}
        async def group(self, gid):
            return {"group": {"id": gid, "title": "Workshop", "state": "Revising", "current_proposal_id": "p1",
                "members": [{"owner_id": "alice", "name": "Alice"}, {"owner_id": "bob", "name": "Bob"}]},
                "proposals": [{"id": "p1", "terms": {}, "decisions": [], "evaluations": [
                    {"owner_id": "alice", "purpose": "evaluate", "verdict": "objection", "skipped": True,
                     "reasons": [{"category": "hard_requirement"}]}]}]}
    chat = OwnerChat(Profile(), writes(prefs), None, tmp_path / "status.jsonl")
    chat.coordinator = Coordinator()
    chat.private_evaluation = lambda *args: None
    result = asyncio.run(chat.reply("Check my plans", "check-plans-skipped", read_only=True))
    assert "The organizer skipped your answer" in result["text"] and "must-have" not in result["text"]


def test_check_plans_preserves_a_known_reopen_notice_without_reading_private_evidence(prefs, tmp_path):
    class Coordinator:
        async def home(self):
            return {"groups": [{"id": "mine", "title": "Workshop"}], "reopen": [{"group_id": "mine"}]}
        async def group(self, gid):
            return {"group": {"id": gid, "title": "Workshop", "state": "Agreed", "current_proposal_id": "p1",
                "members": [{"owner_id": "alice", "name": "Alice"}, {"owner_id": "bob", "name": "Bob"}]},
                "proposals": [{"id": "p1", "terms": {}, "decisions": [],
                    "evaluations": [{"owner_id": "alice", "purpose": "evaluate", "verdict": "acceptable"}]}]}
    chat = OwnerChat(Profile(), writes(prefs), None, tmp_path / "status.jsonl")
    chat.coordinator = Coordinator()
    chat.private_evaluation = lambda *args: pytest.fail("Status cannot read raw private evidence")
    result = asyncio.run(chat.reply("Check my plans", "check-plans-reopen", read_only=True))
    assert "Your information has changed since the last check" in result["text"]
    assert "Your check found no objection" not in result["text"]


def test_private_group_reply_uses_recorded_approvals_and_dates_instead_of_model_claims(prefs, tmp_path):
    from representative.models.client import Completion, ToolCall

    class Coordinator:
        async def home(self):
            return {"groups": [{"id": "mine", "title": "Dinner"}]}

        async def group(self, gid):
            return {"group": {"id": gid, "title": "Dinner", "state": "AwaitingOwners",
                "current_proposal_id": "p1", "proposal_fields": DOMAINS["plan"]["proposal_fields"],
                "members": [{"owner_id": "alice", "name": "Alice", "required": True},
                            {"owner_id": "bob", "name": "Bob", "required": True}]},
                "proposals": [{"id": "p1", "terms": {"start": "2026-12-04T18:00:00-08:00"},
                    "evaluations": [{"owner_id": "alice", "purpose": "evaluate", "verdict": "acceptable"}],
                    "decisions": []}]}

    class Model:
        def __init__(self):
            self.calls = 0

        async def complete(self, messages, tools):
            self.calls += 1
            return Completion(content="Both approved it for Thursday. I'll update the proposal.",
                tool_calls=[ToolCall("route", "route_owner_message", {"group_ids": ["mine"], "access": "group_read"})],
                finish_reason="stop", provider="test", model="test", usage={}, seconds=0)

    chat = OwnerChat(Profile(), writes(prefs), Model(), tmp_path / "private.jsonl")
    chat.coordinator = Coordinator()
    chat._append({"role": "owner", "text": "For dinners I must keep cost below $35."})
    chat._append({"role": "representative", "text": "The dinner is approved as-is."})
    result = asyncio.run(chat.reply("What is happening with dinner with Bob, and does it work for me?"))
    assert "Friday, Dec 4" in result["text"] and "waiting for Alice and Bob to approve" in result["text"]
    assert "Your check found no objection" in result["text"] and "Thursday" not in result["text"]
    assert "I'll update" not in result["text"] and result["changes"] == []


def test_unsaved_memory_acknowledgment_requires_rule_tool_or_truthful_failure(prefs, tmp_path):
    from representative.models.client import Completion

    class Model:
        def __init__(self):
            self.calls = 0

        async def complete(self, messages, tools):
            self.calls += 1
            if tools[0]["function"]["name"] == "route_owner_message":
                from representative.models.client import ToolCall
                return Completion(content="", tool_calls=[ToolCall("route", "route_owner_message", {"group_ids": [], "access": "rule_write"})],
                                  finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)
            return Completion(content="I'll keep that rule in mind for future dinner proposals.", tool_calls=[],
                              finish_reason="stop", provider="test", model="test", usage={}, seconds=0)

    model = Model()
    chat = OwnerChat(Profile(), writes(prefs), model, tmp_path / "rules.jsonl")
    class Coordinator:
        async def home(self): return {"groups": []}
    chat.coordinator = Coordinator()
    entry = asyncio.run(chat.reply("For dinners, I must keep the cost at or below $35 per person."))
    assert model.calls == 3 and entry["changes"] == []
    assert "keep that rule in mind" not in entry["text"] and "saved" in entry["text"].lower()


@pytest.mark.parametrize("verdict,expected", [("acceptable", "found no objection"),
    ("unknown", "could not confirm"), ("owner_input_required", "needs your review")])
def test_group_summary_uses_requested_zone_viewer_title_and_exact_verdict(verdict, expected):
    from representative.agent.group_conversation import group_reply
    from zoneinfo import ZoneInfo

    group = {"title": "Dinner with Bob", "domain_title": "Dinner", "state": "AwaitingOwners",
        "current_proposal_id": "p1", "proposal_fields": DOMAINS["plan"]["proposal_fields"],
        "members": [{"owner_id": "alice", "name": "Alice", "role": "organizer"},
                    {"owner_id": "bob", "name": "Bob", "role": "participant"}]}
    view = {"group": group, "proposals": [{"id": "p1", "terms": {"start": "2026-12-12T21:00:00-05:00"},
        "decisions": [], "evaluations": [{"owner_id": "bob", "verdict": verdict, "reasons": []}]}]}
    text = group_reply(view, "bob", ZoneInfo("America/Los_Angeles"))
    assert text.startswith("Dinner with Alice on Saturday, Dec 12 at 6:00 PM PST:") and expected in text
    group["title"] = "Saturday supper"
    assert group_reply(view, "bob", ZoneInfo("America/Los_Angeles")).startswith("Saturday supper on")
