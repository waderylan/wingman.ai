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


def formats(values=("in_person",)):
    current = deepcopy(configured())
    current["request"]["values"]["formats"] = list(values)
    return current


def format_choices(choices):
    return [{"field": "format", "price_field": None,
             "choices": [{"value": value, "price": None} for value in choices]}]


def test_supplied_nonempty_choices_override_the_configured_enum_without_mutating_inputs():
    current = formats()
    stored = deepcopy(current)
    assert requests.choice_sets(current, current["request"]) == format_choices(["in_person"])
    assert current == stored


@pytest.mark.parametrize("empty", [False, True])
def test_absent_or_empty_supplied_choices_fall_back_to_the_configured_enum(empty):
    current = formats(())
    if not empty:
        current["request"]["values"].pop("formats")
    expected = next(f["values"] for f in current["proposal_fields"] if f["name"] == "format")
    assert requests.choice_sets(current, current["request"]) == format_choices(expected)


@pytest.mark.parametrize("amount", [None, 0])
def test_fixed_explicit_values_keep_unknown_and_zero_but_omit_missing_optional_sets(amount):
    current = formats()
    current["request"]["values"]["fee_per_person_usd"] = amount
    current["request_fields"].append({"name": "optional_note", "type": "string", "sets": "note"})
    current["proposal_fields"].append({"name": "note", "type": "string"})
    fixed = requests.fixed_values(current, current["request"])
    assert fixed == {"topic": "Statistics", "fee_per_person_usd": amount, "format": "in_person"}
    assert "note" not in fixed
    assert (fixed["fee_per_person_usd"] is None) == (amount is None)


@pytest.mark.parametrize("amount", [None, 0])
def test_singleton_supplied_choice_fixes_its_linked_price_without_guessing(amount):
    domain = {"proposal_fields": [{"name": "place", "type": "string"},
                                   {"name": "amount", "type": "number", "unit": "usd"}],
              "request_fields": [{"name": "places", "type": "list", "choices_for": "place", "prices": "amount"}]}
    request = {"values": {"places": [{"value": "A", "price": amount}]}}
    assert requests.choice_sets(domain, request) == [{"field": "place", "price_field": "amount",
                                                     "choices": [{"value": "A", "price": amount}]}]
    assert requests.fixed_values(domain, request) == {"place": "A", "amount": amount}


def test_fixed_enum_fallback_is_recognized_without_a_supplied_list():
    current = formats(())
    next(f for f in current["proposal_fields"] if f["name"] == "format")["values"] = ["in_person"]
    assert requests.fixed_values(current, current["request"])["format"] == "in_person"


def test_same_value_compares_aware_datetimes_as_instants_and_distinguishes_unknown_from_zero():
    field = {"name": "start", "type": "datetime"}
    assert proposals.same_value(field, "2030-01-07T10:00:00-08:00", "2030-01-07T18:00:00+00:00")
    assert not proposals.same_value(field, "2030-01-07T10:00:00-08:00", "2030-01-07T10:00:00+00:00")
    assert proposals.same_value({"name": "amount", "type": "number"}, 0, 0)
    assert not proposals.same_value({"name": "amount", "type": "number"}, None, 0)


@pytest.mark.parametrize("field,new_value", [("format", "video_call"), ("topic", "Linear algebra")])
def test_change_schema_and_validation_reject_only_fixed_values_already_equal_to_the_base(field, new_value):
    versions = history(field=field)
    current = formats()
    value = strategy(base=1, change=[field], targets=[target(field=field)])
    assert list(Draft202012Validator(planning.strategy_schema(current, versions, [])).iter_errors(value))
    assert planning.strategy_errors(current, value, versions, [])
    if field == "format":
        current["request"]["values"]["formats"] = [new_value]
    else:
        current["request"]["values"][field] = new_value
    assert list(Draft202012Validator(planning.strategy_schema(current, versions, [])).iter_errors(value)) == []
    assert planning.strategy_errors(current, value, versions, []) == []


