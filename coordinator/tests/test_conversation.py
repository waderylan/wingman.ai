"""Public explanations and correction drafts cannot access private evidence or apply changes."""

import asyncio
import copy
import json
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from coordinator.app.conversation import answer, compile_correction, correction_errors, full_request, model_context
from coordinator.app.model_client import CoordinatorModel
from coordinator.app.proposals import domains
from coordinator.tests.groups import request
from schemas.requests import apply_context_edits, duration_from_quote, quoted_duration, resolved_title


PLANNED = {"start": "2030-01-10T18:00:00+00:00", "end": "2030-01-10T20:00:00+00:00"}


def view():
    draft = request()
    return {"viewer": "a", "group": {
        "id": "g", "title": "Review", "domain": "plan", "state": "AwaitingOwners",
        "request": {k: draft[k] for k in ("title", "timezone", "values", "details")},
        "request_revision": 1, "research_revision": 0, "current_version": 1,
        "members": [{"owner_id": "a", "name": "A", "role": "organizer"},
                    {"owner_id": "b", "name": "B", "role": "participant"}],
        "request_fields": domains()["plan"]["request_fields"], "proposal_fields": domains()["plan"]["proposal_fields"]},
        "proposals": [], "private_evidence": "PRIVATE-SOURCE", "my_decision": "PRIVATE-OWNER-STATE"}


class Model:
    def __init__(self, request):
        self.request = request
        self.messages = None
        self.calls = 0

    async def complete_json(self, messages, schema, *args):
        self.messages = messages
        self.calls += 1
        context = json.loads(messages[1]["content"])
        output = patch(self.request, context) if self.request else {"values": {}, "context_edits": []}
        if "intent" in schema["properties"]:
            output.update(intent="change_request" if self.request else "conversation", search_requested=False)
        return SimpleNamespace(text=json.dumps(output))


def patch(candidate, context=None):
    context = context or {}
    before = context.get("request_preview", {}).get("details", "")
    from schemas.requests import _DURATION
    matches = list(_DURATION.finditer(context.get("message", "")))
    return {"question": None,
            "title": candidate.get("title"), "context_edits": [] if candidate.get("details", "") == before else [{"before": before, "after": candidate.get("details", "")}],
            "duration_quote": matches[0].group() if matches else None,
            "values": {k: v for k, v in candidate["values"].items() if k not in ("earliest", "latest")},
            "clear_fields": [], "time_change": {"kind": "none"}}


def test_group_context_is_shared_only_and_has_no_private_evidence():
    shared = view()
    shared["membership_candidates"] = [{"id": "outside-group", "name": "PRIVATE-FRIEND"}]
    context = model_context(shared, "a", "Why are we waiting?")
    assert "membership_candidates" not in context
    assert "PRIVATE-" not in json.dumps(context)
    assert context["request_preview"] == full_request(shared["group"], "a")
    assert context["may_revise"]


@pytest.mark.parametrize("invalid_first", [False, True])
def test_status_question_retains_untyped_arrangement_changes_and_validates_the_patch(invalid_first):
    shared = view()
    before = copy.deepcopy(shared)

    class StatusModel:
        calls = 0

        async def complete_json(self, messages, schema, *args):
            self.calls += 1
            edits = [{"before": "missing stored arrangement" if invalid_first and self.calls == 1 else "",
                      "after": "Bring a shared notebook."}]
            output = {"values": {}, "context_edits": edits, "question": None}
            if "intent" in schema["properties"]:
                output.update(intent="status" if self.calls == 1 else "change_request", search_requested=False)
            return SimpleNamespace(text=json.dumps(output))

    model = StatusModel()
    reply, candidate, sources, _ = asyncio.run(answer(model, shared, "a", "How is planning going? Add that we should bring a shared notebook."))
    assert candidate is not None and candidate["details"].endswith("Bring a shared notebook.")
    assert candidate["values"] == full_request(shared["group"], "a")["values"]
    assert model.calls == 2
    assert shared == before and sources == []


@pytest.mark.parametrize("quote,expected", [("one hour", 60), ("two hours", 120), ("an hour", 60),
    ("ninety minutes", 90), ("one and a half hours", 90), ("1 hour and 30 minutes", 90), ("a day", 1440),
    ("an hour and a half", 90), ("an hour and a quarter", 75), ("two hours and a half", 150), ("half an hour", 30),
    ("two and a half hours", 150), ("1.5 hours", 90), ("90 minutes", 90)])
