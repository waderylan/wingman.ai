"""Outbox dispatcher: delivers EvaluateProposal, planner RequestContext and PlanAgreed messages over A2A, runs
planner steps, and fires join deadlines.

Each run handles one outbox record for one bounded step (send, check the task once, or one planner
call) and schedules the next step through the task queue. Records are durable in Firestore, so a
restarted coordinator resumes them with `sweep()`. A planner model call runs outside any transaction;
`Lifecycle.record_draft` then checks that the group still waits for that draft before writing.
"""

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta

from a2a.types import TaskState
from google.cloud.firestore import AsyncClient, AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, TaskNotFound, answer_from, reply_text
from coordinator.app import planner
from coordinator.app.lifecycle import LIMITS, PLANNING_LIMITS, TERMINAL_STATES, Conflict, Lifecycle, now
from coordinator.app.model_client import CoordinatorModel, ModelError
from schemas.validation import schema, validation_errors
from schemas.json_text import last_json_object
from schemas.proposals import aware_time
from schemas.proposals import domains, with_free_costs
from schemas.research import research_criteria, prepare_research
from shared.web_search import Tavily, SearchUnavailable, discover_options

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
        if hasattr(model, "set_attempt_accounting"):
            model.set_attempt_accounting(lifecycle.admit_model_attempt, lifecycle.finish_model_attempt)
        self.enqueue = None  # set by the task queue: async enqueue(op_id, delay_seconds)
        self.keep_replies = False  # set from COORDINATOR_INSPECT: keep a text answer's raw text for the inspector
        self._clock_enqueued = set()

    async def enqueue_all(self, op_ids: list[str]):
        for op_id in op_ids:
            await self.enqueue(op_id, 0.0)
        for op_id in op_ids:
            op = (await self.db.collection("outbox").document(op_id).get()).to_dict()
            group = (await self.lifecycle.group_ref(op["group_id"]).get()).to_dict() if op else None
            clock = group.get("planning_deadline_id") if group else None
            if clock and clock not in self._clock_enqueued:
                deadline = (await self.db.collection("outbox").document(clock).get()).to_dict()
                await self.enqueue(clock, max(0, (deadline["not_before"] - now()).total_seconds()) + 0.5)
                self._clock_enqueued.add(clock)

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
            group_snap = await self.lifecycle.group_ref(op["group_id"]).get(transaction=tx)
            group = group_snap.to_dict() if group_snap.exists else None
            attempts = []
            if op["purpose"] == "draft" and op.get("claim_generation", 0):
                attempts = await self.db.collection("model_calls").where(
                    filter=FieldFilter("op_id", "==", op_id)).get(transaction=tx)
            if group and op["purpose"] != "deadline":
                active = group.get("planning_budget", {}).get("active_seconds", 0)
                if group.get("planning_active_since"):
                    active += (now() - group["planning_active_since"]).total_seconds()
                if active >= group.get("planning_limits", PLANNING_LIMITS)["active_seconds"] and group["state"] not in TERMINAL_STATES:
                    self.lifecycle._blocked(tx, group, "Planning ran out of time.")
                    self.lifecycle._save_group(tx, group)
                    tx.update(ref, {"status": "superseded", "lease_until": None})
                    return None, None
            lease = DRAFT_LEASE if op["purpose"] == "draft" else LEASE
            op["claim_generation"] = op.get("claim_generation", 0) + 1
            for attempt in attempts:
                record = attempt.to_dict()
                if record.get("status") == "intent" and not record.get("budget_finished"):
                    tx.set(attempt.reference, {"status": "unknown", "superseded": True,
                                               "outcome_unknown": True, "lease_expired_at": now()}, merge=True)
            tx.update(ref, {"lease_until": now() + lease, "claimed_at": now(),
                            "claim_generation": op["claim_generation"]})
            if op.get("step_id"):
                tx.set(self.lifecycle.group_ref(op["group_id"]).collection("planning_steps").document(op["step_id"]),
                       {"claim_generation": op["claim_generation"], "claimed_at": now()}, merge=True)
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
        except Conflict:
            await self._update_op(op_id, op, {"status": "superseded", "lease_until": None})
        except Exception:
            log.exception("dispatch %s encountered an execution error", op_id)
            if op["purpose"] == "agreed":
                await self._notice_failed(op_id, op, "notice could not complete", permanent=False)
            else:
                await self._failed(op_id, "A planning step could not complete", permanent=False, op=op)

    async def _update_op(self, op_id, op, changes):
        @async_transactional
        async def run(tx):
            ref = self.db.collection("outbox").document(op_id)
            current = (await ref.get(transaction=tx)).to_dict()
            if current and self.lifecycle._fenced(current, op.get("claim_generation")):
                tx.update(ref, changes)
                return True
            return False
        return await run(self.db.transaction())

    async def _save_message(self, op_id, op, message):
        @async_transactional
        async def run(tx):
            ref = self.db.collection("outbox").document(op_id)
            current = (await ref.get(transaction=tx)).to_dict()
            group = (await self.lifecycle.group_ref(op["group_id"]).get(transaction=tx)).to_dict()
            if not current or not self.lifecycle._fenced(current, op.get("claim_generation")):
                return None
            if op["purpose"] == "ask":
                member = next((m for m in group["members"] if m["agent_id"] == op["agent_id"]), None)
                allowed = (group["state"] == "Revising" and op["draft_key"] == group.get("draft_key") and
                           member and member.get("joined") and planner.share(op["ask"]) in member.get("shares", []))
            else:
                member = next((m for m in group["members"] if m["agent_id"] == op["agent_id"]), None)
                allowed = (member and member.get("joined") and not member.get("withdrawn") and
                           op["proposal_id"] == group.get("current_proposal_id") and
                           group["state"] in ("Evaluating", "AwaitingOwners") and
                           (op["purpose"] == "recheck") == bool(group.get("rechecking")))
            if not allowed:
                tx.update(ref, {"status": "superseded", "lease_until": None})
                return None
            if not self.lifecycle._work_allowed(tx, group):
                tx.update(ref, {"status": "superseded", "lease_until": None})
                self.lifecycle._save_group(tx, group)
                return None
            saved = current.get("outbound_message") or message
            tx.update(ref, {"outbound_message": saved, "message_id": saved["message_id"]})
            return saved
        saved = await run(self.db.transaction())
        if saved is None:
            raise Conflict("operation changed before send")
        op.update(outbound_message=saved, message_id=saved["message_id"])
        return saved

    async def _step(self, op_id: str, op: dict):
        ref = self.db.collection("outbox").document(op_id)
        group = (await self.lifecycle.group_ref(op["group_id"]).get()).to_dict()
        if op["purpose"] == "deadline":
            if op["not_before"] > now():
                await self._update_op(op_id, op, {"lease_until": None})
                await self.enqueue(op_id, (op["not_before"] - now()).total_seconds() + 0.5)
            else:
                delay = await self.lifecycle.record_deadline(op_id, op["claim_generation"])
                if delay:
                    await self.enqueue(op_id, delay + 0.5)
            return
        if op["purpose"] == "agreed":
            await self._notify(op_id, op, group)
            return
        if op["purpose"] == "verify":
            await self.enqueue_all(await self.lifecycle.record_verification(op_id, op["claim_generation"]))
            return
        if op["purpose"] in ("draft", "ask"):
            if group["state"] != "Revising" or op["draft_key"] != group.get("draft_key"):
                await self._update_op(op_id, op, {"status": "superseded", "lease_until": None})
                return
            if op["purpose"] == "draft":
                try:
                    await asyncio.wait_for(self._draft(op_id, group, op), timeout=DRAFT_SECONDS)
                except TimeoutError:
                    await self._failed(op_id, "planner time limit reached", permanent=False, op=op)
            else:
                await self._ask(op_id, op, group)
            return
        if op["proposal_id"] != group.get("current_proposal_id") or group["state"] not in ("Evaluating", "AwaitingOwners"):
            await self._update_op(op_id, op, {"status": "superseded", "lease_until": None})
            return
        agent = (await self.db.collection("agents").document(op["agent_id"]).get()).to_dict()
        try:
            if not op["task_id"]:
                message = await self._save_message(op_id, op, await self._message(group, op))
                task = await self.a2a.send(agent, message)
                op.update(task_id=task.id, message_id=message["message_id"])
                if not await self._update_op(op_id, op, {"task_id": task.id, "context_id": task.context_id,
                                                        "message_id": message["message_id"]}):
                    return
                log.info("sent %s to %s as A2A task %s", op_id, op["agent_id"], task.id)
            else:
                task = await self.a2a.get_task(agent, op["task_id"])
        except TaskNotFound as exc:
            log.warning("dispatch %s: %s", op_id, exc)
            await self._failed(op_id, "agent task not found", permanent=False, op=op, missing_task=True)
            return
        except AgentUnavailable as exc:
            log.warning("dispatch %s: %s", op_id, exc)
            await self._failed(op_id, "agent unavailable", permanent=False, op=op)
            return
        state = task.status.state
        if state == TaskState.TASK_STATE_COMPLETED:
            await self._completed(op_id, op, task)
        elif state == TaskState.TASK_STATE_REJECTED:
            await self._failed(op_id, task_failure(task), permanent=True, op=op)
        elif state in WAITING_STATES and op["polls"] < MAX_POLLS:
            await self._update_op(op_id, op, {"polls": op["polls"] + 1, "lease_until": None})
            await self.enqueue(op_id, POLL_SECONDS)
        else:
            await self._update_op(op_id, op, {"task_id": None})
            await self._failed(op_id, task_failure(task), permanent=False, op=op)

    async def _message(self, group: dict, op: dict) -> dict:
        proposal = (await self.lifecycle.group_ref(group["id"]).collection("proposals")
                    .document(op["proposal_id"]).get()).to_dict()
        message_id = str(uuid.uuid4())
        purpose = {k: group["request"][k] for k in ("title", "values", "details") if k in group["request"]}
        purpose["members"] = [{"owner_id": member["owner_id"], "name": member["name"]}
                              for member in sorted(group["members"], key=lambda m: m["owner_id"])
                              if not member.get("withdrawn")]
        return {"schema_version": "1", "message_id": message_id, "group_id": group["id"],
                "type": "EvaluateProposal", "correlation_id": message_id, "proposal_id": proposal["id"],
                "proposal_version": proposal["version"], "purpose": op["purpose"], "domain": group["domain"],
                "group_purpose": json.dumps(purpose, ensure_ascii=False),
                "fields": group["proposal_fields"],
                "terms": proposal["terms"]}

    async def _notify(self, op_id: str, op: dict, group: dict):
        """Sends one PlanAgreed to a member's agent. Best effort: its outcome changes only this outbox record,
        never the group."""
        if group["state"] != "Agreed" or op["proposal_id"] != group.get("current_proposal_id"):
            await self._update_op(op_id, op, {"status": "superseded", "lease_until": None})
            return
        agent = (await self.db.collection("agents").document(op["agent_id"]).get()).to_dict()
        try:
            if not op["task_id"]:
                message = op.get("outbound_message")
                if not message:
                    proposal = (await self.lifecycle.group_ref(group["id"]).collection("proposals")
                                .document(op["proposal_id"]).get()).to_dict()
                    message_id = str(uuid.uuid4())
                    message = {"schema_version": "1", "message_id": message_id, "group_id": group["id"],
                               "type": "PlanAgreed", "correlation_id": message_id, "proposal_id": proposal["id"],
                               "proposal_version": proposal["version"], "title": group["title"],
                               "fields": group["proposal_fields"], "terms": proposal["terms"]}
                    if not await self._update_op(op_id, op, {"outbound_message": message, "message_id": message_id}):
                        return
                    op.update(outbound_message=message, message_id=message_id)
                task = await self.a2a.send(agent, message)
                op.update(task_id=task.id)
                if not await self._update_op(op_id, op, {"task_id": task.id, "context_id": task.context_id}):
                    return
            else:
                task = await self.a2a.get_task(agent, op["task_id"])
        except TaskNotFound:
            await self._notice_failed(op_id, op, "agent task not found", permanent=False, changes={"task_id": None})
            return
        except AgentUnavailable:
            await self._notice_failed(op_id, op, "agent unavailable", permanent=False)
            return
        state = task.status.state
        if state == TaskState.TASK_STATE_COMPLETED:
            await self._update_op(op_id, op, {"status": "done", "lease_until": None})
        elif state == TaskState.TASK_STATE_REJECTED:
            await self._notice_failed(op_id, op, task_failure(task), permanent=True)
        elif state in WAITING_STATES and op["polls"] < MAX_POLLS:
            await self._update_op(op_id, op, {"polls": op["polls"] + 1, "lease_until": None})
            await self.enqueue(op_id, POLL_SECONDS)
        else:
            await self._notice_failed(op_id, op, "agent could not answer", permanent=False, changes={"task_id": None})

    async def _notice_failed(self, op_id: str, op: dict, error: str, permanent: bool, changes: dict | None = None):
        """Records a failed PlanAgreed on its outbox record only, with a fixed reason, and retries within the
        delivery limit with the same message."""
        attempts = op["attempts"] + 1
        gave_up = permanent or attempts >= LIMITS["max_delivery_attempts"]
        log.warning("notice %s failed: %s", op_id, error)
        saved = await self._update_op(op_id, op, {"status": "failed" if gave_up else "pending", "attempts": attempts,
                                                  "polls": 0, "lease_until": None, "last_error": error, **(changes or {})})
        if saved and not gave_up:
            await self.enqueue(op_id, 10.0 * 3 ** (attempts - 1))

    async def _history(self, group: dict) -> tuple[list[dict], list[dict]]:
        """This request's earlier versions (terms, per-member verdicts and reason categories, declines) and the
        answers to the planner's own asks."""
        ref = self.lifecycle.group_ref(group["id"])
        owners = {m["agent_id"]: m["owner_id"] for m in group["members"] if m["required"] and not m.get("withdrawn")}
        active = set(owners.values())
        evaluations = [s.to_dict() for s in await ref.collection("evaluations").get()]
        decisions = [s.to_dict() for s in await ref.collection("decisions").get()]
        versions = []
        for snap in await ref.collection("proposals").order_by("version").get():
            p = snap.to_dict()
            if p.get("request_revision") != group["request_revision"]:
                continue
            latest = {}
            for e in sorted((e for e in evaluations if e["proposal_id"] == p["id"] and not e.get("late")
                             and e["agent_id"] in owners),
                            key=lambda e: e["purpose"] == "recheck"):
                latest[e["agent_id"]] = e  # a freshness check replaces the first evaluation
            versions.append({"version": p["version"], "terms": p["terms"], "outcome": p["status"],
                             "evaluations": [{"member": owners[a], "verdict": e["verdict"], "reasons": e["reasons"]}
                                             for a, e in latest.items()],
                             "declined_by": [d["owner_id"] for d in decisions
                                             if d["proposal_id"] == p["id"] and d["decision"] == "reject"
                                             and d["owner_id"] in active],
                             "declines": [{"member": d["owner_id"], "reason": d["reason"]} for d in decisions
                                          if d["proposal_id"] == p["id"] and d.get("reason") and d["owner_id"] in active]})
        context = sorted((s.to_dict() for s in await ref.collection("planner_context").get()), key=lambda c: c["at"])
        return versions, [c for c in context if c["member"] in active and c["request_revision"] == group["request_revision"] and
                          (c.get("status") == "refused" or (not c.get("stale") and
                          (not group.get("member_context_revisions", {}).get(c["member"]) or
                           c.get("context_revision") == group["member_context_revisions"][c["member"]])))]

    async def _draft(self, op_id: str, group: dict, op: dict | None = None):
        op = op or (await self.db.collection("outbox").document(op_id).get()).to_dict()
        if group["request"].get("web_search") and op.get("stage") not in ("binding", "membership"):
            try:
                group = await self._research(op_id, group, op)
            except (SearchUnavailable, ModelError, ValueError):
                await self._failed(op_id, "Public search could not complete; your request is saved", permanent=False, op=op)
                return
            if group is None:
                return
        await self._strategy_draft(op_id, op, group)

    async def _research(self, op_id, group, op):
        domain = domains()[group["domain"]]
        request = prepare_research(domain, group["request"])
        criteria = research_criteria(domain, request)
        if not criteria:
            field = domain["research"]["choices_field"]
            if field and request["values"].get(field):
                return group
            raise SearchUnavailable("The search needs an area or topic")
        key = hashlib.sha256(json.dumps([group["request_revision"], criteria], sort_keys=True).encode()).hexdigest()[:24]
        if key in group.get("research_keys", []):
            return group
        ref = self.lifecycle.group_ref(group["id"]).collection("research_calls")
        records = sorted((s.to_dict() for s in await ref.get()), key=lambda r: r["retrieved_at"])
        cached = {r["id"]: r for r in records}
        async def save(record):
            await ref.document(record["attempt_id"]).set(record)
        search = Tavily(cached=cached, save=save,
                        authorize=lambda: self.lifecycle.research_authorized(group["id"], op={**op, "id": op_id}))
        correction_turn = 0
        async def complete_json(messages, schema):
            nonlocal correction_turn
            purpose = {**self._model_purpose(op_id, op, group, "research"), "correction_turn": correction_turn}
            correction_turn += 1
            answer = await self.model.complete_json(messages, schema, purpose)
            return json.loads(answer.text)
        result = await discover_options(search, domain, request, complete_json)
        if domain["research"]["choices_field"] and not result["choices"]:
            await self.enqueue_all(await self.lifecycle.record_draft(op_id, {
                "action": "stop", "reason": result["question"] or "No options turned up. What should change about the search?"},
                op.get("claim_generation")))
            return None
        saved = await self.lifecycle.record_research(op_id, op.get("claim_generation"), key, result)
        return saved

    @staticmethod
    def _model_purpose(op_id, op, group, purpose):
        return {"group_id": group["id"], "op_id": op_id, "request_revision": group["request_revision"],
                "planning_revision": op.get("planning_revision", 0), "claim_generation": op.get("claim_generation", 0),
                "purpose": purpose, "strategy_id": op.get("strategy_id"), "step_id": op.get("step_id")}

    async def _record_rejection(self, op_id, purpose, correction_turn, errors):
        """Keeps the planner's rejected-answer reasons on that answer's model call record."""
        calls = [(s.reference, s.to_dict()) for s in
                 await self.db.collection("model_calls").where(filter=FieldFilter("op_id", "==", op_id)).get()]
        calls = [(ref, call) for ref, call in calls if call.get("purpose") == purpose
                 and call.get("correction_turn") == correction_turn and call.get("status") == "completed"]
        if calls:
            ref, _ = max(calls, key=lambda pair: pair[1]["at"])
            await ref.set({"rejected": errors}, merge=True)

    async def _strategy_draft(self, op_id, op, group):
        if op.get("stage") == "membership":
            await self._membership_check(op_id, op, group)
            return
        from coordinator.app import planning
        versions, context = await self._history(group)
        generation = op["claim_generation"]
        async def finish(result):
            await self.enqueue_all(await self.lifecycle.record_draft(op_id, result, generation))
        stop = planner.deterministic_stop(group, versions, context)
        if stop:
            await finish({"action": "stop", "reason": stop})
            return
        if op.get("stage") == "binding":
            strategy = (await self.lifecycle.group_ref(group["id"]).collection("strategies")
                        .document(op["strategy_id"]).get()).to_dict()
            if planning.binding_dependency_errors(group, strategy, context):
                await self.enqueue_all(await self.lifecycle.invalidate_strategy(op_id, generation, "dependency_expired"))
                return
            # Dependencies must still be answered under the current request and sharing publication.
            for prior in strategy["steps"][:op["step_index"]]:
                if prior["action"] == "ask" and not any(c.get("status") == "answered" and
                        c.get("strategy_id") == strategy["id"] and c["member"] == prior["ask"]["member"] and
                        c["item"] == prior["ask"]["item"] and c.get("field") == prior["ask"].get("field") for c in context):
                    await self.enqueue_all(await self.lifecycle.invalidate_strategy(op_id, generation, "dependency_expired"))
                    return
            conflicts = planning.binding_conflicts(group, strategy, versions)
            if conflicts:
                await self.enqueue_all(await self.lifecycle.invalidate_strategy(
                    op_id, generation, "binding_mismatch", conflicts))
                return
            messages = planning.binding_messages(group, strategy, versions, context, now())
            schema = planning.binding_schema(group)
            validate = lambda output: planning.binding_errors(group, output, strategy, versions, context)
            purpose = "binding"
        else:
            asked = [c for c in context if c.get("draft_round") == group["round"]]
            busy = [m for m in planner.unasked_busy(group, versions, context) if not any(
                c["member"] == m and c["item"] == "availability" and c.get("status") == "refused" for c in context)]
            consumed = max(len(asked), group.get("asks_this_round", 0))
            if busy and consumed < planner.MAX_ASKS:
                await finish({"action": "ask", "asks": [{"member": member, "item": "availability"}
                              for member in busy[:planner.MAX_ASKS - consumed]]})
                return
            previous = None
            if group.get("previous_strategy_id"):
                previous = (await self.lifecycle.group_ref(group["id"]).collection("strategies")
                            .document(group["previous_strategy_id"]).get()).to_dict()
            trigger = group.get("planning_trigger")
            messages = planning.strategy_messages(group, versions, context, now(), previous, trigger)
            schema = planning.strategy_schema(group, versions, context)
            validate = lambda output: planning.strategy_errors(group, output, versions, context, previous, trigger)
            purpose = "synthesis"
        output = None
        last_conflict = None
        for correction_turn in range(2):
            try:
                answer = await self.model.complete_json(messages, schema,
                    {**self._model_purpose(op_id, op, group, purpose), "correction_turn": correction_turn})
            except ModelError as exc:
                await self._failed(op_id, f"planner model unavailable ({exc.cause})", permanent=False, op=op)
                return
            output, errors = planner.parse(answer.text)
            if purpose == "binding" and not errors and isinstance(output.get("terms"), dict):
                output["terms"] = with_free_costs(group["proposal_fields"], output["terms"])
            errors = errors or validate(output)
            if not errors and purpose == "binding":
                from coordinator.app.consistency import allows_proposal, check_public_plan
                async def complete_check(messages, schema, attempt):
                    checked = await self.model.complete_json(messages, schema,
                        {**self._model_purpose(op_id, op, group, "public_consistency"),
                         "binding_turn": correction_turn, "correction_turn": attempt})
                    return json.loads(checked.text)
                check = await check_public_plan(domains()[group["domain"]], group["request"], output["terms"], complete_check,
                                                members=group["members"])
                await self.lifecycle.record_public_check(op_id, generation, output["terms"], check)
                if check["status"] == "uncertain" and not allows_proposal(check, group["proposal_fields"], output["terms"]):
                    from schemas.proposals import unresolved_fields
                    await finish({"action": "stop", "reason": check["question"],
                                  "unknown_fields": unresolved_fields(group["proposal_fields"], output["terms"])})
                    return
                elif check["status"] == "conflict":
                    last_conflict = check
                    errors = ["Public requirements conflict: " + json.dumps(check, ensure_ascii=False)]
            if not errors:
                break
            await self._record_rejection(op_id, purpose, correction_turn, errors[:6])
            messages += [{"role": "assistant", "content": answer.text}, {"role": "user", "content":
                         "Rejected: " + "; ".join(errors[:6]) + ". Return one corrected JSON object."}]
            output = None
        if not output:
            await finish({"action": "stop", "reason": last_conflict["reason"]} if last_conflict
                         else {"action": "invalid", "errors": errors})
        elif output["action"] == "stop":
            await finish({"action": "stop", "reason": planner.unresolved_reason(group, versions)})
        elif purpose == "synthesis":
            await self.enqueue_all(await self.lifecycle.record_strategy(op_id, output, generation))
        else:
            result = planner.clean(output)
            result["choice_skips"] = planning.binding_choice_skips(group, output, strategy, versions, context)
            await finish(result)

    async def _membership_check(self, op_id, op, group):
        from coordinator.app.consistency import check_public_plan
        proposal = (await self.lifecycle.group_ref(group["id"]).collection("proposals")
                    .document(group["current_proposal_id"]).get()).to_dict()
        async def complete(messages, schema, attempt):
            response = await self.model.complete_json(messages, schema,
                {**self._model_purpose(op_id, op, group, "public_consistency"), "correction_turn": attempt})
            return json.loads(response.text)
        check = await check_public_plan(domains()[group["domain"]], group["request"], proposal["terms"], complete,
                                        members=group["members"])
        await self.lifecycle.record_public_check(op_id, op["claim_generation"], proposal["terms"], check)
        await self.enqueue_all(await self.lifecycle.record_membership_check(op_id, op["claim_generation"], check))

    async def _ask(self, op_id: str, op: dict, group: dict):
        """A planner RequestContext over A2A; availability covers the request's earliest to latest time."""
        ask = op["ask"]
        member = next(m for m in group["members"] if m["agent_id"] == op["agent_id"])
        share = "availability" if ask["item"] == "availability" else "limit:" + ask["field"]
        if not member.get("joined") or share not in member.get("shares", []):
            await self.enqueue_all(await self.lifecycle.record_ask(op_id, {"status": "stale", "draft_round": group["round"]},
                                                                  op["claim_generation"]))
            return
        message_id = str(uuid.uuid4())
        message = {"schema_version": "1", "message_id": message_id, "group_id": group["id"], "type": "RequestContext",
                   "correlation_id": message_id, "item": ask["item"]}
        if ask["item"] == "availability":
            roles = {f.get("role"): f["name"] for f in group["request_fields"] if f.get("role")}
            values = group["request"]["values"]
            message.update(window_start=values[roles["window_earliest"]], window_end=values[roles["window_latest"]])
        else:
            message["field"] = ask["field"]
        message = await self._save_message(op_id, op, message)
        agent = (await self.db.collection("agents").document(op["agent_id"]).get()).to_dict()
        outcome = {"status": "unavailable", "draft_round": group["round"],
                   "a2a_task_id": op.get("task_id"), "a2a_context_id": op.get("context_id")}
        outcome.update({k: message[k] for k in ("window_start", "window_end") if k in message})
        outcome.update(request_message_id=message["message_id"], correlation_id=message["correlation_id"])
        try:
            if op.get("task_id"):
                task = await self.a2a.get_task(agent, op["task_id"])
            else:
                task = await self.a2a.send(agent, message, wait=True)
                if not await self._update_op(op_id, op, {"task_id": task.id, "context_id": task.context_id}):
                    return
        except AgentUnavailable as exc:
            if op["attempts"] + 1 < group["limits"]["max_delivery_attempts"]:
                await self._failed(op_id, "agent task not found" if isinstance(exc, TaskNotFound) else "agent unavailable",
                                   permanent=False, op=op, missing_task=isinstance(exc, TaskNotFound))
                return
            task = None
        if task and task.status.state == TaskState.TASK_STATE_COMPLETED:
            answer = answer_from(task)
            if context_answer_matches(message, answer):
                outcome.update(status="answered", message_id=answer["message_id"], response_message_id=answer["message_id"],
                               **{k: answer[k] for k in ("busy", "limits", "grant_revision", "context_revision") if k in answer})
        elif task and task.status.state == TaskState.TASK_STATE_REJECTED:
            outcome["status"] = "refused"
        elif task and task.status.state in WAITING_STATES and op["polls"] < MAX_POLLS:
            await self._update_op(op_id, op, {"polls": op["polls"] + 1, "lease_until": None})
            await self.enqueue(op_id, POLL_SECONDS)
            return
        if task:
            outcome.update(a2a_task_id=task.id, a2a_context_id=task.context_id)
        await self.enqueue_all(await self.lifecycle.record_ask(op_id, outcome, op["claim_generation"]))

    async def _completed(self, op_id: str, op: dict, task):
        evaluation, reply = answer_from(task), None
        if evaluation is not None:
            error = "invalid Evaluation" if validation_errors("evaluation.schema.json", evaluation) else None
            permanent = True
        elif (reply := reply_text(task)) is None:
            error, permanent = "no Evaluation artifact", True
        else:
            group = (await self.lifecycle.group_ref(op["group_id"]).get()).to_dict()
            member = next(m for m in group["members"] if m["agent_id"] == op["agent_id"])
            evaluation, error = evaluation_from_text(reply, op, [f["name"] for f in group["proposal_fields"]],
                                                     member.get("grant_revision", 1))
            permanent = False
        if not error and (evaluation["correlation_id"] != op["message_id"]
                          or evaluation["proposal_id"] != op["proposal_id"]
                          or evaluation["group_id"] != op["group_id"]
                          or evaluation["proposal_version"] != op["proposal_version"]):
            error = "Evaluation does not answer this request"
        if error:
            await self._failed(op_id, error, permanent=permanent, op=op, new_request=reply is not None)
            return
        ops = await self.lifecycle.record_evaluation(op_id, evaluation, task.id, task.context_id,
                                                     op["claim_generation"], reply if self.keep_replies else None)
        await self.enqueue_all(ops)

    async def _failed(self, op_id: str, error: str, permanent: bool, op: dict | None = None,
                      missing_task: bool = False, new_request: bool = False):
        log.warning("dispatch %s failed: %s", op_id, error)
        delay = await self.lifecycle.record_delivery_failure(op_id, error, permanent,
                                                              op.get("claim_generation") if op else None,
                                                              missing_task=missing_task, new_request=new_request)
        if delay is not None:
            await self.enqueue(op_id, delay)


