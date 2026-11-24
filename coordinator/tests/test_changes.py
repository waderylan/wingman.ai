"""Changing requirements, stale approvals, resuming a Blocked group, context requests, and dispatch
retries across a coordinator restart, against the Firestore emulator (skipped without FIRESTORE_EMULATOR_HOST)."""

import asyncio
import os
import uuid
from datetime import timedelta

import pytest
from a2a.types import Artifact, Task, TaskState, TaskStatus
from a2a.helpers import new_data_part
from google.cloud.firestore import AsyncClient

from coordinator.app.a2a_client import AgentUnavailable
from coordinator.app.lifecycle import MAX_CONTEXT_REQUESTS_PER_HOUR, Conflict, Lifecycle, RateLimited, now
from coordinator.app.outbox import Dispatcher

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")

FIELDS = [{"name": "travel_mode", "type": "enum", "values": ["drive", "flight"], "description": "mode"},
          {"name": "cost", "type": "number", "minimum": 0, "description": "cost"}]
MEMBERS = [{"owner_id": "a", "agent_id": "rep-a", "name": "A", "role": "organizer", "required": True},
           {"owner_id": "b", "agent_id": "rep-b", "name": "B", "role": "participant", "required": True}]
OPTIONS = [{"id": "o1", "terms": {"travel_mode": "drive", "cost": 380}},
           {"id": "o2", "terms": {"travel_mode": "drive", "cost": 260}}]


def evaluation(op: str, verdict: str = "acceptable", context: str = "0" * 16) -> dict:
    return {"verdict": verdict, "reasons": [], "grant_revision": 1, "context_revision": context,
            "message_id": f"msg-{op}"}


async def new_group(max_rounds: int = 5) -> tuple[Lifecycle, AsyncClient]:
    db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
    lifecycle = Lifecycle(db)
    await db.collection("groups").document("g").set({
        "id": "g", "title": "T", "purpose": "P", "proposal_fields": FIELDS, "members": MEMBERS, "options": OPTIONS,
        "tried_options": [], "state": "Draft", "round": 0, "current_version": 0, "current_proposal_id": None,
        "rechecking": False, "limits": {"max_revision_rounds": max_rounds, "max_delivery_attempts": 3}})
    return lifecycle, db


async def group(lifecycle: Lifecycle) -> dict:
    return (await lifecycle.group_ref("g").get()).to_dict()


async def awaiting_owners(lifecycle: Lifecycle, version: int = 1):
    for op in (f"g-v{version}.evaluate.rep-a", f"g-v{version}.evaluate.rep-b"):
        await lifecycle.record_evaluation(op, evaluation(op), "task", "ctx")
    assert (await group(lifecycle))["state"] == "AwaitingOwners"


async def decide(lifecycle: Lifecycle, owner: str, version: int, digest: str):
    return await lifecycle.record_decision("g", owner, {
        "proposal_id": f"g-v{version}", "proposal_version": version, "terms_digest": digest,
        "evaluation_id": f"msg-g-v{version}.evaluate.rep-{owner}", "decision": "approve", "operation_id": f"op-{owner}"})


def changed(proposal_id: str, context: str = "1" * 16) -> dict:
    return {"schema_version": "1", "message_id": "c1", "group_id": "g", "type": "ContextChanged",
            "correlation_id": "c1", "proposal_id": proposal_id, "context_revision": context}