def test_duration_conversion_uses_stated_quantities_and_units(quote, expected):
    assert duration_from_quote(quote, "minutes") == expected


@pytest.mark.parametrize("quote", [
    "The outing lasts 3 hours and must use exactly one listed session.",
    "The workshop takes three hours.",
    "The duration is 180 minutes.",
])
def test_duration_quote_can_include_its_explicit_activity_length_clause(quote):
    assert quoted_duration(quote, quote, "minutes", changed=True) == 180


@pytest.mark.parametrize("quote", [
    "The availability window lasts 3 hours.",
    "The available time slot takes three hours.",
    "The outing lasts one hour within a three-hour window.",
    "We are available for 3 hours.",
])
def test_activity_length_clause_does_not_infer_duration_from_an_availability_window(quote):
    with pytest.raises(ValueError):
        duration_from_quote(quote, "minutes")


@pytest.mark.parametrize("values,quote,expected", [
    ({"duration_minutes": 60}, "60 hours", 3600),
    ({}, "two hours", 120),
])
def test_shared_duration_quote_controls_units_even_when_numeric_quantity_is_unchanged_or_omitted(values, quote, expected):
    shared = view()
    shared["group"]["request"]["values"].update(
        earliest="2030-01-10T18:00:00+00:00", latest="2030-01-15T21:00:00+00:00", duration_minutes=60)
    candidate, errors = compile_correction(shared, "a", f"Make it {quote}.", {
        "values": values, "duration_quote": quote, "context_edits": [], "time_change": {"kind": "none"}})
    assert errors == [] and candidate["values"]["duration_minutes"] == expected


def test_sparse_context_edits_preserve_unrelated_arrangements_and_reject_missing_targets():
    before = "Meet at my apartment. Bring borrowed pencils. Budget at most $18."
    assert apply_context_edits(before, [], "Send it") == before
    assert apply_context_edits(before, [{"before": "$18", "after": "$12"}], "Make the cap twelve dollars") == before.replace("$18", "$12")
    with pytest.raises(ValueError, match="exact saved"):
        apply_context_edits(before, [{"before": "Meet at the library", "after": "Meet elsewhere"}], "Move the meeting")


def test_correction_updates_only_the_superseded_context_with_changed_budget():
    shared = view()
    shared["group"]["request"]["details"] = "Bring pencils; cap is $18 per person."
    shared["group"]["request"]["values"]["budget_cap_usd"] = 18
    output = {"values": {"budget_cap_usd": 12}, "context_edits": [{"before": "$18", "after": "$12"}]}
    corrected, errors = compile_correction(shared, "a", "Reduce the cap to $12; keep the pencils.", output)
    assert not errors
    assert corrected["values"]["budget_cap_usd"] == 12
    assert corrected["details"] == "Bring pencils; cap is $12 per person."


@pytest.mark.parametrize("previous,activity,proposed,rename,expected", [
    ("Our observatory evening", "Telescope assembly", "Unrelated generated name", False, "Our observatory evening"),
    ("Plan", "Telescope assembly", "Unrelated generated name", False, "Telescope assembly"),
    ("", "Telescope assembly", None, False, "Telescope assembly"),
    ("Old activity", "Telescope assembly", None, False, "Telescope assembly"),
    ("Plan", "Old activity", "None", False, "Plan"),
    ("Old activity", "Old activity", "None", False, "Old activity"),
    ("Our observatory evening", "Telescope assembly", " Mirror workshop ", True, "Mirror workshop"),
])
def test_shared_title_policy_preserves_custom_names_and_derives_automatic_names(previous, activity, proposed, rename, expected):
    before = {"title": previous, "values": {"activity": "Old activity"}}
    assert resolved_title(before, {"values": {"activity": activity}}, proposed, rename, "Plan") == expected


@pytest.mark.parametrize("title", [None, "", "  ", "x" * 81])
def test_explicit_rename_requires_a_valid_name(title):
    with pytest.raises(ValueError, match="between 1 and 80"):
        resolved_title({"title": "Custom", "values": {}}, {"values": {}}, title, True, "Plan")


