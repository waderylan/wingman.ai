from coordinator.app.lifecycle import plan_next

MEMBERS = [{"owner_id": "a", "agent_id": "rep-a", "name": "A", "role": "organizer", "required": True},
           {"owner_id": "b", "agent_id": "rep-b", "name": "B", "role": "participant", "required": True}]


def group(state="Evaluating", tried=("o1",), round_=0, rechecking=False, max_rounds=5):
    return {"id": "g", "state": state, "members": MEMBERS, "current_version": len(tried), "round": round_,
            "tried_options": list(tried), "rechecking": rechecking,
            "options": [{"id": "o1", "terms": {}}, {"id": "o2", "terms": {}}],
            "limits": {"max_revision_rounds": max_rounds, "max_delivery_attempts": 3}}


def ev(verdict, *categories):
    return {"verdict": verdict, "reasons": [{"category": c} for c in categories]}


def test_waits_until_every_required_representative_answers():
    assert plan_next(group(), {"rep-a": ev("acceptable")}, {}, {}) is None


def test_objection_revises_to_the_next_supplied_option():
    plan = plan_next(group(), {"rep-a": ev("acceptable"), "rep-b": ev("objection", "schedule_conflict")}, {}, {})
    assert [t[1] for t in plan.transitions] == ["Revising", "Evaluating"]
    assert plan.new_option["id"] == "o2"
    assert "schedule_conflict" in plan.transitions[0][2]


def test_no_option_left_blocks_without_claiming_no_solution_exists():
    plan = plan_next(group(tried=("o1", "o2")), {"rep-a": ev("objection", "hard_requirement"),
                                                 "rep-b": ev("acceptable")}, {}, {})
    assert plan.transitions[-1][1] == "Blocked" and "does not show that no acceptable option exists" in plan.blocker


def test_revision_round_limit_blocks():
    plan = plan_next(group(round_=1, max_rounds=1), {"rep-a": ev("objection"), "rep-b": ev("acceptable")}, {}, {})
    assert plan.transitions[-1][1] == "Blocked" and plan.new_option is None


def test_no_objection_waits_for_owners():
    plan = plan_next(group(), {"rep-a": ev("acceptable"), "rep-b": ev("unknown")}, {}, {})
    assert plan.transitions == [("Evaluating", "AwaitingOwners", plan.transitions[0][2])]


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


def test_fresh_check_objection_or_rejection_returns_to_revision():
    evaluations = {"rep-a": ev("acceptable"), "rep-b": ev("acceptable")}
    both = {"a": {"decision": "approve"}, "b": {"decision": "approve"}}
    stale = plan_next(group("AwaitingOwners", rechecking=True), evaluations,
                      {"rep-a": ev("acceptable"), "rep-b": ev("objection", "schedule_conflict")}, both)
    assert stale.new_option["id"] == "o2" and not stale.agreed
    rejected = plan_next(group("AwaitingOwners"), evaluations, {}, {"a": {"decision": "reject"}})
    assert rejected.transitions[0] == ("AwaitingOwners", "Revising", rejected.transitions[0][2])
