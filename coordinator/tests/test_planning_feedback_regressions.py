"""Regression expectations for real feedback and finite supplied-choice contradictions.

Pure checks call no model. The runtime check uses a scripted model and an isolated
Firestore emulator project; it does not represent a real owner or provider run.
"""

import asyncio
import json
import os
from copy import deepcopy

import pytest

from coordinator.app import planning
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.outbox import Dispatcher
from coordinator.app.proposals import domains
from coordinator.tests.groups import SHARES, evaluation, group, iso, new_store
from coordinator.tests.test_planning import busy, configured, evaluations, history, proposal, strategy
from coordinator.tests.test_planning_runtime import ScriptedModel
from coordinator.tests.test_planner import SOON


def bare_history():
    versions = history()
    versions[0]["evaluations"][0]["reasons"] = []
    return versions


def test_bare_objection_remains_a_mismatch_without_inventing_its_reason():
    saved = evaluations("objection", [])
    result = planning.verify_strategy(configured(), strategy(), proposal(), saved, [])
    assert result["status"] == "mismatch" and not result["ready_for_owner_review"]
    assert all(r.get("category") is None and r.get("field") is None for r in result["new_objections"])
    assert saved["rep-alice"]["reasons"] == []


def test_bare_objection_trigger_and_model_input_do_not_manufacture_a_hard_requirement():
    result = planning.verify_strategy(configured(), strategy(), proposal(), evaluations("objection", []), [])
    payload = json.loads(planning.strategy_messages(
        configured(), bare_history(), [], SOON, trigger={"type": "verification", "id": "check", **result})[1]["content"])
    assert payload["available_targets"] == []
    assert "hard_requirement" not in json.dumps(payload)
    assert all(r.get("category") is None and r.get("field") is None
               for r in payload["trigger"].get("new_objections", []))


def test_legacy_trigger_drops_unsupported_reason_without_rewriting_saved_history():
    trigger = {"type": "verification", "id": "old-check", "status": "mismatch",
               "new_objections": [{"member": "alice", "category": "hard_requirement", "field": None}]}
    stored = deepcopy(trigger)
    payload = json.loads(planning.strategy_messages(
        configured(), bare_history(), [], SOON, trigger=trigger)[1]["content"])
    assert trigger == stored
    assert payload["available_targets"] == []
    projected = payload["trigger"]
    assert (projected["id"], projected["type"], projected["status"]) == ("old-check", "verification", "mismatch")
    assert all(r.get("category") is None and r.get("field") is None
               for r in projected.get("new_objections", []))
    assert "hard_requirement" not in json.dumps(payload)


def test_trigger_retains_a_genuinely_shared_current_typed_reason():
    reason = {"member": "alice", "category": "hard_requirement", "field": "option"}
    trigger = {"type": "verification", "id": "current-check", "status": "mismatch", "new_objections": [reason]}
    stored = deepcopy(trigger)
    payload = json.loads(planning.strategy_messages(
        configured(), history(), [], SOON, trigger=trigger)[1]["content"])
    assert trigger == stored
    assert payload["trigger"]["new_objections"] == [reason]
    assert payload["available_targets"] == [{"version": 1, **reason}]


def test_initial_strategy_prompt_explicitly_has_no_base_proposal():
    payload = json.loads(planning.strategy_messages(configured(), [], [], SOON)[1]["content"])
    assert "base_proposal" in payload and payload["base_proposal"] is None


@pytest.mark.parametrize("amount", [None, 0])
def test_strategy_prompt_projects_latest_base_terms_without_changing_unknown_or_zero(amount):
    current = configured()
    versions = history()
    latest = deepcopy(versions[0])
    latest.update(version=2)
    latest["terms"].update(cost_per_person_usd=amount, private_annotation="PRIVATE-BASE-ANNOTATION")
    versions.append(latest)
    stored = deepcopy(versions)
    payload = json.loads(planning.strategy_messages(current, versions, [], SOON)[1]["content"])
    assert versions == stored
    allowed = {f["name"] for f in current["proposal_fields"]}
    assert payload["base_proposal"] == {"version": 2,
        "terms": {key: value for key, value in latest["terms"].items() if key in allowed}}
    assert "private_annotation" not in payload["base_proposal"]["terms"]
    observed = payload["base_proposal"]["terms"]["cost_per_person_usd"]
    if amount is None:
        assert observed is None
    else:
        assert observed == 0 and not isinstance(observed, bool)


def test_replacement_prompt_omits_initial_only_no_base_and_empty_change_instructions():
    initial = planning.strategy_messages(configured(), [], [], SOON)[0]["content"]
    replacement = planning.strategy_messages(configured(), history(), [], SOON,
        previous=strategy(), trigger={"type": "verification", "id": "check", "status": "mismatch"})[0]["content"]
    assert replacement != initial
    assert "no base proposal exists" not in replacement.lower()
    assert "preserve=[]" not in replacement and "change=[]" not in replacement


