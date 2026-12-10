"""Executable restrictions and external verification for internal saved strategies."""

import json
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from coordinator.app import planning
from coordinator.app.lifecycle_rules import terms_digest
from coordinator.tests.test_planner import CANARY, SOON, group, iso, study_request, terms


def configured():
    value = group(study_request(options=[{"value": "in_person", "price": 0}, {"value": "video_call", "price": 0}]))
    value.update(request_revision=1)
    return value


def strategy(*, base=None, preserve=(), change=(), priority=(), source="request_window", references=(), targets=(), asks=()):
    steps = [{"action": "ask", "depends_on": list(range(i)), "ask": ask, "proposal": None, "success": "answered"}
             for i, ask in enumerate(asks)]
    steps += [{"action": "propose", "depends_on": list(range(len(asks))), "ask": None, "success": "installed",
               "proposal": {"base_version": base, "preserve": list(preserve), "change": list(change),
                            "choice_priority": list(priority), "time_source": {"kind": source, "references": list(references)},
                            "limit_sources": []}},
              {"action": "verify", "depends_on": [len(asks)], "ask": None, "proposal": None, "success": "checked"}]
    return {"action": "strategy", "steps": steps, "targets": list(targets), "reason": "Check the supplied options."}


def history(category="hard_requirement", field="option"):
    return [{"version": 1, "terms": terms(option="in_person"), "outcome": "superseded", "declined_by": [],
             "evaluations": [{"member": "alice", "verdict": "objection", "reasons": [{"category": category, "field": field}]}]}]


def target(category="hard_requirement", field="option"):
    return {"version": 1, "member": "alice", "category": category, "field": field}


def binding(**changes):
    return {"action": "propose", "terms": terms(**changes), "note": "Check this option."}


def busy(**changes):
    return {"id": "ctx-1", "group_id": "g", "request_revision": 1, "member": "alice", "item": "availability",
            "status": "answered", "busy": [{"start": iso(1), "end": iso(3)}],
            "window_start": iso(0), "window_end": iso(48), "draft_round": 0, **changes}


def proposal(**changes):
    return {"id": "g-v2", "version": 2, "request_revision": 1, "terms": terms(), **changes}


def evaluations(verdict="acceptable", reasons=()):
    return {agent: {"id": "evaluation-" + agent, "agent_id": agent, "proposal_id": "g-v2", "proposal_version": 2,
                    "purpose": "evaluate", "verdict": verdict if agent == "rep-alice" else "acceptable",
                    "reasons": list(reasons) if agent == "rep-alice" else []}
            for agent in ("rep-alice", "rep-carol")}


def test_generated_strategy_has_two_to_four_typed_steps_and_no_model_record_ids():
    g = configured()
    assert planning.strategy_errors(g, strategy(), [], []) == []
    for mutate in (lambda s: s.update(id="model-id"), lambda s: s["steps"].append(s["steps"][-1]),
                   lambda s: s["steps"][0].update(depends_on=[0]),
                   lambda s: s["steps"][1].update(success="answered")):
        value = strategy()
        mutate(value)
        assert planning.strategy_errors(g, value, [], [])
    value = strategy()
    value["steps"] *= 3
    assert planning.strategy_errors(g, value, [], [])


def test_initial_provider_schema_excludes_actions_and_parameters_without_existing_evidence():
    schema = planning.strategy_schema(configured(), [], [])
    assert list(Draft202012Validator(schema).iter_errors(strategy())) == []
    for value in (strategy(preserve=["activity"]), strategy(change=["start"]),
                  strategy(asks=[{"member": "alice", "item": "availability", "field": None}]),
                  strategy(priority=[{"field": "start", "values": [iso(0)]}])):
        assert list(Draft202012Validator(schema).iter_errors(value))


def test_replacement_provider_schema_excludes_a_stale_base_proposal():
    versions = history() + [{**history()[0], "version": 2}]
    validate = Draft202012Validator(planning.strategy_schema(configured(), versions, []))
    value = strategy(base=2, change=["option"], targets=[{**target(), "version": 2}])
    assert list(validate.iter_errors(value)) == []
    value["steps"][0]["proposal"]["base_version"] = 1
    assert list(validate.iter_errors(value))