CONTEXT_CHANGED = "personal context changed during evaluation"


def task_failure(task) -> str:
    """A fixed reason for a task that ended without an answer. The agent's own status text is never kept; it is
    only matched against the one phrase the group conversation explains."""
    if task.status.state == TaskState.TASK_STATE_REJECTED:
        return "agent refused the request"
    parts = task.status.message.parts if task.status.HasField("message") else []
    return CONTEXT_CHANGED if any(CONTEXT_CHANGED in p.text for p in parts) else "agent could not answer"


def evaluation_from_text(text: str, op: dict, field_names: list[str],
                         grant_revision: int) -> tuple[dict | None, str | None]:
    """The Evaluation for an agent's text answer, or a fixed reason it was rejected. The coordinator's own request
    supplies the envelope; only the verdict and each reason's category and proposal field are taken from the text.
    A field that is not a proposal field is dropped and its reason keeps its category."""
    answer = last_json_object(text)
    if answer is None:
        return None, "answer rejected: no JSON object"
    reasons = answer["reasons"] if isinstance(answer.get("reasons"), list) else []
    if not all(isinstance(reason, dict) for reason in reasons):
        return None, "answer rejected: reason not allowed"
    reasons = [{k: reason[k] for k in ("category", "field")
                if k in reason and (k == "category" or reason[k] in field_names)} for reason in reasons]
    content = {"verdict": answer.get("verdict"), "reasons": reasons}
    evaluation = {"schema_version": "1", "message_id": str(uuid.uuid4()), "group_id": op["group_id"],
                  "type": "Evaluation", "correlation_id": op["message_id"], "proposal_id": op["proposal_id"],
                  "proposal_version": op["proposal_version"], **content, "grant_revision": grant_revision,
                  "context_revision": hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:16]}
    if not validation_errors("evaluation.schema.json", evaluation):
        return evaluation, None
    properties = schema("evaluation.schema.json")["properties"]
    if content["verdict"] not in properties["verdict"]["enum"]:
        return None, "answer rejected: verdict not allowed"
    if len(reasons) > properties["reasons"]["maxItems"]:
        return None, "answer rejected: too many reasons"
    return None, "answer rejected: reason not allowed"


def context_answer_matches(message: dict, answer: dict | None) -> bool:
    if not answer or validation_errors("context-answer.schema.json", answer):
        return False
    if (answer["correlation_id"] != message["message_id"] or answer["group_id"] != message["group_id"] or
            answer["item"] != message["item"] or answer.get("field") != message.get("field")):
        return False
    if message["item"] == "limit":
        return "limits" in answer and "busy" not in answer
    if "busy" not in answer or "limits" in answer:
        return False
    start, end = aware_time(message["window_start"]), aware_time(message["window_end"])
    if not start or not end:
        return False
    for busy in answer["busy"]:
        left, right = aware_time(busy["start"]), aware_time(busy["end"])
        if not left or not right or not start <= left < right <= end:
            return False
    return True
