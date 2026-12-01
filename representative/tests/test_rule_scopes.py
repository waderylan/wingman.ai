"""Private applicability judgments cannot waive structured comparisons or become public limits."""

import asyncio
import copy
import json

import pytest

from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.loop import ToolInputError
from representative.disclosure.gate import release_context
from representative.disclosure.probing import RequestLedger
from representative.tests.test_worker import FIELDS, ScriptedModel, dinner_request, note_source
from schemas.preferences import check_preferences, judgment_key, validate_assessments


RULE = {"id": "pool-budget", "kind": "hard", "source": "explicit", "text": "Never over $20 when playing pool",
        "scope": "Playing pool", "field": "cost_per_person_usd", "op": "<=", "value": 20}


def assessment(**changes):
    return {"preference_id": RULE["id"], "applies": True, "resolution": "checked", "violates": False,
            "comparison": "The plan is a game of pool, so the owner's scope applies.", "field": "cost_per_person_usd",
            "owner_question": "", **changes}


def proposal():
    result = dinner_request()
    result["group_purpose"] = "Play pool together"
    result["terms"] = {**result["terms"], "activity": "Play pool", "plan": "Two hours at the supplied tables.",
                       "cost_per_person_usd": 30}
    return result


def source_with_rule(tmp_path, rule=RULE):
    source = note_source(tmp_path)
    source.notes = lambda: []
    (tmp_path / "preferences.json").write_text(json.dumps([rule]))
    return source