async def stale_approval_scenario():
    lifecycle, _ = await new_group()
    await lifecycle.start("g", "a")
    await awaiting_owners(lifecycle)
    v1 = (await lifecycle.group_ref("g").collection("proposals").document("g-v1").get()).to_dict()
    await decide(lifecycle, "a", 1, v1["terms_digest"])

    # The same inputs, or a proposal that is no longer current, change nothing.
    assert (await lifecycle.record_context_change("g", "a", changed("g-v1", "0" * 16)))[0] == []
    assert (await lifecycle.record_context_change("g", "a", changed("g-v0")))[0] == []
    with pytest.raises(Conflict):
        await lifecycle.record_context_change("g", "stranger", changed("g-v1"))

    ops, detail = await lifecycle.record_context_change("g", "a", changed("g-v1"))
    assert sorted(ops) == ["g-v2.evaluate.rep-a", "g-v2.evaluate.rep-b"] and "version 2" in detail
    state = await group(lifecycle)
    v2 = (await lifecycle.group_ref("g").collection("proposals").document("g-v2").get()).to_dict()
    assert (state["state"], state["round"], v2["terms_digest"]) == ("Evaluating", 1, v1["terms_digest"])
    assert (await lifecycle.group_ref("g").collection("proposals").document("g-v1").get()).get("status") == "superseded"

    # A's approval of version 1 does not carry over, and B can no longer approve version 1.
    with pytest.raises(Conflict, match="review needed"):
        await decide(lifecycle, "b", 1, v1["terms_digest"])
    await lifecycle.record_evaluation("g-v2.evaluate.rep-a", evaluation("g-v2.evaluate.rep-a", "objection"), "t", "c")
    await lifecycle.record_evaluation("g-v2.evaluate.rep-b", evaluation("g-v2.evaluate.rep-b"), "t", "c")
    state = await group(lifecycle)
    assert (state["state"], state["current_proposal_id"]) == ("Evaluating", "g-v3")
    await awaiting_owners(lifecycle, 3)
    v3 = (await lifecycle.group_ref("g").collection("proposals").document("g-v3").get()).to_dict()
    await decide(lifecycle, "a", 3, v3["terms_digest"])
    rechecks = await decide(lifecycle, "b", 3, v3["terms_digest"])
    for op in rechecks:
        await lifecycle.record_evaluation(op, evaluation(op), "t", "c")
    assert (await group(lifecycle))["state"] == "Agreed"

    # A relevant change after agreement does not reopen the group until its owner confirms.
    ops, detail = await lifecycle.record_context_change("g", "b", changed("g-v3"))
    state = await group(lifecycle)
    assert ops == [] and "conflicts with an agreed plan" in detail
    assert (state["state"], state["reopen_requests"]) == ("Agreed", {"b": "g-v3"})
    with pytest.raises(Conflict):  # only the owner whose inputs changed is asked
        await lifecycle.reopen("g", "a", True)
    assert await lifecycle.reopen("g", "b", False) == ([], "The agreed plan (version 3) stands.")
    assert (await group(lifecycle))["state"] == "Agreed"
    with pytest.raises(Conflict):  # the question was answered
        await lifecycle.reopen("g", "b", True)

    await lifecycle.record_context_change("g", "b", changed("g-v3"))
    ops, detail = await lifecycle.reopen("g", "b", True)
    state = await group(lifecycle)
    assert ops and "version 4" in detail and (state["state"], state["current_version"]) == ("Evaluating", 4)
    v3 = (await lifecycle.group_ref("g").collection("proposals").document("g-v3").get()).to_dict()
    assert v3["status"] == "superseded" and v3["agreed_at"]


def test_a_changed_requirement_makes_earlier_approvals_stale():
    asyncio.run(stale_approval_scenario())


async def resume_scenario():
    lifecycle, _ = await new_group(max_rounds=1)
    with pytest.raises(Conflict):
        await lifecycle.resume("g", "a", None)
    await lifecycle.start("g", "a")
    await lifecycle.record_delivery_failure("g-v1.evaluate.rep-b", "agent unavailable", permanent=True)
    assert (await group(lifecycle))["state"] == "Blocked"
    with pytest.raises(Conflict):
        await lifecycle.resume("g", "stranger", None)
    with pytest.raises(Conflict, match="other terms"):
        await lifecycle.resume("g", "b", {"id": "o2", "terms": {"travel_mode": "flight", "cost": 1}})
    with pytest.raises(Conflict, match="proposal fields"):
        await lifecycle.resume("g", "b", {"id": "o3", "terms": {"travel_mode": "boat", "cost": 1}})

    ops = await lifecycle.resume("g", "b", None)  # the same terms again
    state = await group(lifecycle)
    assert sorted(ops) == ["g-v2.evaluate.rep-a", "g-v2.evaluate.rep-b"]
    assert (state["state"], state["round"], state["blocker"]) == ("Evaluating", 0, None)

    await lifecycle.record_evaluation("g-v2.evaluate.rep-a", evaluation("g-v2.evaluate.rep-a", "objection"), "t", "c")
    await lifecycle.record_evaluation("g-v2.evaluate.rep-b", evaluation("g-v2.evaluate.rep-b"), "t", "c")
    await lifecycle.record_evaluation("g-v3.evaluate.rep-a", evaluation("g-v3.evaluate.rep-a", "objection"), "t", "c")
    await lifecycle.record_evaluation("g-v3.evaluate.rep-b", evaluation("g-v3.evaluate.rep-b"), "t", "c")
    assert "revision rounds" in (await group(lifecycle))["blocker"]
    new = {"id": "o3", "terms": {"travel_mode": "drive", "cost": 200}}
    assert await lifecycle.resume("g", "a", new) == ["g-v4.evaluate.rep-a", "g-v4.evaluate.rep-b"]
    state = await group(lifecycle)
    assert state["options"][-1] == new and state["tried_options"][-1] == "o3"


