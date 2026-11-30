"""Public explanations and correction drafts cannot access private evidence or apply changes."""

import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from coordinator.app.conversation import answer, compile_correction, correction_errors, full_request, model_context
from coordinator.app.proposals import domains
from coordinator.tests.groups import request
from schemas.requests import context_update_errors, resolved_title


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
        output = patch(self.request) if self.request else {"values": {}, "details": None}
        if "intent" in schema["properties"]:
            output.update(intent="change_request" if self.request else "conversation", research_mode="keep")
        return SimpleNamespace(text=json.dumps(output))


def patch(candidate):
    return {"question": None,
            "title": candidate.get("title"), "details": candidate.get("details"),
            "values": {k: v for k, v in candidate["values"].items() if k not in ("earliest", "latest")},
            "clear_fields": [], "time_change": {"kind": "none"}}


def test_group_context_is_shared_only_and_has_no_private_evidence():
    shared = view()
    context = model_context(shared, "a", "Why are we waiting?")
    assert "PRIVATE-" not in json.dumps(context)
    assert context["request_preview"] == full_request(shared["group"], "a")
    assert context["may_revise"]


@pytest.mark.parametrize("old_values,new_values,old_details,new_details,requires_refresh", [
    ({"budget_cap_usd": 18}, {"budget_cap_usd": 12}, "Bring pencils; cap is $18.", None, True),
    ({"budget_cap_usd": 18}, {"budget_cap_usd": 12}, "Bring pencils; cap is $18.", "Bring pencils; cap is $12.", False),
    ({"budget_cap_usd": 18}, {"budget_cap_usd": 18}, "Bring pencils.", None, False),
    ({"budget_cap_usd": 18}, {"budget_cap_usd": 12}, "", None, False),
    ({"budget_cap_usd": 18}, {}, "Keep pencils.", None, True),
])
def test_context_refresh_follows_typed_changes_and_existing_context(old_values, new_values, old_details, new_details, requires_refresh):
    errors = context_update_errors({"values": old_values, "details": old_details}, {"values": new_values}, new_details)
    assert bool(errors) is requires_refresh


def test_correction_requires_updated_public_context_with_changed_budget():
    shared = view()
    shared["group"]["request"]["details"] = "Bring pencils; cap is $18 per person."
    shared["group"]["request"]["values"]["budget_cap_usd"] = 18
    output = {"values": {"budget_cap_usd": 12}, "details": None}
    _, errors = compile_correction(shared, "a", "Reduce the cap to $12; keep the pencils.", output)
    assert errors == ["Return the current details, removing superseded facts and preserving unrelated requirements"]
    output["details"] = "Bring pencils; cap is $12 per person."
    corrected, errors = compile_correction(shared, "a", "Reduce the cap to $12; keep the pencils.", output)
    assert not errors
    assert corrected["values"]["budget_cap_usd"] == 12
    assert corrected["details"] == output["details"]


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
    output = {"values": {}, "details": None, "title": "Generated replacement"}
    corrected, errors = compile_correction(shared, "a", "What is the current status?", output)
    assert not errors and corrected["title"] == "Our observatory evening"
    output["rename_title"] = True
    corrected, errors = compile_correction(shared, "a", "Name it Generated replacement", output)
    assert not errors and corrected["title"] == "Generated replacement"
    output["title"] = None
    _, errors = compile_correction(shared, "a", "Rename it", output)
    assert errors == ["Supply a name between 1 and 80 characters for the rename"]


def test_organizer_receives_validated_preview_without_changing_request_or_approvals():
    shared = view()
    before = copy.deepcopy(shared)
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    model = Model(changed)
    text, preview, sources = asyncio.run(answer(model, shared, "a", "Make it 30 minutes"))
    assert preview == changed and text == "A revised request is ready."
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
    reply, preview, sources = asyncio.run(answer(model, shared, "a",
        "The complete admission and materials total is $38 per person. Keep the other details. What's the current status?"))
    assert preview == changed and reply == "A revised request is ready."
    assert model.calls == 1 and shared == before and sources == []