def test_a_missing_amount_is_not_something_a_replacement_strategy_may_change_but_a_price_objection_is():
    missing = history("missing_information", "cost_per_person_usd")
    validate = Draft202012Validator(planning.strategy_schema(configured(), missing, []))
    asked = strategy(base=1, change=["start", "end"], targets=[target("missing_information", "cost_per_person_usd")])
    assert list(validate.iter_errors(asked)) == []
    for field in ("spending_scope", "cost_per_person_usd"):
        assert list(validate.iter_errors(strategy(base=1, change=[field], targets=asked["targets"])))
    priced = history("hard_requirement", "cost_per_person_usd")
    validate = Draft202012Validator(planning.strategy_schema(configured(), priced, []))
    assert list(validate.iter_errors(strategy(base=1, change=["spending_scope"],
                                              targets=[target("hard_requirement", "cost_per_person_usd")]))) == []


def test_binding_provider_schema_requires_exact_terms_and_null_unused_decisions():
    validate = Draft202012Validator(planning.binding_schema(configured()))
    assert list(validate.iter_errors(binding(estimates=None))) == []
    for value in ({**binding(), "asks": []}, {**binding(), "reason": "reason"}, {**binding(), "terms": None}):
        assert list(validate.iter_errors(value))


def test_initial_strategy_cannot_ask_and_replacement_cannot_ask_unshared_items():
    g = configured()
    value = strategy(asks=[{"member": "alice", "item": "availability", "field": None}])
    assert any("initial" in e for e in planning.strategy_errors(g, value, [], []))
    for ask in ({"member": "carol", "item": "availability", "field": None},
                {"member": "alice", "item": "limit", "field": "cost_per_person_usd"}):
        value = strategy(base=1, change=["option"], targets=[target()], asks=[ask])
        assert any("does not share" in e for e in planning.strategy_errors(g, value, history(), []))


def test_refused_questions_and_exhausted_ask_allowance_are_enforced():
    ask = {"member": "alice", "item": "availability", "field": None}
    value = strategy(base=1, change=["option"], targets=[target()], asks=[ask])
    assert planning.strategy_errors(configured(), value, history(), [busy(status="refused", draft_round=-1)])
    assert planning.strategy_errors(configured(), value, history(), [busy(), busy(id="ctx-2")])


def test_targets_must_name_current_objections_and_change_a_relevant_field():
    g = configured()
    assert planning.strategy_errors(g, strategy(base=1), history(), [])
    assert planning.strategy_errors(g, strategy(base=1, change=["start"], targets=[target()]), history(), [])
    value = strategy(base=1, change=["option"], targets=[target()])
    assert planning.strategy_errors(g, value, history(), []) == []
    value["targets"][0]["member"] = "carol"
    assert planning.strategy_errors(g, value, history(), [])


def test_schedule_target_without_shared_field_remains_null_while_time_fields_change():
    g = configured()
    versions = history("schedule_conflict", None)
    value = strategy(base=1, change=["start", "end"], targets=[target("schedule_conflict", None)])
    schema = Draft202012Validator(planning.strategy_schema(g, versions, []))
    assert list(schema.iter_errors(value)) == []
    assert planning.strategy_errors(g, value, versions, []) == []
    projected = json.loads(planning.strategy_messages(g, versions, [], SOON)[1]["content"])
    assert projected["available_targets"] == [target("schedule_conflict", None)]
    for field in ("start", "end"):
        changed = deepcopy(value)
        changed["targets"][0]["field"] = field
        assert list(schema.iter_errors(changed))
        assert planning.strategy_errors(g, changed, versions, [])


def test_target_provider_schema_preserves_complete_recorded_tuples_for_multiple_members():
    g = configured()
    versions = history("schedule_conflict", None)
    versions[0]["evaluations"].append({"member": "carol", "verdict": "objection",
                                      "reasons": [{"category": "hard_requirement", "field": "option"}]})
    targets = [target("schedule_conflict", None), {**target(), "member": "carol"}]
    value = strategy(base=1, change=["start", "end", "option"], targets=targets)
    validate = Draft202012Validator(planning.strategy_schema(g, versions, []))
    assert list(validate.iter_errors(value)) == []
    changed = deepcopy(value)
    changed["targets"][0]["member"] = "carol"
    assert list(validate.iter_errors(changed))
    changed = deepcopy(value)
    changed["targets"][1]["version"] = 2
    assert list(validate.iter_errors(changed))


