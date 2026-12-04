"""Changing requirements, stale approvals, trying a Blocked group again, context requests, planner steps run
by the dispatcher, and dispatch retries across a coordinator restart, against the Firestore emulator (skipped
without FIRESTORE_EMULATOR_HOST)."""

import asyncio
import json
import os
from datetime import timedelta

import pytest
from a2a.helpers import new_data_part, new_text_part
from a2a.types import Artifact, Message, Role, Task, TaskState, TaskStatus

from coordinator.tests.groups import checked_draft
from coordinator.app.a2a_client import AgentUnavailable
from coordinator.app.lifecycle import now
from coordinator.app.lifecycle_rules import MAX_CONTEXT_REQUESTS_PER_HOUR, Conflict, RateLimited
from coordinator.app.model_client import Answer
from coordinator.app.outbox import Dispatcher
from schemas.validation import validation_errors
from coordinator.tests.groups import (all_evaluate, created, decide, evaluation, evaluating, group, joined, new_store,
                                      proposal, terms)

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


def changed(group_id: str, proposal_id: str, context: str = "1" * 16) -> dict:
    return {"schema_version": "1", "message_id": "c1", "group_id": group_id, "type": "ContextChanged",
            "correlation_id": "c1", "proposal_id": proposal_id, "context_revision": context}


async def stale_approval_scenario():
    lifecycle, _ = await new_store()
    g, _ = await evaluating(lifecycle)
    await all_evaluate(lifecycle, g, 1)
    v1 = await proposal(lifecycle, g, 1)
    await decide(lifecycle, g, "a", 1)

    # The same inputs, or a proposal that is no longer current, change nothing.
    assert (await lifecycle.record_context_change(g, "a", changed(g, v1["id"], "0" * 16)))[0] == []
    assert (await lifecycle.record_context_change(g, "a", changed(g, f"{g}-v0")))[0] == []
    with pytest.raises(Conflict):
        await lifecycle.record_context_change(g, "stranger", changed(g, v1["id"]))

    ops, detail = await lifecycle.record_context_change(g, "a", changed(g, v1["id"]))
    assert sorted(ops) == [f"{g}-v2.evaluate.rep-a", f"{g}-v2.evaluate.rep-b"] and detail == "Checking the plan again."
    state, v2 = await group(lifecycle, g), await proposal(lifecycle, g, 2)
    assert (state["state"], state["round"], v2["terms_digest"]) == ("Evaluating", 1, v1["terms_digest"])
    assert (await proposal(lifecycle, g, 1))["status"] == "superseded"

    # A's approval of version 1 does not carry over, and B can no longer approve version 1.
    with pytest.raises(Conflict, match="changed before your decision"):
        await decide(lifecycle, g, "b", 1)
    await all_evaluate(lifecycle, g, 2, ("objection", "acceptable"))
    state = await group(lifecycle, g)
    assert state["state"] == "Revising"
    await checked_draft(lifecycle, f"{g}.{state['draft_key']}.draft", {"action": "propose", "terms": terms(9),
                                                                    "note": "later"})
    await all_evaluate(lifecycle, g, 3)
    await decide(lifecycle, g, "a", 3)
    for op in await decide(lifecycle, g, "b", 3):
        await lifecycle.record_evaluation(op, evaluation(op), "t", "c")
    assert (await group(lifecycle, g))["state"] == "Agreed"

    # A relevant change after agreement does not reopen the group until its owner confirms.
    ops, detail = await lifecycle.record_context_change(g, "b", changed(g, f"{g}-v3"))
    state = await group(lifecycle, g)
    assert ops == [] and "conflicts with an agreed plan" in detail
    assert (state["state"], state["reopen_requests"]) == ("Agreed", {"b": f"{g}-v3"})
    with pytest.raises(Conflict):  # only the owner whose inputs changed is asked
        await lifecycle.reopen(g, "a", True)
    assert await lifecycle.reopen(g, "b", False) == ([], "The agreed plan stands.")
    with pytest.raises(Conflict):  # the question was answered
        await lifecycle.reopen(g, "b", True)

    await lifecycle.record_context_change(g, "b", changed(g, f"{g}-v3"))
    ops, detail = await lifecycle.reopen(g, "b", True)
    state = await group(lifecycle, g)
    assert ops and detail == "Checking the plan again." and (state["state"], state["current_version"]) == ("Evaluating", 4)
    v3 = await proposal(lifecycle, g, 3)
    assert v3["status"] == "superseded" and v3["agreed_at"]


