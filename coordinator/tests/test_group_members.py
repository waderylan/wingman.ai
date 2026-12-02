"""Membership permissions, exact approvals and stale work against the isolated emulator."""

import asyncio
import os

import pytest

from coordinator.app.friends import friendship, friendship_id
from coordinator.app.lifecycle import Conflict
from coordinator.tests.groups import (SHARES, all_evaluate, decide, evaluation, evaluating, group,
                                      new_store, proposal, spending_assessment)

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


async def add_friend(lifecycle, actor="b", target="c"):
    await lifecycle.db.collection("owners").document(target).set({"name": target.upper()})
    await lifecycle.db.collection("agents").document(f"rep-{target}").set({"owner_id": target})
    await lifecycle.db.collection("friendships").document(friendship_id(actor, target)).set(
        friendship(actor, target, actor, "accepted"))


async def checked_membership(lifecycle, op_id, *, status="consistent"):
    op = (await lifecycle.db.collection("outbox").document(op_id).get()).to_dict()
    current = await proposal(lifecycle, op["group_id"], op["proposal_version"])
    check = {"status": status, "field": None, "requirements": [], "terms": {}, "reason": "", "question": "",
             "spending_assessment": spending_assessment(current["terms"])}
    await lifecycle.record_public_check(op_id, op["claim_generation"], current["terms"], check)
    return await lifecycle.record_membership_check(op_id, op["claim_generation"], check)


async def agreed(lifecycle):
    g, _ = await evaluating(lifecycle)
    await all_evaluate(lifecycle, g, 1)
    await decide(lifecycle, g, "a", 1)
    for op in await decide(lifecycle, g, "b", 1):
        await lifecycle.record_evaluation(op, evaluation(op), "task", "context")
    assert (await group(lifecycle, g))["state"] == "Agreed"
    return g


def test_member_adds_own_friend_after_agreement_and_only_new_owner_must_approve():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            before = await proposal(lifecycle, g, 1)
            await add_friend(lifecycle)
            with pytest.raises(Conflict, match="accepted friends"):
                await lifecycle.change_member(g, "a", "add", "c", "organizer-not-friend")
            ops, _ = await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            state = await group(lifecycle, g)
            assert state["state"] == "Gathering" and state["current_version"] == 1
            decisions = await lifecycle.group_ref(g).collection("decisions").get()
            assert {d.get("owner_id") for d in decisions} == {"a", "b"}
            [check] = await lifecycle.join(g, "c", SHARES)
            [evaluate] = await checked_membership(lifecycle, check)
            assert evaluate == f"{g}-v1.evaluate.rep-c"
            await lifecycle.record_evaluation(evaluate, evaluation(evaluate), "new-task", "new-context")
            assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
            rechecks = await decide(lifecycle, g, "c", 1)
            assert len(rechecks) == 3
            for index, op in enumerate(rechecks):
                await lifecycle.record_evaluation(op, evaluation(op), "fresh-task", "fresh-context")
                if index < len(rechecks) - 1:
                    assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
            assert (await group(lifecycle, g))["state"] == "Agreed"
            assert (await proposal(lifecycle, g, 1))["terms_digest"] == before["terms_digest"]
            assert len(await lifecycle.group_ref(g).collection("decisions").get()) == 3
            replay, _ = await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            assert len((await group(lifecycle, g))["members"]) == 3
            with pytest.raises(Conflict, match="different membership"):
                await lifecycle.change_member(g, "b", "add", "a", "invite-c")
        finally:
            db.close()
    asyncio.run(scenario())


def test_only_organizer_removes_and_stale_recheck_cannot_apply_after_removal():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            await all_evaluate(lifecycle, g, 1)
            await decide(lifecycle, g, "a", 1)
            old_rechecks = await decide(lifecycle, g, "b", 1)
            for op in old_rechecks:
                await db.collection("outbox").document(op).update({"claim_generation": 4})
            with pytest.raises(Conflict, match="Only the organizer"):
                await lifecycle.change_member(g, "b", "remove", "a", "non-owner-remove")
            [check], _ = await lifecycle.change_member(g, "a", "remove", "b", "remove-b")
            rechecks = await checked_membership(lifecycle, check)
            assert rechecks == [f"{g}-v1.recheck.rep-a"]
            op = rechecks[0]
            assert await lifecycle.record_evaluation(op, evaluation(op, "objection"), "late", "late", 4) == []
            assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
            await lifecycle.record_evaluation(op, evaluation(op), "fresh", "fresh")
            state = await group(lifecycle, g)
            assert state["state"] == "Agreed" and state["current_version"] == 1
            removed = next(m for m in state["members"] if m["owner_id"] == "b")
            assert removed["withdrawn"] and removed["removed"] and not removed["required"]
            assert (await lifecycle.group_ref(g).collection("departures").document("b").get()).get("current_version") == 1
            with pytest.raises(Conflict):
                await lifecycle.join(g, "b", SHARES)
            with pytest.raises(Conflict):
                await lifecycle.append_conversation(g, "b", {"id": "late-message", "text": "not allowed"})
            with pytest.raises(Conflict, match="cannot rejoin"):
                await lifecycle.change_member(g, "a", "add", "b", "readd-b")
            assert len(await lifecycle.group_ref(g).collection("decisions").get()) == 2
        finally:
            db.close()
    asyncio.run(scenario())


