import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from representative.agent import intake as intake_module
from representative.agent.intake import Intake, relative_day, request_problems
from representative.agent.intake_updates import _date_bounds, _spending_cap
from representative.agent import intake_research
from representative.agent.owner_chat import plain
from representative.models.client import Completion, ToolCall
from schemas.requests import request_values_schema
from schemas.proposals import domains

ROOT = Path(__file__).resolve().parents[2]
DOMAINS = domains()
PROFILE = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
USERS = [{"id": p, "name": p.title()} for p in ("alice", "bob", "carol", "dave")]
NOW = datetime(2026, 11, 24, 18, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))


@pytest.mark.parametrize("text,expected", [
    ("My budget is $1000. Cedar Lake costs $200 per person.", 1000),
    ("Luna costs $35 per person.", None), ("No budget cap; Cedar Lake costs $200 per person.", None),
    ("No budget cap, Cedar Lake costs $200 per person.", None),
    ("Keep it under $400 per person. Cedar Lake costs $200 each.", 400)])
def test_candidate_prices_cannot_become_spending_caps(text, expected):
    assert _spending_cap(text) == expected


class Model:
    def __init__(self, *patches):
        self.patches = list(patches)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append((messages, tools))
        patch = self.patches.pop(0)
        patch = {k: v for k, v in patch.items() if k not in ("reply", "domain")}
        patch.setdefault("search_requested", False)
        saved = json.loads(messages[0]["content"].split("Current private setup task, including the exact pending question and fields it asks for:\n", 1)[1].split("\nRules:", 1)[0])["request"]
        invitees = patch.pop("invitees", None)
        patch.setdefault("people_changes", {"add": [i for i in invitees if i not in saved["invitees"]],
            "remove": [i for i in saved["invitees"] if i not in invitees]} if invitees is not None else {"add": [], "remove": []})
        details = patch.pop("details", None)
        patch.setdefault("context_edits", [] if details is None or details == saved.get("details", "") else [{"before": saved.get("details", ""), "after": details}])
        patch.setdefault("rename_title", False)
        patch.setdefault("action", "answer" if patch.get("question_answer") else "continue")
        patch.setdefault("needs_clarification", bool(patch.get("question_answer", "").endswith("?")))
        fields = tools[0]["function"]["parameters"]["properties"]["values"]["properties"]
        values = patch.get("values") or {}
        if "duration_quote" not in patch:
            from schemas.requests import _DURATION
            matches = list(_DURATION.finditer(messages[-1]["content"]))
            patch["duration_quote"] = matches[0].group() if matches else None
            if not matches:
                values.pop("duration_minutes", None)
        if patch.get("title"):
            values.setdefault("activity", patch["title"])
        patch["values"] = {**dict.fromkeys(fields), **values}
        return Completion(content="", tool_calls=[ToolCall("draft", "update_draft", patch)],
                          finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(intake_module, "current_time", lambda zone: NOW.astimezone(zone))


def chat(tmp_path, model):
    return Intake(PROFILE, DOMAINS, model, tmp_path)


def turn(agent, text, draft=None, web_search=False):
    return asyncio.run(agent.reply(draft, text, USERS, web_search=web_search))


def test_starter_question_survives_restart_and_is_model_context(tmp_path):
    from representative.agent.intake import STARTERS
    draft_id = "starterplanning01"
    agent = chat(tmp_path, Model())
    opening = asyncio.run(agent.start(draft_id, "ideas"))
    assert opening["entries"][0]["text"] == STARTERS["ideas"]
    model = Model({"title": "Garden workshop", "values": {"activity": "Garden workshop"},
                   "question_answer": "Try a seed exchange or plan a shared planting afternoon."})
    restarted = chat(tmp_path, model)
    assert asyncio.run(restarted.start(draft_id, "ideas")) == opening
    asyncio.run(restarted.reply(draft_id, "A garden workshop", USERS, operation_id="starter-answer-01"))
    assert any(m["role"] == "assistant" and m["content"] == STARTERS["ideas"] for m in model.calls[0][0])
    assert sum(e.get("starter") == "ideas" for e in restarted.transcript(draft_id)) == 1


def test_ideas_start_requires_help_beyond_a_valid_draft_and_keeps_new_facts(tmp_path):
    facts = {"title": "Community activity", "invitees": ["bob"],
             "values": {"activity": "Community activity", "budget_cap_usd": 20}}
    suggestions = "Try sharing a skill or making something together with materials you already have."
    model = Model(facts, {**facts, "question_answer": suggestions})
    agent = chat(tmp_path, model)
    asyncio.run(agent.start("ideasprogress01", "ideas"))
    result = asyncio.run(agent.reply("ideasprogress01", "Ideas for a community activity with Bob. Budget $20.", USERS))
    assert len(model.calls) == 2
    assert "question_answer" in model.calls[0][1][0]["function"]["parameters"]["required"]
    assert result["reply"] == suggestions
    assert result["request"]["values"]["budget_cap_usd"] == 20
    assert result["request"]["invitees"] == ["bob"]
    assert not result["request"]["values"].get("options")
    assert result["request"]["values"].get("cost_per_person_usd") is None
    assert agent.transcript("ideasprogress01")[-1]["answer_provided"] is True


def test_answer_to_a_question_is_visible_when_the_same_turn_updates_facts(tmp_path):
    answer = "An earlier start leaves more time for breaks."
    model = Model({"title": "Shared activity", "values": {"activity": "Shared activity", "duration_minutes": 90},
                   "question_answer": answer})
    result = turn(chat(tmp_path, model), "Make our shared activity 90 minutes; why start earlier?")
    assert result["reply"] == answer
    assert result["request"]["values"]["duration_minutes"] == 90


def test_unchanged_ready_setup_requires_an_actual_answer_to_the_current_question(tmp_path):
    answer = "The saved arrangement uses your existing materials, so it lists no additional supplies to obtain."
    model = Model({"invitees": ["bob"], "values": {"activity": "Practice a shared craft", "earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00"},
        "context_edits": [{"before": "", "after": "Meet at the apartment using existing materials."}]},
        {"values": {}, "action": "continue"},
        {"values": {}, "action": "answer", "question_answer": answer})
    agent = chat(tmp_path, model)
    first = turn(agent, "Practice a shared craft with Bob December 1 within 1 to 4pm at the apartment using existing materials.")
    result = turn(agent, "Do we already have what we need?", first["draft_id"])
    assert first["ready"] and result["ready"] and result["reply"] == answer
    assert result["request"] == first["request"] and len(model.calls) == 3
    assert "conversational progress" in json.dumps(model.calls[-1][0])


def test_a_question_on_a_ready_setup_keeps_it_ready_and_a_changed_fact_is_rechecked(tmp_path):
    answer = "You picked Wednesday, December 2. Is this a trail you already know?"
    model = Model({"invitees": ["bob"], "values": {"activity": "Mushroom walk", "earliest": "2026-12-02", "latest": "2026-12-02"},
                   "date_only": ["earliest", "latest"]},
                  {"values": {}, "question_answer": answer},
                  {"values": {"activity": "Mushroom or bird walk"}, "action": "answer", "needs_clarification": True,
                   "question_answer": "Which one do you want?"})
    agent = chat(tmp_path, model)
    first = turn(agent, "A mushroom walk with Bob on December 2.")
    asked = turn(agent, "Remind me, which day of the week did I pick?", first["draft_id"])
    assert first["ready"] and asked["ready"] and asked["action"] == "review"
    assert asked["reply"].startswith(answer) and asked["request"] == first["request"]
    changed = turn(agent, "Make it a mushroom or bird walk.", first["draft_id"])
    assert not changed["ready"] and changed["action"] == "continue"


def test_submission_requires_ready_unchanged_review_and_replays_one_operation(tmp_path):
    facts = {"invitees": ["bob"], "action": "submit", "values": {
        "activity": "Shared activity", "earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00",
        "duration_minutes": 60}}
    model = Model(facts, {"values": {}, "question_answer": "The supplied arrangements are retained."},
                  {"values": {"duration_minutes": 120}, "action": "continue"},
                  {"values": {}, "action": "submit"})
    agent = chat(tmp_path, model)
    first = turn(agent, "Set up a shared activity with Bob December 1, 1 to 4pm, for one hour.")
    assert first["ready"] and first["action"] == "review"
    second = turn(agent, "Do we already have what we need?", first["draft_id"])
    assert second["ready"] and second["action"] == "review"
    changed = turn(agent, "Make it two hours and send it.", first["draft_id"])
    assert changed["ready"] and changed["action"] == "review"
    assert changed["request"]["values"]["duration_minutes"] == 120
    sent = asyncio.run(agent.reply(first["draft_id"], "Send it.", USERS, operation_id="send-reviewed-01"))
    assert sent["action"] == "submit" and sent["request"] == changed["request"]
    assert asyncio.run(agent.reply(first["draft_id"], "Send it.", USERS, operation_id="send-reviewed-01")) == sent
    assert len(model.calls) == 4
    schema = model.calls[-1][1][0]["function"]["parameters"]["properties"]["values"]
    assert not schema.get("required")


def test_go_ahead_submits_a_ready_review_despite_an_unanswered_optional_question(tmp_path):
    model = Model({"invitees": ["carol"], "values": {"activity": "Sourdough baking", "earliest": "2026-12-13T10:00",
                   "latest": "2026-12-13T13:00"},
                   "follow_up": {"field": "preferences", "question": "Build a starter from scratch or use an active one?"}},
                  {"values": {}, "action": "submit"})
    agent = chat(tmp_path, model)
    first = turn(agent, "Sourdough baking with Carol on December 13 between 10am and 1pm.")
    assert first["ready"] and first["action"] == "review" and first["follow_up"] == "preferences"
    sent = turn(agent, "Looks good, create the group.", first["draft_id"])
    assert sent["action"] == "submit" and sent["request"] == first["request"] and len(model.calls) == 2


def test_missing_facts_cannot_submit_and_question_punctuation_does_not_block_ready_review(tmp_path):
    model = Model({"action": "submit", "values": {"activity": "Shared activity"}},
                  {"action": "review", "needs_clarification": False,
                   "invitees": ["bob"], "values": {"earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00"},
                   "question_answer": "Ready to set up this group?"})
    agent = chat(tmp_path, model)
    first = turn(agent, "Set up a shared activity.")
    assert not first["ready"] and first["action"] == "continue"
    second = turn(agent, "With Bob December 1 from 1 to 4pm.", first["draft_id"])
    assert second["ready"] and second["action"] == "review"


def test_ideas_can_continue_without_changing_facts_or_question_punctuation(tmp_path):
    first = "Try a skill exchange using materials you already have."
    next_answer = "You could share short demonstrations and then practice together."
    model = Model({"title": "Shared activity", "values": {"activity": "Shared activity"}, "question_answer": first},
                  {"question_answer": next_answer})
    agent = chat(tmp_path, model)
    asyncio.run(agent.start("ideasfollowup01", "ideas"))
    initial = asyncio.run(agent.reply("ideasfollowup01", "Suggest a shared activity", USERS))
    followup = asyncio.run(agent.reply("ideasfollowup01", "Explain that a little more", USERS))
    assert followup["reply"] == next_answer
    assert followup["request"] == initial["request"]


def test_nullable_title_preserves_the_current_name_during_a_clock_change(tmp_path):
    model = Model({"title": "Shared activity at home", "rename_title": True, "values": {"activity": "Shared activity",
                  "earliest": "2026-12-01T12:00", "latest": "2026-12-01T16:00"}},
                  {"title": None, "values": {"earliest": "2026-12-01T13:00"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Plan a shared activity December 1 from noon to 4pm; call it Shared activity at home")
    updated = turn(agent, "Move the start to 1pm", first["draft_id"])
    assert updated["request"]["title"] == "Shared activity at home"
    assert "T13:00" in updated["request"]["values"]["earliest"]
    assert model.calls[-1][1][0]["function"]["parameters"]["properties"]["title"]["type"] == ["string", "null"]


def test_incidental_model_title_cannot_replace_a_custom_name(tmp_path):
    model = Model({"title": "Custom name", "rename_title": True, "details": "Use existing materials.",
                   "values": {"activity": "Shared activity", "budget_cap_usd": 18}},
                  {"title": "None", "rename_title": False, "details": "Use existing materials.",
                   "values": {"activity": None, "budget_cap_usd": 12}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Shared activity, budget $18; call it Custom name")
    result = turn(agent, "Change the cap to $12", first["draft_id"])
    assert result["request"]["title"] == "Custom name"
    assert result["request"]["values"]["budget_cap_usd"] == 12


def test_placeholder_text_in_an_empty_field_does_not_fail_setup(tmp_path):
    model = Model({"title": "None", "duration_quote": "None",
                   "values": {"activity": "Shared activity", "preferences": "null"}})
    result = turn(chat(tmp_path, model), "Plan a shared activity")
    assert result["request"]["title"] == "Shared activity" and len(model.calls) == 1
    assert not {"duration_minutes", "preferences"} & set(result["request"]["values"])


def test_automatic_name_follows_the_activity_without_a_model_rename(tmp_path):
    model = Model({"values": {"activity": "Shared activity"}}, {"values": {"activity": "Different activity"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Plan a shared activity")
    result = turn(agent, "Change the activity", first["draft_id"])
    assert first["request"]["title"] == "Shared activity"
    assert result["request"]["title"] == "Different activity"


def test_complete_helpful_answer_is_not_cut_at_a_character_boundary(tmp_path):
    answer = ("Share a short demonstration, then practice together using the materials you already have. " * 6).strip()
    model = Model({"title": "Shared activity", "values": {"activity": "Shared activity"}, "question_answer": answer})
    result = turn(chat(tmp_path, model), "Suggest an approach for our shared activity")
    assert len(answer) > 500
    assert result["reply"] == answer


def test_typed_correction_updates_only_obsolete_context_and_keeps_unrelated_arrangements(tmp_path):
    model = Model({"title": "Shared activity", "details": "Use existing materials; budget at most $18 per person.",
                   "values": {"activity": "Shared activity", "budget_cap_usd": 18}},
                  {"values": {"budget_cap_usd": 12}, "context_edits": [{"before": "; budget at most $18 per person", "after": ""}]})
    agent = chat(tmp_path, model)
    first = turn(agent, "Shared activity, budget $18; use existing materials")
    assert "People" in first["missing"]
    result = turn(agent, "Make the cap $12 instead", first["draft_id"])
    assert len(model.calls) == 2
    assert "context_edits" in model.calls[-1][1][0]["function"]["parameters"]["required"]
    assert "details" not in model.calls[-1][1][0]["function"]["parameters"]["properties"]
    assert result["request"]["values"]["budget_cap_usd"] == 12
    assert result["request"]["details"] == "Use existing materials."
    assert result["missing"] == first["missing"]


def test_duration_witness_keeps_window_and_context_and_submit_cannot_rewrite_review(tmp_path):
    model = Model({"values": {"activity": "Practice a new craft", "earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00", "duration_minutes": 180},
        "duration_quote": "one hour", "invitees": ["bob"], "context_edits": [{"before": "", "after": "Meet at my apartment; use our existing materials."}]},
        {"values": {}, "question_answer": "The saved arrangements use your existing materials."},
        {"values": {"duration_minutes": 180}, "duration_quote": "two hours"},
        {"values": {}, "action": "submit", "context_edits": [{"before": "my apartment", "after": "a different location"}]},
        {"values": {}, "action": "submit", "context_edits": []})
    agent = chat(tmp_path, model)
    first = turn(agent, "Practice a new craft with Bob December 1, within 1 to 4pm, for one hour at my apartment using existing materials.")
    assert first["ready"] and first["request"]["values"]["duration_minutes"] == 60
    second = turn(agent, "What materials do we need?", first["draft_id"])
    assert second["request"] == first["request"]
    changed = turn(agent, "Make it two hours.", first["draft_id"])
    assert changed["request"]["values"]["duration_minutes"] == 120
    assert changed["request"]["values"]["latest"] == first["request"]["values"]["latest"]
    assert changed["request"]["details"] == first["request"]["details"]
    submitted = turn(agent, "Send it.", first["draft_id"])
    assert submitted["action"] == "submit" and submitted["request"] == changed["request"]
    assert len(model.calls) == 5
    assert all("a different location" not in entry.get("request", {}).get("details", "") for entry in agent.transcript(first["draft_id"]))


def test_empty_people_changes_preserve_members_and_submit_never_echoes_execution_claims(tmp_path):
    model = Model({"invitees": ["bob"], "values": {"activity": "Make a shared object", "earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00", "budget_cap_usd": 50}},
        {"values": {"budget_cap_usd": 40}, "people_changes": {"add": [], "remove": []}},
        {"values": {}, "people_changes": {"add": [], "remove": []}, "action": "submit", "question_answer": "I created the group and invited Bob."},
        {"values": {}, "people_changes": {"add": ["carol"], "remove": ["bob"]}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Make a shared object with Bob December 1 within 1 to 4pm, cap $50.")
    changed = turn(agent, "Cap $40; keep everything else.", first["draft_id"])
    assert changed["request"]["invitees"] == ["bob"]
    sent = turn(agent, "Set it up.", first["draft_id"])
    assert sent["action"] == "submit" and sent["request"] == changed["request"]
    assert "created" not in sent["reply"] and "invited" not in sent["reply"]
    removed = asyncio.run(agent.reply(first["draft_id"], "Invite Carol instead of Bob.", USERS, operation_id="swap-people-01"))
    assert removed["request"]["invitees"] == ["carol"]
    assert removed["people_changes"] == {"add": ["carol"], "remove": ["bob"]}
    replayed = asyncio.run(agent.reply(first["draft_id"], "Invite Carol instead of Bob.", USERS, operation_id="swap-people-01"))
    assert replayed["people_changes"] == removed["people_changes"] and len(model.calls) == 4


def test_people_delta_validates_identifiers_conflicts_and_preserves_order_without_duplicates(tmp_path):
    from representative.agent.loop import ToolInputError
    agent = chat(tmp_path, Model())
    before = {"domain": "plan", "title": "General plan", "timezone": PROFILE["timezone"],
              "values": {"activity": "General plan"}, "details": "", "invitees": ["bob"]}
    def patch(changes):
        return agent._patch(before, set(), {"people_changes": changes}, "Update the people", "Update the people", USERS[1:], NOW)[0]
    assert patch({"add": [], "remove": []})["invitees"] == ["bob"]
    assert patch({"add": ["bob", "carol", "carol", "dave"], "remove": []})["invitees"] == ["bob", "carol", "dave"]
    with pytest.raises(ToolInputError, match="both added and removed"):
        patch({"add": ["carol"], "remove": ["carol"]})
    with pytest.raises(ToolInputError, match="directory"):
        patch({"add": ["unknown"], "remove": []})


def test_deadline_retains_saved_state_and_retries_same_operation_without_another_owner_row(tmp_path, monkeypatch):
    cancelled = []
    async def delayed_result(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
    agent = chat(tmp_path, Model({"invitees": ["bob"], "values": {"activity": "Build a shared project", "earliest": "2026-12-01T13:00", "latest": "2026-12-01T16:00"},
        "context_edits": [{"before": "", "after": "Meet at the apartment with borrowed materials."}]}))
    first = turn(agent, "Build a shared project with Bob December 1 within 1 to 4pm at the apartment with borrowed materials.")
    original = intake_module.structured_result
    monkeypatch.setattr(intake_module, "structured_result", delayed_result)
    monkeypatch.setattr(intake_module, "TURN_SECONDS", 0.03)
    failed = asyncio.run(agent.reply(first["draft_id"], "What materials do we have?", USERS, operation_id="retry-deadline-01"))
    assert cancelled and failed["retryable"] and failed["ready"] and failed["action"] == "continue"
    assert failed["request"] == first["request"]
    monkeypatch.setattr(intake_module, "TURN_SECONDS", 45)
    monkeypatch.setattr(intake_module, "structured_result", original)
    agent.model = Model({"values": {}, "question_answer": "The borrowed materials remain in the saved setup."})
    recovered = asyncio.run(agent.reply(first["draft_id"], "What materials do we have?", USERS, operation_id="retry-deadline-01"))
    assert recovered["ready"] and not recovered.get("retryable") and recovered["request"] == first["request"]
    history = agent.transcript(first["draft_id"])
    assert sum(entry["role"] == "owner" and entry.get("operation_id") == "retry-deadline-01" for entry in history) == 1
    assert any(entry.get("retryable") and entry.get("operation_id") == "retry-deadline-01" for entry in history)


def test_typed_start_and_duplicate_operation_preserve_original_words_once(tmp_path):
    from representative.agent.loop import ToolInputError
    draft_id = "typedplanning01"
    text = "  Build a telescope with Bob; keep the mirror borrowed.  "
    model = Model({"title": "Telescope", "invitees": ["bob"],
                   "details": "Keep the mirror borrowed.", "values": {"activity": "Build a telescope"}})
    agent = chat(tmp_path, model)
    asyncio.run(agent.start(draft_id, "message"))
    async def repeat():
        return await asyncio.gather(*(agent.reply(draft_id, text, USERS, operation_id="typed-message-01") for _ in range(2)))
    first, second = asyncio.run(repeat())
    assert first == second and len(model.calls) == 1
    owner = [e for e in agent.transcript(draft_id) if e["role"] == "owner"]
    assert len(owner) == 1 and owner[0]["text"] == text
    assert model.calls[0][0][-1]["content"] == text
    assert first["request"]["details"] == "Keep the mirror borrowed."
    restarted = chat(tmp_path, Model())
    assert asyncio.run(restarted.reply(draft_id, text, USERS, operation_id="typed-message-01")) == first
    with pytest.raises(ToolInputError):
        asyncio.run(restarted.reply(draft_id, "Different message", USERS, operation_id="typed-message-01"))
    with pytest.raises(ToolInputError):
        asyncio.run(restarted.start(draft_id, "ideas"))


def test_infeasible_budget_is_saved_in_draft_and_context_retains_prior_turns(tmp_path):
    model=Model({"domain":"plan","title":"Dinner","invitees":["bob"],"values":{
        "options":[{"value":"Luna","price":35}],"earliest":"2026-12-01T18:00","latest":"2026-12-01T21:00",
        "duration_minutes":90,"budget_cap_usd":50}}, {"values":{"budget_cap_usd":20}})
    agent=chat(tmp_path,model)
    first=turn(agent,"Dinner with Bob December 1 from 6 to9pm, 90 minutes. Luna costs $35 per person; my cap is $50.")
    assert first["ready"]
    second=turn(agent,"Bring my cap down to $20.",first["draft_id"])
    assert second["request"]["values"]["budget_cap_usd"] == 20 and not second["ready"]
    assert second["request"]["values"]["options"] == [{"value":"Luna","price":35}]
    messages=model.calls[-1][0]
    assert any(m["role"]=="assistant" and m["content"]==first["reply"] for m in messages)
    assert messages[-1] == {"role":"user","content":"Bring my cap down to $20."}


@pytest.mark.parametrize("text,expected", [
    ("next Wednesday evening", "2026-12-02"), ("next Thursday", "2026-11-26"),
    ("today", "2026-11-25"), ("tomorrow", "2026-11-26"), ("day after tomorrow", "2026-11-27"),
    ("next Wednesday, December 9", None), ("next Wednesday, 12/9", None),
    ("next Wednesday, 2026-12-09", None), ("next Wednesday through Friday", None),
    ("not today", None), ("avoid next Wednesday", None)])
def test_relative_day_uses_a_future_weekday_and_preserves_explicit_dates(text, expected):
    now = datetime(2026, 11, 25, 11, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))
    result = relative_day(text, now)
    assert (result.isoformat() if result else None) == expected


@pytest.mark.parametrize("text,today,expected", [
    ("golf this weekend", "2026-11-25", ("2026-11-28", "2026-11-29")),
    ("golf this weekend", "2026-11-27", ("2026-11-28", "2026-11-29")),
    ("golf this weekend", "2026-11-28", ("2026-11-28", "2026-11-29")),
    ("golf this weekend", "2026-11-29", ("2026-11-29", "2026-11-29")),
    ("golf over the weekend", "2026-11-29", ("2026-11-29", "2026-11-29")),
    ("golf next weekend", "2026-11-25", ("2026-12-05", "2026-12-06")),
    ("golf next weekend", "2026-11-29", ("2026-12-05", "2026-12-06"))])
def test_a_weekend_is_saturday_and_sunday_and_the_one_under_way_still_counts(text, today, expected):
    now = datetime.fromisoformat(today + "T11:00:00").replace(tzinfo=ZoneInfo(PROFILE["timezone"]))
    assert tuple(d.isoformat() for d in _date_bounds(text, now)) == expected


def test_relative_weekday_uses_the_owners_current_local_date():
    instant = datetime.fromisoformat("2026-11-26T05:30:00+00:00")
    assert relative_day("next Thursday", instant.astimezone(ZoneInfo("America/Los_Angeles"))).isoformat() == "2026-11-26"
    assert relative_day("next Thursday", instant.astimezone(ZoneInfo("America/New_York"))).isoformat() == "2026-12-03"


def test_next_same_weekday_corrects_model_date_and_retains_clocks_across_corrections(tmp_path, monkeypatch):
    now = datetime(2026, 11, 25, 11, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))
    monkeypatch.setattr(intake_module, "current_time", lambda zone: now.astimezone(zone))
    values = {"options": [{"value": "Luna Trattoria", "price": 30}, {"value": "Cedar Cafe", "price": 25}],
              "earliest": "2026-11-25T18:00", "latest": "2026-11-25T20:00",
              "duration_minutes": 120, "budget_cap_usd": 40}
    model = Model({"domain": "plan", "title": "Dinner with Bob and Carol", "invitees": ["bob", "carol"], "values": values},
                  {"values": {"earliest": "2026-12-03T18:00", "latest": "2026-12-03T20:00"}},
                  {"values": {"earliest": "2026-12-09T18:00", "latest": "2026-12-09T20:00"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Plan dinner with Bob and Carol next Wednesday evening, from 6 to 8. Luna Trattoria for $30 each or Cedar Cafe for $25 each, budget $40 per person.")
    assert first["ready"] and first["date_only"] == []
    assert first["request"]["values"]["earliest"] == "2026-12-02T18:00:00-08:00"
    assert first["request"]["values"]["latest"] == "2026-12-02T20:00:00-08:00"
    assert first["reply"].count("with Bob and Carol") == 1
    second = turn(agent, "Actually make it tomorrow instead, keeping the same time and places.", first["draft_id"])
    assert second["ready"] and second["request"]["values"]["earliest"] == "2026-11-26T18:00:00-08:00"
    assert second["request"]["values"]["latest"] == "2026-11-26T20:00:00-08:00"
    third = turn(agent, "Actually next Wednesday, December 9. Keep the times unchanged.", first["draft_id"])
    assert third["ready"] and third["request"]["values"]["earliest"] == "2026-12-09T18:00:00-08:00"
    assert third["request"]["values"]["options"] == first["request"]["values"]["options"]


def test_typed_values_schema_requires_canonical_choice_keys():
    import jsonschema

    schema = request_values_schema(DOMAINS["plan"])
    jsonschema.validate({"options": [{"value": "Luna", "price": 35}]}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"options": [{"name": "Luna", "price": 35}]}, schema)


def test_direct_priced_choices_keep_owner_amounts_without_model_quote_metadata(tmp_path):
    model = Model({"domain": "plan", "title": "Dinner", "invitees": ["bob"], "values": {
        "options": [{"value": "Olive Garden", "price": 30}, {"value": "Luna Trattoria", "price": 35}],
        "earliest": "2026-12-04T18:00", "latest": "2026-12-04T21:00", "duration_minutes": 90,
        "budget_cap_usd": 40}})
    result = turn(chat(tmp_path, model), "Dinner with Bob on December 4, 6 to 9 pm. Olive Garden for $30 each or Luna Trattoria for $35 each, 90 minutes. Budget $40 each.")
    assert result["ready"] and result["request"]["values"]["options"] == [
        {"value": "Olive Garden", "price": 30}, {"value": "Luna Trattoria", "price": 35}]
    assert result["request"]["values"]["budget_cap_usd"] == 40


def test_weekend_trip_description_does_not_override_explicit_calendar_dates(tmp_path):
    model = Model({"domain": "plan", "title": "Trip", "invitees": ["bob"], "values": {
        "options": [{"value": "Joshua Tree", "price": None}], "earliest": "2026-12-11",
        "latest": "2026-12-13",  "budget_cap_usd": 3000}})
    result = turn(chat(tmp_path, model), "Weekend trip with Bob December 11 to December 13, Joshua Tree, two nights, drive. Budget 3k each.")
    values = result["request"]["values"]
    assert result["ready"] and values["earliest"] == "2026-12-11T00:00:00-08:00"
    assert values["latest"] == "2026-12-14T00:00:00-08:00" and values["options"][0]["price"] is None


def test_date_only_metadata_cannot_widen_explicit_times_or_later_corrections(tmp_path):
    values = {"options": [{"value": "Luna", "price": 35}], "earliest": "2026-12-04T18:00",
              "latest": "2026-12-04T21:00", "duration_minutes": 90, "budget_cap_usd": 40}
    first = turn(chat(tmp_path, Model({"domain": "plan", "title": "Dinner", "invitees": ["bob"],
        "values": values, "date_only": ["earliest", "latest"]})),
        "Dinner with Bob December 4 between 6 and 9 pm, Luna for $35 each, 90 minutes, budget $40 each.")
    assert first["ready"] and first["date_only"] == []
    assert first["request"]["values"]["earliest"] == "2026-12-04T18:00:00-08:00"
    assert first["request"]["values"]["latest"] == "2026-12-04T21:00:00-08:00"
    assert "06:00 PM to 09:00 PM" in first["reply"]
    next_turn = turn(chat(tmp_path, Model({"values": {"earliest": "2026-12-04", "latest": "2026-12-04",
        "budget_cap_usd": 38}, "date_only": ["earliest", "latest"]})), "Actually budget $38 each", first["draft_id"])
    assert next_turn["ready"] and next_turn["date_only"] == []
    assert next_turn["request"]["values"]["earliest"] == first["request"]["values"]["earliest"]
    assert next_turn["request"]["values"]["latest"] == first["request"]["values"]["latest"]


def test_date_literal_for_an_explicit_clock_request_gets_a_corrective_tool_turn(tmp_path):
    base = {"domain": "plan", "title": "Dinner", "invitees": ["bob"], "date_only": ["earliest", "latest"],
            "values": {"options": [{"value": "Luna", "price": None}], "earliest": "2026-12-04",
                       "latest": "2026-12-04", "duration_minutes": 90}}
    model = Model(base, {**base, "date_only": [], "values": {**base["values"],
        "earliest": "2026-12-04T18:00", "latest": "2026-12-04T21:00"}})
    result = turn(chat(tmp_path, model), "Dinner with Bob December 4, Luna, 90 minutes, between 6 and 9 pm")
    assert result["ready"] and result["date_only"] == [] and len(model.calls) == 2
    assert "clock time" in json.dumps(model.calls[1][0])


@pytest.mark.parametrize("date_only", [True, False])
def test_adding_only_clocks_keeps_both_saved_window_dates_despite_a_collapsed_model_patch(tmp_path, date_only):
    first_values = {"activity": "Craft workshop", "earliest": "2026-12-04" if date_only else "2026-12-04T09:00",
                    "latest": "2026-12-06" if date_only else "2026-12-06T17:00"}
    model = Model({"invitees": ["bob"], "values": first_values,
                   "date_only": ["earliest", "latest"] if date_only else []},
                  {"values": {"earliest": "2026-12-04T10:00", "latest": "2026-12-04T13:00"}})
    agent = chat(tmp_path, model)
    message = "Craft workshop with Bob December 4 through December 6" + ("" if date_only else ", 9 am to 5 pm")
    first = turn(agent, message)
    second = turn(agent, "Each session starts at 10 am and ends at 1 pm.", first["draft_id"])
    assert second["ready"] and second["date_only"] == []
    assert second["request"]["values"]["earliest"] == "2026-12-04T10:00:00-08:00"
    assert second["request"]["values"]["latest"] == "2026-12-06T13:00:00-08:00"
    assert len(model.calls) == 2


def test_clock_only_multi_day_update_keeps_explicit_zone_conversion(tmp_path):
    model = Model({"invitees": ["bob"], "values": {"activity": "Remote workshop", "earliest": "2026-12-04",
                  "latest": "2026-12-06"}, "date_only": ["earliest", "latest"]},
                  {"values": {"earliest": "2026-12-04T18:00:00-05:00", "latest": "2026-12-04T21:00:00-05:00"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Remote workshop with Bob December 4 through December 6")
    second = turn(agent, "Each session runs from 6 pm to 9 pm Eastern time.", first["draft_id"])
    assert second["request"]["values"]["earliest"] == "2026-12-04T15:00:00-08:00"
    assert second["request"]["values"]["latest"] == "2026-12-06T18:00:00-08:00"


@pytest.mark.parametrize("prior_end", ["2026-12-04T23:30", "2026-12-05T02:00"])
def test_clock_only_change_supports_existing_or_new_overnight_windows(tmp_path, prior_end):
    model = Model({"invitees": ["bob"], "values": {"activity": "Meteor watching", "earliest": "2026-12-04T22:00",
                  "latest": prior_end}},
                  {"values": {"earliest": "2026-12-04T23:00", "latest": "2026-12-05T03:00"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Meteor watching with Bob December 4 from 10 pm")
    second = turn(agent, "Start at 11 pm and finish at 3 am.", first["draft_id"])
    assert second["ready"]
    assert second["request"]["values"]["earliest"] == "2026-12-04T23:00:00-08:00"
    assert second["request"]["values"]["latest"] == "2026-12-05T03:00:00-08:00"


@pytest.mark.parametrize("message,start,end", [
    ("Move it to December 9 from 10 am to 1 pm.", "2026-12-09T10:00", "2026-12-09T13:00"),
    ("Move it to the following week from 10 am to 1 pm.", "2026-12-11T10:00", "2026-12-13T13:00"),
    ("Move it two weeks later from 10 am to 1 pm.", "2026-12-18T10:00", "2026-12-20T13:00"),
])
def test_clock_changes_do_not_override_owner_supplied_date_changes(tmp_path, message, start, end):
    model = Model({"invitees": ["bob"], "values": {"activity": "Workshop", "earliest": "2026-12-04T09:00",
                  "latest": "2026-12-06T17:00"}}, {"values": {"earliest": start, "latest": end}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Workshop with Bob December 4 through December 6, 9 am to 5 pm")
    second = turn(agent, message, first["draft_id"])
    assert second["request"]["values"]["earliest"] == start + ":00-08:00"
    assert second["request"]["values"]["latest"] == end + ":00-08:00"


def test_seeded_group_correction_retains_request_and_draft_after_restart(tmp_path):
    request = {"domain": "plan", "title": "Dinner", "timezone": PROFILE["timezone"], "invitees": ["bob"],
               "details": "Catch up", "values": {"activity": "Dinner", "options": [{"value": "Luna", "price": None}],
                   "earliest": "2026-11-27T18:00:00-08:00", "latest": "2026-11-27T21:00:00-08:00",
                   "duration_minutes": 60}}
    view = {"group": {"id": "dinner-1", "domain": "plan", "request_revision": 2, "current_version": 3,
                      "request": {k: request[k] for k in ("title", "timezone", "values", "details")},
                      "members": [{"owner_id": "alice"}, {"owner_id": "bob"}]}}
    agent = chat(tmp_path, Model({"values": {"duration_minutes": 90}, "details": "Catch up"}))
    seed = agent.seed_group(view)
    assert seed["request"] == request and seed["ready"]
    result = turn(agent, "Make it 90 minutes", seed["draft_id"])
    assert result["request"]["values"]["duration_minutes"] == 90
    resumed = chat(tmp_path, Model()).seed_group(view)
    assert resumed["draft_id"] == seed["draft_id"] and resumed["request"] == result["request"]
    assert resumed["request_revision"] == 2 and resumed["research_revision"] == 0
    assert view["group"]["request"]["values"]["duration_minutes"] == 60
    view["group"]["current_version"] = 4
    reviewed = chat(tmp_path, Model()).seed_group(view)
    assert reviewed["request"] == resumed["request"] and reviewed["research_revision"] == 0


def test_partial_generic_activity_retains_context_and_accepts_short_followups(tmp_path):
    first = turn(chat(tmp_path, Model({"title": "Trip", "details": "Drive, one night, bring our equipment",
        "values": {"activity": "Ski trip"}})), "Ski trip this weekend, drive, one night, bring our equipment")
    assert not first["ready"] and first["request"]["domain"] == "plan"
    assert first["missing"] == ["People"]
    second = turn(chat(tmp_path, Model({"invitees": ["bob"], "details": "Drive, one night, bring our equipment", "values": {"budget_cap_usd": 4000,
        "options": [{"value": "Whistler", "price": None}]}})), "Bob. Whistler, under $4000 each", first["draft_id"])
    assert second["ready"] and second["request"]["values"]["activity"] == "Ski trip"
    assert second["request"]["details"] == first["request"]["details"]
    assert second["request"]["values"]["options"] == [{"value": "Whistler", "price": None}]
    assert request_problems(second["request"], DOMAINS, {"bob", "carol", "dave"}, NOW) == []


def test_corrections_preserve_unmentioned_facts_and_do_not_extend_an_exclusive_date_twice(tmp_path):
    model = Model({"domain": "plan", "title": "Ski trip", "invitees": ["bob"], "values": {
        "options": [{"value": "Whistler", "price": None}], "budget_cap_usd": 4000}, "reply": "Ready to review."})
    first = turn(chat(tmp_path, model), "Trip this weekend with Bob, Whistler, one night, drive, budget $4000 each")
    assert first["ready"]
    old = first["request"]["values"]
    second = turn(chat(tmp_path, Model({"values": {"budget_cap_usd": None, "earliest": old["earliest"], "latest": old["latest"]},
        "date_only": [], "reply": "Each trip costs $3,000."})),
        "actually cap 3k each", first["draft_id"])
    assert second["ready"]
    assert second["request"]["values"] == {**old, "budget_cap_usd": 3000}
    assert second["request"]["invitees"] == ["bob"]
    assert second["date_only"] == ["earliest", "latest"]
    assert "up to $3,000 per person" in second["reply"] and second["request"]["values"]["options"][0]["price"] is None


def test_unknown_fields_are_refused_and_do_not_pollute_saved_facts(tmp_path):
    model = Model({"values": {"invented_field": 90}},
                  {"values": {"activity": "Walk dogs"}, "question_answer": "Who's coming?"})
    result = turn(chat(tmp_path, model), "Walk dogs this weekend")
    assert "invented_field" not in result["request"]["values"]
    assert result["request"]["values"]["activity"] == "Walk dogs"
    assert len(model.calls) == 2
    assert any(m["role"] == "tool" and "Additional properties" in m["content"] for m in model.calls[1][0])


def test_actual_price_needs_an_owner_quote_and_an_omitted_optional_cap_stays_absent(tmp_path):
    model = Model({"domain": "plan", "title": "Dinner", "invitees": ["bob"], "values": {
        "options": [{"value": "Luna", "price": 35}], "duration_minutes": 60,
        "earliest": "2026-11-27T18:00:00+09:00", "latest": "2026-11-27T21:00:00+09:00", "budget_cap_usd": 0},
        "price_quotes": {"Luna": "Luna costs $35"}, "reply": "Ready to review."})
    result = turn(chat(tmp_path, model), "Dinner Friday with Bob. Luna costs $35, one hour, 6 to 9 pm")
    assert result["ready"]
    assert result["request"]["values"]["options"] == [{"value": "Luna", "price": 35}]
    assert "budget_cap_usd" not in result["request"]["values"]
    assert result["request"]["values"]["earliest"] == "2026-11-27T18:00:00-08:00"
    assert result["date_only"] == []


def test_missing_fixed_fee_is_unknown_and_replies_are_never_sliced_mid_sentence(tmp_path):
    result = turn(chat(tmp_path, Model({"domain": "plan", "title": "Stats", "invitees": ["bob"], "values": {
        "activity": "Statistics", "duration_minutes": 60}, "reply": "The draft is ready to review."})),
        "Statistics study session this weekend with Bob for one hour")
    assert result["ready"] and "cost_per_person_usd" not in result["request"]["values"]
    text = "A complete sentence. " * 50
    assert plain(text) == text.strip()


def test_a_known_estimate_can_equal_the_cap_when_both_have_owner_context(tmp_path):
    result = turn(chat(tmp_path, Model({"domain": "plan", "title": "Dinner", "invitees": ["bob"], "values": {
        "options": [{"value": "Luna", "price": 35}], "duration_minutes": 60, "budget_cap_usd": 35},
        "price_quotes": {"Luna": "Luna costs $35 per person"}})),
        "Dinner this weekend with Bob for one hour. Luna costs $35 per person; my budget is $35.")
    assert result["ready"]
    assert result["request"]["values"]["budget_cap_usd"] == 35
    assert result["request"]["values"]["options"] == [{"value": "Luna", "price": 35}]
    assert "Costs remain unknown" not in result["reply"]


def test_a_failed_correction_keeps_the_last_draft_and_its_ready_review(tmp_path):
    first = turn(chat(tmp_path, Model({"domain": "plan", "title": "Dinner", "invitees": ["bob"], "values": {
        "options": [{"value": "Luna", "price": None}], "duration_minutes": 60}})),
        "Dinner this weekend with Bob at Luna for one hour")
    assert first["ready"]
    failed = turn(chat(tmp_path, Model()), "Actually only Saturday", first["draft_id"])
    assert failed["request"] == first["request"]
    assert failed["retryable"] and failed["ready"] and failed["missing"] == []
    assert "couldn't update" in failed["reply"].lower()


def test_a_failed_turn_in_a_group_edit_keeps_its_ready_review_after_reload(tmp_path):
    agent = chat(tmp_path, Model())
    view = {"group": {"id": "group-1", "request_revision": 1, "current_version": 1, "domain": "plan",
        "request": {"title": "Dinner", "details": "", "values": {"activity": "Dinner", "cost_per_person_usd": 20,
        "earliest": "2026-12-01T00:00:00-08:00", "latest": "2026-12-02T00:00:00-08:00"}, "timezone": PROFILE["timezone"], "web_search": False},
        "members": [{"owner_id": "alice"}, {"owner_id": "bob"}]}}
    seeded = agent.seed_group(view)
    assert seeded["ready"]
    failed = asyncio.run(agent.reply(seeded["draft_id"], "Make it $30", USERS))
    assert failed["retryable"] and "try that message again" in failed["reply"].lower()
    reloaded = agent.seed_group(view)
    assert reloaded["ready"] and reloaded["request"] == seeded["request"]


def test_contextual_invitation_lists_preserve_exclusions_and_negation(tmp_path):
    first = turn(chat(tmp_path, Model({"domain": "plan", "invitees": ["carol", "dave"]})),
                 "Dinner this weekend, everyone except Bob")
    assert first["request"]["invitees"] == ["carol", "dave"]
    other = tmp_path / "other"
    other.mkdir()
    second = turn(chat(other, Model({"domain": "plan", "invitees": ["bob"]})),
                  "Dinner this weekend. Do not invite everyone; just Bob")
    assert second["request"]["invitees"] == ["bob"]


def test_accessibility_language_does_not_expand_the_models_explicit_invitation_subset(tmp_path):
    result = turn(chat(tmp_path, Model({"invitees": ["bob"], "values": {"activity": "Review introductory online resources"}})),
                  "Plan with Bob using free introductory web resources everyone can read")
    assert result["request"]["invitees"] == ["bob"]


def test_invitee_patches_are_sparse_and_an_explicit_empty_list_clears_membership(tmp_path):
    agent = chat(tmp_path, Model({"invitees": ["bob"]},
        {"question_answer": "Bob is the current invitee."}, {"invitees": []}))
    first = turn(agent, "Plan with Bob")
    preserved = turn(agent, "Who is coming?", first["draft_id"])
    assert preserved["request"]["invitees"] == ["bob"]
    cleared = turn(agent, "Remove the invitees", first["draft_id"])
    assert cleared["request"]["invitees"] == [] and "People" in cleared["missing"]


def test_collective_invitation_is_supplied_by_contextual_extraction_not_keyword_inference(tmp_path):
    result = turn(chat(tmp_path, Model({"invitees": ["bob", "carol", "dave"]})), "Invite everyone")
    assert result["request"]["invitees"] == ["bob", "carol", "dave"]


def test_pending_activity_and_date_cannot_be_saved_only_as_details(tmp_path):
    first = turn(chat(tmp_path, Model({"invitees": ["bob"]})), "Plan something with Bob")
    model = Model({"details": "Agentic AI class. December 1"},
                  {"values": {"activity": "Agentic AI class", "earliest": "2026-12-01", "latest": "2026-12-01"}})
    result = turn(chat(tmp_path, model), "agentic ai class. dec 1", first["draft_id"])
    assert result["ready"] and result["request"]["values"]["activity"] == "Agentic AI class"
    assert result["request"]["values"]["earliest"] == "2026-12-01T00:00:00-08:00"
    assert result["request"]["values"]["latest"] == "2026-12-02T00:00:00-08:00"
    assert len(model.calls) == 2


def test_a_search_request_with_the_switch_off_keeps_the_facts_and_says_how_to_turn_it_on(tmp_path, monkeypatch):
    async def forbidden(*args):
        raise AssertionError("Search is off")

    monkeypatch.setattr(intake_research, "discover_options", forbidden)
    model = Model({"invitees": ["bob"], "search_requested": True, "values": {
        "activity": "Have a picnic", "earliest": "2026-12-01T12:00", "latest": "2026-12-01T16:00"},
        "question_answer": "I found three picnic spots."})
    result = turn(chat(tmp_path, model), "Search for picnic spots with Bob December 1 noon to 4pm")
    assert result["parts"][-1] == "Web search is off. Turn it on with the globe button, then ask again."
    assert "I found" not in result["reply"] and result["sources"] == []
    assert result["ready"] and result["request"]["web_search"] is False and "research" not in result["request"]


def test_planning_without_search_needs_no_location_or_options(tmp_path):
    model = Model({"invitees": ["bob"], "values": {
        "activity": "Pottery evening", "earliest": "2026-12-01T18:00", "latest": "2026-12-01T21:00"}})
    result = turn(chat(tmp_path, model), "Pottery evening with Bob December 1 from 6pm to 9pm")
    assert result["ready"] and result["request"]["web_search"] is False and "research" not in result["request"]


def test_fact_update_with_a_stray_reply_is_applied_and_summarized_by_the_application(tmp_path):
    stray = "Got it: it now runs from 2 to 2:30pm. I'll set that up."
    model = Model({"invitees": ["bob"], "values": {"activity": "Build a tabletop model", "earliest": "2026-12-01T14:00", "latest": "2026-12-01T17:00", "duration_minutes": 45}},
        {"values": {"duration_minutes": 30}, "duration_quote": "30 minutes", "action": "continue", "question_answer": stray})
    agent = chat(tmp_path, model)
    first = turn(agent, "Build a tabletop model with Bob December 1 within 2 to 5pm for 45 minutes.")
    result = turn(agent, "Make it 30 minutes.", first["draft_id"])
    assert len(model.calls) == 2
    assert result["ready"] and result["action"] == "review"
    assert result["request"]["values"]["duration_minutes"] == 30
    assert stray not in result["reply"] and "30" in result["reply"]


def test_setup_sources_belong_to_the_successful_turn_and_survive_operation_replay(tmp_path, monkeypatch):
    from shared.web_search import SearchUnavailable

    source = {"candidate": "North Commons", "url": "https://example.org/commons", "title": "North Commons",
              "quote": "North Commons has public picnic tables.", "price": None, "price_quote": "",
              "source_kind": "page", "retrieved_at": "2026-11-24T18:00:00-08:00"}
    calls = []

    async def discover(*args):
        calls.append(1)
        if len(calls) > 1:
            raise SearchUnavailable("Simulated failed follow-up")
        return {"status": "complete", "choices": [{"value": "North Commons", "price": None}],
                "sources": [source], "question": "", "errors": []}

    monkeypatch.setattr(intake_research, "discover_options", discover)
    agent = chat(tmp_path, Model({"invitees": ["bob"], "search_requested": True, "values": {
        "activity": "Have a picnic", "area": "Pasadena", "earliest": "2026-12-01T12:00", "latest": "2026-12-01T16:00"}},
        {"values": {}, "question_answer": "The request is ready to review."},
        {"values": {}, "search_requested": True}))
    first = asyncio.run(agent.reply(None, "Find picnic tables in Pasadena with Bob December 1 noon to 4pm", USERS,
                                     operation_id="source-turn", web_search=True))
    assert first["sources"] == [source] and len(calls) == 1
    saved = agent.transcript(first["draft_id"])[-1]
    assert saved["sources"] == [source]
    replayed = asyncio.run(agent.reply(first["draft_id"], "Find picnic tables in Pasadena with Bob December 1 noon to 4pm", USERS,
                                        operation_id="source-turn", web_search=True))
    assert replayed["sources"] == [source] and replayed["reply"] == first["reply"] and len(calls) == 1

    status = turn(agent, "Is it ready?", first["draft_id"], web_search=True)
    assert status["sources"] == [] and status["request"]["research"]["sources"] == [source]
    failed = turn(agent, "Check those public details again", first["draft_id"], web_search=True)
    assert "couldn't finish the search" in failed["reply"].lower() and failed["sources"] == []
    assert failed["request"]["research"]["sources"] == [source] and len(calls) == 2


def test_online_setup_without_an_area_reaches_the_shared_research_transport(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from coordinator.tests.test_web_search import mock_mcp

    dispatched = []

    async def initialize():
        pass

    async def call_tool(tool, arguments):
        dispatched.append(tool)
        return SimpleNamespace(isError=False, structuredContent={"results": [{"url": "https://example.org/stats",
            "title": "Stats Guide", "content": "Stats Guide provides online introductory statistics lessons."}]})

    mock_mcp(monkeypatch, initialize, call_tool)

    class ResearchModel:
        async def complete(self, messages, tools):
            tool = tools[0]["function"]
            if tool["name"] == "update_draft":
                values = dict.fromkeys(tool["parameters"]["properties"]["values"]["properties"])
                values.update(activity="Study introductory statistics online", earliest="2026-12-01T18:00", latest="2026-12-01T20:00")
                arguments = {"values": values, "people_changes": {"add": ["bob"], "remove": []}, "search_requested": True, "context_edits": [], "duration_quote": None, "rename_title": False,
                             "action": "continue", "needs_clarification": False}
            elif "query" in tool["parameters"]["properties"]:
                assert "area" not in json.loads(messages[1]["content"])
                arguments = {"query": "introductory statistics online resources"}
            else:
                source = json.loads(messages[1]["content"])["sources"][0]
                arguments = {"options": [{"name": "Stats Guide", "url": source["url"],
                    "passage_id": source["passages"][-1]["id"], "price": None, "price_passage_id": None}], "question": ""}
            return Completion(content="", tool_calls=[ToolCall("research", tool["name"], arguments)],
                              finish_reason="tool_calls", provider="simulated", model="simulated", usage={}, seconds=0)

    result = turn(chat(tmp_path, ResearchModel()), "Find online statistics guides for Bob and me December 1 from 6pm to 8pm", web_search=True)
    assert result["ready"] and "area" not in result["request"]["values"]
    assert result["sources"][0]["candidate"] == "Stats Guide"
    assert dispatched == ["tavily_search", "tavily_extract"]


def test_legitimate_primary_setup_clarification_does_not_search_before_its_answer(tmp_path, monkeypatch):
    async def forbidden(*args):
        raise AssertionError("A subject clarification must precede public research")

    monkeypatch.setattr(intake_research, "discover_options", forbidden)
    question = "Which subject should these online resources cover?"
    agent = chat(tmp_path, Model({"invitees": ["bob"], "search_requested": True, "values": {
        "activity": "Study online learning resources", "earliest": "2026-12-01T18:00", "latest": "2026-12-01T20:00"},
        "question_answer": question, "question_fields": ["preferences"]}))
    result = turn(agent, "Find good online resources for Bob and me December 1 from 6pm to 8pm", web_search=True)
    assert result["reply"] == question and not result["ready"] and result["sources"] == []


@pytest.mark.parametrize("text", ["sushi anytime now till 12/8", "dinner after 12/3", "any day before 12/8"])
def test_a_date_after_a_bound_word_is_one_end_of_the_window_not_the_whole_window(text):
    from datetime import date
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 1, 12, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert intake_module._date_bounds(text, now) is None
    assert intake_module._date_bounds("dinner on 12/8", now) == (date(2026, 12, 8), date(2026, 12, 8))


def test_one_optional_follow_up_is_asked_once_when_ready_about_an_open_field(tmp_path):
    ready = {"invitees": ["bob"], "values": {"activity": "Hike", "earliest": "2026-12-01T09:00", "latest": "2026-12-01T13:00"}}
    model = Model({**ready, "values": {**ready["values"], "area": "Torrey Pines"}, "follow_up": {"field": "area", "question": "Which hike?"}},
                  {**ready, "follow_up": {"field": "preferences", "question": "How hard a trail?"}},
                  {"values": {"preferences": "Easy"}, "follow_up": {"field": "area", "question": "Where?"}})
    agent = chat(tmp_path, model)
    filled = turn(agent, "Hike with Bob December 1 from 9 to 1")
    assert filled["ready"] and "Which hike?" not in filled["reply"] and filled["follow_up"] is None
    asked = turn(agent, "Hike with Bob December 1 from 9 to 1", filled["draft_id"] + "x")
    assert asked["ready"] and asked["reply"].endswith("How hard a trail?") and asked["follow_up"] == "preferences"
    answered = turn(agent, "Easy", asked["draft_id"])
    assert answered["request"]["values"]["preferences"] == "Easy" and "Where?" not in answered["reply"]


def test_the_model_can_suggest_web_search_once_per_draft(tmp_path):
    facts = {"invitees": ["bob"], "values": {"activity": "Dinner", "earliest": "2026-12-01", "latest": "2026-12-01"}}
    line = "Turn on web search to find options."
    model = Model({**facts, "suggest_search": True}, {"values": {"area": "Encinitas"}, "suggest_search": True})
    agent = chat(tmp_path, model)
    first = turn(agent, "Dinner with Bob December 1")
    assert first["reply"].endswith(line)
    assert line not in turn(agent, "In Encinitas", first["draft_id"])["reply"]
