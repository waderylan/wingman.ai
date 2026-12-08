"""Lifecycle transactions against the Firestore emulator (skipped when FIRESTORE_EMULATOR_HOST is unset):
create, auto-join, planner drafts and asks, decisions, Blocked with edit-and-retry, and the join deadline."""

import asyncio
import os

import pytest
from google.cloud.firestore_v1 import FieldFilter

from coordinator.tests.groups import checked_draft
from coordinator.app.lifecycle_rules import Conflict
from coordinator.app.proposals import domains
from coordinator.tests.groups import (SHARES, all_evaluate, created, decide, evaluation, evaluating, group, joined,
                                      new_store, proposal, request, spending_assessment, terms)

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


async def invite_and_join():
    lifecycle, db = await new_store()
    group_id, ops = await created(lifecycle)
    g = await group(lifecycle, group_id)
    assert g["state"] == "Gathering" and [m["joined"] for m in g["members"]] == [False, False]
    assert ops == [f"{group_id}.r1.join.deadline"]
    with pytest.raises(Conflict):
        await lifecycle.join(group_id, "stranger", SHARES)
    with pytest.raises(Conflict):
        await lifecycle.join(group_id, "a", ["everything"])
    with pytest.raises(Conflict):  # limits only on this group's proposal fields
        await lifecycle.join(group_id, "a", ["limit:undeclared_amount"])
    assert await lifecycle.join(group_id, "a", SHARES) == []
    assert await lifecycle.join(group_id, "a", SHARES + ["limit:cost_per_person_usd"]) == []  # sharing changed
    [draft] = await lifecycle.join(group_id, "b", SHARES)
    g = await group(lifecycle, group_id)
    assert g["state"] == "Revising" and draft == f"{group_id}.r1.d1.draft"
    assert g["members"][0]["shares"] == sorted(SHARES + ["limit:cost_per_person_usd"])
    await lifecycle.record_deadline(f"{group_id}.r1.join.deadline")  # everyone joined in time: no effect
    assert (await group(lifecycle, group_id))["state"] == "Revising"


def test_invited_agents_join_and_the_planner_starts():
    asyncio.run(invite_and_join())


def test_stopping_search_preserves_exact_plan_spending_proof_and_final_checks():
    async def scenario():
        lifecycle, db = await new_store()
        group_id, draft = await joined(lifecycle)
        current = await group(lifecycle, group_id)
        current["request"].update(web_search=True, research={"sources": []})
        await lifecycle.group_ref(group_id).update({"request": current["request"]})
        await checked_draft(lifecycle, draft, {"action": "propose", "terms": terms(), "note": "first"})
        await all_evaluate(lifecycle, group_id, 1)
        await decide(lifecycle, group_id, "a", 1)
        before = await proposal(lifecycle, group_id, 1)
        ops, revision = await lifecycle.set_web_search(group_id, "a", False)
        assert ops == [] and revision == 1
        checks = await decide(lifecycle, group_id, "b", 1)
        assert len(checks) == 2
        for op_id in checks:
            await lifecycle.record_evaluation(op_id, evaluation(op_id, "acceptable"), "task", "ctx")
        assert (await group(lifecycle, group_id))["state"] == "Agreed"
        assert (await proposal(lifecycle, group_id, 1))["terms"] == before["terms"]
        from coordinator.app.consistency import check_key
        after = await group(lifecycle, group_id)
        original_key = check_key(domains()["plan"], after["request"], before["terms"], members=after["members"])
        changed = {**after["request"], "details": "Changed mandatory arrangements"}
        assert check_key(domains()["plan"], changed, before["terms"], members=after["members"]) != original_key
    asyncio.run(scenario())


def test_create_operation_is_atomic_and_bound_to_its_original_request_after_revision():
    async def scenario():
        lifecycle, db = await new_store()
        organizer = {"id": "a", "name": "A", "agent_id": "rep-a"}
        invitees = [{"id": "b", "name": "B", "agent_id": "rep-b"}]
        original = request()
        async def create(body=original):
            return await lifecycle.create(organizer, body, domains()["plan"], invitees, operation_id="setup-operation-01")
        first, second = await asyncio.gather(create(), create())
        assert first == second
        group_id, ops = first
        assert len(await db.collection("groups").get()) == 1
        assert len(await lifecycle.group_ref(group_id).collection("events").get()) == 1
        assert ops == [f"{group_id}.r1.join.deadline"]
        revised = {**original, "title": "Revised title"}
        await lifecycle.retry(group_id, "a", revised, 1, 0)
        before = await group(lifecycle, group_id)
        replay_id, pending = await create()
        assert replay_id == group_id and await group(lifecycle, group_id) == before
        assert before["request"]["title"] == "Revised title" and before["request_revision"] == 2
        outbox = await db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get()
        assert set(pending) == {snap.id for snap in outbox if snap.to_dict()["status"] == "pending"}
        with pytest.raises(Conflict, match="different request"):
            await create(revised)
        assert len(await db.collection("groups").get()) == 1
        assert await group(lifecycle, group_id) == before
    asyncio.run(scenario())