def test_shared_correction_renames_only_when_explicitly_flagged():
    shared = view()
    shared["group"]["request"]["title"] = "Our observatory evening"
    output = {"values": {}, "context_edits": [], "title": "Generated replacement"}
    corrected, errors = compile_correction(shared, "a", "What is the current status?", output)
    assert not errors and corrected["title"] == "Our observatory evening"
    output["rename_title"] = True
    corrected, errors = compile_correction(shared, "a", "Name it Generated replacement", output)
    assert not errors and corrected["title"] == "Generated replacement"
    output["title"] = None
    _, errors = compile_correction(shared, "a", "Rename it", output)
    assert errors == ["Supply a name between 1 and 80 characters for the rename"]


@pytest.mark.parametrize("message,output,reply,moved", [
    ("i cna do 12/2", {"values": {}, "time_change": {"kind": "window", "start_time": "16:00", "end_time": "21:00"}},
     "Suggested change", True),
    ("Could we pick another day?", {"question": "Which day would you like to move the dinner to?", "title": "None",
      "rename_title": False, "values": {}, "time_change": {"kind": "none"}},
     "Which day would you like to move the dinner to?", False),
])
def test_placeholder_text_in_an_empty_field_does_not_discard_the_answer(monkeypatch, message, output, reply, moved):
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    shared, day = dinner(), "2030-01-11"
    if moved:
        output["time_change"].update(date=day, end_date=day)
    output["time_change"] = {**dict.fromkeys(("date", "start_time", "end_date", "end_time")), **output["time_change"]}
    content = json.dumps({**output, "clear_fields": [], "context_edits": [], "duration_quote": "None",
                          "intent": "change_request", "search_requested": False})
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

    async def run():
        model = CoordinatorModel(["nvidia/Nemotron-3.5-Super-VL"], transport=httpx.MockTransport(respond))
        try:
            return await answer(model, shared, "b", message)
        finally:
            await model.close()

    text, preview, _, _ = asyncio.run(run())
    assert text.startswith(reply) and len(calls) == 1
    assert (preview["values"]["earliest"].startswith(f"{day}T16:00") if moved else preview is None)


@pytest.mark.parametrize("question,reply", [
    ("How long should it be?", "How long should it be?"),
    (None, "I couldn't make that change. Say what should be different, such as the day, time, length or price."),
])
def test_rejected_correction_shows_the_model_question_and_no_validator_text(question, reply):
    class InvalidModel:
        async def complete_json(self, messages, schema, *args):
            return SimpleNamespace(text=json.dumps({"values": {"duration_minutes": 30}, "context_edits": [],
                "question": question, "intent": "change_request", "search_requested": False}))

    text, preview, _, _ = asyncio.run(answer(InvalidModel(), view(), "a", "Make it shorter"))
    assert preview is None and text == reply


@pytest.mark.parametrize("quote,message,changed", [("2 hours", "Make it two hours", False), (None, "Make it shorter", True)])
def test_a_changed_length_needs_a_quote_from_the_message(quote, message, changed):
    with pytest.raises(ValueError, match="duration_quote"):
        quoted_duration(quote, message, "minutes", changed=changed)
    assert quoted_duration("dinner", "Move dinner to Friday", "minutes", changed=False) is None


def dinner():
    """A participant who cannot make the planned day, with the organizer's approval already recorded."""
    shared = view()
    group = shared["group"]
    group["request"] = {"title": "dinner", "timezone": "America/Los_Angeles", "details": "", "values": {
        "activity": "dinner", "earliest": "2030-01-10T16:00:00-08:00", "latest": "2030-01-10T21:00:00-08:00"}}
    group["current_proposal_id"] = "p"
    for member in group["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p", "terms": {"start": "2030-01-10T18:00:00-08:00", "end": "2030-01-10T20:00:00-08:00"},
                            "decisions": [{"owner_id": "a", "decision": "approve"}]}]
    return shared


def patch_model(**output):
    class Fixed:
        async def complete_json(self, messages, schema, *args):
            return SimpleNamespace(text=json.dumps({"values": {}, "context_edits": [], "question": None,
                                                    "search_requested": False, "intent": "change_request", **output}))
    return Fixed()


def window(day, start, end):
    return {"kind": "window", "date": day, "start_time": start, "end_date": day, "end_time": end}


