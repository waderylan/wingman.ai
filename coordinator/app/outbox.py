"""Outbox dispatcher: delivers EvaluateProposal messages over A2A and collects Evaluations.

Each run handles one outbox record for one bounded step (send, or check the task once)
and schedules the next step through the task queue. Records are durable in Firestore, so
a restarted coordinator resumes them with `sweep()`.
"""

import logging
import uuid
from datetime import datetime, timedelta

from a2a.types import TaskState
from google.cloud.firestore import AsyncClient, AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, answer_from
from coordinator.app.lifecycle import TERMINAL_STATES, Lifecycle, now
from coordinator.app.schemas import validation_errors

log = logging.getLogger(__name__)

LEASE = timedelta(seconds=30)
POLL_SECONDS = 2.0
MAX_POLLS = 90
WAITING_STATES = (TaskState.TASK_STATE_SUBMITTED, TaskState.TASK_STATE_WORKING)


class Dispatcher:
    def __init__(self, db: AsyncClient, lifecycle: Lifecycle, a2a: A2AParticipantClient):
        self.db = db
        self.lifecycle = lifecycle
        self.a2a = a2a
        self.enqueue = None  # set by the task queue: async enqueue(op_id, delay_seconds)

    async def enqueue_all(self, op_ids: list[str]):
        for op_id in op_ids:
            await self.enqueue(op_id, 0.0)

    async def sweep(self, idle: timedelta | None = None):
        """Re-enqueues pending outbox records, after any lease left by a stopped instance. With `idle`, only the
        records no run has claimed for that long: work whose queued retries ran out or were lost."""
        pending = await self.db.collection("outbox").where(filter=FieldFilter("status", "==", "pending")).get()
        last_claim = lambda snap: snap.to_dict().get("claimed_at") or snap.get("created_at")
        stranded = [snap for snap in pending if idle is None or last_claim(snap) < now() - idle]
        for snap in stranded:
            lease = snap.get("lease_until")
            delay = max(0.0, (lease - now()).total_seconds()) + 0.5 if lease else 0.0
            await self.enqueue(snap.id, delay)
        if stranded or idle is None:
            log.info("sweep re-enqueued %d pending outbox records", len(stranded))

    async def _claim(self, op_id: str) -> tuple[dict | None, datetime | None]:
        """The record if this run now holds its lease. Otherwise None, with the end of the lease when another
        run holds the record's lease."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            ref = self.db.collection("outbox").document(op_id)
            snap = await ref.get(transaction=tx)
            op = snap.to_dict() if snap.exists else None
            if not op or op["status"] != "pending":
                return None, None
            if op["lease_until"] and op["lease_until"] > now():
                return None, op["lease_until"]
            tx.update(ref, {"lease_until": now() + LEASE, "claimed_at": now()})
            return op, None
        return await run(self.db.transaction())

    async def run(self, op_id: str):
        op, leased_until = await self._claim(op_id)
        if op is None:
            if leased_until:  # another run holds the lease; look again once it ends
                await self.enqueue(op_id, (leased_until - now()).total_seconds() + 0.5)
            return
        try:
            await self._step(op_id, op)
        except Exception:
            await self.db.collection("outbox").document(op_id).update({"lease_until": None})
            raise

    async def _step(self, op_id: str, op: dict):
        ref = self.db.collection("outbox").document(op_id)
        group = (await self.lifecycle.group_ref(op["group_id"]).get()).to_dict()
        if op["proposal_id"] != group.get("current_proposal_id") or group["state"] in TERMINAL_STATES:
            await ref.update({"status": "superseded", "lease_until": None})
            return
        agent = (await self.db.collection("agents").document(op["agent_id"]).get()).to_dict()
        try:
            if not op["task_id"]:
                message = await self._message(group, op)
                task = await self.a2a.send(agent, message)
                op.update(task_id=task.id, message_id=message["message_id"])
                await ref.update({"task_id": task.id, "context_id": task.context_id,
                                  "message_id": message["message_id"]})
                log.info("sent %s to %s as A2A task %s", op_id, op["agent_id"], task.id)
            else:
                task = await self.a2a.get_task(agent, op["task_id"])
        except AgentUnavailable as exc:
            await self._failed(op_id, f"agent unavailable ({exc})", permanent=False)
            return
        state = task.status.state
        if state == TaskState.TASK_STATE_COMPLETED:
            await self._completed(op_id, op, task)
        elif state == TaskState.TASK_STATE_REJECTED:
            await self._failed(op_id, f"request refused by the agent: {status_text(task)}", permanent=True)
        elif state in WAITING_STATES and op["polls"] < MAX_POLLS:
            await ref.update({"polls": op["polls"] + 1, "lease_until": None})
            await self.enqueue(op_id, POLL_SECONDS)
        else:
            await self._failed(op_id, f"task ended as {TaskState.Name(state)} {status_text(task)}".strip(),
                               permanent=False)

    async def _message(self, group: dict, op: dict) -> dict:
        proposal = (await self.lifecycle.group_ref(group["id"]).collection("proposals")
                    .document(op["proposal_id"]).get()).to_dict()
        message_id = str(uuid.uuid4())
        return {"schema_version": "1", "message_id": message_id, "group_id": group["id"],
                "type": "EvaluateProposal", "correlation_id": message_id, "proposal_id": proposal["id"],
                "proposal_version": proposal["version"], "purpose": op["purpose"], "group_purpose": group["purpose"],
                "fields": group["proposal_fields"], "terms": proposal["terms"]}

    async def _completed(self, op_id: str, op: dict, task):
        evaluation = answer_from(task)
        errors = validation_errors("evaluation.schema.json", evaluation) if evaluation else ["no Evaluation artifact"]
        if not errors and (evaluation["correlation_id"] != op["message_id"]
                           or evaluation["proposal_id"] != op["proposal_id"]
                           or evaluation["group_id"] != op["group_id"]
                           or evaluation["proposal_version"] != op["proposal_version"]):
            errors = ["Evaluation does not answer this request"]
        if errors:
            await self._failed(op_id, f"invalid Evaluation: {errors[:2]}", permanent=True)
            return
        ops = await self.lifecycle.record_evaluation(op_id, evaluation, task.id, task.context_id)
        await self.enqueue_all(ops)

    async def _failed(self, op_id: str, error: str, permanent: bool):
        log.warning("dispatch %s failed: %s", op_id, error)
        delay = await self.lifecycle.record_delivery_failure(op_id, error, permanent)
        if delay is not None:
            await self.enqueue(op_id, delay)


def status_text(task) -> str:
    parts = task.status.message.parts if task.status.HasField("message") else []
    return " ".join(p.text for p in parts if p.text)[:200]
