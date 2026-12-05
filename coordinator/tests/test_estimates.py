"""Estimated amounts and the correction of undeclared required spending, against the Firestore test emulator for the
runtime checks (skipped without FIRESTORE_EMULATOR_HOST)."""

import asyncio
import json
import os

import pytest

from coordinator.app.consistency import allows_proposal, check_public_plan
from coordinator.app.model_client import Answer
from coordinator.app.proposals import bound_errors, domains
from coordinator.tests.groups import SHARES, decide, evaluation, group, iso, new_store, proposal
from coordinator.tests.test_changes import NoticeAgent, dispatcher
from coordinator.tests.test_planning import strategy
from schemas.preferences import check_preferences
from schemas.proposals import term_errors, unresolved_fields

PLAN = domains()["plan"]
emulator = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


def paid_request(**values) -> dict:
    return {"domain": "plan", "title": "Twilight round", "timezone": "UTC", "invitees": ["b"],
            "details": "Nine holes at the twilight rate.",
            "values": {"activity": "Nine holes", "earliest": iso(0), "latest": iso(48), "duration_minutes": 120, **values}}


def estimated(low=60, high=75, **changes) -> dict:
    return {"activity": "Nine holes", "start": iso(2), "end": iso(4), "spending_scope": "spending_required",
            "plan": "Play nine holes at the twilight rate; the green fee is an estimate from the rate page.",
            "cost_per_person_usd": None, "estimates": {"cost_per_person_usd": {"low": low, "high": high}}, **changes}


def check_answer(scope="spending_required") -> dict:
    return {"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [], "reason": "", "question": "",
            "preference_only": False,
            "spending_assessment": {"scope": scope, "complete_total": False, "reason": "Each player pays a green fee."}}


class Model:
    """Plans from the given answers; the public check always finds required spending."""

    def __init__(self, *answers):
        self.answers = [json.dumps(a) for a in answers]
        self.checked = []

    async def complete_json(self, messages, schema, purpose):
        if purpose["purpose"] == "public_consistency":
            self.checked.append(json.loads(messages[1]["content"])["proposed_terms"])
            return Answer(text=json.dumps(check_answer()), provider="test", model="test", seconds=0.0, usage={})
        return Answer(text=self.answers.pop(0), provider="test", model="test", seconds=0.0, usage={})


def test_an_estimate_range_validates_passes_the_check_and_settles_the_amount():
    terms = estimated()
    assert term_errors(PLAN["proposal_fields"], terms) == [] and bound_errors(PLAN, paid_request(), terms) == []
    assert unresolved_fields(PLAN["proposal_fields"], terms) == []
    assert term_errors(PLAN["proposal_fields"], estimated(low=80, high=75))
    assert term_errors(PLAN["proposal_fields"], estimated(cost_per_person_usd=70))
    assert term_errors(PLAN["proposal_fields"], estimated(spending_scope="no_required_spending", cost_per_person_usd=0))
    assert unresolved_fields(PLAN["proposal_fields"], {**terms, "estimates": {}}) == []  # an unknown price never blocks

    async def judge(messages, schema, attempt):
        return check_answer()
    check = asyncio.run(check_public_plan(PLAN, paid_request(), terms, judge))
    assert check["status"] == "consistent" and allows_proposal(check, PLAN["proposal_fields"], terms)


def test_a_cap_is_compared_with_the_high_end_of_an_estimate():
    assert bound_errors(PLAN, paid_request(budget_cap_usd=80), estimated()) == []
    assert any(e.startswith("cost_per_person_usd: must be <= 70") for e in
               bound_errors(PLAN, paid_request(budget_cap_usd=70), estimated()))
    rule = {"id": "r1", "kind": "hard", "source": "explicit", "text": "At most $70", "field": "cost_per_person_usd",
            "op": "<=", "value": 70}
    [over] = check_preferences([rule], estimated(), PLAN["proposal_fields"])
    [within] = check_preferences([rule], estimated(low=65, high=65), PLAN["proposal_fields"])
    assert (over["status"], over["value_basis"], within["status"]) == ("not_met", "estimate", "met")


async def started(request, *answers, a2a=None, plan=None, model=None):
    lifecycle, db = await new_store()
    g, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, request, PLAN,
                                  [{"id": "b", "name": "B", "agent_id": "rep-b"}])
    await lifecycle.join(g, "a", SHARES)
    [draft] = await lifecycle.join(g, "b", SHARES)
    model = model or Model(plan or strategy(), *answers)
    d, scheduled = await dispatcher(db, lifecycle, a2a=a2a, model=model)
    await d.run(draft)
    await d.run(next(op for op, _ in scheduled if op.endswith(".s0")))
    return lifecycle, d, g, model


@emulator
def test_a_draft_that_leaves_out_required_spending_is_corrected_not_blocked():
    async def run():
        free = {k: v for k, v in estimated(spending_scope="no_required_spending").items() if k != "estimates"}
        lifecycle, _, g, model = await started(paid_request(), {"action": "propose", "terms": free, "note": ""})
        state, v1 = await group(lifecycle, g), await proposal(lifecycle, g, 1)
        assert state["state"] == "Evaluating"
        assert (v1["terms"]["spending_scope"], v1["terms"]["cost_per_person_usd"]) == ("spending_required", None)
        assert [t["spending_scope"] for t in model.checked] == ["no_required_spending", "spending_required"]
    asyncio.run(run())


