"""Finite configured choices constrain saved strategies without inventing binding freedom.

All checks are pure and call no model or service.
"""

import json
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from coordinator.app import planner, planning
from coordinator.tests.test_planning import configured, history, strategy, target
from coordinator.tests.test_planner import SOON
from schemas import proposals, requests
from schemas.planning import conflict_value


def options(values=("in_person",)):
    current = deepcopy(configured())
    # A test-only enum/list contract exercises metadata independently of the product's optional named options.
    current["proposal_fields"] = [f for f in current["proposal_fields"] if f["name"] != "spending_scope"]
    next(f for f in current["proposal_fields"] if f["name"] == "option").update(type="enum", values=["in_person", "video_call"])
    next(f for f in current["proposal_fields"] if f["name"] == "cost_per_person_usd").pop("applicable_when", None)
    next(f for f in current["request_fields"] if f["name"] == "options").pop("prices")
    current["request"]["values"]["options"] = list(values)
    return current


def format_choices(choices):
    return [{"field": "option", "price_field": None,
             "choices": [{"value": value, "price": None} for value in choices]}]


def test_supplied_nonempty_choices_override_the_configured_enum_without_mutating_inputs():
    current = options()
    stored = deepcopy(current)
    assert requests.choice_sets(current, current["request"]) == format_choices(["in_person"])
    assert current == stored


@pytest.mark.parametrize("empty", [False, True])
def test_absent_or_empty_supplied_choices_fall_back_to_the_configured_enum(empty):
    current = options(())
    if not empty:
        current["request"]["values"].pop("options")
    expected = next(f["values"] for f in current["proposal_fields"] if f["name"] == "option")
    assert requests.choice_sets(current, current["request"]) == format_choices(expected)


@pytest.mark.parametrize("amount", [None, 0])
def test_fixed_explicit_values_keep_zero_but_allow_unknown_amounts_to_resolve(amount):
    current = options()
    current["request"]["values"]["cost_per_person_usd"] = amount
    current["request_fields"].append({"name": "optional_note", "type": "string", "sets": "note"})
    current["proposal_fields"].append({"name": "note", "type": "string"})
    fixed = requests.fixed_values(current, current["request"])
    assert fixed == {"activity": "Statistics", "option": "in_person", **({"cost_per_person_usd": amount} if amount is not None else {})}
    assert "note" not in fixed
    assert ("cost_per_person_usd" not in fixed) == (amount is None)


@pytest.mark.parametrize("amount", [None, 0])
def test_singleton_supplied_choice_fixes_its_linked_price_without_guessing(amount):
    domain = {"proposal_fields": [{"name": "place", "type": "string"},
                                   {"name": "amount", "type": "number", "unit": "usd"}],
              "request_fields": [{"name": "places", "type": "list", "choices_for": "place", "prices": "amount"}]}
    request = {"values": {"places": [{"value": "A", "price": amount}]}}
    assert requests.choice_sets(domain, request) == [{"field": "place", "price_field": "amount",
                                                     "choices": [{"value": "A", "price": amount}]}]
    assert requests.fixed_values(domain, request) == {"place": "A", **({"amount": amount} if amount is not None else {})}


def test_fixed_enum_fallback_is_recognized_without_a_supplied_list():
    current = options(())
    next(f for f in current["proposal_fields"] if f["name"] == "option")["values"] = ["in_person"]
    assert requests.fixed_values(current, current["request"])["option"] == "in_person"


def test_same_value_compares_aware_datetimes_as_instants_and_distinguishes_unknown_from_zero():
    field = {"name": "start", "type": "datetime"}
    assert proposals.same_value(field, "2030-01-07T10:00:00-08:00", "2030-01-07T18:00:00+00:00")
    assert not proposals.same_value(field, "2030-01-07T10:00:00-08:00", "2030-01-07T10:00:00+00:00")
    assert proposals.same_value({"name": "amount", "type": "number"}, 0, 0)
    assert not proposals.same_value({"name": "amount", "type": "number"}, None, 0)


@pytest.mark.parametrize("field,new_value", [("option", "video_call"), ("activity", "Linear algebra")])
def test_change_schema_and_validation_reject_only_fixed_values_already_equal_to_the_base(field, new_value):
    versions = history(field=field)
    current = options()
    value = strategy(base=1, change=[field], targets=[target(field=field)])
    assert list(Draft202012Validator(planning.strategy_schema(current, versions, [])).iter_errors(value))
    assert planning.strategy_errors(current, value, versions, [])
    if field == "option":
        current["request"]["values"]["options"] = [new_value]
    else:
        current["request"]["values"][field] = new_value
    assert list(Draft202012Validator(planning.strategy_schema(current, versions, [])).iter_errors(value)) == []
    assert planning.strategy_errors(current, value, versions, []) == []