def test_a_member_resumes_a_blocked_group():
    asyncio.run(resume_scenario())


async def context_request_scenario():
    lifecycle, _ = await new_group()
    ask = {"member": "b", "item": "limit", "field": "cost"}
    with pytest.raises(Conflict):  # the group has not started
        await lifecycle.admit_context_request("g", "a", ask)
    await lifecycle.start("g", "a")
    for body, owner in (({**ask, "member": "a"}, "a"), (ask, "stranger"), ({**ask, "field": "budget"}, "a")):
        with pytest.raises(Conflict):
            await lifecycle.admit_context_request("g", owner, body)
    for _ in range(MAX_CONTEXT_REQUESTS_PER_HOUR):
        record = await lifecycle.admit_context_request("g", "a", ask)
    with pytest.raises(RateLimited):
        await lifecycle.admit_context_request("g", "a", ask)
    assert await lifecycle.admit_context_request("g", "b", {**ask, "member": "a"})  # the limit is per asker
    await lifecycle.record_context_outcome("g", record, "refused", None, "not permitted")
    stored = (await lifecycle.group_ref("g").collection("context_requests").document(record["id"]).get()).to_dict()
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


async def retry_scenario():
    lifecycle, db = await new_group()
    for agent in ("rep-a", "rep-b"):
        await db.collection("agents").document(agent).set({"a2a_url": "http://unused", "coordinator_token": "x"})
    ops = await lifecycle.start("g", "a")
    scheduled = []

    async def remember(op_id, delay):
        scheduled.append((op_id, delay))

    first = Dispatcher(db, lifecycle, FlakyAgent(failures=2))
    first.enqueue = remember
    for op in ops:
        await first.run(op)
    assert sorted(scheduled) == [("g-v1.evaluate.rep-a", 10.0), ("g-v1.evaluate.rep-b", 10.0)]
    assert (await group(lifecycle))["state"] == "Evaluating"

    # The coordinator restarts: a new dispatcher finds the pending records and finishes them.
    restarted = Dispatcher(db, lifecycle, FlakyAgent(failures=0))
    scheduled.clear()
    restarted.enqueue = remember
    await restarted.sweep()
    assert sorted(op for op, _ in scheduled) == sorted(ops)
    for op in ops:
        await restarted.run(op)
        await restarted.run(op)  # a duplicate delivery of the same step does nothing more
    state = await group(lifecycle)
    assert state["state"] == "AwaitingOwners" and len(restarted.a2a.sent) == 2
    outbox = [(await db.collection("outbox").document(op).get()).to_dict() for op in ops]
    assert [(o["status"], o["attempts"]) for o in outbox] == [("done", 1), ("done", 1)]


def test_failed_deliveries_are_retried_after_a_coordinator_restart():
    asyncio.run(retry_scenario())


async def failed_step_scenario():
    lifecycle, db = await new_group()
    await db.collection("agents").document("rep-a").set({"a2a_url": "http://unused", "coordinator_token": "x"})
    await db.collection("agents").document("rep-b").set({"a2a_url": "http://unused", "coordinator_token": "x"})
    op = (await lifecycle.start("g", "a"))[0]
    scheduled = []

    async def remember(op_id, delay):
        scheduled.append((op_id, delay))

    dispatcher = Dispatcher(db, lifecycle, FlakyAgent(failures=0))
    dispatcher.enqueue = remember
    record = lifecycle.record_evaluation
    failures = [RuntimeError("Transaction lock timeout")]

    async def fails_once(*args):
        if failures:
            raise failures.pop()
        return await record(*args)

    lifecycle.record_evaluation = fails_once
    with pytest.raises(RuntimeError):
        await dispatcher.run(op)
    assert (await db.collection("outbox").document(op).get()).get("lease_until") is None  # released for the retry
    await dispatcher.run(op)  # the queue's retry
    assert (await db.collection("outbox").document(op).get()).get("status") == "done"
    assert (await lifecycle.group_ref("g").collection("evaluations").document(op).get()).exists

    # A run that finds another run's live lease looks again when that lease ends instead of returning as done.
    other = (await lifecycle.group_ref("g").get()).get("current_proposal_id") + ".evaluate.rep-b"
    await db.collection("outbox").document(other).update({"lease_until": now() + timedelta(seconds=30)})
    scheduled.clear()
    await dispatcher.run(other)
    assert [op_id for op_id, _ in scheduled] == [other] and 29 < scheduled[0][1] < 31
    assert (await db.collection("outbox").document(other).get()).get("status") == "pending"


def test_a_step_that_raises_is_retried_and_recorded():
    asyncio.run(failed_step_scenario())
