"""Outbox dispatcher: delivers EvaluateProposal and planner RequestContext messages over A2A, runs planner
steps, and fires join deadlines.

Each run handles one outbox record for one bounded step (send, check the task once, or one planner
call) and schedules the next step through the task queue. Records are durable in Firestore, so a
restarted coordinator resumes them with `sweep()`. A planner model call runs outside any transaction;
`Lifecycle.record_draft` then checks that the group still waits for that draft before writing.
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from a2a.types import TaskState
from google.cloud.firestore import AsyncClient, AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, answer_from
from coordinator.app import planner
from coordinator.app.lifecycle import TERMINAL_STATES, Lifecycle, now
from coordinator.app.model_client import CoordinatorModel, ModelError
from coordinator.app.schemas import validation_errors

log = logging.getLogger(__name__)

LEASE = timedelta(seconds=30)
DRAFT_SECONDS = 540  # two routes, two attempts, two turns, plus persistence
DRAFT_LEASE = timedelta(seconds=DRAFT_SECONDS + 30)
POLL_SECONDS = 2.0
MAX_POLLS = 90
WAITING_STATES = (TaskState.TASK_STATE_SUBMITTED, TaskState.TASK_STATE_WORKING)


class Dispatcher:
    def __init__(self, db: AsyncClient, lifecycle: Lifecycle, a2a: A2AParticipantClient, model: CoordinatorModel):
        self.db = db
        self.lifecycle = lifecycle
        self.a2a = a2a
        self.model = model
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
            lease = DRAFT_LEASE if op["purpose"] == "draft" else LEASE
            tx.update(ref, {"lease_until": now() + lease, "claimed_at": now()})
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
        if op["purpose"] == "deadline":
            if op["not_before"] > now():
                await ref.update({"lease_until": None})
                await self.enqueue(op_id, (op["not_before"] - now()).total_seconds() + 0.5)
            else:
                await self.lifecycle.record_deadline(op_id)
            return
        if op["purpose"] in ("draft", "ask"):
            if group["state"] != "Revising" or op["draft_key"] != group.get("draft_key"):
                await ref.update({"status": "superseded", "lease_until": None})
                return
            if op["purpose"] == "draft":
                try:
                    await asyncio.wait_for(self._draft(op_id, group), timeout=DRAFT_SECONDS)
                except TimeoutError:
                    await self._failed(op_id, "planner time limit reached", permanent=False)
            else:
                await self._ask(op_id, op, group)
            return
        if op["proposal_id"] != group.get("current_proposal_id") or group["state"] not in ("Evaluating", "AwaitingOwners"):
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
                "proposal_version": proposal["version"], "purpose": op["purpose"], "domain": group["domain"],
                "group_purpose": f"{group['domain_title']}: {group['title']}", "fields": group["proposal_fields"],
                "terms": proposal["terms"]}

    async def _history(self, group: dict) -> tuple[list[dict], list[dict]]:
        """This request's earlier versions (terms, per-member verdicts and reason categories, declines) and the
        answers to the planner's own asks."""
        ref = self.lifecycle.group_ref(group["id"])
        owners = {m["agent_id"]: m["owner_id"] for m in group["members"]}
        evaluations = [s.to_dict() for s in await ref.collection("evaluations").get()]
        decisions = [s.to_dict() for s in await ref.collection("decisions").get()]
        versions = []
        for snap in await ref.collection("proposals").order_by("version").get():
            p = snap.to_dict()
            if p.get("request_revision") != group["request_revision"]:
                continue
            latest = {}
            for e in sorted((e for e in evaluations if e["proposal_id"] == p["id"] and not e.get("late")),
                            key=lambda e: e["purpose"] == "recheck"):
                latest[e["agent_id"]] = e  # a freshness check replaces the first evaluation
            versions.append({"version": p["version"], "terms": p["terms"], "outcome": p["status"],
                             "evaluations": [{"member": owners[a], "verdict": e["verdict"], "reasons": e["reasons"]}
                                             for a, e in latest.items()],
                             "declined_by": [d["owner_id"] for d in decisions
                                             if d["proposal_id"] == p["id"] and d["decision"] == "reject"]})
        context = sorted((s.to_dict() for s in await ref.collection("planner_context").get()), key=lambda c: c["at"])
        return versions, [c for c in context if c["request_revision"] == group["request_revision"]]

    async def _draft(self, op_id: str, group: dict):
        versions, context = await self._history(group)
        stop = planner.deterministic_stop(group, versions)
        if stop:
            await self.enqueue_all(await self.lifecycle.record_draft(op_id, {"action": "stop", "reason": stop}))
            return
        tried = [v["terms"] for v in versions]
        asked = [c for c in context if c.get("draft_round") == group["round"]]
        busy = planner.unasked_busy(group, versions, context)
        if busy and len(asked) < planner.MAX_ASKS:
            result = {"action": "ask", "asks": [{"member": member, "item": "availability"}
                                                  for member in busy[:planner.MAX_ASKS - len(asked)]]}
            await self.enqueue_all(await self.lifecycle.record_draft(op_id, result))
            return
        messages = planner.messages(group, versions, context, now())
        schema = planner.output_schema(group)
        result = None
        for _ in range(2):  # one corrective turn
            try:
                answer = await self.model.complete_json(messages, schema, {"group_id": group["id"], "op_id": op_id})
            except ModelError as exc:
                await self._failed(op_id, f"planner model unavailable ({exc.cause})", permanent=False)
                return
            output, errors = planner.parse(answer.text)
            errors = errors or planner.output_errors(group, output, tried, asked,
                                                     bool(planner.open_times(group, versions, context)),
                                                     planner.unasked_busy(group, versions, context),
                                                     planner.untried_choices(group, versions))
            if not errors:
                result = planner.clean(output)
                break
            log.info("planner output for %s rejected: %s", op_id, errors)
            messages = messages + [{"role": "assistant", "content": answer.text},
                                   {"role": "user", "content": "That answer was rejected: " + "; ".join(errors[:6])
                                                               + ". Answer again with one corrected JSON object."}]
        result = result or {"action": "invalid", "reason": "Could not draft a valid plan"}
        if result["action"] == "stop":
            result["reason"] = planner.unresolved_reason(group, versions)
        await self.enqueue_all(await self.lifecycle.record_draft(op_id, result))

    async def _ask(self, op_id: str, op: dict, group: dict):
        """A planner RequestContext over A2A; availability covers the request's earliest to latest time."""
        ask = op["ask"]
        message_id = str(uuid.uuid4())
        message = {"schema_version": "1", "message_id": message_id, "group_id": group["id"], "type": "RequestContext",
                   "correlation_id": message_id, "item": ask["item"]}
        if ask["item"] == "availability":
            roles = {f.get("role"): f["name"] for f in group["request_fields"] if f.get("role")}
            values = group["request"]["values"]
            message.update(window_start=values[roles["window_earliest"]], window_end=values[roles["window_latest"]])
        else:
            message["field"] = ask["field"]
        agent = (await self.db.collection("agents").document(op["agent_id"]).get()).to_dict()
        outcome = {"status": "unavailable", "draft_round": group["round"]}
        try:
            task = await self.a2a.send(agent, message, wait=True)
        except AgentUnavailable:
            task = None
        if task and task.status.state == TaskState.TASK_STATE_COMPLETED:
            answer = answer_from(task)
            if answer and not validation_errors("context-answer.schema.json", answer) \
                    and answer["correlation_id"] == message_id:
                outcome.update(status="answered", **{k: answer[k] for k in ("busy", "limits") if k in answer})
        elif task and task.status.state == TaskState.TASK_STATE_REJECTED:
            outcome["status"] = "refused"
        await self.enqueue_all(await self.lifecycle.record_ask(op_id, outcome))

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