@pytest.mark.parametrize("field,new_value", [("format", "video_call"), ("topic", "Linear algebra")])
def test_objection_to_an_old_fixed_value_does_not_stop_a_reviewed_request_with_different_terms(field, new_value):
    current, versions = formats(), history(field=field)
    assert planner.deterministic_stop(current, versions) is not None
    if field == "format":
        current["request"]["values"]["formats"] = [new_value]
    else:
        current["request"]["values"][field] = new_value
    assert planner.deterministic_stop(current, versions) is None


@pytest.mark.parametrize("source", ["supplied", "enum"])
def test_singleton_unpriced_choice_proves_that_changing_its_equal_base_is_impossible(source):
    current = formats()
    if source == "enum":
        current["request"]["values"].pop("formats")
        next(f for f in current["proposal_fields"] if f["name"] == "format")["values"] = ["in_person"]
    proofs = planning.binding_conflicts(current, strategy(base=1, change=["format"]), history())
    assert len(proofs) == 1
    assert proofs[0]["field"] == "format" and proofs[0]["price_field"] is None
    assert len(proofs[0]["rejected"]) == 1
    row = proofs[0]["rejected"][0]
    assert row["value"] == "in_person" and row["price"] is None and row["reasons"]


def test_two_unpriced_choices_have_a_survivor_for_a_required_choice_change():
    assert planning.binding_conflicts(formats(("in_person", "video_call")),
                                      strategy(base=1, change=["format"]), history()) == []


def test_old_base_cannot_be_preserved_after_a_reviewed_request_selects_a_different_singleton():
    current = formats(("video_call",))
    proofs = planning.binding_conflicts(current, strategy(base=1, preserve=["format"]), history())
    assert len(proofs) == 1 and proofs[0]["field"] == "format"
    assert [r["value"] for r in proofs[0]["rejected"]] == ["video_call"]
    assert all(r["reasons"] for r in proofs[0]["rejected"])
    assert planning.binding_conflicts(current, strategy(base=1, change=["format"]), history()) == []


@pytest.mark.parametrize("source", ["supplied", "enum"])
def test_redundant_current_singleton_priority_is_not_an_executable_strategy_change(source):
    current = formats()
    if source == "enum":
        current["request"]["values"].pop("formats")
        next(f for f in current["proposal_fields"] if f["name"] == "format")["values"] = ["in_person"]
    previous = strategy(base=1)
    revised = strategy(base=1, priority=[{"field": "format", "values": ["in_person"]}])
    stored = deepcopy((previous, revised))
    assert not planning.strategy_changed(current, previous, revised)
    assert (previous, revised) == stored


@pytest.mark.parametrize("values", [["video_call", "in_person"], ["in_person"]])
def test_real_multichoice_priority_order_and_subset_remain_executable_changes(values):
    current = formats(("in_person", "video_call"))
    previous = strategy(base=1, priority=[{"field": "format", "values": ["in_person", "video_call"]}])
    revised = strategy(base=1, priority=[{"field": "format", "values": values}])
    assert planning.strategy_changed(current, previous, revised)


@pytest.mark.parametrize("restriction", ["ask", "dependency", "preserve", "change"])
def test_singleton_priority_normalization_does_not_erase_other_executable_changes(restriction):
    current, previous = formats(), strategy(base=1)
    revised = strategy(base=1, priority=[{"field": "format", "values": ["in_person"]}])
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
    proof = {"field": "format", "price_field": None, "private_note": "PRIVATE-CONFLICT",
             "rejected": [{"value": "in_person", "price": None, "reasons": ["format must change"],
                           "private_note": "PRIVATE-ROW"}]}
    stored = deepcopy(proof)
    expected = [{"field": "format", "rejected": [{"value": "in_person", "reasons": ["format must change"]}]}]
    assert conflict_value([proof]) == expected
    payload = json.loads(planning.strategy_messages(formats(), history(), [], SOON,
        trigger={"type": "binding_mismatch", "id": "step", "conflicts": [proof]})[1]["content"])
    assert payload["trigger"]["conflicts"] == expected
    assert proof == stored