def test_a_changed_requirement_makes_earlier_approvals_stale():
    asyncio.run(stale_approval_scenario())


async def offline_scenario():
    lifecycle, _ = await new_store()
    g, _ = await evaluating(lifecycle)
    with pytest.raises(Conflict):
        await lifecycle.resume(g, "a")
    await lifecycle.record_delivery_failure(f"{g}-v1.evaluate.rep-b", "agent unavailable", permanent=True)
    state = await group(lifecycle, g)
    assert (state["state"], state["blocker_kind"], state["blocker"]) == ("Blocked", "offline", "Couldn't get B's check. Try again.")
    with pytest.raises(Conflict):
        await lifecycle.resume(g, "stranger")
    ops = await lifecycle.resume(g, "b")  # the same terms again
    state = await group(lifecycle, g)
    assert sorted(ops) == [f"{g}-v2.evaluate.rep-a", f"{g}-v2.evaluate.rep-b"]
    assert (state["state"], state["round"], state["blocker"]) == ("Evaluating", 0, None)
    assert (await proposal(lifecycle, g, 2))["terms"] == (await proposal(lifecycle, g, 1))["terms"]


def test_a_member_tries_an_offline_block_again_with_the_same_terms():
    asyncio.run(offline_scenario())


async def context_request_scenario():
    lifecycle, _ = await new_store()
    g, _ = await created(lifecycle)
    ask = {"member": "b", "item": "limit", "field": "cost_per_person_usd"}
    for body, owner in (({**ask, "member": "a"}, "a"), (ask, "stranger"), ({**ask, "field": "budget"}, "a")):
        with pytest.raises(Conflict):
            await lifecycle.admit_context_request(g, owner, body)
    for _ in range(MAX_CONTEXT_REQUESTS_PER_HOUR):
        record = await lifecycle.admit_context_request(g, "a", ask)
    with pytest.raises(RateLimited):
        await lifecycle.admit_context_request(g, "a", ask)
    assert await lifecycle.admit_context_request(g, "b", {**ask, "member": "a"})  # the limit is per asker
    await lifecycle.record_context_outcome(g, record, "refused", None, "not permitted")
    stored = (await lifecycle.group_ref(g).collection("context_requests").document(record["id"]).get()).to_dict()
    assert (stored["status"], stored["reason"]) == ("refused", "not permitted")


def test_context_requests_check_membership_fields_and_rate():
    asyncio.run(context_request_scenario())


class FlakyAgent:
    """Unavailable for the first `failures` sends, then completes each task with an acceptable Evaluation."""

    def __init__(self, failures: int):
        self.failures = failures
        self.sent = []
        self.tasks = {}

    async def send(self, agent, payload, wait=False):
        if self.failures:
            self.failures -= 1
            raise AgentUnavailable("ConnectError: connection refused")
        self.sent.append(payload)
        answer = {"schema_version": "1", "message_id": f"e-{payload['message_id']}", "group_id": payload["group_id"],
                  "type": "Evaluation", "correlation_id": payload["message_id"], "proposal_id": payload["proposal_id"],
                  "proposal_version": payload["proposal_version"], "verdict": "acceptable", "reasons": [],
                  "grant_revision": 1, "context_revision": "0" * 16}
        task = Task(id=f"task-{len(self.sent)}", context_id="ctx",
                    status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
                    artifacts=[Artifact(artifact_id="a", parts=[new_data_part(answer)])])
        self.tasks[task.id] = task
        return task

    async def get_task(self, agent, task_id):
        return self.tasks[task_id]