def test_strategy_cannot_change_fixed_fields_or_invent_choices():
    assert planning.strategy_errors(configured(), strategy(base=1, change=["activity"], targets=[target()]), history(), [])
    value = strategy(priority=[{"field": "option", "values": ["boat"]}])
    assert planning.strategy_errors(configured(), value, [], [])


def test_step_binding_requires_prior_matching_ask_and_dependency():
    ask = {"member": "alice", "item": "availability", "field": None}
    value = strategy(base=1, change=["start", "end"], targets=[target("schedule_conflict", "start")],
                     asks=[ask], source="answered_busy", references=[{"source": "step", "id": "0"}])
    g, versions = configured(), history("schedule_conflict", "start")
    assert planning.strategy_errors(g, value, versions, []) == []
    for reference in ({"source": "step", "id": "2"}, {"source": "context", "id": "absent"}):
        changed = deepcopy(value)
        changed["steps"][1]["proposal"]["time_source"]["references"] = [reference]
        assert planning.strategy_errors(g, changed, versions, [])
    value["steps"][1]["depends_on"] = []
    assert planning.strategy_errors(g, value, versions, [])


def limit_record(**changes):
    return {"id": "limit-1", "group_id": "g", "request_revision": 1, "member": "alice", "item": "limit",
            "field": "cost_per_person_usd", "status": "answered", "limits": [{"op": "<=", "value": 0}], **changes}


def test_provider_schema_lets_each_source_cite_only_matching_current_evidence_or_a_step_index():
    g, versions = configured(), history("schedule_conflict", None)
    g["members"][0]["shares"].append("limit:cost_per_person_usd")
    context = [busy(), busy(id="stale", stale=True), limit_record()]
    validate = Draft202012Validator(planning.strategy_schema(g, versions, context))
    value = strategy(base=1, change=["start", "end"], targets=[target("schedule_conflict", None)], source="answered_busy")
    proposal = value["steps"][0]["proposal"]

    def accepts(references, limit_sources=()):
        proposal["time_source"]["references"], proposal["limit_sources"] = list(references), list(limit_sources)
        return not list(validate.iter_errors(value))

    assert accepts([{"source": "context", "id": "ctx-1"}])
    assert accepts([{"source": "step", "id": "0"}])
    for reference in ({"source": "context", "id": "stale"}, {"source": "context", "id": "limit-1"},
                      {"source": "step", "id": "ctx-1"}, {"source": "step", "id": "2"}):
        assert not accepts([reference])
    assert accepts([], [{"field": "cost_per_person_usd", "reference": {"source": "context", "id": "limit-1"}}])
    assert accepts([], [{"field": "option", "reference": {"source": "step", "id": "1"}}])
    for source in ({"field": "cost_per_person_usd", "reference": {"source": "context", "id": "ctx-1"}},
                   {"field": "option", "reference": {"source": "context", "id": "limit-1"}}):
        assert not accepts([], [source])


def test_reference_corrections_name_the_slot_the_reference_sent_and_the_allowed_references():
    g, versions = configured(), history("schedule_conflict", None)
    g["members"][0]["shares"].append("limit:cost_per_person_usd")
    context = [busy(), limit_record()]
    value = strategy(base=1, change=["start", "end"], targets=[target("schedule_conflict", None)],
                     source="answered_busy", references=[{"source": "step", "id": "0"}])
    [error] = planning.strategy_errors(g, value, versions, context)
    assert error.startswith('time_source reference {"source": "step", "id": "0"} step reference must name a prior step')
    assert error.endswith("allowed: source context id ctx-1")
    value["steps"][0]["proposal"].update(time_source={"kind": "request_window", "references": []}, limit_sources=[
        {"field": "cost_per_person_usd", "reference": {"source": "context", "id": "ctx-1"}}])
    [error] = planning.strategy_errors(g, value, versions, context)
    assert 'limit_sources cost_per_person_usd reference {"source": "context", "id": "ctx-1"}' in error
    assert "it answers availability" in error and error.endswith("allowed: source context id limit-1")