def test_applicable_scope_cannot_override_failed_numeric_math(tmp_path):
    source, request = source_with_rule(tmp_path), proposal()
    worker = CoordinationWorker(source, None)
    tools = {t.name: t.run for t in worker.tools(request)}
    with pytest.raises(ToolInputError, match="check_requirements"):
        tools["submit_evaluation"]({"verdict": "acceptable", "reasons": []})
    checks = tools["check_requirements"]({"assessments": [assessment()]})["checks"]
    assert checks[0]["status"] == "not_met"
    submitted = tools["submit_evaluation"]({"verdict": "acceptable", "reasons": [], "spending_assessment": {
        "scope": request["terms"]["spending_scope"], "complete_total": True, "reason": "The fixture supplies a complete total."}})
    result = worker._reconcile(request, submitted)
    assert result["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "cost_per_person_usd"} in result["reasons"]


def test_unrelated_scope_is_not_a_global_budget_and_is_not_disclosed(tmp_path):
    request = proposal()
    request["terms"]["activity"] = "Dinner"
    source = source_with_rule(tmp_path)
    answer = {"verdict": "acceptable", "reasons": [], "_rule_assessments": [assessment(applies=False)],
              "_rule_judgment_key": judgment_key([RULE], request)}
    assert CoordinationWorker(source, None)._reconcile(request, answer)["verdict"] == "acceptable"
    assert CoordinationWorker(source, None)._reconcile(request, {**answer, "verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "cost_per_person_usd"}]})["verdict"] == "acceptable"
    context = {"message_id": "ctx", "group_id": "g1", "item": "limit", "field": "cost_per_person_usd"}
    released = release_context(context, {"revision": 1, "domain": "plan"}, source)
    assert released["limits"] == [] and "Playing pool" not in json.dumps(released)


@pytest.mark.parametrize("judgments", [[], [assessment(applies=False, resolution="missing_information")]])
def test_missing_or_uncertain_scope_cannot_authorize_acceptance(tmp_path, judgments):
    request, source = proposal(), source_with_rule(tmp_path)
    answer = {"verdict": "acceptable", "reasons": [], "_rule_assessments": judgments,
              "_rule_judgment_key": judgment_key([RULE], request)}
    assert CoordinationWorker(source, None)._reconcile(request, answer)["verdict"] == "unknown"


def test_judgment_is_bound_to_exact_terms_and_private_rule_revision(tmp_path):
    request, source = proposal(), source_with_rule(tmp_path)
    answer = {"verdict": "acceptable", "reasons": [], "_rule_assessments": [assessment(applies=False)],
              "_rule_judgment_key": judgment_key([RULE], request)}
    request["terms"]["plan"] = "A changed paid arrangement."
    assert CoordinationWorker(source, None)._reconcile(request, answer)["verdict"] == "unknown"
    assert judgment_key([RULE], request) != judgment_key([{**RULE, "scope": "All activities"}], request)


def test_no_spending_compares_zero_obligation_without_fabricating_a_price():
    request = proposal()
    request["terms"].update(spending_scope="no_required_spending", cost_per_person_usd=None)
    before = copy.deepcopy(request["terms"])
    result = check_preferences([RULE], request["terms"], FIELDS, [assessment()])[0]
    assert result["status"] == "met" and result["proposal_value"] == 0
    assert result["value_basis"] == "spending_obligation" and request["terms"] == before


def test_scope_assessments_need_all_known_ids_once():
    for judgments in ([], [assessment(), assessment()], [assessment(preference_id="invented")]):
        with pytest.raises(ValueError):
            validate_assessments([RULE], judgments, FIELDS)


def test_a_judgment_of_a_rule_that_code_compares_is_dropped_and_errors_name_the_problem():
    structured = {"id": "budget", "kind": "hard", "source": "explicit", "text": "Never over $40",
                  "field": "cost_per_person_usd", "op": "<=", "value": 40}
    kept = validate_assessments([structured, RULE], [assessment(preference_id="budget"), assessment()], FIELDS)
    assert [a["preference_id"] for a in kept] == [RULE["id"]]
    with pytest.raises(ValueError, match="not assessed yet.*pool-budget"):
        validate_assessments([structured, RULE], [assessment(preference_id="budget")], FIELDS)
    with pytest.raises(ValueError, match="not a rule to assess.*invented"):
        validate_assessments([RULE], [assessment(), assessment(preference_id="invented")], FIELDS)


def test_private_rule_question_is_persisted_for_owner_instead_of_acceptance(tmp_path):
    source = source_with_rule(tmp_path)
    source.notes = lambda: []
    model = ScriptedModel([[("check_requirements", {"assessments": [assessment(applies=False, resolution="owner_input",
        owner_question="Does your pool budget include this private home game?")]})],
        [("submit_evaluation", {"verdict": "acceptable", "reasons": []})]])
    worker = CoordinationWorker(source, model, tmp_path / "private.sqlite")
    result = asyncio.run(worker.evaluate(proposal()))
    assert result["verdict"] == "owner_input_required"
    assert worker.evidence.questions()[0]["question"] == "Does your pool budget include this private home game?"


def test_inferred_rule_cannot_decide_the_verdict(tmp_path):
    rule = {**RULE, "source": "inferred", "scope": ""}
    source = source_with_rule(tmp_path, rule)
    result = CoordinationWorker(source, None)._reconcile(proposal(), {"verdict": "objection", "reasons": [
        {"category": "hard_requirement", "field": "cost_per_person_usd"}]})
    assert result["verdict"] == "acceptable" and result["reasons"] == []


def test_numeric_probing_ignores_generated_wording_across_restart(tmp_path):
    path = tmp_path / "requests.sqlite"
    request = proposal()
    ledger = RequestLedger(path)
    for index, price in enumerate((10, 20, 30)):
        candidate = {**request, "terms": {**request["terms"], "cost_per_person_usd": price, "plan": f"wording {index}"}}
        assert ledger.refusal(candidate, {"operations": ["verdict"]}) is None
        ledger.record(candidate, "released")
    request["terms"].update(cost_per_person_usd=40, plan="Another paraphrase")
    assert "differ only in cost_per_person_usd" in RequestLedger(path).refusal(request, {"operations": ["verdict"]})


def test_a_free_plan_meets_a_scoped_spending_limit_without_a_judgment():
    terms = {**proposal()["terms"], "spending_scope": "no_required_spending", "cost_per_person_usd": 0}
    assert check_preferences([RULE], terms, FIELDS)[0]["status"] == "met"
    # A rule that nothing spent cannot satisfy still needs its scope judged.
    assert check_preferences([{**RULE, "op": ">="}], terms, FIELDS)[0]["status"] == "unknown"
    paid = {**terms, "spending_scope": "spending_required", "cost_per_person_usd": None}
    assert check_preferences([RULE], paid, FIELDS)[0]["status"] == "unknown"