def test_create_without_operation_identifier_keeps_independent_groups():
    async def scenario():
        lifecycle, db = await new_store()
        first, _ = await created(lifecycle)
        second, _ = await created(lifecycle)
        assert first != second and len(await db.collection("groups").get()) == 2
    asyncio.run(scenario())


async def draft_to_agreement():
    lifecycle, _ = await new_store()
    group_id, draft = await joined(lifecycle)
    ops = await checked_draft(lifecycle, draft, {"action": "propose", "terms": terms(), "note": "first"})
    assert sorted(ops) == [f"{group_id}-v1.evaluate.rep-a", f"{group_id}-v1.evaluate.rep-b"]
    assert await checked_draft(lifecycle, draft, {"action": "propose", "terms": terms(5), "note": ""}) == []  # duplicate
    assert (await proposal(lifecycle, group_id, 1))["note"] == "first"
    await all_evaluate(lifecycle, group_id, 1)
    assert (await group(lifecycle, group_id))["state"] == "AwaitingOwners"
    p = await proposal(lifecycle, group_id, 1)
    body = {"proposal_id": p["id"], "proposal_version": 1, "terms_digest": p["terms_digest"],
            "evaluation_id": f"msg-{p['id']}.evaluate.rep-a", "decision": "approve", "operation_id": "op-a"}
    with pytest.raises(Conflict):
        await lifecycle.record_decision(group_id, "a", {**body, "terms_digest": "0" * 64})
    with pytest.raises(Conflict):
        await lifecycle.record_decision(group_id, "a", {**body, "evaluation_id": f"msg-{p['id']}.evaluate.rep-b"})
    assert await lifecycle.record_decision(group_id, "a", body) == []
    assert await lifecycle.record_decision(group_id, "a", body) == []
    rechecks = await decide(lifecycle, group_id, "b", 1)
    assert sorted(rechecks) == [f"{group_id}-v1.recheck.rep-a", f"{group_id}-v1.recheck.rep-b"]
    for op in rechecks:
        await lifecycle.record_evaluation(op, evaluation(op), "task", "ctx")
    assert (await group(lifecycle, group_id))["state"] == "Agreed"


def test_a_drafted_plan_reaches_agreement():
    asyncio.run(draft_to_agreement())


def test_checks_answered_together_are_all_recorded():
    async def scenario():
        lifecycle, _ = await new_store()
        group_id, ops = await evaluating(lifecycle)
        await asyncio.gather(*(lifecycle.record_evaluation(op, evaluation(op), "task", "ctx") for op in ops))
        assert (await group(lifecycle, group_id))["state"] == "AwaitingOwners"
    asyncio.run(scenario())


def test_proposal_install_requires_a_current_check_of_the_exact_request_and_terms():
    async def scenario():
        lifecycle, _ = await new_store()
        group_id, draft = await joined(lifecycle)
        candidate = {"action": "propose", "terms": terms(), "note": ""}
        with pytest.raises(Conflict, match="public requirement check"):
            await lifecycle.record_draft(draft, candidate)
        await lifecycle.record_public_check(draft, None, candidate["terms"], {
            "status": "consistent", "field": None, "requirements": [], "terms": {}, "reason": "", "question": "",
            "spending_assessment": spending_assessment(candidate["terms"])})
        with pytest.raises(Conflict, match="public requirement check"):
            await lifecycle.record_draft(draft, {**candidate, "terms": terms(plan="A changed arrangement.")})
        await lifecycle.group_ref(group_id).update({"request.details": "Use existing supplies only"})
        with pytest.raises(Conflict, match="public requirement check"):
            await lifecycle.record_draft(draft, candidate)
        assert not await lifecycle.group_ref(group_id).collection("proposals").get()
        assert (await group(lifecycle, group_id))["current_version"] == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["approve", "recheck"])