@pytest.mark.parametrize("metadata", [
    {"details": "An unrelated arrangement invented by extraction."},
    {"title": "An unrelated replacement title", "details": "A different unsupported narrative."},
])
@pytest.mark.parametrize("past_agreement", [False, True])
def test_pure_status_discards_arbitrary_metadata_rewrites_even_when_the_saved_window_is_past(metadata, past_agreement):
    shared = view()
    shared["group"]["current_proposal_id"] = "p1"
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1,
                            "decisions": [{"owner_id": "a", "decision": "approve"}]}]
    if past_agreement:
        shared["group"]["state"] = "Agreed"
        shared["group"]["request"]["values"].update(earliest="2000-01-10T18:00:00+00:00", latest="2000-01-10T21:00:00+00:00")
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "research_mode": "keep", "values": {}, "time_change": {"kind": "none"}, **metadata}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources = asyncio.run(answer(StatusModel(), shared, "a", "What's the current status?"))
    assert preview is None and sources == [] and shared == before
    assert reply == "Plan 1 is agreed." if past_agreement else "Waiting for B" in reply


@pytest.mark.parametrize("intent", ["change_request", "conversation"])
def test_new_context_only_arrangements_still_produce_a_reviewable_request(intent):
    shared = view()
    before = copy.deepcopy(shared)
    arrangement = "Meet at the south entrance and bring the borrowed maps."

    class ContextModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": intent, "research_mode": "keep", "values": {}, "details": arrangement}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources = asyncio.run(answer(ContextModel(), shared, "a", arrangement))
    assert reply == "A revised request is ready." and preview["details"] == arrangement
    assert preview["values"] == before["group"]["request"]["values"] and sources == [] and shared == before


@pytest.mark.parametrize("mode", ["stop", "discover", "lookup"])
def test_status_intent_cannot_change_research_permission_or_dispatch_public_research(monkeypatch, mode):
    from coordinator.app import conversation

    shared = view()
    shared["group"]["request"]["research"] = {"enabled": True, "allow_new_options": True, "sources": []}
    before = copy.deepcopy(shared)

    async def forbidden(*args, **kwargs):
        raise AssertionError("A read-only status intent cannot perform research authority actions")

    class StatusModel:
        calls = 0

        async def complete_json(self, messages, schema, *args):
            self.calls += 1
            output = {"intent": "status", "research_mode": mode, "values": {}, "details": None}
            return SimpleNamespace(text=json.dumps(output))

    monkeypatch.setattr(conversation, "research_answer", forbidden)
    model = StatusModel()
    reply, preview, sources = asyncio.run(answer(model, shared, "a", "What's the current status?", stop_research=forbidden))
    assert reply == "A plan is not ready for approval yet." and preview is None and sources == []
    assert shared == before
    assert model.calls == 1


def test_explicit_research_stop_with_action_intent_still_revokes_before_answering():
    shared = view()
    shared["group"]["request"]["research"] = {"enabled": True, "allow_new_options": True, "sources": []}
    stopped = []

    async def stop():
        stopped.append(True)
        return 1

    class ActionModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "change_request", "research_mode": "stop", "values": {}, "details": None}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources = asyncio.run(answer(ActionModel(), shared, "a", "Stop public search and tell me the status", stop_research=stop))
    assert stopped == [True] and reply == "Public search stopped." and preview is None and sources == []
    assert shared["group"]["research_revision"] == 1
    assert not shared["group"]["request"]["research"]["enabled"]
    assert not shared["group"]["request"]["research"]["allow_new_options"]


def test_explanation_uses_shared_facts_instead_of_repeating_a_compiler_clarification():
    shared = view()
    before = copy.deepcopy(shared)

    class ExplanationModel:
        async def complete_json(self, messages, schema, *args):
            if "intent" in schema["properties"]:
                output = {"intent": "conversation", "research_mode": "keep", "values": {}, "details": None, "question": "Which activity should I use?"}
            elif "values" in schema["properties"]:
                output = {"values": {}, "details": None, "question": "Which activity should I use?"}
            else:
                output = {"reply": "The request already specifies Stats and the supplied time window."}
            return SimpleNamespace(text=json.dumps(output))

    reply, candidate, sources = asyncio.run(answer(ExplanationModel(), shared, "a", "Why is the request ready?"))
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
    reply, preview, sources = asyncio.run(answer(Model(changed), shared, "a", "Make it shorter"))
    assert preview is None and "ceiling supplies no price" in reply
    changed["invitees"] = ["eve"]
    assert asyncio.run(answer(Model(changed), shared, "a", "Invite Eve"))[1] is None