@emulator
def test_spending_found_after_the_strategy_said_free_is_corrected_not_blocked():
    """Live failure: the strategy fixed spending_scope to no_required_spending before the green fee was seen."""
    async def run():
        free = {k: v for k, v in estimated(spending_scope="no_required_spending", cost_per_person_usd=0).items()
                if k != "estimates"}
        planned = strategy(priority=[{"field": "spending_scope", "values": ["no_required_spending"]}])
        lifecycle, _, g, _ = await started(paid_request(), {"action": "propose", "terms": free, "note": ""}, plan=planned)
        assert (await group(lifecycle, g))["state"] == "Evaluating"
        v1 = await proposal(lifecycle, g, 1)
        assert (v1["terms"]["spending_scope"], v1["terms"]["cost_per_person_usd"]) == ("spending_required", None)
    asyncio.run(run())


class DisputingModel(Model):
    """The public check disputes any stated price or estimate and accepts the plan once the price is unknown."""

    async def complete_json(self, messages, schema, purpose):
        if purpose["purpose"] != "public_consistency":
            return await super().complete_json(messages, schema, purpose)
        terms = json.loads(messages[1]["content"])["proposed_terms"]
        self.checked.append(terms)
        answer = check_answer()
        if terms.get("estimates"):
            answer.update(status="uncertain", field="cost_per_person_usd", requirement_ids=["contract:cost_per_person_usd"],
                          term_fields=["cost_per_person_usd"], reason="The cited rates are higher than the estimate.",
                          question="What is the green fee?")
        return Answer(text=json.dumps(answer), provider="test", model="test", seconds=0.0, usage={})


@emulator
def test_a_disputed_estimate_becomes_an_unknown_price_and_the_plan_goes_on():
    """Live failure: a $35-65 estimate the sources contradicted stopped planning."""
    async def run():
        model = DisputingModel(strategy(), {"action": "propose", "terms": estimated(low=35, high=65), "note": ""})
        lifecycle, _, g, _ = await started(paid_request(), model=model)
        assert (await group(lifecycle, g))["state"] == "Evaluating"
        v1 = await proposal(lifecycle, g, 1)
        assert v1["terms"]["cost_per_person_usd"] is None and not v1["terms"].get("estimates")
    asyncio.run(run())


@emulator
def test_a_plan_with_an_estimated_price_reaches_agreement_and_sends_the_agreed_plan():
    async def run():
        participant = NoticeAgent("completed")
        lifecycle, d, g, _ = await started(paid_request(budget_cap_usd=80),
                                           {"action": "propose", "terms": estimated(), "note": ""}, a2a=participant)
        v1 = await proposal(lifecycle, g, 1)
        assert v1["terms"]["estimates"] == {"cost_per_person_usd": {"low": 60, "high": 75}}
        pending = []
        for owner in "ab":
            op = f"{g}-v1.evaluate.rep-{owner}"
            pending += await lifecycle.record_evaluation(op, evaluation(op), "task", "ctx")
        for op in pending:
            await d.run(op)
        assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
        await decide(lifecycle, g, "a", 1)
        agreed = []
        for op in await decide(lifecycle, g, "b", 1):
            agreed += await lifecycle.record_evaluation(op, evaluation(op), "t", "c")
        assert (await group(lifecycle, g))["state"] == "Agreed"
        for op in agreed:
            await d.run(op)
        assert [n["terms"]["estimates"] for n in participant.notices] == [v1["terms"]["estimates"]] * 2
    asyncio.run(run())


@emulator
def test_a_draft_unsure_whether_spending_is_required_becomes_required_spending_at_an_unknown_price():
    """Live failure: unresolved spending scope could never be approved and stalled the plan at Needs details."""
    async def run():
        unsure = {k: v for k, v in estimated(spending_scope="unresolved", cost_per_person_usd=40).items() if k != "estimates"}
        lifecycle, _, g, model = await started(paid_request(), {"action": "propose", "terms": unsure, "note": ""})
        assert (await group(lifecycle, g))["state"] == "Evaluating"
        v1 = await proposal(lifecycle, g, 1)
        assert (v1["terms"]["spending_scope"], v1["terms"]["cost_per_person_usd"]) == ("spending_required", None)
        assert unresolved_fields(PLAN["proposal_fields"], v1["terms"]) == []
        assert [t["spending_scope"] for t in model.checked] == ["spending_required"]
    asyncio.run(run())


def test_a_scope_the_request_fixes_is_never_normalized():
    from coordinator.app.consistency import settled_spending_terms
    unsure = estimated(spending_scope="unresolved")
    assert settled_spending_terms(PLAN, paid_request(), unsure)["spending_scope"] == "spending_required"
    assert settled_spending_terms(PLAN, paid_request(spending_scope="spending_required"), unsure) is None
    assert settled_spending_terms(PLAN, paid_request(), estimated()) is None