@pytest.mark.parametrize("message,expected", [
    ("i cant do 1/10, but i can do 1/11", ("2030-01-11T16:00:00-08:00", "2030-01-11T21:00:00-08:00")),
    ("can we do 1/11 from 7 to 9pm", ("2030-01-11T19:00:00-07:00", "2030-01-11T21:00:00-07:00")),
])
def test_a_new_day_keeps_the_requested_hours_and_a_stated_time_uses_the_speakers_zone(message, expected):
    shared = dinner()
    model = patch_model(time_change=window("2030-01-11", "19:00", "21:00"))
    reply, preview, _, _ = asyncio.run(answer(model, shared, "b", message, speaker_zone="America/Denver"))
    saved = [datetime.fromisoformat(preview["values"][name]) for name in ("earliest", "latest")]
    assert saved == [datetime.fromisoformat(value) for value in expected]
    assert "Jan 11" in reply and "MST. Waiting for A to apply it." in reply


def test_status_names_the_approved_day_and_the_suggestion_that_waits_for_the_organizer():
    shared = dinner()
    suggested = copy.deepcopy(shared["group"]["request"])
    suggested["values"].update(earliest="2030-01-11T16:00:00-08:00", latest="2030-01-11T21:00:00-08:00")
    shared["group"]["open_suggestion"] = {"id": "r", "suggested_by": "b"}
    shared["conversation"] = [{"role": "coordinator", "name": "Coordinator", "text": "ready", "request_draft": {
        "id": "r", "request": {**suggested, "domain": "plan", "invitees": ["b"]}, "request_revision": 1}}]
    reply, preview, _, _ = asyncio.run(answer(patch_model(intent="status"), shared, "b", "good",
                                           speaker_zone="America/Denver"))
    assert preview is None
    assert reply == ("A approved the plan for Thu, Jan 10, 7:00 PM \u2013 9:00 PM MST. B suggested a change for "
                     "Fri, Jan 11, 5:00 PM \u2013 10:00 PM MST. Waiting for A to apply it.")


def test_organizer_receives_validated_preview_without_changing_request_or_approvals():
    shared = view()
    before = copy.deepcopy(shared)
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    model = Model(changed)
    text, preview, sources, _ = asyncio.run(answer(model, shared, "a", "Make it 30 minutes"))
    assert preview == changed and text.startswith("Suggested change")
    assert shared == before
    assert "PRIVATE-" not in json.dumps(model.messages)


def test_supplied_facts_take_priority_over_status_classification():
    shared = view()
    shared["group"]["request"]["values"]["spending_scope"] = "spending_required"
    changed = full_request(shared["group"], "a")
    changed["values"]["cost_per_person_usd"] = 38
    class StatusModel(Model):
        async def complete_json(self, messages, schema, *args):
            result = await super().complete_json(messages, schema, *args)
            output = json.loads(result.text)
            if "intent" in schema["properties"]:
                output["intent"] = "status"
            return SimpleNamespace(text=json.dumps(output))
    before = copy.deepcopy(shared)
    model = StatusModel(changed)
    reply, preview, sources, _ = asyncio.run(answer(model, shared, "a",
        "The complete admission and materials total is $38 per person. Keep the other details. What's the current status?"))
    assert preview == changed and reply.startswith("Suggested change")
    assert model.calls == 1 and shared == before and sources == []


@pytest.mark.parametrize("metadata", [
    {"context_edits": [{"before": "", "after": "An unrelated arrangement invented by extraction."}]},
    {"title": "An unrelated replacement title", "context_edits": [{"before": "", "after": "A different unsupported narrative."}]},
])
@pytest.mark.parametrize("past_agreement", [False, True])
def test_pure_status_discards_arbitrary_metadata_rewrites_even_when_the_saved_window_is_past(metadata, past_agreement):
    shared = view()
    shared["group"]["current_proposal_id"] = "p1"
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1, "terms": PLANNED,
                            "decisions": [{"owner_id": "a", "decision": "approve"}]}]
    if past_agreement:
        shared["group"]["state"] = "Agreed"
        shared["group"]["request"]["values"].update(earliest="2000-01-10T18:00:00+00:00", latest="2000-01-10T21:00:00+00:00")
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "search_requested": False, "values": {}, "time_change": {"kind": "none"}, **metadata}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources, _ = asyncio.run(answer(StatusModel(), shared, "a", "What's the current status?"))
    assert preview is None and sources == [] and shared == before
    assert reply.startswith("Everyone approved the plan for") if past_agreement else "Waiting for B" in reply