def ask_after_bare_objection():
    return strategy(base=1, change=["option"],
        asks=[{"member": "alice", "item": "availability", "field": None}],
        source="answered_busy", references=[{"source": "step", "id": "0"}])


def test_optional_shared_ask_uses_actual_latest_bare_objection_verdict():
    assert planning.strategy_errors(configured(), ask_after_bare_objection(), bare_history(), []) == []


def test_optional_ask_is_also_allowed_after_recorded_owner_rejection():
    versions = bare_history()
    versions[0]["evaluations"][0]["verdict"] = "acceptable"
    versions[0]["declined_by"] = ["alice"]
    value = ask_after_bare_objection()
    value["targets"] = [{"version": 1, "member": "alice", "category": "owner_rejection", "field": None}]
    assert planning.strategy_errors(configured(), value, versions, []) == []


@pytest.mark.parametrize("restriction", ["unshared", "refused", "allowance", "no_objection", "old_objection"])
def test_bare_objection_does_not_bypass_existing_ask_permissions_or_limits(restriction):
    current, versions, context = configured(), bare_history(), []
    if restriction == "unshared":
        current["members"][0]["shares"].remove("availability")
    elif restriction == "refused":
        context = [busy(status="refused", draft_round=-1)]
    elif restriction == "allowance":
        context = [busy(id="first"), busy(id="second")]
    elif restriction == "no_objection":
        versions[0]["evaluations"][0]["verdict"] = "acceptable"
    elif restriction == "old_objection":
        versions.append({**deepcopy(versions[0]), "version": 2})
        versions[-1]["evaluations"][0]["verdict"] = "acceptable"
    value = ask_after_bare_objection()
    value["steps"][1]["proposal"]["base_version"] = versions[-1]["version"]
    assert planning.strategy_errors(current, value, versions, context)


def supplied_group(rows):
    current = configured()
    current.update(proposal_fields=[{"name": "selection", "type": "string"},
                                    {"name": "amount", "type": "number", "unit": "usd", "minimum": 0}],
        request_fields=[{"name": "choices", "type": "list", "choices_for": "selection", "prices": "amount"}],
        request={"values": {"choices": rows}})
    return current


def supplied_history(selection="A", amount=18, version=1):
    return [{"version": version, "terms": {"selection": selection, "amount": amount}, "evaluations": [],
             "outcome": "superseded", "declined_by": []}]


def conflict_rows(proof, expected):
    assert len(proof) == 1
    assert set(proof[0]) == {"field", "price_field", "rejected"}
    assert (proof[0]["field"], proof[0]["price_field"]) == ("selection", "amount")
    rejected = proof[0]["rejected"]
    assert [(row["value"], row["price"]) for row in rejected] == expected
    for row in rejected:
        assert set(row) == {"value", "price", "reasons"}
        assert row["reasons"] and all(isinstance(reason, str) and reason for reason in row["reasons"])


def test_finite_choice_price_proof_covers_every_excluded_supplied_pair_and_is_pure():
    current = supplied_group([{"value": "A", "price": 18}, {"value": "B", "price": 22}])
    saved = strategy(base=1, preserve=["amount"], change=["selection"])
    versions = supplied_history()
    before = deepcopy((current, saved, versions))
    conflict_rows(planning.binding_conflicts(current, saved, versions), [("A", 18), ("B", 22)])
    assert (current, saved, versions) == before
    saved["steps"][0]["proposal"]["preserve"] = []
    assert planning.binding_conflicts(current, saved, versions) == []


def test_nonempty_priority_restricts_eligible_rows_but_empty_priority_does_not():
    current = supplied_group([{"value": "A", "price": 18}, {"value": "B", "price": 22}])
    saved = strategy(base=1, change=["selection"], priority=[{"field": "selection", "values": ["A"]}])
    conflict_rows(planning.binding_conflicts(current, saved, supplied_history()), [("A", 18)])
    saved["steps"][0]["proposal"]["choice_priority"][0]["values"] = []
    assert planning.binding_conflicts(current, saved, supplied_history()) == []


def test_pair_restrictions_use_the_cited_base_instead_of_the_latest_version():
    current = supplied_group([{"value": "A", "price": 18}, {"value": "B", "price": 22},
                              {"value": "C", "price": 18}])
    versions = supplied_history() + supplied_history("B", 22, 2)
    saved = strategy(base=1, preserve=["amount"], change=["selection"])
    assert planning.binding_conflicts(current, saved, versions) == []
    saved["steps"][0]["proposal"]["base_version"] = 2
    conflict_rows(planning.binding_conflicts(current, saved, versions), [("A", 18), ("B", 22), ("C", 18)])


def test_preserved_choice_and_changed_price_are_checked_within_the_same_supplied_row():
    current = supplied_group([{"value": "A", "price": 18}, {"value": "B", "price": 22}])
    conflict_rows(planning.binding_conflicts(current, strategy(base=1, preserve=["selection"], change=["amount"]),
                                            supplied_history()), [("A", 18), ("B", 22)])