def test_unchanged_field_correction_names_the_value_sent_and_the_allowed_values():
    g, versions = configured(), history()
    value = strategy(base=1, change=["option"], targets=[target()])
    assert ('option: strategy requires changing its base value, and the value sent "in_person" '
            'equals base value "in_person"; allowed: "video_call"') in planning.binding_errors(
        g, binding(option="in_person"), value, versions, [])
    value = strategy(base=1, change=["option", "activity"], targets=[target()])
    errors = planning._restriction_errors(g, terms(option="video_call"), value, versions, [])
    assert any(e.startswith("activity:") and e.endswith("allowed: any value other than the base value") for e in errors)


def test_binding_rechecks_request_repeat_and_preserved_changed_fields():
    g, versions = configured(), history()
    value = strategy(base=1, preserve=["start", "end"], change=["option"], targets=[target()])
    assert planning.binding_errors(g, binding(), value, versions, []) == []
    assert planning.binding_errors(g, binding(option="in_person"), value, versions, [])
    assert planning.binding_errors(g, binding(start=iso(5), end=iso(6.5)), value, versions, [])
    assert planning.binding_errors(g, binding(activity="Other"), value, versions, [])
    assert planning.binding_errors(g, {**binding(), "terms": None}, value, versions, [])


def test_binding_takes_preserved_values_and_the_end_from_the_requested_length():
    g, versions = configured(), history()
    value = strategy(base=1, preserve=["activity", "plan"], change=["start", "end"], targets=[target()])
    sent = terms(activity="Other", start=iso(6), end=iso(9), plan="A rewritten plan for the new time.")
    bound = planning.bound_terms(g, sent, value, versions)
    assert bound["activity"] == "Statistics" and bound["end"] == iso(7.5)
    assert bound["plan"] == "A rewritten plan for the new time."
    assert planning.binding_errors(g, {"action": "propose", "terms": bound, "note": "Later."}, value, versions, []) == []


def test_a_moved_start_moves_a_preserved_end_when_the_request_fixes_the_length():
    g, versions = configured(), history()
    value = strategy(base=1, preserve=["activity", "end"], change=["start"], targets=[target()])
    bound = planning.bound_terms(g, terms(start=iso(6)), value, versions)
    assert bound["end"] == iso(7.5)
    assert planning.binding_errors(g, {"action": "propose", "terms": bound, "note": "Later."}, value, versions, []) == []


def test_binding_must_follow_the_highest_valid_supplied_choice():
    value = strategy(priority=[{"field": "option", "values": ["in_person", "video_call"]}])
    assert any("earlier" in e for e in planning.binding_errors(configured(), binding(), value, [], []))
    assert planning.binding_errors(configured(), binding(option="in_person"), value, [], []) == []
    value = strategy(base=1, change=["option"], targets=[target()],
                     priority=[{"field": "option", "values": ["in_person", "video_call"]}])
    assert planning.binding_errors(configured(), binding(), value, history(), []) == []
    skips = planning.binding_choice_skips(configured(), binding(), value, history(), [])
    assert skips and skips[0]["value"] == "in_person" and skips[0]["reasons"]


@pytest.mark.parametrize("record", [busy(status="refused"), busy(stale=True), busy(request_revision=0),
                                    busy(group_id="other"), busy(busy=[{"start": "bad", "end": iso(3)}])])
def test_late_binding_rejects_absent_refused_stale_and_malformed_time_evidence(record):
    value = strategy(source="answered_busy", references=[{"source": "context", "id": "ctx-1"}])
    assert planning.binding_errors(configured(), binding(), value, [], [record])