class ScriptedModel:
    """Returns the given answers in order and keeps the messages it was sent."""

    def __init__(self, *answers: dict):
        self.answers = [json.dumps(a) for a in answers]
        self.calls = []

    async def complete_json(self, messages, schema, purpose):
        self.calls.append(messages)
        if purpose["purpose"] == "public_consistency":
            from coordinator.tests.groups import spending_assessment
            return Answer(text=json.dumps({"status": "consistent", "field": None, "requirement_ids": [],
                "term_fields": [], "reason": "", "question": "", "preference_only": False,
                "spending_assessment": spending_assessment(json.loads(messages[1]["content"])["proposed_terms"])}), provider="test", model="test", seconds=0.0, usage={})
        return Answer(text=self.answers.pop(0), provider="test", model="test", seconds=0.0, usage={})


async def dispatcher(db, lifecycle, a2a=None, model=None) -> tuple[Dispatcher, list]:
    for agent in ("rep-a", "rep-b"):
        await db.collection("agents").document(agent).set({"a2a_url": "http://unused", "coordinator_token": "x"})
    scheduled = []

    async def remember(op_id, delay):
        scheduled.append((op_id, delay))

    d = Dispatcher(db, lifecycle, a2a or FlakyAgent(0), model or ScriptedModel())
    d.enqueue = remember
    return d, scheduled


async def planner_step_scenario():
    from coordinator.tests.test_planning import strategy
    lifecycle, db = await new_store()
    g, draft = await joined(lifecycle)
    outside = {"action": "propose", "terms": terms(-5), "note": "too early"}
    good = {"action": "propose", "terms": terms(4), "note": "Thursday"}
    model = ScriptedModel(strategy(), outside, good)
    d, scheduled = await dispatcher(db, lifecycle, model=model)
    await d.run(draft)
    binding_id = next(op for op, _ in scheduled if op.endswith(".s0"))
    scheduled.clear()
    await d.run(binding_id)
    assert len(model.calls) == 4 and "rejected" in model.calls[2][-1]["content"].lower()
    v1 = await proposal(lifecycle, g, 1)
    assert (v1["terms"], v1["note"]) == (terms(4), "Thursday")
    clock = (await group(lifecycle, g))["planning_deadline_id"]
    assert sorted(op for op, _ in scheduled if op != clock) == [f"{g}-v1.evaluate.rep-a", f"{g}-v1.evaluate.rep-b"]

    # Two invalid answers in a row: the group is Blocked and nothing is sent to the agents.
    lifecycle, db = await new_store()
    g, draft = await joined(lifecycle)
    d, scheduled = await dispatcher(db, lifecycle, model=ScriptedModel(strategy(), outside, {**outside, "terms": terms(60)}))
    await d.run(draft)
    binding_id = next(op for op, _ in scheduled if op.endswith(".s0"))
    scheduled.clear()
    await d.run(binding_id)
    state = await group(lifecycle, g)
    assert (state["state"], state["blocker_kind"], state["blocker"], scheduled) == (
        "Blocked", "planner", "Couldn't come up with a plan. Try again.", [])
    [retry] = await lifecycle.resume(g, "a")
    d.model = ScriptedModel(good)
    await d.run(retry)
    state = await group(lifecycle, g)
    assert state["state"] == "Evaluating" and state["request_revision"] == 1 and state["round"] == 0


def test_the_dispatcher_validates_planner_output_with_one_corrective_turn():
    asyncio.run(planner_step_scenario())


