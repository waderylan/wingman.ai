"""Membership permissions, exact approvals and stale work against the isolated emulator."""

import asyncio
import os

import pytest
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.friends import friendship, friendship_id
from coordinator.app.lifecycle_rules import Conflict
from coordinator.tests.groups import (SHARES, all_evaluate, decide, evaluation, evaluating, group,
                                      new_store, proposal, spending_assessment, checked_draft, request, terms)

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


def test_a_participant_leaving_cancels_their_work_and_planning_continues_without_them():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            [check] = await lifecycle.withdraw(g, "b")
            saved = await group(lifecycle, g)
            left = next(m for m in saved["members"] if m["owner_id"] == "b")
            assert saved["state"] == "Revising" and saved["blocker"] is None and saved["membership_check_pending"]
            assert left["withdrawn"] and not left["required"] and not left.get("removed")
            events = [e.to_dict()["text"] for e in await lifecycle.group_ref(g).collection("events").get()]
            assert "B left the group. Everyone else's approvals still stand." in events
            assert (await lifecycle.group_ref(g).collection("departures").document("b").get()).exists
            pending = await db.collection("outbox").where(filter=FieldFilter("group_id", "==", g)).get()
            assert {s.id for s in pending if s.to_dict()["status"] == "pending" and s.to_dict()["purpose"] != "deadline"} == {check}
            with pytest.raises(Conflict):
                await lifecycle.join(g, "b", SHARES)
            assert await lifecycle.withdraw(g, "b") == []
            [evaluate] = await checked_membership(lifecycle, check)
            assert evaluate == f"{g}-v1.evaluate.rep-a"
            op = evaluate
            await lifecycle.record_evaluation(op, evaluation(op), "task", "context")
            state = await group(lifecycle, g)
            assert (state["state"], state["current_version"]) == ("AwaitingOwners", 1)
            assert await decide(lifecycle, g, "a", 1) == [f"{g}-v1.recheck.rep-a"]
        finally:
            db.close()
    asyncio.run(scenario())


def test_a_participant_leaving_after_the_others_approved_keeps_their_approvals():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            await all_evaluate(lifecycle, g, 1)
            await decide(lifecycle, g, "a", 1)
            [check] = await lifecycle.withdraw(g, "b")
            [recheck] = await checked_membership(lifecycle, check)
            assert recheck == f"{g}-v1.recheck.rep-a"
            await lifecycle.record_evaluation(recheck, evaluation(recheck), "fresh", "fresh")
            assert (await group(lifecycle, g))["state"] == "Agreed"
        finally:
            db.close()
    asyncio.run(scenario())


def test_the_organizer_leaving_stops_planning():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            assert await lifecycle.withdraw(g, "a") == []
            state = await group(lifecycle, g)
            assert state["state"] == "Blocked" and state["blocker_kind"] == "withdrawal"
        finally:
            db.close()
    asyncio.run(scenario())


def test_an_owner_can_approve_a_plan_their_own_check_could_not_confirm():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            await all_evaluate(lifecycle, g, 1, ("acceptable", "unknown"))
            assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
            await decide(lifecycle, g, "a", 1)
            rechecks = await decide(lifecycle, g, "b", 1)
            for op in rechecks:
                await lifecycle.record_evaluation(op, evaluation(op, "unknown" if op.endswith("rep-b") else "acceptable"),
                                                  "fresh", "fresh")
            assert (await group(lifecycle, g))["state"] == "Agreed"
        finally:
            db.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("departure", ["withdraw", "remove"])