def test_empty_busy_answer_is_valid_but_its_window_and_shared_busy_intervals_constrain_binding():
    value = strategy(source="answered_busy", references=[{"source": "context", "id": "ctx-1"}])
    g = configured()
    assert planning.binding_errors(g, binding(), value, [], [busy(busy=[])]) == []
    assert planning.binding_dependency_errors(g, value, [busy(busy=[])]) == []
    assert planning.binding_dependency_errors(g, value, [busy(status="refused")])
    assert planning.binding_errors(g, binding(), value, [], [busy()])
    assert planning.binding_errors(g, binding(), value, [], [busy(busy=[], window_start=iso(5))])
    g["members"][0]["shares"] = ["verdict"]
    assert planning.binding_errors(g, binding(), value, [], [busy(busy=[])])


def test_cited_shared_limits_constrain_binding_without_inventing_a_private_value():
    g = configured()
    g["members"][0]["shares"].append("limit:cost_per_person_usd")
    value = strategy()
    value["steps"][0]["proposal"]["limit_sources"] = [{"field": "cost_per_person_usd", "reference": {"source": "context", "id": "limit"}}]
    record = {"id": "limit", "member": "alice", "item": "limit", "field": "cost_per_person_usd", "status": "answered",
              "limits": [{"op": "<=", "value": -1}]}
    assert any("shared limit" in e for e in planning.binding_errors(g, binding(), value, [], [record]))
    record["limits"][0]["value"] = 0
    assert planning.binding_errors(g, binding(), value, [], [record]) == []


def test_strategy_change_ignores_wording_ids_binding_terms_and_evidence_id_churn():
    first = strategy(source="answered_busy", references=[{"source": "context", "id": "ctx-1"}])
    second = deepcopy(first)
    second.update(id="new", revision=3, reason="Different explanation.", terms={"start": iso(5)})
    second["steps"][0]["proposal"]["base_version"] = 9
    second["steps"][0]["proposal"]["time_source"]["references"][0]["id"] = "ctx-2"
    assert not planning.strategy_changed(configured(), first, second)
    second["steps"][0]["proposal"]["time_source"] = {"kind": "retain", "references": []}
    assert planning.strategy_changed(configured(), first, second)


def test_continuation_requires_external_trigger_and_does_not_count_as_strategy_change():
    g, versions = configured(), history()
    first = strategy(base=1, change=["option"], targets=[target()])
    assert planning.strategy_errors(g, first, versions, [], previous=first, trigger={"id": "verification"}) == []
    assert not planning.strategy_changed(g, first, first)
    changed = deepcopy(first)
    changed["steps"][0]["proposal"]["preserve"] = ["start", "end"]
    assert planning.strategy_errors(g, changed, versions, [], previous=first)
    assert planning.strategy_errors(g, changed, versions, [], previous=first, trigger={"id": "verification"}) == []


def test_model_projections_exclude_private_records_and_strategy_execution_metadata():
    value = strategy()
    value["private_note"] = CANARY
    value["steps"][0]["private_note"] = CANARY
    value["steps"][0]["proposal"]["private_note"] = CANARY
    trigger = {"id": "v1", "private_note": CANARY, "targets": [{**target(), "private_note": CANARY}]}
    context = [busy(busy=[{"start": iso(0), "end": iso(1), "private_note": CANARY}], private_note=CANARY)]
    messages = planning.strategy_messages(configured(), [], context, SOON, value, trigger)
    messages += planning.binding_messages(configured(), value, [], context, SOON)
    assert CANARY not in json.dumps(messages)
    assert "ctx-1" in json.dumps(messages)


@pytest.mark.parametrize("verdict", ["unknown", "owner_input_required"])
def test_unknown_and_owner_judgment_stay_unresolved_and_route_to_exact_term_review(verdict):
    result = planning.verify_strategy(configured(), strategy(), proposal(), evaluations(verdict), [])
    assert result["status"] == "unresolved"
    assert result["unresolved"] == ["alice"]
    assert result["ready_for_owner_review"]


def test_verification_uses_authenticated_current_records_and_never_prose_acceptance():
    saved = evaluations()
    saved["rep-alice"]["proposal_version"] = 1
    saved["rep-alice"]["note"] = "Everyone accepted."
    result = planning.verify_strategy(configured(), strategy(), proposal(), saved, [])
    assert result["status"] == "waiting" and result["missing_members"] == ["alice"]
    assert not result["ready_for_owner_review"]