def test_busy_members_are_asked_in_code_without_a_model_turn():
    async def scenario():
        lifecycle, db = await new_store()
        group_id, ops = await evaluating(lifecycle)
        for i, op in enumerate(ops):
            reasons = [{"category": "schedule_conflict"}] if i == 0 else []
            await lifecycle.record_evaluation(op, evaluation(op, "objection" if reasons else "acceptable",
                                                           reasons=reasons), "task", "ctx")
        current = await group(lifecycle, group_id)
        model = ScriptedModel()
        d, scheduled = await dispatcher(db, lifecycle, model=model)
        await d.run(f"{group_id}.{current['draft_key']}.draft")
        clock = (await group(lifecycle, group_id))["planning_deadline_id"]
        scheduled = [(op, delay) for op, delay in scheduled if op != clock]
        assert model.calls == [] and len(scheduled) == 1
        ask = (await db.collection("outbox").document(scheduled[0][0]).get()).to_dict()
        assert ask["purpose"] == "ask" and ask["ask"] == {"member": "a", "item": "availability"}

    asyncio.run(scenario())


def test_a_planner_step_times_out_before_its_lease_expires(monkeypatch):
    from coordinator.app import outbox

    class SlowModel:
        async def complete_json(self, *args):
            await asyncio.sleep(60)

    async def scenario():
        lifecycle, db = await new_store()
        group_id, draft = await joined(lifecycle)
        d, scheduled = await dispatcher(db, lifecycle, model=SlowModel())
        monkeypatch.setattr(outbox, "DRAFT_SECONDS", 0.01)
        await d.run(draft)
        op = (await db.collection("outbox").document(draft).get()).to_dict()
        assert op["status"] == "pending" and op["lease_until"] is None and op["attempts"] == 1
        assert op["last_error"] == "planner time limit reached" and scheduled == [(draft, 10.0)]
        assert (await group(lifecycle, group_id))["state"] == "Revising"

    asyncio.run(scenario())


async def retry_scenario():
    lifecycle, db = await new_store()
    g, ops = await evaluating(lifecycle)
    first, scheduled = await dispatcher(db, lifecycle, a2a=FlakyAgent(failures=2))
    for op in ops:
        await first.run(op)
    assert sorted(scheduled) == sorted((op, 10.0) for op in ops)
    assert (await group(lifecycle, g))["state"] == "Evaluating"

    # The coordinator restarts: a new dispatcher finds the pending records and finishes them.
    restarted, scheduled = await dispatcher(db, lifecycle)
    await restarted.sweep()
    clock = (await group(lifecycle, g))["planning_deadline_id"]
    assert sorted(op for op, _ in scheduled) == sorted(ops + [f"{g}.r1.join.deadline", clock])
    for op in ops:
        await restarted.run(op)
        await restarted.run(op)  # a duplicate delivery of the same step does nothing more
    state = await group(lifecycle, g)
    assert state["state"] == "AwaitingOwners" and len(restarted.a2a.sent) == 2
    assert restarted.a2a.sent[0]["domain"] == "plan"
    outbox = [(await db.collection("outbox").document(op).get()).to_dict() for op in ops]
    assert [(o["status"], o["attempts"]) for o in outbox] == [("done", 1), ("done", 1)]


def test_failed_deliveries_are_retried_after_a_coordinator_restart():
    asyncio.run(retry_scenario())


async def failed_step_scenario():
    lifecycle, db = await new_store()
    g, ops = await evaluating(lifecycle)
    op = ops[0]
    d, scheduled = await dispatcher(db, lifecycle)
    record = lifecycle.record_evaluation
    failures = [RuntimeError("Transaction lock timeout")]

    async def fails_once(*args):
        if failures:
            raise failures.pop()
        return await record(*args)

    lifecycle.record_evaluation = fails_once
    await d.run(op)
    assert (await db.collection("outbox").document(op).get()).get("attempts") == 1
    assert (await db.collection("outbox").document(op).get()).get("lease_until") is None  # released for the retry
    await d.run(op)  # the queue's retry
    assert (await db.collection("outbox").document(op).get()).get("status") == "done"
    assert (await lifecycle.group_ref(g).collection("evaluations").document(op).get()).exists

    # A run that finds another run's live lease looks again when that lease ends instead of returning as done.
    other = ops[1]
    await db.collection("outbox").document(other).update({"lease_until": now() + timedelta(seconds=30)})
    scheduled.clear()
    await d.run(other)
    assert [op_id for op_id, _ in scheduled] == [other] and 29 < scheduled[0][1] < 31
    assert (await db.collection("outbox").document(other).get()).get("status") == "pending"

    # A join deadline that is not due yet waits, even when a sweep runs it early.
    deadline = f"{g}.r1.join.deadline"
    scheduled.clear()
    await d.run(deadline)
    assert (await db.collection("outbox").document(deadline).get()).get("status") == "pending"
    assert scheduled and scheduled[0][1] > 200


