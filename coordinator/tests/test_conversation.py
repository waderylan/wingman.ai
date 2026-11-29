"""Public explanations and correction drafts cannot access private evidence or apply changes."""

import asyncio
import copy
import json
from types import SimpleNamespace

from coordinator.app.conversation import answer, compile_correction, correction_errors, full_request, model_context
from coordinator.app.proposals import domains
from coordinator.tests.groups import request


def view():
    draft = request()
    return {"viewer": "a", "group": {
        "id": "g", "title": "Review", "domain": "study-session", "state": "AwaitingOwners",
        "request": {k: draft[k] for k in ("title", "timezone", "values", "details")},
        "request_revision": 1, "current_version": 1,
        "members": [{"owner_id": "a", "name": "A", "role": "organizer"},
                    {"owner_id": "b", "name": "B", "role": "participant"}],
        "request_fields": domains()["study-session"]["request_fields"], "proposal_fields": []},
        "proposals": [], "private_evidence": "PRIVATE-SOURCE", "my_decision": "PRIVATE-OWNER-STATE"}


class Model:
    def __init__(self, request):
        self.request = request
        self.messages = None

    async def complete_json(self, messages, schema, *args):
        self.messages = messages
        if "intent" in schema["properties"]:
            output = {"intent": "change_request" if self.request else "conversation"}
        else:
            output = patch(self.request)
        return SimpleNamespace(text=json.dumps(output))


def patch(candidate):
    return {"reply": "A public explanation.", "question": None,
            "title": candidate.get("title"), "details": candidate.get("details"),
            "values": {k: v for k, v in candidate["values"].items() if k not in ("earliest", "latest")},
            "clear_fields": [], "time_change": {"kind": "none"}}


def test_group_context_is_shared_only_and_has_no_private_evidence():
    shared = view()
    context = model_context(shared, "a", "Why are we waiting?")
    assert "PRIVATE-" not in json.dumps(context)
    assert context["request_preview"] == full_request(shared["group"], "a")
    assert context["may_revise"]


def test_organizer_receives_validated_preview_without_changing_request_or_approvals():
    shared = view()
    before = copy.deepcopy(shared)
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    model = Model(changed)
    text, preview = asyncio.run(answer(model, shared, "a", "Make it 30 minutes"))
    assert preview == changed and text == "A revised request is ready."
    assert shared == before
    assert "PRIVATE-" not in json.dumps(model.messages)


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
    changed["values"]["fee_per_person_usd"] = 30
    reply, preview = asyncio.run(answer(Model(changed), shared, "a", "Make it shorter"))
    assert preview is None and "explicitly" in reply
    changed["invitees"] = ["eve"]
    assert asyncio.run(answer(Model(changed), shared, "a", "Invite Eve"))[1] is None


def test_public_mutable_request_preview_gets_immutable_metadata_from_stored_group():
    shared = view()
    changed = copy.deepcopy(shared["group"]["request"])
    changed["values"]["duration_minutes"] = 30
    _, preview = asyncio.run(answer(Model(changed), shared, "a", "Could we do 30 minutes instead?"))
    assert preview["domain"] == "study-session" and preview["invitees"] == ["b"]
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
            if "intent" in schema["properties"]:
                return SimpleNamespace(text=json.dumps({"intent": "change_request"}))
            self.calls.append(copy.deepcopy(messages))
            candidate = original if len(self.calls) == 1 else revised
            return SimpleNamespace(text=json.dumps(patch(candidate)))

    model = Model()
    _, preview = asyncio.run(answer(model, shared, "a", "Could we do 30 minutes instead?"))
    assert preview == revised and len(model.calls) == 2
    assert "changes no request values" in model.calls[-1][-1]["content"]
    assert shared["group"]["request"]["values"]["duration_minutes"] == 60


def test_unchanged_draft_correction_is_bounded_and_cannot_apply_anything():
    shared = view()
    original = full_request(shared["group"], "a")

    class Model:
        calls = 0

        async def complete_json(self, messages, schema, *args):
            if "intent" in schema["properties"]:
                return SimpleNamespace(text=json.dumps({"intent": "change_request"}))
            self.calls += 1
            return SimpleNamespace(text=json.dumps(patch(original)))

    model = Model()
    _, preview = asyncio.run(answer(model, shared, "a", "Keep the current request"))
    assert preview is None and model.calls == 2