@pytest.mark.parametrize("intent", ["change_request", "conversation"])
def test_new_context_only_arrangements_still_produce_a_reviewable_request(intent):
    shared = view()
    before = copy.deepcopy(shared)
    arrangement = "Meet at the south entrance and bring the borrowed maps."

    class ContextModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": intent, "search_requested": False, "values": {}, "context_edits": [{"before": "", "after": arrangement}]}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources, _ = asyncio.run(answer(ContextModel(), shared, "a", arrangement))
    assert reply.startswith("Suggested change") and preview["details"] == arrangement
    assert preview["values"] == before["group"]["request"]["values"] and sources == [] and shared == before


@pytest.mark.parametrize("speaker,message", [
    ("a", "Web search is off. Turn it on with the globe button, then ask again."),
    ("b", "Web search is off for this group. Only A can turn it on."),
])
def test_a_search_request_while_the_switch_is_off_says_who_can_turn_it_on_and_searches_nothing(monkeypatch, speaker, message):
    from coordinator.app import conversation

    shared = view()
    before = copy.deepcopy(shared)

    async def forbidden(*args, **kwargs):
        raise AssertionError("Search is off")

    monkeypatch.setattr(conversation, "research_answer", forbidden)
    model = patch_model(search_requested=True, values={"area": "Pasadena"})
    reply, preview, sources, _ = asyncio.run(answer(model, shared, speaker, "Find some places in Pasadena online"))
    assert reply == message and preview is None and sources == [] and shared == before


def test_explanation_uses_shared_facts_instead_of_repeating_a_compiler_clarification():
    shared = view()
    before = copy.deepcopy(shared)

    class ExplanationModel:
        async def complete_json(self, messages, schema, *args):
            if "intent" in schema["properties"]:
                output = {"intent": "conversation", "search_requested": False, "values": {}, "context_edits": [], "question": "Which activity should I use?"}
            elif "values" in schema["properties"]:
                output = {"values": {}, "context_edits": [], "question": "Which activity should I use?"}
            else:
                output = {"reply": "The request already specifies Stats and the supplied time window."}
            return SimpleNamespace(text=json.dumps(output))

    reply, candidate, sources, _ = asyncio.run(answer(ExplanationModel(), shared, "a", "Why is the request ready?"))
    assert reply == "The request already specifies Stats and the supplied time window."
    assert candidate is None and sources == [] and shared == before


def test_members_can_suggest_a_reviewable_request_and_agreed_groups_keep_their_terms():
    shared = view()
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    assert asyncio.run(answer(Model(changed), shared, "b", "Make it 30 minutes"))[1] == changed
    assert shared["group"]["request"]["values"]["duration_minutes"] != 30
    shared["group"]["state"] = "Agreed"
    assert asyncio.run(answer(Model(changed), shared, "a", "Make it 30 minutes"))[1] is None


def test_model_cannot_invent_amounts_or_change_membership():
    shared = view()
    changed = full_request(shared["group"], "a")
    changed["values"]["cost_per_person_usd"] = 30
    reply, preview, sources, _ = asyncio.run(answer(Model(changed), shared, "a", "Make it shorter"))
    assert preview is None and "ceiling supplies no price" in reply
    changed["invitees"] = ["eve"]
    assert asyncio.run(answer(Model(changed), shared, "a", "Invite Eve"))[1] is None


def test_public_mutable_request_preview_gets_immutable_metadata_from_stored_group():
    shared = view()
    changed = copy.deepcopy(shared["group"]["request"])
    changed["values"]["duration_minutes"] = 30
    _, preview, sources, _ = asyncio.run(answer(Model(changed), shared, "a", "Could we do 30 minutes instead?"))
    assert preview["domain"] == "plan" and preview["invitees"] == ["b"]
    assert preview["values"]["duration_minutes"] == 30


def test_current_duration_evidence_corrects_a_stale_model_number_without_an_extra_call():
    shared = view()
    original = full_request(shared["group"], "a")
    revised = copy.deepcopy(original)
    revised["values"]["duration_minutes"] = 30

    class Model:
        def __init__(self):
            self.calls = []

        async def complete_json(self, messages, schema, *args):
            self.calls.append(copy.deepcopy(messages))
            output = patch(original, json.loads(messages[1]["content"]))
            if "intent" in schema["properties"]:
                output.update(intent="change_request", search_requested=False)
            return SimpleNamespace(text=json.dumps(output))

    model = Model()
    _, preview, sources, _ = asyncio.run(answer(model, shared, "a", "Could we do 30 minutes instead?"))
    assert preview == revised and len(model.calls) == 1
    assert shared["group"]["request"]["values"]["duration_minutes"] == 60