def test_changed_membership_public_conflict_uses_normal_revision_and_closed_groups_refuse_changes():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            [check] = await lifecycle.join(g, "c", SHARES)
            [draft] = await checked_membership(lifecycle, check, status="conflict")
            assert (await group(lifecycle, g))["state"] == "Revising"
            assert (await db.collection("outbox").document(draft).get()).get("stage") == "synthesis"
            await lifecycle.close(g, "a")
            with pytest.raises(Conflict, match="closed"):
                await lifecycle.change_member(g, "a", "remove", "c", "closed-remove")
        finally:
            db.close()
    asyncio.run(scenario())


def test_dispatcher_membership_stage_uses_real_admission_and_public_check(monkeypatch):
    import json
    import httpx
    from coordinator.app.model_client import CoordinatorModel
    from coordinator.app.outbox import Dispatcher
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    sent = []
    def respond(request):
        sent.append(json.loads(request.content))
        output = {"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [],
                  "reason": "", "question": "", "spending_assessment": {
                      "scope": "spending_required", "complete_total": True, "reason": "The simulated plan supplies its complete total."}}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
    async def scenario():
        lifecycle, db = await new_store()
        model = CoordinatorModel(["Qwen/Qwen3-235B-A22B-Instruct-2507"], db, httpx.MockTransport(respond))
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            [check] = await lifecycle.join(g, "c", SHARES)
            worker = Dispatcher(db, lifecycle, None, model)
            scheduled = []
            async def enqueue(op, delay):
                scheduled.append(op)
            worker.enqueue = enqueue
            await worker.run(check)
            saved = (await db.collection("outbox").document(check).get()).to_dict()
            assert saved["status"] == "done"
            state = await group(lifecycle, g)
            assert state["state"] == "Evaluating" and state["current_version"] == 1
            assert state["planning_budget"]["attempts"] == 1
            assert state["planning_budget"]["charged_tokens"] == 24
            assert f"{g}-v1.evaluate.rep-c" in scheduled
            assert len(await lifecycle.group_ref(g).collection("decisions").get()) == 2
            assert len(sent) == 1
        finally:
            await model.close()
            db.close()
    asyncio.run(scenario())


def test_concurrent_invitation_removal_and_invitation_replay_keep_one_membership_change_each():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle, actor="a")
            await asyncio.gather(lifecycle.change_member(g, "a", "add", "c", "invite-c"),
                                 lifecycle.change_member(g, "a", "remove", "b", "remove-b"),
                                 lifecycle.change_member(g, "a", "add", "c", "invite-c"))
            state = await group(lifecycle, g)
            assert len([m for m in state["members"] if m["owner_id"] == "c"]) == 1
            assert next(m for m in state["members"] if m["owner_id"] == "b")["removed"]
            assert state["membership_revision"] == 2
            assert len(await lifecycle.group_ref(g).collection("membership_changes").get()) == 2
        finally:
            db.close()
    asyncio.run(scenario())


def test_dispatched_checks_include_active_people_and_change_context_when_membership_changes():
    import json
    from coordinator.app.outbox import Dispatcher
    from coordinator.app.schemas import validation_errors
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            worker = Dispatcher(db, lifecycle, None, None)
            op = {"proposal_id": f"{g}-v1", "purpose": "recheck"}
            before = await worker._message(await group(lifecycle, g), op)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            added = await worker._message(await group(lifecycle, g), op)
            await lifecycle.change_member(g, "a", "remove", "b", "remove-b")
            removed = await worker._message(await group(lifecycle, g), op)
            contexts = [json.loads(message["group_purpose"]) for message in (before, added, removed)]
            assert [context["members"] for context in contexts] == [
                [{"owner_id": "a", "name": "A"}, {"owner_id": "b", "name": "B"}],
                [{"owner_id": "a", "name": "A"}, {"owner_id": "b", "name": "B"}, {"owner_id": "c", "name": "C"}],
                [{"owner_id": "a", "name": "A"}, {"owner_id": "c", "name": "C"}]]
            assert before["terms"] == added["terms"] == removed["terms"]
            assert before["proposal_id"] == added["proposal_id"] == removed["proposal_id"]
            assert len({message["group_purpose"] for message in (before, added, removed)}) == 3
            for message, context in zip((before, added, removed), contexts):
                assert set(context) == {"title", "values", "details", "members"}
                assert all(set(member) == {"owner_id", "name"} for member in context["members"])
                assert validation_errors("evaluate-proposal.schema.json", message) == []
        finally:
            db.close()
    asyncio.run(scenario())