def test_new_unknown_venue_price_cannot_be_filled_from_budget():
    group = {"request_fields": domains()["dinner"]["request_fields"],
             "request": {"values": {"venues": [{"value": "Tacos", "price": None}], "budget_cap_usd": 40}}}
    candidate = {"values": {"venues": [{"value": "Italian", "price": 40}], "budget_cap_usd": 40}}
    assert correction_errors(group, candidate, "Try Italian instead, keep the budget $40")
    candidate["values"]["venues"][0]["price"] = None
    assert not correction_errors(group, candidate, "Try Italian instead, keep the budget $40")
    candidate["values"]["venues"][0]["price"] = 35
    assert not correction_errors(group, candidate, "Italian costs $35")
    assert not correction_errors(group, candidate, "Italian at $35")
    candidate["values"].pop("budget_cap_usd")
    assert correction_errors(group, candidate, "Italian costs $35")


def test_renaming_choice_preserves_an_explicitly_kept_known_price():
    group = {"request_fields": domains()["dinner"]["request_fields"],
             "request": {"values": {"venues": [{"value": "Green Fork", "price": 22}], "budget_cap_usd": 40}}}
    candidate = {"values": {"venues": [{"value": "Garden Table", "price": 22}], "budget_cap_usd": 40}}
    text = "Please change ONLY the venue name to Garden Table. Keep $22 per person, the date, and the exact time unchanged."
    assert not correction_errors(group, candidate, text)
    candidate["values"]["venues"][0]["price"] = 40
    assert correction_errors(group, candidate, "Rename it Garden Table. Keep the budget $40.")


def test_public_followup_keeps_the_unapplied_correction():
    shared = view()
    changed = full_request(shared["group"], "a")
    changed["values"]["duration_minutes"] = 30
    shared["conversation"] = [{"request_draft": {"request": changed, "request_revision": 1, "proposal_version": 1}}]
    model = Model(changed)
    _, preview = asyncio.run(answer(model, shared, "a", "Keep the shorter duration"))
    assert preview == changed
    assert json.loads(model.messages[1]["content"])["request_preview"] == changed


def test_requested_clock_zone_compiles_to_storage_zone_and_venue_only_keeps_times():
    shared = view()
    group = shared["group"]
    group.update(domain="dinner", request_fields=domains()["dinner"]["request_fields"])
    group["request"] = {"title": "Dinner", "details": "", "timezone": "America/New_York", "values": {
        "venues": [{"value": "Green Fork", "price": 22}, {"value": "Luna", "price": 32}],
        "earliest": "2026-12-04T21:00:00-05:00", "latest": "2026-12-05T00:00:00-05:00",
        "duration_minutes": 90, "budget_cap_usd": 40}}
    output = {"values": {}, "clear_fields": None,
              "time_change": {"kind": "start", "date": "2026-12-04", "start_time": "18:30"}}
    candidate, errors = compile_correction(shared, "a", "Could we do 6:30 pm Los Angeles time instead?", output)
    assert not errors and candidate["timezone"] == "America/New_York" and candidate["invitees"] == ["b"]
    assert candidate["values"]["earliest"] == "2026-12-04T21:30:00-05:00"
    assert candidate["values"]["latest"] == "2026-12-04T23:00:00-05:00"
    output = {"values": {"venues": [{"value": "Green Fork", "price": 22}]}, "clear_fields": None,
              "time_change": {"kind": "none"}, "timezone": "America/Los_Angeles", "invitees": ["eve"]}
    candidate, errors = compile_correction(shared, "a", "Change the place to Green Fork at $22. Keep the date and time.", output)
    assert not errors and candidate["timezone"] == "America/New_York" and candidate["invitees"] == ["b"]
    assert candidate["values"]["earliest"] == group["request"]["values"]["earliest"]
    assert candidate["values"]["latest"] == group["request"]["values"]["latest"]
    assert candidate["values"]["venues"] == [{"value": "Green Fork", "price": 22}]
