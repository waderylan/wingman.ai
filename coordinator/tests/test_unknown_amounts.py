"""Unknown monetary amounts remain explicit through planning and cannot be approved."""

import asyncio
import os

import pytest

from coordinator.tests.groups import checked_draft
from coordinator.app import planner
from coordinator.app.lifecycle import Conflict
from coordinator.app.proposals import bound_errors, domains, request_errors
from coordinator.tests.groups import (all_evaluate, decide, group, joined, new_store, proposal, request, terms)
from coordinator.tests.test_planner import group as planner_group
from schemas.proposals import proposal_errors, unresolved_fields


def test_unknown_amount_is_distinct_from_an_omitted_or_invalid_term():
    fields = domains()["plan"]["proposal_fields"]
    pending = terms(cost_per_person_usd=None)
    assert proposal_errors("plan", fields, pending) == []
    assert unresolved_fields(fields, pending) == ["cost_per_person_usd"]
    assert proposal_errors("plan", fields, {k: v for k, v in pending.items() if k != "cost_per_person_usd"})
    assert proposal_errors("plan", fields, {**pending, "activity": None})
    assert proposal_errors("plan", fields, {**pending, "cost_per_person_usd": "unknown"})


def test_request_validation_supports_partial_drafts_and_explicit_unknown_money():
    domain = domains()["plan"]
    draft = {**request(), "values": {"activity": "Stats"}}
    assert request_errors(domain, draft, partial=True) == []
    assert request_errors(domain, draft)
    assert request_errors(domain, request(cost_per_person_usd=None)) == []
    assert request_errors(domain, request(cost_per_person_usd="unknown"), partial=True)
    assert not request_errors(domain, request(duration_minutes=None))


def test_unknown_choice_price_cannot_be_replaced_with_zero_or_the_budget():
    domain = domains()["plan"]
    values = {"activity": "Cafe gathering", "options": [{"value": "Cafe", "price": None}], "earliest": request()["values"]["earliest"],
              "latest": request()["values"]["latest"], "duration_minutes": 60, "budget_cap_usd": 40}
    req = {**request(), "domain": "plan", "values": values}
    pending = {"activity": "Cafe gathering", "plan": "Meet at Cafe.", "spending_scope": "spending_required", "option": "Cafe", "start": terms()["start"], "end": terms()["end"], "cost_per_person_usd": None}
    assert request_errors(domain, req) == []
    assert bound_errors(domain, req, pending) == []
    for invented in (0, 40, 35):
        assert bound_errors(domain, req, {**pending, "cost_per_person_usd": invented})
    known = {**req, "values": {**values, "options": [{"value": "Cafe", "price": 35}]}}
    assert bound_errors(domain, known, pending)


def test_planner_copies_unknown_fixed_money_instead_of_inventing_a_quote():
    req = request(cost_per_person_usd=None, options=[])
    g = planner_group(req)
    pending = {k: v for k, v in terms(cost_per_person_usd=None).items() if k != "option"}
    assert planner.output_errors(g, {"action": "propose", "terms": pending}, [], []) == []
    assert planner.output_errors(g, {"action": "propose", "terms": {**pending, "cost_per_person_usd": 0}}, [], [])
    prop = planner.output_schema(g)["properties"]["terms"]["anyOf"][0]["properties"]["cost_per_person_usd"]
    assert {"type": "null"} in prop["anyOf"]


@pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")
def test_unresolved_amount_blocks_even_acceptable_agents_and_cannot_be_approved_then_can_be_supplied():
    async def scenario():
        lifecycle, db = await new_store()
        gid, draft = await joined(lifecycle)
        await lifecycle.group_ref(gid).update({"request": request(cost_per_person_usd=None, options=[])})
        await checked_draft(lifecycle, draft, {"action": "propose", "terms": {k: v for k, v in terms(cost_per_person_usd=None).items() if k != "option"}, "note": "Amount unknown"})
        await all_evaluate(lifecycle, gid, 1)  # guard does not depend on model verdicts
        g = await group(lifecycle, gid)
        assert (g["state"], g["blocker_kind"]) == ("Blocked", "information")
        assert "Cost per person needs clarification" in g["blocker"]
        # Even a stale/corrupt workflow cache cannot make unresolved terms approvable.
        await lifecycle.group_ref(gid).update({"state": "AwaitingOwners", "unknown_fields": []})
        with pytest.raises(Conflict, match="amount is unknown"):
            await decide(lifecycle, gid, "a", 1)
        assert await lifecycle.group_ref(gid).collection("decisions").get() == []
        await lifecycle.group_ref(gid).update({"state": "Blocked"})
        [next_draft] = await lifecycle.retry(gid, "a", request(cost_per_person_usd=10))
        await checked_draft(lifecycle, next_draft, {"action": "propose", "terms": terms(cost_per_person_usd=10), "note": "Owner supplied amount"})
        await all_evaluate(lifecycle, gid, 2)
        assert (await group(lifecycle, gid))["state"] == "AwaitingOwners"
        assert (await proposal(lifecycle, gid, 1))["terms"]["cost_per_person_usd"] is None
        await decide(lifecycle, gid, "a", 2)
        assert len(await decide(lifecycle, gid, "b", 2)) == 2
    asyncio.run(scenario())