def test_a_step_that_raises_is_retried_and_recorded():
    asyncio.run(failed_step_scenario())


class NoticeAgent(FlakyAgent):
    """Completes plan checks; completes, refuses, or cannot be reached for PlanAgreed."""

    def __init__(self, outcome: str):
        super().__init__(0)
        self.outcome = outcome
        self.notices = []

    async def send(self, agent, payload, wait=False):
        if payload["type"] != "PlanAgreed":
            return await super().send(agent, payload, wait)
        self.notices.append(payload)
        if self.outcome == "unreachable":
            raise AgentUnavailable("ConnectError: connection refused")
        state = TaskState.TASK_STATE_COMPLETED if self.outcome == "completed" else TaskState.TASK_STATE_REJECTED
        return Task(id=f"notice-{len(self.notices)}", context_id="ctx", status=TaskStatus(
            state=state, message=Message(role=Role.ROLE_AGENT, message_id="x", parts=[new_text_part("PRIVATE TEXT")])))


@pytest.mark.parametrize("outcome", ["completed", "refused", "unreachable"])
def test_agreement_sends_one_plan_agreed_per_member_and_its_outcome_never_changes_the_group(outcome):
    async def run():
        lifecycle, db = await new_store()
        g, _ = await evaluating(lifecycle)
        await all_evaluate(lifecycle, g, 1)
        await decide(lifecycle, g, "a", 1)
        ops = []
        for op in await decide(lifecycle, g, "b", 1):
            ops += await lifecycle.record_evaluation(op, evaluation(op), "t", "c")
        assert sorted(ops) == [f"{g}-v1.agreed.rep-a", f"{g}-v1.agreed.rep-b"]
        before = await group(lifecycle, g)
        events = len(await lifecycle.group_ref(g).collection("events").get())
        participant = NoticeAgent(outcome)
        worker, scheduled = await dispatcher(db, lifecycle, a2a=participant)
        for op in ops:
            for _ in range(5):
                await worker.run(op)
        assert await group(lifecycle, g) == before
        assert len(await lifecycle.group_ref(g).collection("events").get()) == events
        records = {op: (await db.collection("outbox").document(op).get()).to_dict() for op in ops}
        for op, record in records.items():
            message = record["outbound_message"]
            assert not validation_errors("plan-agreed.schema.json", message)
            assert (message["proposal_id"], message["terms"]) == (f"{g}-v1", (await proposal(lifecycle, g, 1))["terms"])
            assert "PRIVATE TEXT" not in json.dumps(record, default=str)
        statuses = {(r["status"], r["attempts"], r["last_error"]) for r in records.values()}
        if outcome == "completed":
            assert statuses == {("done", 0, None)} and len(participant.notices) == 2
        elif outcome == "refused":
            assert statuses == {("failed", 1, "agent refused the request")} and len(participant.notices) == 2
        else:
            assert statuses == {("failed", 3, "agent unavailable")}
            assert [n["message_id"] for n in participant.notices] == [records[ops[0]]["message_id"]] * 3 + [
                records[ops[1]]["message_id"]] * 3  # a transport retry resends the same message
            assert [delay for _, delay in scheduled] == [10.0, 30.0, 10.0, 30.0]
    asyncio.run(run())