@pytest.mark.parametrize("field,new_value", [("option", "video_call"), ("activity", "Linear algebra")])
def test_objection_to_an_old_fixed_value_does_not_stop_a_reviewed_request_with_different_terms(field, new_value):
    current, versions = options(), history(field=field)
    assert planner.deterministic_stop(current, versions) is not None
    if field == "option":
        current["request"]["values"]["options"] = [new_value]
    else:
        current["request"]["values"][field] = new_value
    assert planner.deterministic_stop(current, versions) is None


@pytest.mark.parametrize("source", ["supplied", "enum"])
def test_singleton_unpriced_choice_proves_that_changing_its_equal_base_is_impossible(source):
    current = options()
    if source == "enum":
        current["request"]["values"].pop("options")
        next(f for f in current["proposal_fields"] if f["name"] == "option")["values"] = ["in_person"]
    proofs = planning.binding_conflicts(current, strategy(base=1, change=["option"]), history())
    assert len(proofs) == 1
    assert proofs[0]["field"] == "option" and proofs[0]["price_field"] is None
    assert len(proofs[0]["rejected"]) == 1
    row = proofs[0]["rejected"][0]
    assert row["value"] == "in_person" and row["price"] is None and row["reasons"]


def test_two_unpriced_choices_have_a_survivor_for_a_required_choice_change():
    assert planning.binding_conflicts(options(("in_person", "video_call")),
                                      strategy(base=1, change=["option"]), history()) == []


def test_old_base_cannot_be_preserved_after_a_reviewed_request_selects_a_different_singleton():
    current = options(("video_call",))
    proofs = planning.binding_conflicts(current, strategy(base=1, preserve=["option"]), history())
    assert len(proofs) == 1 and proofs[0]["field"] == "option"
    assert [r["value"] for r in proofs[0]["rejected"]] == ["video_call"]
    assert all(r["reasons"] for r in proofs[0]["rejected"])
    assert planning.binding_conflicts(current, strategy(base=1, change=["option"]), history()) == []


@pytest.mark.parametrize("source", ["supplied", "enum"])
def test_redundant_current_singleton_priority_is_not_an_executable_strategy_change(source):
    current = options()
    if source == "enum":
        current["request"]["values"].pop("options")
        next(f for f in current["proposal_fields"] if f["name"] == "option")["values"] = ["in_person"]
    previous = strategy(base=1)
    revised = strategy(base=1, priority=[{"field": "option", "values": ["in_person"]}])
    stored = deepcopy((previous, revised))
    assert not planning.strategy_changed(current, previous, revised)
    assert (previous, revised) == stored


@pytest.mark.parametrize("values", [["video_call", "in_person"], ["in_person"]])
def test_real_multichoice_priority_order_and_subset_remain_executable_changes(values):
    current = options(("in_person", "video_call"))
    previous = strategy(base=1, priority=[{"field": "option", "values": ["in_person", "video_call"]}])
    revised = strategy(base=1, priority=[{"field": "option", "values": values}])
    assert planning.strategy_changed(current, previous, revised)


@pytest.mark.parametrize("restriction", ["ask", "dependency", "preserve", "change"])
def test_singleton_priority_normalization_does_not_erase_other_executable_changes(restriction):
    current, previous = options(), strategy(base=1)
    revised = strategy(base=1, priority=[{"field": "option", "values": ["in_person"]}])
    if restriction == "ask":
        revised = strategy(base=1, asks=[{"member": "alice", "item": "availability", "field": None}])
    elif restriction == "dependency":
        previous = strategy(base=1, asks=[{"member": "alice", "item": "availability", "field": None}])
        revised = deepcopy(previous)
        revised["steps"][-1]["depends_on"] = [0, 1]
    else:
        revised["steps"][0]["proposal"][restriction] = ["start"]
    assert planning.strategy_changed(current, previous, revised)


def test_unpriced_conflict_projection_omits_money_keys_and_private_extra_fields():
    proof = {"field": "option", "price_field": None, "private_note": "PRIVATE-CONFLICT",
             "rejected": [{"value": "in_person", "price": None, "reasons": ["option must change"],
                           "private_note": "PRIVATE-ROW"}]}
    stored = deepcopy(proof)
    expected = [{"field": "option", "rejected": [{"value": "in_person", "reasons": ["option must change"]}]}]
    assert conflict_value([proof]) == expected
    payload = json.loads(planning.strategy_messages(options(), history(), [], SOON,
        trigger={"type": "binding_mismatch", "id": "step", "conflicts": [proof]})[1]["content"])
    assert payload["trigger"]["conflicts"] == expected
    assert proof == stored