def test_public_mutable_request_preview_gets_immutable_metadata_from_stored_group():
    shared = view()
    changed = copy.deepcopy(shared["group"]["request"])
    changed["values"]["duration_minutes"] = 30
    _, preview, sources = asyncio.run(answer(Model(changed), shared, "a", "Could we do 30 minutes instead?"))
    assert preview["domain"] == "plan" and preview["invitees"] == ["b"]
    assert preview["values"]["duration_minutes"] == 30


def test_unchanged_model_draft_gets_one_correction_with_actual_requested_values():
    shared = view()
    original = full_request(shared["group"], "a")
    revised = copy.deepcopy(original)
    revised["values"]["duration_minutes"] = 30

    class Model:
        def __init__(self):
            self.calls = []

        async def complete_json(self, messages, schema, *args):
            self.calls.append(copy.deepcopy(messages))
            candidate = original if len(self.calls) == 1 else revised
            output = patch(candidate)
            if "intent" in schema["properties"]:
                output.update(intent="change_request", research_mode="keep")
            return SimpleNamespace(text=json.dumps(output))

    model = Model()
    _, preview, sources = asyncio.run(answer(model, shared, "a", "Could we do 30 minutes instead?"))
    assert preview == revised and len(model.calls) == 2
    assert "changes no request values" in model.calls[-1][-1]["content"]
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
                output.update(intent="change_request", research_mode="keep")
            return SimpleNamespace(text=json.dumps(output))

    model = Model()
    _, preview, sources = asyncio.run(answer(model, shared, "a", "Keep the current request"))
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
    _, preview, sources = asyncio.run(answer(model, shared, "a", "Keep the shorter duration"))
    assert preview is None
    assert shared["conversation"][0]["request_draft"]["request"] == changed
    assert json.loads(model.messages[1]["content"])["request_preview"] == changed


def test_status_with_an_unapplied_draft_answers_recorded_approvals_without_reemitting_the_draft():
    shared = view()
    shared["group"]["current_proposal_id"] = "p1"
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1,
                            "decisions": [{"owner_id": "a", "decision": "approve"}]}]
    pending = full_request(shared["group"], "a")
    pending["values"]["duration_minutes"] = 30
    shared["conversation"] = [{"request_draft": {"request": pending, "request_revision": 1, "research_revision": 0}}]
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "research_mode": "keep", "values": {}, "details": pending["details"]}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources = asyncio.run(answer(StatusModel(), shared, "a", "Who still needs to approve?"))
    assert preview is None and reply.startswith("Approved by A.") and "Waiting for B" in reply
    assert sources == []
    assert shared == before


def test_status_of_an_agreed_plan_after_its_window_passes_does_not_run_future_date_validation():
    shared = view()
    shared["group"].update(state="Agreed", current_proposal_id="p1")
    shared["group"]["request"]["values"].update(earliest="2000-01-10T18:00:00+00:00", latest="2000-01-10T21:00:00+00:00")
    for member in shared["group"]["members"]:
        member["required"] = True
    shared["proposals"] = [{"id": "p1", "version": 1,
                            "decisions": [{"owner_id": "a", "decision": "approve"},
                                          {"owner_id": "b", "decision": "approve"}]}]
    before = copy.deepcopy(shared)

    class StatusModel:
        async def complete_json(self, messages, schema, *args):
            output = {"intent": "status", "research_mode": "keep", "values": {}, "details": shared["group"]["request"]["details"]}
            return SimpleNamespace(text=json.dumps(output))

    reply, preview, sources = asyncio.run(answer(StatusModel(), shared, "a", "What was agreed?"))
    assert reply == "Plan 1 is agreed." and preview is None
    assert shared == before


def test_requested_clock_zone_compiles_to_storage_zone_and_venue_only_keeps_times():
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