def test_target_clears_only_on_acceptable_and_records_changed_and_new_objections():
    value = strategy(base=1, change=["option"], targets=[target()])
    saved = evaluations("objection", [{"category": "schedule_conflict", "field": "start"}])
    result = planning.verify_strategy(configured(), value, proposal(), saved, [])
    assert result["status"] == "mismatch" and result["targets"][0]["status"] == "changed"
    assert result["new_objections"] == [{"member": "alice", "category": "schedule_conflict", "field": "start"}]
    result = planning.verify_strategy(configured(), value, proposal(), evaluations(), [])
    assert result["status"] == "passed" and result["targets"][0]["status"] == "cleared"


def test_verification_rechecks_dependencies_and_unknown_money():
    value = strategy(base=1, change=["option"], targets=[target()], source="answered_busy",
                     references=[{"source": "context", "id": "ctx-1"}])
    result = planning.verify_strategy(configured(), value, proposal(), evaluations(), [busy(status="refused")])
    assert result["status"] == "mismatch" and result["errors"]
    g = configured()
    g["request"]["values"]["cost_per_person_usd"] = None
    result = planning.verify_strategy(g, strategy(), proposal(terms=terms(cost_per_person_usd=None)), evaluations(), [])
    assert result["status"] == "mismatch" and not result["ready_for_owner_review"]


def test_owner_rejection_target_requires_authenticated_exact_term_approval():
    value = strategy(base=1, change=["option"], targets=[target("owner_rejection", None)])
    result = planning.verify_strategy(configured(), value, proposal(), evaluations(), [])
    assert result["status"] == "unresolved" and result["targets"][0]["status"] == "unresolved"
    decision = {"owner_id": "alice", "proposal_id": "g-v2", "terms_digest": terms_digest(terms()),
                "evaluation_id": "evaluation-rep-alice", "decision": "approve"}
    result = planning.verify_strategy(configured(), value, proposal(), evaluations(), [], [decision])
    assert result["targets"][0]["status"] == "cleared"
    decision["terms_digest"] = "stale"
    result = planning.verify_strategy(configured(), value, proposal(), evaluations(), [], [decision])
    assert result["targets"][0]["status"] == "unresolved"


def test_a_target_no_change_can_answer_does_not_reject_a_plan_that_addresses_another():
    g = configured()
    versions = history("schedule_conflict", None)
    unanswerable = target("missing_information", "cost_per_person_usd")
    versions[-1]["evaluations"][0]["reasons"].append({"category": "missing_information", "field": "cost_per_person_usd"})
    targets = [target("schedule_conflict", None), unanswerable]
    assert planning.strategy_errors(g, strategy(base=1, change=["start", "end"], targets=targets), versions, []) == []
    [error] = planning.strategy_errors(g, strategy(base=1, change=["option"], targets=targets), versions, [])
    assert "alice schedule_conflict" in error and "alice missing_information on cost_per_person_usd" in error


def test_a_free_cost_is_neither_a_change_nor_a_preservation_failure():
    g = configured()
    free = {"spending_scope": "no_required_spending", "cost_per_person_usd": 0}
    base = [{**history()[0], "terms": terms(option="in_person", spending_scope="no_required_spending",
                                            cost_per_person_usd=None)}]
    for field in ("preserve", "change"):
        plan = strategy(base=1, **{field: ["cost_per_person_usd"]})
        assert planning._restriction_errors(g, terms(option="in_person", **free), plan, base, []) == []


def test_a_cost_with_no_supplied_amount_changes_only_with_its_spending_scope():
    g = configured()
    del g["request"]["values"]["options"], g["request"]["values"]["cost_per_person_usd"]
    def cost_errors(**proposal):
        return [e for e in planning.strategy_errors(g, strategy(base=1, **proposal), history(), [])
                if "no supplied or sourced amount" in e]
    assert cost_errors(preserve=["spending_scope"], change=["cost_per_person_usd"])
    assert cost_errors(change=["spending_scope", "cost_per_person_usd"]) == []
    g["request"]["values"]["cost_per_person_usd"] = 20
    assert cost_errors(preserve=["spending_scope"], change=["cost_per_person_usd"]) == []