def test_departure_freezes_complete_group_and_home_across_mutable_history_changes(departure):
    from coordinator.app.views import group_view, member_view, owner_home
    from coordinator.tests.groups import iso

    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            ref = lifecycle.group_ref(g)
            await ref.update({"reopen_requests": {"b": f"{g}-v1"}})
            at = lifecycle._now()
            await ref.collection("planner_context").document("shared-times").set({
                "id": "shared-times", "member": "a", "agent_id": "rep-a", "request_revision": 1, "at": at,
                "status": "answered", "item": "availability", "window_start": iso(0), "window_end": iso(48),
                "busy": [{"start": iso(3), "end": iso(4)}]})
            await ref.collection("context_requests").document("owner-ask").set({
                "id": "owner-ask", "agent_id": "rep-a", "asker_id": "b", "at": at,
                "status": "pending", "item": "availability"})
            await ref.collection("strategies").document("frozen-strategy").set({
                "id": "frozen-strategy", "steps": [{"action": "propose", "proposal": {"base_version": 1,
                    "preserve": ["start", "end"], "change": ["plan"]}}]})
            await ref.collection("planning_steps").document("frozen-step").set({
                "id": "frozen-step", "strategy_id": "frozen-strategy", "action": "propose",
                "status": "pending", "created_at": at})
            await ref.collection("events").document("history-event").set({
                "seq": 999, "at": at, "kind": "planning", "outcome": "generated", "strategy_id": "frozen-strategy"})
            if departure == "withdraw":
                await lifecycle.withdraw(g, "b")
            else:
                await lifecycle.change_member(g, "a", "remove", "b", "remove-b")
            frozen = await member_view(db, g, "b")
            assert frozen["departure_records"]
            before_group = await group_view(db, g, {"id": "b"}, frozen, inspect=False)
            before_home = await owner_home(db, {"id": "b"})
            assert before_home["reopen"] == []
            await add_friend(lifecycle, actor="a")
            await lifecycle.change_member(g, "a", "add", "c", "post-departure-invite")
            await lifecycle.close(g, "a")
            for snap in await ref.collection("evaluations").get():
                await snap.reference.update({"late": True})
            for snap in await ref.collection("decisions").get():
                await snap.reference.update({"decision": "reject", "reason": "other"})
            await ref.collection("planner_context").document("shared-times").update({"busy": [], "stale": True})
            await ref.collection("context_requests").document("owner-ask").update({
                "status": "answered", "answered_at": lifecycle._now(), "answer": {"busy": []}})
            await ref.collection("planning_steps").document("frozen-step").update({
                "status": "done", "proposal_id": "a-plan-after-departure"})
            await ref.collection("strategies").document("frozen-strategy").update({"steps": []})
            assert await member_view(db, g, "b") == frozen
            after_group = await group_view(db, g, {"id": "b"}, frozen, inspect=False)
            after_home = await owner_home(db, {"id": "b"})
            assert after_group == before_group
            assert after_home == before_home
            assert {m["owner_id"] for m in after_group["group"]["members"]} == {"a", "b"}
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
                  "reason": "", "question": "", "preference_only": False, "spending_assessment": {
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
    from schemas.validation import validation_errors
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


def test_membership_after_reviewed_request_edit_requires_new_proposal_and_every_approval():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g, _ = await evaluating(lifecycle)
            await all_evaluate(lifecycle, g, 1)
            await decide(lifecycle, g, "a", 1)
            edited = request()
            edited["details"] = "The participants will use the supplied handout."
            [stale_draft] = await lifecycle.retry(g, "a", edited)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            [fresh_draft] = await lifecycle.join(g, "c", SHARES)
            assert (await db.collection("outbox").document(fresh_draft).get()).get("stage") == "synthesis"
            assert (await proposal(lifecycle, g, 1))["status"] == "superseded"
            assert await checked_draft(lifecycle, stale_draft, {"action": "propose", "terms": terms()}) == []
            ops = await checked_draft(lifecycle, fresh_draft, {"action": "propose", "terms": terms(), "note": "simulated"})
            for op in ops:
                await lifecycle.record_evaluation(op, evaluation(op), "task", "context")
            assert (await proposal(lifecycle, g, 2))["request_revision"] == 2
            await decide(lifecycle, g, "b", 2)
            assert await decide(lifecycle, g, "c", 2) == []
            assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
            rechecks = await decide(lifecycle, g, "a", 2)
            for op in rechecks:
                await lifecycle.record_evaluation(op, evaluation(op), "task", "context")
            assert (await group(lifecycle, g))["state"] == "Agreed"
            assert len(rechecks) == 3
        finally:
            db.close()
    asyncio.run(scenario())


def test_request_edit_fences_an_inflight_membership_check():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            [stale] = await lifecycle.join(g, "c", SHARES)
            op = (await db.collection("outbox").document(stale).get()).to_dict()
            edited = request()
            edited.update(invitees=["b", "c"], details="The participants will use the supplied handout.")
            await lifecycle.retry(g, "a", edited)
            assert await lifecycle.record_membership_check(stale, op["claim_generation"], {"status": "consistent"}) == []
            assert (await proposal(lifecycle, g, 1))["status"] == "superseded"
            assert (await group(lifecycle, g))["state"] == "Revising"
        finally:
            db.close()
    asyncio.run(scenario())


def test_closed_group_rejects_late_join_and_keeps_withdrawal_terminal():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            [deadline], _ = await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            await lifecycle.close(g, "a")
            before = await group(lifecycle, g)
            with pytest.raises(Conflict, match="closed"):
                await lifecycle.join(g, "c", SHARES)
            assert await group(lifecycle, g) == before
            await lifecycle.record_deadline(deadline)
            await lifecycle.withdraw(g, "c")
            saved = await group(lifecycle, g)
            assert saved["state"] == "Closed"
            assert next(m for m in saved["members"] if m["owner_id"] == "c")["withdrawn"]
            assert not next(m for m in saved["members"] if m["owner_id"] == "c")["joined"]
        finally:
            db.close()
    asyncio.run(scenario())


def test_retry_join_deadlines_survive_restart_and_old_generations_cannot_block():
    from coordinator.app.lifecycle import Lifecycle
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            [first], _ = await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            await lifecycle.record_deadline(first)
            assert (await group(lifecycle, g))["state"] == "Blocked"
            lifecycle = Lifecycle(db)
            [retry] = await lifecycle.resume(g, "a")
            assert retry != first
            await lifecycle.record_deadline(retry)
            assert (await group(lifecycle, g))["state"] == "Blocked"
            [old] = await lifecycle.resume(g, "a")
            await add_friend(lifecycle, target="d")
            [current], _ = await lifecycle.change_member(g, "b", "add", "d", "invite-d")
            await lifecycle.record_deadline(old)
            assert (await group(lifecycle, g))["state"] == "Gathering"
            await lifecycle.record_deadline(current)
            assert (await group(lifecycle, g))["state"] == "Blocked"
        finally:
            db.close()
    asyncio.run(scenario())


def test_legacy_pending_membership_work_remains_recoverable():
    from google.cloud.firestore import DELETE_FIELD
    from coordinator.app.lifecycle import Lifecycle
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            [deadline], _ = await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            await db.collection("outbox").document(deadline).update({"join_deadline_seq": DELETE_FIELD})
            await lifecycle.group_ref(g).update({"join_deadline_seq": DELETE_FIELD})
            lifecycle = Lifecycle(db)
            await lifecycle.record_deadline(deadline)
            assert (await group(lifecycle, g))["state"] == "Blocked"
            [retry] = await lifecycle.resume(g, "a")
            await db.collection("outbox").document(retry).update({"membership_revision": DELETE_FIELD,
                                                                 "join_deadline_seq": DELETE_FIELD})
            await lifecycle.group_ref(g).update({"join_deadline_seq": DELETE_FIELD})
            await Lifecycle(db).record_deadline(retry)
            assert (await group(lifecycle, g))["state"] == "Blocked"
            [check] = await lifecycle.join(g, "c", SHARES)
            await db.collection("outbox").document(check).update({"membership_revision": DELETE_FIELD})
            [op] = await checked_membership(lifecycle, check)
            await db.collection("outbox").document(op).update({"membership_revision": DELETE_FIELD})
            await Lifecycle(db).record_evaluation(op, evaluation(op), "task", "context")
            assert (await group(lifecycle, g))["state"] == "AwaitingOwners"
        finally:
            db.close()
    asyncio.run(scenario())


def test_legacy_membership_deadline_cannot_end_a_new_wait_early():
    from google.cloud.firestore import DELETE_FIELD
    from coordinator.app.lifecycle import Lifecycle
    async def scenario():
        lifecycle, db = await new_store()
        try:
            g = await agreed(lifecycle)
            await add_friend(lifecycle)
            await lifecycle.change_member(g, "b", "add", "c", "invite-c")
            await add_friend(lifecycle, target="d")
            [old], _ = await lifecycle.change_member(g, "b", "add", "d", "invite-d")
            await db.collection("outbox").document(old).update({"join_deadline_seq": DELETE_FIELD})
            await lifecycle.group_ref(g).update({"join_deadline_seq": DELETE_FIELD})
            lifecycle = Lifecycle(db)
            [current] = await lifecycle.join(g, "c", SHARES)
            assert (await db.collection("outbox").document(current).get()).get("join_deadline_seq") == 1
            await lifecycle.record_deadline(old)
            assert (await group(lifecycle, g))["state"] == "Gathering"
            await lifecycle.record_deadline(current)
            assert (await group(lifecycle, g))["state"] == "Blocked"
        finally:
            db.close()
    asyncio.run(scenario())


def test_departed_declines_evaluations_and_context_leave_active_planning_history():
    from coordinator.app import planner
    from coordinator.app.outbox import Dispatcher
    async def scenario():
        lifecycle, db = await new_store()
        try:
            from coordinator.app.proposals import domains
            proposed = terms()
            g, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"},
                request(earliest=proposed["start"], latest=proposed["end"]), domains()["plan"],
                [{"id": "b", "name": "B", "agent_id": "rep-b"}])
            await lifecycle.join(g, "a", SHARES)
            [draft] = await lifecycle.join(g, "b", SHARES)
            await checked_draft(lifecycle, draft, {"action": "propose", "terms": proposed, "note": "simulated"})
            await all_evaluate(lifecycle, g, 1)
            saved = await proposal(lifecycle, g, 1)
            await lifecycle.record_decision(g, "b", {
                "proposal_id": saved["id"], "proposal_version": 1, "terms_digest": saved["terms_digest"],
                "evaluation_id": f"msg-{g}-v1.evaluate.rep-b", "decision": "reject", "reason": "time",
                "operation_id": "decline-b"})
            await lifecycle.group_ref(g).collection("planner_context").document("b-busy").set({
                "member": "b", "request_revision": 1, "at": saved["created_at"], "status": "refused",
                "item": "availability"})
            [check], _ = await lifecycle.change_member(g, "a", "remove", "b", "remove-b")
            await checked_membership(lifecycle, check, status="conflict")
            state = await group(lifecycle, g)
            versions, context = await Dispatcher(db, lifecycle, None, None)._history(state)
            assert versions[-1]["declines"] == versions[-1]["declined_by"] == []
            assert {e["member"] for e in versions[-1]["evaluations"]} == {"a"}
            assert context == []
            assert planner.declined_times(state, versions) == []
            assert planner.deterministic_stop(state, versions, context) is None
            assert planner.unasked_busy(state, versions, context) == []
            assert len(await lifecycle.group_ref(g).collection("decisions").get()) == 1
            assert len(await lifecycle.group_ref(g).collection("evaluations").get()) == 2
        finally:
            db.close()
    asyncio.run(scenario())