def test_unchanged_draft_correction_is_bounded_and_cannot_apply_anything():
    shared = view()
    original = full_request(shared["group"], "a")

    class Model:
        calls = 0

        async def complete_json(self, messages, schema, *args):
            self.calls += 1
            output = patch(original)
            if "intent" in schema["properties"]:
                output.update(intent="change_request", search_requested=False)
            return SimpleNamespace(text=json.dumps(output))

    model = Model()
    _, preview, sources, _ = asyncio.run(answer(model, shared, "a", "Keep the current request"))
    assert preview is None and model.calls == 2


def test_new_unknown_venue_price_cannot_be_filled_from_budget():
    group = {"request_fields": domains()["plan"]["request_fields"],
             "request": {"values": {"options": [{"value": "Tacos", "price": None}], "budget_cap_usd": 40}}}
    candidate = {"values": {"options": [{"value": "Italian", "price": 40}], "budget_cap_usd": 40}}
    assert correction_errors(group, candidate, "Try Italian instead, keep the budget $40")
    candidate["values"]["options"][0]["price"] = None
    assert not correction_errors(group, candidate, "Try Italian instead, keep the budget $40")
    candidate["values"]["options"][0]["price"] = 35
    assert not correction_errors(group, candidate, "Italian costs $35")
    assert not correction_errors(group, candidate, "Italian at $35")
    candidate["values"].pop("budget_cap_usd")
    assert not correction_errors(group, candidate, "Italian costs $35")


def test_renaming_choice_preserves_an_explicitly_kept_known_price():
    group = {"request_fields": domains()["plan"]["request_fields"],
             "request": {"values": {"options": [{"value": "Green Fork", "price": 22}], "budget_cap_usd": 40}}}
    candidate = {"values": {"options": [{"value": "Garden Table", "price": 22}], "budget_cap_usd": 40}}
    text = "Please change ONLY the option name to Garden Table. Keep $22 per person, the date, and the exact time unchanged."
    assert not correction_errors(group, candidate, text)
    candidate["values"]["options"][0]["price"] = 40
    assert correction_errors(group, candidate, "Rename it Garden Table. Keep the budget $40.")


def test_public_followup_keeps_the_unapplied_correction_without_reemitting_it():
    shared = view()
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    shared["conversation"] = [{"request_draft": {"request": changed, "request_revision": 1, "research_revision": 0}}]
    model = Model(changed)
    _, preview, sources, _ = asyncio.run(answer(model, shared, "a", "Keep the shorter duration"))
    assert preview is None
    assert shared["conversation"][0]["request_draft"]["request"] == changed
    assert json.loads(model.messages[1]["content"])["request_preview"] == changed


def test_status_with_an_unapplied_draft_answers_recorded_approvals_without_reemitting_the_draft():
    shared = view()
    shared["group"]["current_proposal_id"] = "p1"
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1, "terms": PLANNED,
                            "decisions": [{"owner_id": "a", "decision": "approve"}]}]
    pending = full_request(shared["group"], "a")
    pending["values"]["duration_minutes"] = 30
    shared["conversation"] = [{"request_draft": {"request": pending, "request_revision": 1, "research_revision": 0}}]
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "search_requested": False, "values": {}, "context_edits": []}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources, _ = asyncio.run(answer(StatusModel(), shared, "a", "Who still needs to approve?"))
    assert preview is None and reply.startswith("A approved the plan for") and "Waiting for B" in reply
    assert sources == []
    assert shared == before


def test_status_of_an_agreed_plan_after_its_window_passes_does_not_run_future_date_validation():
    shared = view()
    shared["group"].update(state="Agreed", current_proposal_id="p1")
    shared["group"]["request"]["values"].update(earliest="2000-01-10T18:00:00+00:00", latest="2000-01-10T21:00:00+00:00")
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1, "terms": PLANNED,
                            "decisions": [{"owner_id": "a", "decision": "approve"},
                                          {"owner_id": "b", "decision": "approve"}]}]
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "search_requested": False, "values": {}, "context_edits": []}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources, _ = asyncio.run(answer(StatusModel(), shared, "a", "What was agreed?"))
    assert reply.startswith("Everyone approved the plan for") and preview is None
    assert shared == before


