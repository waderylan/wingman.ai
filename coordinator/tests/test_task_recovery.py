"""Confirmed missing A2A tasks retry saved messages; transport failures retain task IDs.

The dispatcher checks use simulated participants and an isolated Firestore emulator project.
"""

import asyncio
import json
import os
from datetime import timedelta

import httpx
import pytest
from a2a.types import Task, TaskState, TaskStatus

from coordinator.app import a2a_client
from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, TaskNotFound
from coordinator.app.lifecycle import now
from coordinator.app.lifecycle_rules import Conflict
from coordinator.tests.groups import decide, evaluation, evaluating, group, new_store
from coordinator.tests.test_changes import FlakyAgent, dispatcher
from coordinator.tests.test_planning_runtime import installed, revising, with_ask


@pytest.mark.parametrize("failure,expected", [(-32001, TaskNotFound), (-32603, AgentUnavailable),
                                              ("timeout", AgentUnavailable), ("http404", AgentUnavailable)])
def test_client_distinguishes_protocol_missing_task_from_transport_failure(monkeypatch, failure, expected):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={
                "name": "Participant", "description": "Simulated participant", "version": "1",
                "supportedInterfaces": [{"url": "http://participant.test/a2a/jsonrpc",
                                         "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
                "capabilities": {}, "defaultInputModes": ["application/json"],
                "defaultOutputModes": ["application/json"], "skills": []})
        if failure == "timeout":
            raise httpx.ReadTimeout("task not found", request=request)
        if failure == "http404":
            return httpx.Response(404, text="task not found")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": json.loads(request.content)["id"],
                                        "error": {"code": failure, "message": "task not found"}})

    original = httpx.AsyncClient
    monkeypatch.setattr(a2a_client.httpx, "AsyncClient",
                        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    with pytest.raises(expected) as caught:
        asyncio.run(A2AParticipantClient().get_task(
            {"a2a_url": "http://participant.test", "coordinator_token": "simulated"}, "lost"))
    assert type(caught.value) is expected


emulator = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")


class LostTaskParticipant(FlakyAgent):
    def __init__(self, failure=TaskNotFound):
        super().__init__(0)
        self.failure = failure
        self.polled = []

    async def send(self, agent, payload, wait=False):
        task = await super().send(agent, payload, wait)
        if len(self.sent) == 1:
            return Task(id=task.id, context_id=task.context_id,
                        status=TaskStatus(state=TaskState.TASK_STATE_WORKING))
        return task

    async def get_task(self, agent, task_id):
        self.polled.append(task_id)
        raise self.failure("simulated participant restart")


@emulator
def test_lost_evaluation_task_retries_exact_saved_payload_with_backoff():
    async def run():
        lifecycle, db = await new_store()
        gid, [op_id, _] = await evaluating(lifecycle)
        participant = LostTaskParticipant()
        worker, scheduled = await dispatcher(db, lifecycle, a2a=participant)
        await worker.run(op_id)
        original = (await db.collection("outbox").document(op_id).get()).to_dict()
        scheduled.clear()
        await worker.run(op_id)
        missing = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert missing["attempts"] == 0 and missing["missing_task_resends"] == 1
        assert missing["task_id"] is None and missing["context_id"] is None
        assert missing["outbound_message"] == original["outbound_message"]
        assert scheduled == [(op_id, 2.0)]
        await worker.run(op_id)
        finished = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert finished["status"] == "done" and finished["attempts"] == 0
        assert participant.sent == [original["outbound_message"], original["outbound_message"]]
        assert participant.polled == [original["task_id"]]
        assert len(await lifecycle.group_ref(gid).collection("evaluations").get()) == 1
    asyncio.run(run())


class RestartingParticipant(LostTaskParticipant):
    """Answers twice as unreachable while it restarts, then reports the task it lost before the restart."""

    async def get_task(self, agent, task_id):
        self.polled.append(task_id)
        raise (AgentUnavailable if len(self.polled) <= 2 else TaskNotFound)("simulated participant restart")


@emulator
def test_check_lost_to_a_participant_restart_is_resent_after_earlier_failures():
    async def run():
        lifecycle, db = await new_store()
        gid, [op_id, _] = await evaluating(lifecycle)
        participant = RestartingParticipant()
        worker, _ = await dispatcher(db, lifecycle, a2a=participant)
        for _ in range(5):
            await worker.run(op_id)
        saved = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert saved["status"] == "done" and saved["attempts"] == 2 and saved["missing_task_resends"] == 1
        assert participant.sent == [saved["outbound_message"]] * 2
        assert (await group(lifecycle, gid))["state"] != "Blocked"
    asyncio.run(run())


@emulator
def test_unknown_transport_keeps_task_id_and_stops_after_three_failures():
    async def run():
        lifecycle, db = await new_store()
        gid, [op_id, _] = await evaluating(lifecycle)
        participant = LostTaskParticipant(AgentUnavailable)
        worker, scheduled = await dispatcher(db, lifecycle, a2a=participant)
        await worker.run(op_id)
        for _ in range(4):
            await worker.run(op_id)
        saved = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert saved["status"] == "failed" and saved["attempts"] == 3
        assert saved["task_id"] == "task-1" and saved["context_id"] == "ctx"
        assert len(participant.sent) == 1 and participant.polled == ["task-1"] * 3
        assert (await group(lifecycle, gid))["state"] == "Blocked"
        assert [(op, delay) for op, delay in scheduled if delay >= 10] == [(op_id, 10.0), (op_id, 30.0)]
    asyncio.run(run())


@emulator
def test_missing_task_recovery_is_fenced_and_resends_once_beyond_the_delivery_limit():
    async def run():
        lifecycle, db = await new_store()
        gid, [op_id, _] = await evaluating(lifecycle)
        participant = LostTaskParticipant()
        worker, _ = await dispatcher(db, lifecycle, a2a=participant)
        await worker.run(op_id)
        old, _ = await worker._claim(op_id)
        await db.collection("outbox").document(op_id).update({"lease_until": now() - timedelta(seconds=1)})
        current, _ = await worker._claim(op_id)
        assert await lifecycle.record_delivery_failure(op_id, "lost", False, old["claim_generation"],
                                                       missing_task=True) is None
        saved = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert saved["attempts"] == 0 and saved["task_id"] == "task-1"
        await db.collection("outbox").document(op_id).update({"attempts": 2})
        assert await lifecycle.record_delivery_failure(op_id, "lost", False, current["claim_generation"],
                                                       missing_task=True) == 2.0
        saved = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert saved["attempts"] == 2 and saved["status"] == "pending" and saved["missing_task_resends"] == 1
        assert await lifecycle.record_delivery_failure(op_id, "lost", False, current["claim_generation"],
                                                       missing_task=True) is None
        saved = (await db.collection("outbox").document(op_id).get()).to_dict()
        assert saved["attempts"] == 3 and saved["status"] == "failed" and saved["task_id"] is None
        assert saved["message_id"] == participant.sent[0]["message_id"]
        await worker.run(op_id)
        assert len(participant.sent) == 1 and (await group(lifecycle, gid))["state"] == "Blocked"
    asyncio.run(run())


@emulator
@pytest.mark.parametrize("exhausted", [False, True])
def test_lost_context_task_retries_saved_message_without_another_ask(exhausted):
    from coordinator.tests.test_planning_runtime import ContextParticipant

    class Context(LostTaskParticipant):
        async def send(self, agent, payload, wait=False):
            self.sent.append(payload)
            if len(self.sent) == 1 or exhausted:
                return Task(id="lost-context", context_id="context",
                            status=TaskStatus(state=TaskState.TASK_STATE_WORKING))
            return await ContextParticipant().send(agent, payload, wait)

    async def run():
        lifecycle, db, gid, _, worker, model, queued = await revising()
        model.outputs.append(with_ask())
        await worker.run(queued.pop())
        ask_id = queued.pop()
        participant = Context()
        worker.a2a = participant
        await db.collection("agents").document("rep-b").set({"id": "rep-b"})
        await worker.run(ask_id)
        await worker.run(ask_id)
        saved = (await db.collection("outbox").document(ask_id).get()).to_dict()
        assert saved["attempts"] == 0 and saved["missing_task_resends"] == 1 and saved["task_id"] is None
        for _ in range(6 if exhausted else 1):
            await worker.run(ask_id)
        assert len(participant.sent) == (4 if exhausted else 2)
        assert all(p == participant.sent[0] for p in participant.sent)
        assert participant.polled == ["lost-context"] * (4 if exhausted else 1)
        answers = [s.to_dict() for s in await lifecycle.group_ref(gid).collection("planner_context").get()]
        assert len(answers) == 1 and answers[0]["status"] == ("unavailable" if exhausted else "answered")
        assert answers[0]["request_message_id"] == participant.sent[0]["message_id"]
        assert (await group(lifecycle, gid))["asks_this_round"] == 1
        assert (await group(lifecycle, gid))["state"] == "Revising"
    asyncio.run(run())


@emulator
def test_offline_resume_preserves_completed_verification_and_request_budgets():
    async def run():
        lifecycle, db, gid, _, worker, _, queued = await installed()
        verification = []
        for op_id in list(queued):
            verification += await lifecycle.record_evaluation(op_id, evaluation(op_id), "task", "context")
        await worker.run(verification[0])
        steps = lifecycle.group_ref(gid).collection("planning_steps")
        original = (await steps.document(verification[0]).get()).to_dict()
        assert original["status"] == "done" and original["result"]["status"] == "passed"
        assert await decide(lifecycle, gid, "a", 1) == []
        rechecks = await decide(lifecycle, gid, "b", 1)
        assert len(rechecks) == 2
        for _ in range(3):
            await lifecycle.record_delivery_failure(rechecks[0], "simulated offline participant", False)
        blocked = await group(lifecycle, gid)
        assert blocked["state"] == "Blocked" and blocked["blocker_kind"] == "offline"
        evaluations = await lifecycle.resume(gid, "a")
        resumed = await group(lifecycle, gid)
        assert resumed["current_version"] == 2 and resumed["active_strategy_id"] == blocked["active_strategy_id"]
        for counter in ("attempts", "reserved_tokens", "charged_tokens"):
            assert resumed["planning_budget"][counter] == blocked["planning_budget"][counter]
        assert len(evaluations) == 2
        verification = []
        for op_id in evaluations:
            verification += await lifecycle.record_evaluation(op_id, evaluation(op_id), "task", "context")
        assert len(verification) == 1 and verification[0] != original["id"]
        assert (await steps.document(original["id"]).get()).to_dict() == original
        pending = (await steps.document(verification[0]).get()).to_dict()
        assert pending["status"] == "pending" and pending["proposal_id"] == resumed["current_proposal_id"]
        assert pending["dependency_ids"] == original["dependency_ids"]
        await worker.run(verification[0])
        assert (await steps.document(original["id"]).get()).to_dict() == original
        assert (await group(lifecycle, gid))["state"] == "AwaitingOwners"
        current = (await steps.document(verification[0]).get()).to_dict()
        assert current["result"]["status"] == "passed" and current["proposal_id"] != original["proposal_id"]
        events = [s.to_dict() for s in await lifecycle.group_ref(gid).collection("events").get()]
        checks = [e for e in events if e.get("kind") == "planning" and e.get("outcome") == "passed"]
        assert {(e["proposal_id"], e["step_id"]) for e in checks} == {
            (original["proposal_id"], original["id"]), (current["proposal_id"], current["id"])}
        with pytest.raises(Conflict):
            await decide(lifecycle, gid, "a", 1)
    asyncio.run(run())