def test_legacy_public_check_without_spending_assessment_cannot_approve_or_agree(phase):
    async def scenario():
        lifecycle, _ = await new_store()
        group_id, _ = await evaluating(lifecycle)
        await all_evaluate(lifecycle, group_id, 1)
        rechecks = []
        if phase == "recheck":
            await decide(lifecycle, group_id, "a", 1)
            rechecks = await decide(lifecycle, group_id, "b", 1)
        checks = await lifecycle.group_ref(group_id).collection("public_checks").get()
        assert len(checks) == 1
        await checks[0].reference.update({"spending_assessment": None})
        before = await group(lifecycle, group_id)
        with pytest.raises(Conflict, match="fix it with Edit request"):
            if phase == "approve":
                await decide(lifecycle, group_id, "a", 1)
            else:
                await lifecycle.record_evaluation(rechecks[0], evaluation(rechecks[0]), "task", "ctx")
        assert await group(lifecycle, group_id) == before
        assert before["state"] == "AwaitingOwners"
        ops = await lifecycle.retry(group_id, "a", request(), 1, 0)
        refreshed = await group(lifecycle, group_id)
        assert refreshed["request_revision"] == 2 and refreshed["state"] == "Revising" and ops
        assert (await proposal(lifecycle, group_id, 1))["status"] == "superseded"
    asyncio.run(scenario())


def test_the_organizer_leaving_stops_planning_and_cancels_unfinished_work():
    async def scenario():
        lifecycle, db = await new_store()
        group_id, _ = await evaluating(lifecycle)
        assert await lifecycle.withdraw(group_id, "a") == []
        saved = await group(lifecycle, group_id)
        assert saved["state"] == "Blocked" and saved["blocker_kind"] == "withdrawal"
        assert next(m for m in saved["members"] if m["owner_id"] == "a")["withdrawn"]
        pending = await db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get()
        assert all(s.to_dict()["status"] in ("done", "failed", "superseded") for s in pending)
        with pytest.raises(Conflict):
            await lifecycle.resume(group_id, "b")
        await lifecycle.withdraw(group_id, "a")
        assert (await group(lifecycle, group_id))["state"] == "Blocked"
    asyncio.run(scenario())


def test_withdrawal_preserves_an_agreed_proposal_and_decisions():
    async def scenario():
        lifecycle, _ = await new_store()
        group_id, _ = await evaluating(lifecycle)
        await all_evaluate(lifecycle, group_id, 1)
        await decide(lifecycle, group_id, "a", 1)
        rechecks = await decide(lifecycle, group_id, "b", 1)
        for op in rechecks:
            await lifecycle.record_evaluation(op, evaluation(op), "task", "ctx")
        before = await proposal(lifecycle, group_id, 1)
        await lifecycle.withdraw(group_id, "b")
        assert (await group(lifecycle, group_id))["state"] == "Agreed"
        assert await proposal(lifecycle, group_id, 1) == before
    asyncio.run(scenario())


@pytest.mark.parametrize("leaving", ["a", "b"])
def test_inflight_context_answer_is_withheld_after_either_party_leaves(leaving):
    async def scenario():
        lifecycle, db = await new_store()
        group_id, _ = await evaluating(lifecycle)
        record = await lifecycle.admit_context_request(group_id, "a", {"member": "b", "item": "availability"})
        await lifecycle.withdraw(group_id, leaving)
        released = await lifecycle.record_context_outcome(group_id, record, "answered", {"busy": []}, None)
        assert released["status"] == "refused" and released["answer"] is None
        saved = (await lifecycle.group_ref(group_id).collection("context_requests").document(record["id"]).get()).to_dict()
        assert saved["answer"] is None and saved["status"] == "refused"
    asyncio.run(scenario())


async def revise_with_asks_then_stop():
    lifecycle, db = await new_store()
    group_id, _ = await evaluating(lifecycle)
    await all_evaluate(lifecycle, group_id, 1, ("acceptable", "objection"))
    g = await group(lifecycle, group_id)
    assert (g["state"], g["round"], g["draft_key"]) == ("Revising", 1, "r1.d2")
    draft = f"{group_id}.r1.d2.draft"
    asks = await checked_draft(lifecycle, draft, {"action": "ask", "asks": [
        {"member": "b", "item": "availability"}, {"member": "a", "item": "availability"}]})
    assert asks == [f"{draft}.ask0", f"{draft}.ask1"]
    assert await lifecycle.record_ask(asks[0], {"status": "answered", "busy": []}) == []
    [next_draft] = await lifecycle.record_ask(asks[1], {"status": "refused"})
    assert next_draft == f"{group_id}.r1.d3.draft"
    stored = (await lifecycle.group_ref(group_id).collection("planner_context").document(asks[0]).get()).to_dict()
    assert (stored["member"], stored["status"], stored["busy"]) == ("b", "answered", [])
    await checked_draft(lifecycle, next_draft, {"action": "stop", "reason": "B · Busy"})
    g = await group(lifecycle, group_id)
    assert (g["state"], g["blocker_kind"], g["blocker"]) == ("Blocked", "no_plan", "B · Busy")

    with pytest.raises(Conflict):  # nothing to try again without a new request
        await lifecycle.resume(group_id, "b")
    with pytest.raises(Conflict):
        await lifecycle.retry(group_id, "b", request())
    [draft] = await lifecycle.retry(group_id, "a", request(duration_minutes=30))
    g = await group(lifecycle, group_id)
    assert (g["state"], g["round"], g["request_revision"], g["retries"]) == ("Revising", 0, 2, 1)
    assert draft == f"{group_id}.r2.d4.draft" and g["request"]["values"]["duration_minutes"] == 30
    await lifecycle.close(group_id, "a")
    assert (await group(lifecycle, group_id))["state"] == "Closed"


