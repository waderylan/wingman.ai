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


def test_unknown_price_is_approvable_while_unresolved_applicability_is_not():
    unpriced=terms(spending_scope="spending_required")
    assert term_errors(PLAN["proposal_fields"],unpriced)==[] and unresolved_fields(PLAN["proposal_fields"],unpriced)==[]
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


PAID_SERVICE = terms(plan="Use a paid service; mandatory supplies remain unpriced.", spending_scope="spending_required",
                     cost_per_person_usd=15, option="Paid service")


# An incomplete total under a consistent verdict is asked once more; repeated, code records the conflict.
@pytest.mark.parametrize("proposed,assessment,field,attempts", [
    (terms(plan="Each person orders and pays for their own meal; no shared purchase or paid reservation."),
     {"scope": "spending_required", "complete_total": False, "reason": "Individual meal purchases are required."}, "spending_scope", [0]),
    (PAID_SERVICE,
     {"scope": "spending_required", "complete_total": False, "reason": "Mandatory supplies have no complete price."}, "cost_per_person_usd", [0, 1]),
])
def test_independent_spending_assessment_overrides_a_consistent_model_verdict(proposed, assessment, field, attempts):
    from coordinator.app.consistency import allows_proposal, check_public_plan
    # An option estimate is not an organizer total, so it cannot settle completeness.
    draft = request(options=[{"value": "Paid service", "price": 15}]) if proposed["cost_per_person_usd"] is not None else request()
    calls = []
    async def judge(messages, schema, attempt):
        calls.append(attempt)
        assert "spending_assessment" in schema["required"]
        return {"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [],
                "reason": "Everything fits.", "question": "", "preference_only": False, "spending_assessment": assessment}
    check = asyncio.run(check_public_plan(PLAN, draft, proposed, judge))
    assert calls == attempts and check["status"] == "conflict" and check["field"] == field
    assert not allows_proposal(check, PLAN["proposal_fields"], proposed)


def test_consistent_verdict_with_an_incomplete_total_is_asked_again():
    from coordinator.app.consistency import allows_proposal, check_public_plan
    draft = request(options=[{"value": "Paid service", "price": 15}])
    answers = [False, True]
    seen = []
    async def judge(messages, schema, attempt):
        seen.append(messages[-1]["content"])
        return {"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [],
                "reason": "The listed price is the complete cost.", "question": "", "preference_only": False,
                "spending_assessment": {"scope": "spending_required", "complete_total": answers[attempt],
                                        "reason": "The complete per-person total is known."}}
    check = asyncio.run(check_public_plan(PLAN, draft, PAID_SERVICE, judge))
    assert "complete_total is false" in seen[1]
    assert check["status"] == "consistent" and allows_proposal(check, PLAN["proposal_fields"], PAID_SERVICE)


OPTIONS = [{"value": "Flight show", "price": 75}, {"value": "Guided walk", "price": 12}]


def _option_judge(preference_only):
    async def judge(messages, schema, attempt):
        return {"status": "conflict", "field": "option", "requirement_ids": ["context"], "term_fields": ["option"],
                "reason": "The plan uses the walk, not the flight show.", "question": "", "preference_only": preference_only,
                "spending_assessment": {"scope": "spending_required", "complete_total": True, "reason": "The listed price is complete."}}
    return judge


def test_a_stated_preference_does_not_block_while_a_requirement_conflict_does():
    from coordinator.app.consistency import allows_proposal, check_public_plan
    draft = {**request(spending_scope="spending_required", options=OPTIONS), "details": "Bob likes the flight show best; any option works."}
    proposed = terms(spending_scope="spending_required", cost_per_person_usd=12, option="Guided walk")
    preferred = asyncio.run(check_public_plan(PLAN, draft, proposed, _option_judge(True)))
    assert preferred["status"] == "consistent" and allows_proposal(preferred, PLAN["proposal_fields"], proposed)
    required = asyncio.run(check_public_plan(PLAN, {**draft, "details": "It must include a flight show."}, proposed, _option_judge(False)))
    assert required["status"] == "conflict" and not allows_proposal(required, PLAN["proposal_fields"], proposed)


async def _unconfirmed_fee_judge(messages, schema, attempt):
    return {"status": "uncertain", "field": "cost_per_person_usd", "requirement_ids": ["context"],
            "term_fields": ["cost_per_person_usd"], "reason": "The door fee is unconfirmed.",
            "question": "What is the door fee?", "preference_only": False, "spending_assessment": {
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


def test_unconfirmed_details_without_a_supplied_total_leave_the_price_unknown_and_approvable():
    from coordinator.app.consistency import allows_proposal, check_public_plan
    draft = {**request(spending_scope="spending_required", budget_cap_usd=30), "details": STALE_FEE}
    proposed = terms(spending_scope="spending_required")
    check = asyncio.run(check_public_plan(PLAN, draft, proposed, _unconfirmed_fee_judge))
    assert check["status"] == "uncertain" and check["supplied_amounts"] == []
    assert allows_proposal(check, PLAN["proposal_fields"], proposed)
    assert unresolved_fields(PLAN["proposal_fields"], proposed) == []
    # A saved check from a request that supplied no total cannot vouch for an amount.
    assert not allows_proposal(check, PLAN["proposal_fields"], terms(spending_scope="spending_required", cost_per_person_usd=18))


def test_an_assessment_that_cannot_tell_does_not_contradict_required_spending_at_an_unknown_price():
    from schemas.proposals import spending_assessment_errors
    unsure = {"scope": "unresolved", "complete_total": False, "reason": "The rate is not stated."}
    assert spending_assessment_errors(terms(spending_scope="spending_required", cost_per_person_usd=None), unsure) == []
    assert spending_assessment_errors(terms(spending_scope="spending_required", cost_per_person_usd=30), unsure)
    assert spending_assessment_errors(terms(spending_scope="no_required_spending", cost_per_person_usd=0), unsure)


def test_supplied_total_does_not_override_a_conflicting_cap():
    from coordinator.app.consistency import check_public_plan
    draft = {**request(spending_scope="spending_required", cost_per_person_usd=40, budget_cap_usd=30), "details": STALE_FEE}
    assert request_errors(PLAN, draft)
    with pytest.raises(ValueError, match="cost_per_person_usd"):
        asyncio.run(check_public_plan(PLAN, draft, terms(spending_scope="spending_required", cost_per_person_usd=40),
                                      _unconfirmed_fee_judge))


def test_partial_required_spending_stays_unknown_and_approvable_and_legacy_checks_cannot_bypass_assessment():
    from coordinator.app.consistency import allows_proposal
    partial = terms(spending_scope="spending_required")
    check = {"status": "consistent", "spending_assessment": {
        "scope": "spending_required", "complete_total": False, "reason": "Required purchases have an unknown total."}}
    assert allows_proposal(check, PLAN["proposal_fields"], partial)
    assert unresolved_fields(PLAN["proposal_fields"], partial) == []
    assert not allows_proposal({"status": "consistent"}, PLAN["proposal_fields"], terms())


def test_contract_fields_are_accepted_by_the_message_schemas():
    for field in PLAN["proposal_fields"] + PLAN["request_fields"]:
        assert validation_errors("proposal-field.schema.json", field) == [], field["name"]
