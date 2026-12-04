"""Generic commitments distinguish a concrete plan from monetary authority."""

import json
import asyncio
import pytest
from pathlib import Path
from datetime import datetime, timezone

from coordinator.app.proposals import bound_errors
from schemas.validation import validation_errors
from coordinator.app import planner
from schemas.proposals import term_errors, unresolved_fields
from schemas.requests import domain_errors, request_errors

PLAN=json.loads((Path(__file__).resolve().parents[2]/"domains/plan.json").read_text())


def request(**changes):
    return {"domain":"plan","title":"Friends","timezone":"America/Los_Angeles","invitees":["bob"],"details":"Use our existing equipment.",
        "values":{"activity":"Spend time together outdoors","earliest":"2030-12-01T18:00:00-08:00",
                  "latest":"2030-12-01T22:00:00-08:00",**changes}}


def terms(**changes):
    return {"activity":"Spend time together outdoors","start":"2030-12-01T19:00:00-08:00","end":"2030-12-01T20:00:00-08:00",
        "plan":"Meet at the supplied location and use our existing equipment; no purchases, rentals or paid access.",
        "spending_scope":"no_required_spending","cost_per_person_usd":None,**changes}


def test_ordinary_plan_needs_no_options_or_fixed_duration_and_may_record_its_cost_as_free():
    draft=request()
    assert domain_errors(PLAN)==[] and request_errors(PLAN,draft)==[]
    assert bound_errors(PLAN,draft,terms())==[]
    assert unresolved_fields(PLAN["proposal_fields"],terms())==[]
    assert bound_errors(PLAN,draft,terms(cost_per_person_usd=0))==[]
    assert term_errors(PLAN["proposal_fields"],terms(cost_per_person_usd=35))
    group={**PLAN,"request":draft,"domain_title":"Plan","members":[],"limits":{"max_revision_rounds":5},"round":0}
    schema=planner.output_schema(group)
    assert "option" not in schema["properties"]["terms"]["anyOf"][0]["properties"]
    assert planner.open_times(group,[],[{"status":"answered","item":"availability","busy":[]}])==[]


def test_required_unknown_and_unresolved_applicability_cannot_pass_approval():
    assert "cost_per_person_usd" in unresolved_fields(PLAN["proposal_fields"],terms(spending_scope="spending_required"))
    assert "spending_scope" in unresolved_fields(PLAN["proposal_fields"],terms(spending_scope="unresolved",cost_per_person_usd=35))


def test_cap_never_supplies_a_price_or_expands_the_reviewed_scope():
    draft=request(spending_scope="spending_required",budget_cap_usd=45)
    assert bound_errors(PLAN,draft,terms(spending_scope="spending_required",cost_per_person_usd=45))
    assert not bound_errors(PLAN,draft,terms(spending_scope="spending_required"))
    assert bound_errors(PLAN,request(),terms(spending_scope="spending_required",cost_per_person_usd=35))
    quoted=request(spending_scope="spending_required",cost_per_person_usd=35,budget_cap_usd=45)
    assert not bound_errors(PLAN,quoted,terms(spending_scope="spending_required",cost_per_person_usd=35))


def test_generated_details_are_exact_terms_and_option_names_still_need_support():
    assert not term_errors(PLAN["proposal_fields"],terms(plan="Useful concrete commitment. "*30))
    assert term_errors(PLAN["proposal_fields"],terms(plan="x"*2001))
    assert bound_errors(PLAN,request(),terms(option="Invented place"))


def test_owner_total_is_authoritative_over_option_estimates_without_rewriting_sources():
    draft=request(spending_scope="spending_required",cost_per_person_usd=42,budget_cap_usd=60,
                  options=[{"value":"Selected practice","price":30}])
    assert not request_errors(PLAN,draft)
    assert not bound_errors(PLAN,draft,terms(spending_scope="spending_required",cost_per_person_usd=42,option="Selected practice"))
    assert draft["values"]["options"][0]["price"]==30
    assert request_errors(PLAN,request(spending_scope="spending_required",cost_per_person_usd=70,budget_cap_usd=60))
    from coordinator.app.conversation import correction_errors
    before = {**PLAN, "domain": "plan", "request": request(budget_cap_usd=60)}
    assert not correction_errors(before, request(cost_per_person_usd=42,
        options=[{"value": "Selected arrangement", "price": 42}]),
        "Use the selected arrangement; the materials fee is $42 per person total; the cap remains $60.")


def test_schedule_repair_reuses_proposed_duration_when_owner_leaves_it_open():
    group = {**PLAN, "request": request()}
    versions = [{"terms": terms()}]
    available = [{"status": "answered", "item": "availability", "busy": [
        {"start": "2030-12-01T18:00:00-08:00", "end": "2030-12-01T20:00:00-08:00"}]}]
    alternatives = planner.open_times(group, versions, available)
    assert alternatives and alternatives[0] == {"start": "2030-12-01T20:00:00-08:00", "end": "2030-12-01T21:00:00-08:00"}


def test_paraphrasing_descriptive_terms_does_not_reset_numeric_probing():
    from coordinator.app.proposals import numeric_variant_errors
    tried = [terms(plan="First wording", spending_scope="spending_required", cost_per_person_usd=40),
             terms(plan="Second wording", spending_scope="spending_required", cost_per_person_usd=35)]
    assert numeric_variant_errors(PLAN["proposal_fields"], tried,
        terms(plan="Another wording", spending_scope="spending_required", cost_per_person_usd=30))