def test_unknown_price_cannot_establish_a_false_exhaustive_conflict_proof():
    current = supplied_group([{"value": "A", "price": 18}, {"value": "B", "price": None}])
    saved = strategy(base=1, preserve=["amount"], change=["selection"])
    assert planning.binding_conflicts(current, saved, supplied_history()) == []


def test_zero_price_is_known_and_can_prove_a_supplied_pair_conflict():
    current = supplied_group([{"value": "A", "price": 0}, {"value": "B", "price": 22}])
    saved = strategy(base=1, preserve=["amount"], change=["selection"])
    conflict_rows(planning.binding_conflicts(current, saved, supplied_history(amount=0)), [("A", 0), ("B", 22)])


def test_no_finite_choice_price_relation_produces_no_conflict_proof():
    assert planning.binding_conflicts(configured(), strategy(base=1, change=["option"]), history()) == []


@pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")
def test_proven_binding_conflict_saves_unmet_expectation_and_replaces_without_calling_binding_model():
    async def run():
        _, db = await new_store()
        lifecycle = Lifecycle(db)
        request = {"domain": "plan", "title": "Simulated dinner", "timezone": "UTC", "details": "",
            "invitees": ["b"], "values": {"activity": "Dinner", "options": [{"value": "A", "price": 18}, {"value": "B", "price": 22}],
            "earliest": iso(0), "latest": iso(5), "duration_minutes": 60, "budget_cap_usd": 30}}
        gid, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, request,
            domains()["plan"], [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        await lifecycle.join(gid, "a", SHARES)
        [draft] = await lifecycle.join(gid, "b", SHARES)
        initial_terms = {"activity": "Dinner", "plan": "Eat together at A.", "spending_scope": "spending_required", "option": "A", "cost_per_person_usd": 18, "start": iso(1), "end": iso(2)}
        bound = {"action": "propose", "terms": initial_terms, "note": ""}
        model = ScriptedModel([strategy(), bound])
        worker = Dispatcher(db, lifecycle, None, model)
        queued = []

        async def enqueue(op_id, delay):
            if ".clock" not in op_id:
                queued.append(op_id)

        worker.enqueue = enqueue
        await worker.run(draft)
        await worker.run(queued.pop())
        verification = []
        for op_id in list(queued):
            is_b = op_id.endswith("rep-b")
            verification += await lifecycle.record_evaluation(op_id, evaluation(op_id,
                "objection" if is_b else "acceptable",
                reasons=[{"category": "hard_requirement", "field": "option"}] if is_b else []), "task", "context")
        queued.clear()
        await worker.run(verification[0])
        replacement = strategy(base=1, preserve=["start", "end", "cost_per_person_usd"], change=["option"],
            source="retain", targets=[{"version": 1, "member": "b", "category": "hard_requirement", "field": "option"}])
        # Unexpected binding calls consume these answers and violate the saved policy.
        invalid_binding = {**bound, "terms": {**initial_terms, "option": "B", "cost_per_person_usd": 22}}
        model.outputs += [replacement, invalid_binding, invalid_binding]
        await worker.run(queued.pop())
        [binding_id] = queued
        queued.clear()
        before = await group(lifecycle, gid)
        before_purposes = deepcopy(model.purposes)
        await worker.run(binding_id)
        assert model.purposes == before_purposes
        current = await group(lifecycle, gid)
        assert current["current_version"] == 1 and current["state"] == "Revising"
        assert current["active_strategy_id"] is None
        assert current["previous_strategy_id"] == before["active_strategy_id"]
        assert current["strategy_replacements"] == before["strategy_replacements"] + 1
        assert current["strategy_replacements"] <= current["planning_limits"]["replacements"]
        before_budget = before.get("planning_budget", {})
        current_budget = current.get("planning_budget", {})
        assert ("planning_budget" in current) == ("planning_budget" in before)
        for counter in ("attempts", "reserved_tokens", "charged_tokens"):
            assert current_budget.get(counter) == before_budget.get(counter)
        trigger = current["planning_trigger"]
        assert trigger["type"] == "binding_mismatch" and trigger["id"] == binding_id
        [proof] = trigger["conflicts"]
        assert (proof["field"], proof["price_field"]) == ("option", "cost_per_person_usd")
        assert [(r["value"], r["price"]) for r in proof["rejected"]] == [("A", 18), ("B", 22)]
        assert all(r["reasons"] and all(isinstance(reason, str) for reason in r["reasons"])
                   for r in proof["rejected"])
        saved = (await lifecycle.group_ref(gid).collection("planning_steps").document(binding_id).get()).to_dict()
        assert saved["status"] == "done" and saved["result"] == {"status": "mismatch", "conflicts": [proof]}
        assert saved["completed_at"] and saved["claim_generation"] > 0
        assert (await db.collection("outbox").document(binding_id).get()).get("status") == "superseded"
        assert len(queued) == 1
        next_op = (await db.collection("outbox").document(queued[0]).get()).to_dict()
        assert next_op["stage"] == "synthesis" and next_op["status"] == "pending"
        assert len(await lifecycle.group_ref(gid).collection("proposals").get()) == 1
    asyncio.run(run())
