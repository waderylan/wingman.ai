from coordinator.app.lifecycle_rules import plan_next
import pytest

MEMBERS = [{"owner_id": "a", "agent_id": "rep-a", "name": "A", "role": "organizer", "required": True},
           {"owner_id": "b", "agent_id": "rep-b", "name": "B", "role": "participant", "required": True}]


def group(state="Evaluating", round_=0, rechecking=False, max_rounds=5):
    return {"id": "g", "state": state, "members": MEMBERS, "current_version": 1, "round": round_,
            "rechecking": rechecking, "limits": {"max_revision_rounds": max_rounds, "max_delivery_attempts": 3}}


def ev(verdict, *categories):
    return {"verdict": verdict, "reasons": [{"category": c} for c in categories]}


def test_waits_until_every_required_representative_answers():
    assert plan_next(group(), {"rep-a": ev("acceptable")}, {}, {}) is None


def test_objection_hands_the_reasons_to_the_planner():
    plan = plan_next(group(), {"rep-a": ev("acceptable"), "rep-b": ev("objection", "schedule_conflict")}, {}, {})
    assert [t[1] for t in plan.transitions] == ["Revising"] and plan.draft and plan.new_terms is None
    assert "busy then" in plan.transitions[0][2]


def test_revision_round_limit_blocks():
    plan = plan_next(group(round_=1, max_rounds=1), {"rep-a": ev("objection"), "rep-b": ev("acceptable")}, {}, {})
    assert plan.transitions[-1][1] == "Blocked" and not plan.draft and plan.blocker[0] == "no_plan"


def test_no_objection_waits_for_owners():
    plan = plan_next(group(), {"rep-a": ev("acceptable", "tentative_conflict"), "rep-b": ev("owner_input_required")}, {}, {})
    assert plan.transitions == [("Evaluating", "AwaitingOwners", plan.transitions[0][2])]


def test_an_open_owner_question_is_answered_before_a_missing_amount_blocks():
    unknown = {**group(), "unknown_fields": ["cost"], "proposal_fields": [{"name": "cost", "label": "Cost"}]}
    asked = {"rep-a": ev("unknown", "missing_information"), "rep-b": ev("owner_input_required")}
    plan = plan_next(unknown, asked, {}, {})
    assert plan.transitions[0][1] == "AwaitingOwners" and "waiting for B to answer" in plan.transitions[0][2]
    assert plan_next({**unknown, "state": "AwaitingOwners"}, asked, {}, {}) is None
    answered = {**asked, "rep-b": ev("unknown", "missing_information")}
    blocked = plan_next(unknown, answered, {}, {})
    assert blocked.blocker == ("information", "The plan has no cost yet. A can add it in Edit request.")


def test_agreement_needs_every_approval_then_fresh_checks():
    evaluations = {"rep-a": ev("acceptable"), "rep-b": ev("acceptable")}
    one = {"a": {"decision": "approve"}}
    both = {"a": {"decision": "approve"}, "b": {"decision": "approve"}}
    assert plan_next(group("AwaitingOwners"), evaluations, {}, one) is None
    assert plan_next(group("AwaitingOwners"), evaluations, {}, both).recheck
    rechecking = group("AwaitingOwners", rechecking=True)
    assert plan_next(rechecking, evaluations, {"rep-a": ev("acceptable")}, both) is None
    agreed = plan_next(rechecking, evaluations, {"rep-a": ev("acceptable"), "rep-b": ev("acceptable")}, both)
    assert agreed.agreed and agreed.transitions[0][1] == "Agreed"


def test_fresh_check_objection_or_decline_returns_to_revision():
    evaluations = {"rep-a": ev("acceptable"), "rep-b": ev("acceptable")}
    both = {"a": {"decision": "approve"}, "b": {"decision": "approve"}}
    stale = plan_next(group("AwaitingOwners", rechecking=True), evaluations,
                      {"rep-a": ev("acceptable"), "rep-b": ev("objection", "schedule_conflict")}, both)
    assert stale.draft and not stale.agreed
    declined = plan_next(group("AwaitingOwners"), evaluations, {}, {"a": {"decision": "reject"}})
    assert declined.transitions[0][:2] == ("AwaitingOwners", "Revising") and declined.draft


def test_an_unknown_check_leaves_the_decision_to_the_owners():
    plan = plan_next(group(), {"rep-a": ev("acceptable"), "rep-b": ev("unknown", "missing_information")}, {}, {})
    assert plan.transitions[0][:2] == ("Evaluating", "AwaitingOwners") and not plan.blocker


@pytest.mark.parametrize("verdict", ["unknown", "owner_input_required"])
def test_an_unsure_freshness_check_does_not_stop_agreement(verdict):
    evaluations = {"rep-a": ev("acceptable"), "rep-b": ev("acceptable")}
    decisions = {"a": {"decision": "approve"}, "b": {"decision": "approve"}}
    plan = plan_next(group("AwaitingOwners", rechecking=True), evaluations,
                     {"rep-a": ev("acceptable"), "rep-b": ev(verdict)}, decisions)
    assert plan.agreed and plan.transitions[-1][1] == "Agreed" and not plan.blocker