def test_semantic_check_receives_passed_math_as_code_facts():
    from coordinator.app.consistency import check_input
    inputs = check_input(PLAN, request(duration_minutes=75), terms(end="2030-12-01T20:15:00-08:00"))
    assert "PASSED" in inputs["deterministic_checks"]
    assert not {"value:duration_minutes", "value:earliest", "value:latest"} & inputs["requirements"].keys()
    assert "context" in inputs["requirements"] and "contract:plan" in inputs["requirements"]


def test_public_check_receives_authoritative_membership_and_binds_its_proof():
    from coordinator.app.consistency import check_input, check_key
    members = [{"owner_id": "bob", "name": "Bob", "required": True, "joined": True}]
    inputs = check_input(PLAN, request(), terms(), members=members)
    assert inputs["participants"] == members and inputs["request_timezone"] == "America/Los_Angeles"
    key = check_key(PLAN, request(), terms(), members=members)
    assert key != check_key(PLAN, request(), terms(), members=[{**members[0], "withdrawn": True}])


@pytest.mark.parametrize("proposed,assessment,field", [
    (terms(plan="Each person orders and pays for their own meal; no shared purchase or paid reservation."),
     {"scope": "spending_required", "complete_total": False, "reason": "Individual meal purchases are required."}, "spending_scope"),
    (terms(plan="Use a paid service; mandatory supplies remain unpriced.", spending_scope="spending_required",
           cost_per_person_usd=15, option="Paid service"),
     {"scope": "spending_required", "complete_total": False, "reason": "Mandatory supplies have no complete price."}, "cost_per_person_usd"),
])
def test_independent_spending_assessment_overrides_a_consistent_model_verdict(proposed, assessment, field):
    from coordinator.app.consistency import allows_proposal, check_public_plan
    # An option estimate is not an organizer total, so it cannot settle completeness.
    draft = request(options=[{"value": "Paid service", "price": 15}]) if proposed["cost_per_person_usd"] is not None else request()
    calls = []
    async def judge(messages, schema, attempt):
        calls.append(attempt)
        assert "spending_assessment" in schema["required"]
        return {"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [],
                "reason": "Everything fits.", "question": "", "spending_assessment": assessment}
    check = asyncio.run(check_public_plan(PLAN, draft, proposed, judge))
    assert calls == [0] and check["status"] == "conflict" and check["field"] == field
    assert not allows_proposal(check, PLAN["proposal_fields"], proposed)


async def _unconfirmed_fee_judge(messages, schema, attempt):
    return {"status": "uncertain", "field": "cost_per_person_usd", "requirement_ids": ["context"],
            "term_fields": ["cost_per_person_usd"], "reason": "The door fee is unconfirmed.",
            "question": "What is the door fee?", "spending_assessment": {
                "scope": "spending_required", "complete_total": False, "reason": "A door fee is unconfirmed."}}


STALE_FEE = "Each person pays a fee at the door; the amount has not been confirmed yet."


def test_supplied_total_takes_precedence_over_stale_details_calling_it_unconfirmed():
    from coordinator.app.consistency import allows_proposal, check_public_plan
    draft = {**request(spending_scope="spending_required", cost_per_person_usd=18, budget_cap_usd=30), "details": STALE_FEE}
    proposed = terms(spending_scope="spending_required", cost_per_person_usd=18)
    check = asyncio.run(check_public_plan(PLAN, draft, proposed, _unconfirmed_fee_judge))
    assert check["status"] == "consistent" and check["supplied_amounts"] == ["cost_per_person_usd"]
    assert allows_proposal(check, PLAN["proposal_fields"], proposed)
    assert unresolved_fields(PLAN["proposal_fields"], proposed) == []


def test_unconfirmed_details_without_a_supplied_total_still_block_approval():
    from coordinator.app.consistency import allows_proposal, check_public_plan
    draft = {**request(spending_scope="spending_required", budget_cap_usd=30), "details": STALE_FEE}
    proposed = terms(spending_scope="spending_required")
    check = asyncio.run(check_public_plan(PLAN, draft, proposed, _unconfirmed_fee_judge))
    assert check["status"] == "uncertain" and check["supplied_amounts"] == []
    assert unresolved_fields(PLAN["proposal_fields"], proposed) == ["cost_per_person_usd"]
    # A saved check from a request that supplied no total cannot vouch for an amount.
    assert not allows_proposal(check, PLAN["proposal_fields"], terms(spending_scope="spending_required", cost_per_person_usd=18))


def test_supplied_total_does_not_override_a_conflicting_cap():
    from coordinator.app.consistency import check_public_plan
    draft = {**request(spending_scope="spending_required", cost_per_person_usd=40, budget_cap_usd=30), "details": STALE_FEE}
    assert request_errors(PLAN, draft)
    with pytest.raises(ValueError, match="cost_per_person_usd"):
        asyncio.run(check_public_plan(PLAN, draft, terms(spending_scope="spending_required", cost_per_person_usd=40),
                                      _unconfirmed_fee_judge))


def test_partial_required_spending_remains_unapprovable_and_legacy_checks_cannot_bypass_assessment():
    from coordinator.app.consistency import allows_proposal
    partial = terms(spending_scope="spending_required")
    check = {"status": "consistent", "spending_assessment": {
        "scope": "spending_required", "complete_total": False, "reason": "Required purchases have an unknown total."}}
    assert allows_proposal(check, PLAN["proposal_fields"], partial)
    assert unresolved_fields(PLAN["proposal_fields"], partial) == ["cost_per_person_usd"]
    assert not allows_proposal({"status": "consistent"}, PLAN["proposal_fields"], terms())


def test_contract_fields_are_accepted_by_the_message_schemas():
    for field in PLAN["proposal_fields"] + PLAN["request_fields"]:
        assert validation_errors("proposal-field.schema.json", field) == [], field["name"]