def test_requested_clock_zone_compiles_to_storage_zone_and_venue_only_keeps_times(monkeypatch):
    from schemas.requests import request_errors

    monkeypatch.setattr("coordinator.app.conversation.request_errors", lambda domain, candidate: request_errors(
        domain, candidate, now=datetime.fromisoformat("2026-12-01T00:00:00+00:00")))
    shared = view()
    group = shared["group"]
    group.update(domain="plan", request_fields=domains()["plan"]["request_fields"])
    group["request"] = {"title": "Dinner", "details": "", "timezone": "America/New_York", "values": {"activity": "Dinner",
        "options": [{"value": "Green Fork", "price": 22}, {"value": "Luna", "price": 32}],
        "earliest": "2026-12-04T21:00:00-05:00", "latest": "2026-12-05T00:00:00-05:00",
        "duration_minutes": 90, "budget_cap_usd": 40}}
    output = {"values": {}, "clear_fields": None,
              "time_change": {"kind": "start", "date": "2026-12-04", "start_time": "18:30"}}
    candidate, errors = compile_correction(shared, "a", "Could we do 6:30 pm Los Angeles time instead?", output)
    assert not errors and candidate["timezone"] == "America/New_York" and candidate["invitees"] == ["b"]
    assert candidate["values"]["earliest"] == "2026-12-04T21:30:00-05:00"
    assert candidate["values"]["latest"] == "2026-12-04T23:00:00-05:00"
    output = {"values": {"options": [{"value": "Green Fork", "price": 22}]}, "clear_fields": None,
              "time_change": {"kind": "none"}, "timezone": "America/Los_Angeles", "invitees": ["eve"]}
    candidate, errors = compile_correction(shared, "a", "Change the place to Green Fork at $22. Keep the date and time.", output)
    assert not errors and candidate["timezone"] == "America/New_York" and candidate["invitees"] == ["b"]
    assert candidate["values"]["earliest"] == group["request"]["values"]["earliest"]
    assert candidate["values"]["latest"] == group["request"]["values"]["latest"]
    assert candidate["values"]["options"] == [{"value": "Green Fork", "price": 22}]


@pytest.mark.parametrize("intent,target,expected", [("add_member", "c", "add"), ("remove_member", "b", "remove"),
                                                  ("add_member", "invented", None)])
def test_membership_intent_resolves_only_supplied_directory_ids(intent, target, expected):
    shared = view()
    shared["membership_candidates"] = [{"id": "c", "name": "Carol"}]
    class MembershipModel:
        async def complete_json(self, messages, schema, *args):
            assert json.loads(messages[1]["content"])["membership_candidates"] == shared["membership_candidates"]
            return SimpleNamespace(text=json.dumps({"intent": intent, "search_requested": False, "member_id": target,
                "values": {}, "context_edits": [], "time_change": {"kind": "none"}}))
    reply, request, sources, action = asyncio.run(answer(MembershipModel(), shared, "a", "Add Carol"))
    assert request is None and sources == []
    assert (action.action if action else None) == expected
    if expected:
        assert action.member == target
    else:
        assert "friends" in reply


def test_group_explanation_receives_shared_context_without_the_speakers_friend_directory():
    shared = view()
    shared["membership_candidates"] = [{"id": "outside-group", "name": "PRIVATE-FRIEND"}]
    class ExplanationModel:
        calls = 0
        async def complete_json(self, messages, schema, *args):
            self.calls += 1
            supplied = json.loads(messages[1]["content"])
            if "intent" in schema["properties"]:
                assert supplied["membership_candidates"] == shared["membership_candidates"]
                return SimpleNamespace(text=json.dumps({"intent": "conversation", "search_requested": False,
                    "values": {}, "context_edits": [], "time_change": {"kind": "none"}}))
            assert "membership_candidates" not in supplied
            assert "PRIVATE-FRIEND" not in json.dumps(supplied)
            return SimpleNamespace(text=json.dumps({"reply": "The group is waiting for decisions."}))
    model = ExplanationModel()
    reply, draft, sources, membership = asyncio.run(answer(model, shared, "a", "Why are we waiting?"))
    assert reply == "The group is waiting for decisions." and model.calls == 2
    assert draft is None and sources == [] and membership is None