def test_objections_go_back_to_the_planner_and_no_plan_can_be_retried():
    asyncio.run(revise_with_asks_then_stop())


async def join_deadline():
    lifecycle, _ = await new_store()
    group_id, [deadline] = await created(lifecycle)
    await lifecycle.join(group_id, "a", SHARES)
    await lifecycle.record_deadline(deadline)
    g = await group(lifecycle, group_id)
    assert (g["state"], g["blocker_kind"], g["blocker"]) == ("Blocked", "join", "B hasn't joined yet")
    ops = await lifecycle.resume(group_id, "a")
    [retried] = ops
    assert retried != deadline and (await group(lifecycle, group_id))["state"] == "Gathering"
    assert (await lifecycle.db.collection("outbox").document(retried).get()).get("join_deadline_seq") == 2
    [draft] = await lifecycle.join(group_id, "b", SHARES)
    assert (await group(lifecycle, group_id))["state"] == "Revising" and draft.endswith(".draft")


async def skip_a_members_answer():
    lifecycle, _ = await new_store()
    group_id, _ = await evaluating(lifecycle)
    await all_evaluate(lifecycle, group_id, 1, ("acceptable", "owner_input_required"))
    assert (await group(lifecycle, group_id))["state"] == "AwaitingOwners"
    with pytest.raises(Conflict, match="Only the organizer"):
        await lifecycle.skip_answer(group_id, "b", "b")
    with pytest.raises(Conflict, match="isn't being asked"):
        await lifecycle.skip_answer(group_id, "a", "a")
    ops = await lifecycle.skip_answer(group_id, "a", "b")
    assert (await group(lifecycle, group_id))["state"] == "Revising" and ops
    saved = (await lifecycle.group_ref(group_id).collection("evaluations").document(
        f"{group_id}-v1.evaluate.rep-b").get()).to_dict()
    assert (saved["verdict"], saved["reasons"], saved["skipped_by"]) == ("objection", [{"category": "hard_requirement"}], "a")
    with pytest.raises(Conflict, match="isn't being asked"):
        await lifecycle.skip_answer(group_id, "a", "b")
    # The skip holds for the next plan: B's new question is not waited on, and nobody skips twice.
    g = await group(lifecycle, group_id)
    await checked_draft(lifecycle, f"{group_id}.{g['draft_key']}.draft",
                        {"action": "propose", "terms": terms(3), "note": "second"})
    await all_evaluate(lifecycle, group_id, 2, ("acceptable", "owner_input_required"))
    second = (await lifecycle.group_ref(group_id).collection("evaluations").document(
        f"{group_id}-v2.evaluate.rep-b").get()).to_dict()
    assert (second["verdict"], second["skipped_by"]) == ("objection", "a")
    assert (await group(lifecycle, group_id))["state"] == "Revising"


def test_the_organizer_can_stop_waiting_for_a_members_answer():
    asyncio.run(skip_a_members_answer())


def test_an_agent_that_never_joins_blocks_the_group():
    asyncio.run(join_deadline())


def test_concurrent_reviewed_edits_allow_one_and_late_checks_do_not_restore_old_approvals():
    async def run():
        lifecycle, _ = await new_store()
        group_id, ops = await evaluating(lifecycle)
        results = await asyncio.gather(
            lifecycle.retry(group_id, "a", request(duration_minutes=30), 1, 0),
            lifecycle.retry(group_id, "a", request(duration_minutes=90), 1, 0), return_exceptions=True)
        assert sum(isinstance(r, Conflict) for r in results) == 1
        edited = await group(lifecycle, group_id)
        assert edited["request_revision"] == 2 and edited["state"] == "Revising"
        assert (await proposal(lifecycle, group_id, 1))["status"] == "superseded"
        for op in ops:
            assert await lifecycle.record_evaluation(op, evaluation(op), "task", "context") == []
        assert (await group(lifecycle, group_id))["state"] == "Revising"
        with pytest.raises(Conflict):
            await decide(lifecycle, group_id, "a", 1)
        with pytest.raises(Conflict):
            await lifecycle.retry(group_id, "b", request(), 2, 0)
    asyncio.run(run())
