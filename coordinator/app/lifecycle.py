"""Group coordination lifecycle (tech spec sections 11 and 12).

Every operation reads, decides, and writes in one Firestore transaction. A transition and
the outbox records for the work it creates are written together; the caller enqueues the
returned operation IDs after the transaction commits. Outbox purposes: `evaluate` and `recheck`
(EvaluateProposal over A2A), `draft` (one planner step), `ask` (a planner RequestContext over A2A),
`agreed` (a best-effort PlanAgreed notice over A2A) and `deadline` (the join timeout).
"""

import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone
from weakref import WeakValueDictionary

from coordinator.app import membership, planning_transactions, decisions, research_transactions, conversation_transactions
from coordinator.app.lifecycle_rules import (
    TERMINAL_STATES, REQUEST_KEYS, MAX_CONTEXT_REQUESTS_PER_HOUR, PLANNING_LIMITS, Conflict, RateLimited,
    terms_digest, Plan, _names, reevaluate, open_suggestion, CONTENTION_RETRIES,
)
from google.api_core.exceptions import Aborted
from google.cloud.firestore import AsyncClient, AsyncTransaction, SERVER_TIMESTAMP, async_transactional
from google.cloud.firestore_v1 import FieldFilter
from schemas.proposals import unresolved_fields


def now() -> datetime:
    return datetime.now(timezone.utc)


class Lifecycle:
    """Keep group transitions and their outgoing work atomic in Firestore.

    Public operations delegate to focused transaction modules. Shared helpers enforce current
    revisions and work claims; every operation returns work IDs to dispatch after commit.
    """

    @staticmethod
    def _now():
        return now()

    def __init__(self, db: AsyncClient):
        self.db = db
        self._group_locks = WeakValueDictionary()

    async def _serialized(self, group_id: str, transaction):
        """Runs one group's transaction after that group's others in this process, and again after a lock
        conflict with another process, so answers arriving together are all recorded rather than failing."""
        lock = self._group_locks.setdefault(group_id, asyncio.Lock())
        for attempt in range(CONTENTION_RETRIES + 1):
            try:
                async with lock:
                    return await transaction()
            except (Aborted, ValueError) as exc:
                if attempt == CONTENTION_RETRIES or not (isinstance(exc, Aborted) or isinstance(exc.__cause__, Aborted)):
                    raise
            await asyncio.sleep(0.5 + random.random())

    def group_ref(self, group_id: str):
        return self.db.collection("groups").document(group_id)

    @staticmethod
    def _fenced(op: dict, claim_generation: int | None) -> bool:
        return op.get("status") == "pending" and (claim_generation is None or
            op.get("claim_generation", 0) == claim_generation)

    @staticmethod
    def _planning_current(group: dict, op: dict) -> bool:
        return (op.get("request_revision", group["request_revision"]) == group["request_revision"] and
                op.get("membership_revision", group.get("membership_revision", 0)) == group.get("membership_revision", 0) and
                op.get("planning_revision", 0) == group.get("planning_revision", 0) and
                (op.get("purpose") not in ("draft", "ask") or op.get("draft_key") == group.get("draft_key")) and
                (not op.get("strategy_id") or op["strategy_id"] == group.get("active_strategy_id")))

    def _invalidate_planning(self, tx, group, trigger):
        if trigger.get("type") != "request_change":
            used = group.get("strategy_replacements", 0)
            if used >= group.get("planning_limits", PLANNING_LIMITS)["replacements"]:
                self._blocked(tx, group, "Planning stopped after too many restarts.")
            else:
                group["strategy_replacements"] = used + 1
        group["planning_revision"] = group.get("planning_revision", 0) + 1
        if group.get("active_strategy_id"):
            group["previous_strategy_id"] = group["active_strategy_id"]
        group["active_strategy_id"] = None
        group["active_step"] = None
        group["planning_trigger"] = trigger
        if trigger.get("type") == "binding_mismatch":
            self._event(tx, group, "None of the options fit that change.", "planning",
                        strategy_id=group.get("previous_strategy_id"), step_id=trigger["id"], outcome="binding_mismatch")
        elif trigger.get("type") not in ("verification", "revision", "request_change"):
            self._event(tx, group, "Planning inputs changed", "planning", outcome="invalidated")

    def _blocked(self, tx, group, text):
        if group["state"] not in TERMINAL_STATES:
            self._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", text)],
                                       blocker=("planning_limit", text)))

    def _work_allowed(self, tx, group):
        elapsed = group.get("planning_budget", {}).get("active_seconds", 0)
        if group.get("planning_active_since"):
            elapsed += (now() - group["planning_active_since"]).total_seconds()
        if elapsed >= group.get("planning_limits", PLANNING_LIMITS)["active_seconds"]:
            self._blocked(tx, group, "Planning ran out of time.")
            return False
        return group["state"] not in TERMINAL_STATES

    async def admit_model_attempt(self, purpose: dict, metadata: dict) -> str:
        """Reserve one physical provider attempt before network I/O, including failed and stale work."""
        return await planning_transactions.admit_model_attempt(self, purpose, metadata)

    async def finish_model_attempt(self, attempt_id: str, result: dict):
        return await planning_transactions.finish_model_attempt(self, attempt_id, result)

    async def _load(self, tx: AsyncTransaction, group_id: str) -> tuple[dict, dict, dict, dict]:
        group_snap = await self.group_ref(group_id).get(transaction=tx)
        if not group_snap.exists:
            raise Conflict("no such group")
        group = group_snap.to_dict()
        evaluations, rechecks, decisions = {}, {}, {}
        active = {m["agent_id"] for m in group["members"] if m["required"] and not m.get("withdrawn")}
        owners = {m["owner_id"] for m in group["members"] if m["agent_id"] in active}
        proposal_id = group.get("current_proposal_id")
        if proposal_id:
            proposal = (await self.group_ref(group_id).collection("proposals").document(proposal_id)
                        .get(transaction=tx)).to_dict()
            group["unknown_fields"] = unresolved_fields(group["proposal_fields"], proposal["terms"])
            where = FieldFilter("proposal_id", "==", proposal_id)
            for snap in await self.group_ref(group_id).collection("evaluations").where(filter=where).get(transaction=tx):
                record = snap.to_dict()
                if not record.get("late") and record["agent_id"] in active:
                    (rechecks if record["purpose"] == "recheck" else evaluations)[record["agent_id"]] = record
            for snap in await self.group_ref(group_id).collection("decisions").where(filter=where).get(transaction=tx):
                if snap.get("owner_id") in owners:
                    decisions[snap.get("owner_id")] = snap.to_dict()
        return group, evaluations, rechecks, decisions

    def _event(self, tx: AsyncTransaction, group: dict, text: str, kind: str, **extra):
        group["event_seq"] = group.get("event_seq", 0) + 1
        ref = self.group_ref(group["id"]).collection("events").document(f"{group['event_seq']:06d}")
        tx.set(ref, {"seq": group["event_seq"], "at": now(), "kind": kind, "text": text, **extra})

    def _apply(self, tx: AsyncTransaction, group: dict, plan: Plan) -> list[str]:
        """Write a state transition and its outgoing work together in the caller's transaction."""
        if group["state"] == "Closed":
            return []
        if (group["state"] == "Blocked" and group.get("blocker_kind") == "planning_limit" and
                not any(target == "Closed" for _, target, _ in plan.transitions)):
            return []
        ops: list[str] = []
        for from_state, to_state, cause in plan.transitions:
            group["state"] = to_state
            self._event(tx, group, cause, "transition", from_state=from_state, to_state=to_state)
        proposals = self.group_ref(group["id"]).collection("proposals")
        if plan.new_terms or plan.draft:
            group["round"] += plan.counts_round and bool(group.get("current_proposal_id"))
        if plan.new_terms:
            group["planning_revision"] = group.get("planning_revision", 0) + 1
            old_id = group.get("current_proposal_id")
            if old_id:
                tx.update(proposals.document(old_id), {"status": "superseded"})
            version = group["current_version"] + 1
            proposal_id = f"{group['id']}-v{version}"
            terms = plan.new_terms["terms"]
            tx.set(proposals.document(proposal_id), {
                "id": proposal_id, "version": version, "terms": terms, "terms_digest": terms_digest(terms),
                "note": plan.new_terms.get("note", ""), "request_revision": group["request_revision"],
                "predecessor_id": old_id, "status": "current", "created_at": now(),
                "strategy_id": group.get("active_strategy_id")})
            group.update(current_proposal_id=proposal_id, current_version=version, rechecking=False, blocker=None,
                         blocker_kind=None, unknown_fields=unresolved_fields(group["proposal_fields"], terms))
            ops += self._evaluate_ops(tx, group, "evaluate")
        if plan.draft:
            group["asks_this_round"] = 0
            if group.get("active_strategy_id"):
                trigger = group.get("planning_trigger")
                self._invalidate_planning(tx, group, trigger if trigger and trigger.get("type") == "verification" else
                                          {"type": "revision", "proposal_id": group.get("current_proposal_id")})
            ops.append(self._draft_op(tx, group))
        if plan.recheck:
            group["rechecking"] = True
            self._event(tx, group, f"version {group['current_version']}: all required owners approved; "
                                   "checking the plan again", "recheck")
            ops += self._evaluate_ops(tx, group, "recheck")
        if plan.blocker:
            group["blocker_kind"], group["blocker"] = plan.blocker
        if plan.agreed:
            tx.update(proposals.document(group["current_proposal_id"]), {"status": "agreed", "agreed_at": now()})
            ops += [self._op(tx, f"{group['current_proposal_id']}.agreed.{m['agent_id']}", group, "agreed",
                             m["agent_id"], m["name"]) for m in group["members"] if not m.get("withdrawn")]
        return ops

    def _op(self, tx: AsyncTransaction, op_id: str, group: dict, purpose: str, agent_id: str, name: str, **extra):
        tx.set(self.db.collection("outbox").document(op_id), {
            "group_id": group["id"], "agent_id": agent_id, "name": name,
            "proposal_id": group.get("current_proposal_id"), "proposal_version": group["current_version"],
            "request_revision": group["request_revision"],
            "membership_revision": group.get("membership_revision", 0),
            "purpose": purpose, "status": "pending", "attempts": 0, "polls": 0, "task_id": None,
            "message_id": None, "outbound_message": None, "claim_generation": group.get("operation_generation", 0),
            "planning_revision": group.get("planning_revision", 0),
            "lease_until": None, "last_error": None, "created_at": now(), **extra})
        return op_id

    def _evaluate_ops(self, tx: AsyncTransaction, group: dict, purpose: str) -> list[str]:
        return [self._op(tx, f"{group['current_proposal_id']}.{purpose}.{m['agent_id']}", group, purpose,
                         m["agent_id"], m["name"]) for m in group["members"] if m["required"]]

    def _draft_op(self, tx: AsyncTransaction, group: dict, retry: dict | None = None) -> str:
        group["draft_seq"] = group.get("draft_seq", 0) + 1
        group["draft_key"] = f"r{group['request_revision']}.d{group['draft_seq']}"
        parameters = {"stage": "synthesis"}
        if retry and retry.get("strategy_id") == group.get("active_strategy_id") and retry.get("stage") == "binding":
            parameters.update(retry)
        return self._op(tx, f"{group['id']}.{group['draft_key']}.draft", group, "draft", "coordinator", "Planner",
                        draft_key=group["draft_key"], **parameters)

    @staticmethod
    def _planner_retry(op):
        return {key: op[key] for key in ("stage", "strategy_id", "step_id", "step_index") if key in op}

    def _deadline_op(self, tx: AsyncTransaction, group: dict) -> str:
        due = now() + timedelta(seconds=group["limits"]["join_timeout_seconds"])
        group["join_deadline_seq"] = group.get("join_deadline_seq", 0) + 1
        op_id = f"{group['id']}.r{group['request_revision']}.join.deadline"
        if group["join_deadline_seq"] > 1:
            op_id = f"{group['id']}.r{group['request_revision']}.members{group.get('membership_revision', 0)}.join{group['join_deadline_seq']}.deadline"
        return self._op(tx, op_id, group, "deadline",
                        "coordinator", "Join timeout", not_before=due,
                        membership_revision=group.get("membership_revision", 0),
                        join_deadline_seq=group["join_deadline_seq"])

    def _save_group(self, tx: AsyncTransaction, group: dict):
        active = group["state"] in ("Revising", "Evaluating") or (group["state"] == "AwaitingOwners" and group.get("rechecking"))
        if active and not group.get("planning_active_since"):
            group["planning_active_since"] = now()
            group["planning_clock_seq"] = group.get("planning_clock_seq", 0) + 1
            clock_id = f"{group['id']}.r{group['request_revision']}.clock{group['planning_clock_seq']}.deadline"
            used = group.get("planning_budget", {}).get("active_seconds", 0)
            duration = max(0, group.get("planning_limits", PLANNING_LIMITS)["active_seconds"] - used)
            group["planning_deadline_id"] = self._op(tx, clock_id, group, "deadline", "coordinator", "Planning timeout",
                                                     deadline_kind="planning", not_before=now() + timedelta(seconds=duration))
        elif not active and group.get("planning_active_since"):
            budget = group.setdefault("planning_budget", {"attempts": 0, "reserved_tokens": 0,
                                                         "charged_tokens": 0, "active_seconds": 0})
            budget["active_seconds"] += max(0, (now() - group["planning_active_since"]).total_seconds())
            group["planning_active_since"] = None
            group["planning_deadline_id"] = None
        group["revision"] = group.get("revision", 0) + 1
        group["updated_at"] = now()
        tx.set(self.group_ref(group["id"]), {**group, "sync_updated_at": SERVER_TIMESTAMP})

    def _member(self, group: dict, owner_id: str, required: bool = True) -> dict:
        member = next((m for m in group["members"] if m["owner_id"] == owner_id and (m["required"] or not required)),
                      None)
        if member is None:
            raise Conflict("You're not in this group")
        if member.get("withdrawn"):
            raise Conflict("You left this group")
        return member

    @staticmethod
    def _membership_proposal_current(group, proposal):
        return bool(proposal and proposal["id"] == group.get("current_proposal_id")
                    and proposal.get("request_revision") == group["request_revision"]
                    and proposal.get("status") in ("current", "agreed"))

    def _membership_work(self, tx, group, proposal):
        if group["state"] == "Closed":
            return []
        if not all(m["joined"] for m in group["members"] if m["required"]):
            group["state"] = "Gathering"
            return [self._deadline_op(tx, group)]
        group["state"] = "Revising"
        op_id = self._draft_op(tx, group)
        if self._membership_proposal_current(group, proposal):
            tx.update(self.db.collection("outbox").document(op_id), {"stage": "membership"})
        else:
            group.pop("membership_check_pending", None)
        return [op_id]

    async def change_member(self, group_id, owner_id, action, target_id, operation_id, conversation_generation=None):
        """Apply an authenticated member's invitation or the organizer's removal, once per chat operation."""
        return await membership.change_member(self, group_id, owner_id, action, target_id, operation_id,
                                              conversation_generation)

    async def record_membership_check(self, op_id, claim_generation, check):
        """Keep exact terms and approvals when current membership still satisfies the public request."""
        return await membership.record_membership_check(self, op_id, claim_generation, check)

    async def withdraw(self, group_id: str, owner_id: str):
        return await membership.withdraw(self, group_id, owner_id)

    async def creation_receipt(self, owner_id: str, operation_id: str, request: dict,
                               *, transaction=None) -> tuple[str, list[str]] | None:
        group_id = f"group-{terms_digest({'owner': owner_id, 'operation': operation_id})[:32]}"
        existing = (await self.group_ref(group_id).get(transaction=transaction)).to_dict()
        if not existing:
            return None
        if (not any(member["owner_id"] == owner_id and member["role"] == "organizer" for member in existing["members"])
                or existing.get("creation_request_digest") != terms_digest(request)):
            raise Conflict("This setup identifier already belongs to a different request")
        pending = await self.db.collection("outbox").where(
            filter=FieldFilter("group_id", "==", group_id)).get(transaction=transaction)
        return group_id, [snap.id for snap in pending if snap.to_dict()["status"] == "pending"]

    async def create(self, organizer: dict, request: dict, domain: dict, invitees: list[dict],
                     operation_id: str | None = None) -> tuple[str, list[str]]:
        """Creates a group from a validated request: Draft and start are one action, so it opens in Gathering.
`organizer` and each of `invitees` are {"id", "name", "agent_id"}."""
        return await membership.create(self, organizer, request, domain, invitees, operation_id)

    async def join(self, group_id: str, owner_id: str, operations: list[str]) -> list[str]:
        """A member's agent joins with the operations its owner's grant permits (names only; the grant stays
with the agent). Joining again updates the shared operations."""
        return await membership.join(self, group_id, owner_id, operations)

    async def record_deadline(self, op_id: str, claim_generation: int | None = None):
        return await membership.record_deadline(self, op_id, claim_generation)

    def _strategy_step(self, tx, group, strategy, index):
        step = strategy["steps"][index]
        step_id = f"{strategy['id']}.s{index}"
        if step["action"] == "verify":
            step_id += f".v{group['current_version']}"
        group["active_step"] = index
        purpose = {"propose": "draft", "ask": "ask", "verify": "verify"}[step["action"]]
        record = {
            "id": step_id, "strategy_id": strategy["id"], "step_index": index, "action": step["action"],
            "parameters": step, "dependency_ids": [f"{strategy['id']}.s{i}" for i in step["depends_on"]],
            "request_revision": group["request_revision"], "status": "pending", "created_at": now()}
        if step["action"] == "verify":
            record.update(proposal_id=group["current_proposal_id"], proposal_version=group["current_version"])
        tx.set(self.group_ref(group["id"]).collection("planning_steps").document(step_id), record)
        if purpose == "ask":
            group["asks_this_round"] = group.get("asks_this_round", 0) + 1
            group["pending_asks"] = [step_id]
        return self._op(tx, step_id, group, purpose,
                        next((m["agent_id"] for m in group["members"] if step.get("ask") and
                              m["owner_id"] == step["ask"]["member"]), "coordinator"),
                        next((m["name"] for m in group["members"] if step.get("ask") and
                              m["owner_id"] == step["ask"]["member"]), "Planner"),
                        strategy_id=strategy["id"], step_id=step_id, step_index=index,
                        stage="binding" if purpose == "draft" else purpose,
                        draft_key=group["draft_key"], ask=step.get("ask"))

    async def record_strategy(self, op_id: str, result: dict, claim_generation: int) -> list[str]:
        return await planning_transactions.record_strategy(self, op_id, result, claim_generation)

    async def invalidate_strategy(self, op_id: str, claim_generation: int, reason: str,
                                  conflicts: list[dict] | None = None) -> list[str]:
        return await planning_transactions.invalidate_strategy(self, op_id, claim_generation, reason, conflicts)

    async def record_verification(self, op_id: str, claim_generation: int) -> list[str]:
        return await planning_transactions.record_verification(self, op_id, claim_generation)

    async def record_public_check(self, op_id, generation, terms, result):
        return await planning_transactions.record_public_check(self, op_id, generation, terms, result)

    async def _has_public_check(self, tx, group, terms):
        from coordinator.app.consistency import allows_proposal, check_key
        from schemas.proposals import domains
        key = check_key(domains()[group["domain"]], group["request"], terms, members=group["members"])
        check = (await self.group_ref(group["id"]).collection("public_checks").document(key).get(transaction=tx)).to_dict()
        return bool(check and check["request_revision"] == group["request_revision"]
                    and allows_proposal(check, group["proposal_fields"], terms))

    async def record_draft(self, op_id: str, result: dict, claim_generation: int | None = None) -> list[str]:
        """Applies one planner step: a validated proposal, asks for shared context, or a stop."""
        return await planning_transactions.record_draft(self, op_id, result, claim_generation)

    async def record_ask(self, op_id: str, outcome: dict, claim_generation: int | None = None) -> list[str]:
        """Stores a planner ask's outcome for the next draft; when the round's asks are all done, drafts again."""
        return await planning_transactions.record_ask(self, op_id, outcome, claim_generation)

    async def record_evaluation(self, op_id: str, evaluation: dict, task_id: str, context_id: str,
                                claim_generation: int | None = None, reply_text: str | None = None) -> list[str]:
        return await decisions.record_evaluation(self, op_id, evaluation, task_id, context_id, claim_generation, reply_text)

    async def record_decision(self, group_id: str, owner_id: str, body: dict) -> list[str]:
        return await decisions.record_decision(self, group_id, owner_id, body)

    async def record_delivery_failure(self, op_id: str, error: str, permanent: bool,
                                      claim_generation: int | None = None,
                                      missing_task: bool = False, new_request: bool = False) -> float | None:
        """Returns the retry delay in seconds, or None when the dispatch gave up. A missing task is sent again with
the same message; `new_request` (an unreadable answer) asks again with a new message."""
        return await decisions.record_delivery_failure(self, op_id, error, permanent, claim_generation, missing_task, new_request)

    async def record_context_change(self, group_id: str, owner_id: str, body: dict) -> tuple[list[str], str]:
        """Handles a ContextChanged from a member's representative; returns new work and a short outcome."""
        return await decisions.record_context_change(self, group_id, owner_id, body)

    async def _reevaluate(self, tx: AsyncTransaction, group: dict, cause: str) -> tuple[list[str], str]:
        withdrawn = [m for m in group["members"] if m.get("withdrawn") and m["required"]]
        if withdrawn:
            text = f"{_names(withdrawn)} left the group. Planning stops."
            self._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", text)], blocker=("withdrawal", text)))
            self._save_group(tx, group)
            return [], text
        proposal = (await self.group_ref(group["id"]).collection("proposals")
                    .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
        self._invalidate_planning(tx, group, {"type": "context_change", "proposal_id": group["current_proposal_id"]})
        ops = self._apply(tx, group, reevaluate(group, proposal, cause))
        self._save_group(tx, group)
        return ops, "Checking the plan again." if ops else group["blocker"]

    async def reopen(self, group_id: str, owner_id: str, confirmed: bool) -> tuple[list[str], str]:
        """The owner whose inputs changed after Agreed confirms reopening the group, or keeps the agreed plan."""
        return await decisions.reopen(self, group_id, owner_id, confirmed)

    async def resume(self, group_id: str, owner_id: str) -> list[str]:
        """Any required member tries a Blocked group again without changing the request: the same terms after an
agent was offline, otherwise a new draft (or a new wait for joins)."""
        return await decisions.resume(self, group_id, owner_id)

    async def skip_answer(self, group_id: str, organizer_id: str, member_owner_id: str) -> list[str]:
        """The organizer stops waiting for a member's answer to a private question; it counts as an objection."""
        return await decisions.skip_answer(self, group_id, organizer_id, member_owner_id)

    def _suggest(self, tx: AsyncTransaction, group: dict, op_id: str, suggestion: dict):
        """The coordinator's own suggested request change: a conversation line carrying the draft, left open for
        the organizer to apply like any member's suggestion. A member's suggestion still waiting is kept."""
        if open_suggestion(group):
            return
        entry_id = f"{op_id}-suggestion"
        at = now()
        if group.get("conversation_at") and at <= group["conversation_at"]:
            at = group["conversation_at"] + timedelta(microseconds=1)
        group["conversation_at"] = at
        marker = {"request_revision": group["request_revision"], "research_revision": group.get("research_revision", 0),
                  "proposal_version": group["current_version"]}
        tx.set(self.group_ref(group["id"]).collection("conversation").document(entry_id), {
            "id": entry_id, "role": "coordinator", "owner_id": None, "name": "Coordinator", "text": suggestion["text"],
            "sources": [], "at": at, **marker,
            "request_draft": {"id": entry_id, "request": suggestion["request"], "suggested_by": None, **marker}})
        group["pending_request_draft"] = {"id": entry_id, "suggested_by": None, **marker}

    async def append_conversation(self, group_id: str, owner_id: str, entry: dict):
        @async_transactional
        async def run(tx: AsyncTransaction):
            snap = await self.group_ref(group_id).get(transaction=tx)
            if not snap.exists:
                raise Conflict("no such group")
            group = snap.to_dict()
            self._member(group, owner_id)
            existing = await self.group_ref(group_id).collection("conversation").document(entry["id"]).get(transaction=tx)
            if existing.exists:
                return existing.to_dict()
            entry_saved = self._append_conversation(tx, group, entry)
            self._save_group(tx, group)
            return entry_saved
        return await run(self.db.transaction())

    def _append_conversation(self, tx, group, entry):
        """Write one new row and its current review draft in the caller's transaction."""
        at = now()
        if group.get("conversation_at") and at <= group["conversation_at"]:
            at = group["conversation_at"] + timedelta(microseconds=1)
        entry = {**entry, "at": at, "request_revision": group["request_revision"],
                 "proposal_version": group["current_version"]}
        group["conversation_at"] = at
        draft = entry.get("request_draft")
        if (draft and draft["request_revision"] == group["request_revision"]
                and draft.get("research_revision", 0) == group.get("research_revision", 0)):
            group["pending_request_draft"] = {"id": entry["id"], "request_revision": group["request_revision"],
                                               "research_revision": group.get("research_revision", 0),
                                               "proposal_version": group["current_version"],
                                               "suggested_by": draft.get("suggested_by")}
        tx.set(self.group_ref(group["id"]).collection("conversation").document(entry["id"]), entry)
        return entry

    async def claim_conversation(self, group_id, owner_id, entry, timezone, seconds):
        return await conversation_transactions.claim(self, group_id, owner_id, entry, timezone, seconds)

    async def complete_conversation(self, group_id, owner_id, message_id, generation, response):
        return await conversation_transactions.complete(self, group_id, owner_id, message_id, generation, response)

    async def release_conversation(self, group_id, message_id, generation):
        await conversation_transactions.release(self, group_id, message_id, generation)

    async def retry(self, group_id: str, owner_id: str, request: dict,
                    request_revision: int | None = None, research_revision: int | None = None) -> list[str]:
        """Apply an organizer-reviewed request, retaining limits and invalidating earlier decisions."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            if member["role"] != "organizer":
                raise Conflict("Only the organizer can edit the request")
            if any(m.get("withdrawn") and m["required"] for m in group["members"]):
                raise Conflict("Someone left the group, so this request can't be planned.")
            if group["state"] in ("Agreed", "Closed"):
                raise Conflict("This group is already agreed or closed, so the request can't change.")
            if request_revision is not None and request_revision != group["request_revision"]:
                raise Conflict("The request changed. Review the latest version before applying.")
            if research_revision is not None and research_revision != group.get("research_revision", 0):
                raise Conflict("Web search settings changed. Review the latest request before applying.")
            invitees = {m["owner_id"] for m in group["members"] if m["owner_id"] != owner_id and not m.get("withdrawn")}
            if request.get("domain") != group["domain"] or set(request.get("invitees", [])) != invitees:
                raise Conflict("The people in the group can't change here.")
            if request.get("timezone") != group["request"]["timezone"]:
                raise Conflict("the group timezone cannot change")
            if group["retries"] >= group["limits"]["max_request_retries"]:
                raise Conflict(f"the request was already edited {group['retries']} times")
            if group.get("current_proposal_id"):
                tx.update(self.group_ref(group_id).collection("proposals").document(group["current_proposal_id"]),
                          {"status": "superseded"})
            group.update(request={k: request[k] for k in REQUEST_KEYS if k in request},
                         membership_check_pending=False,
                         pending_request_draft=None,
                         title=request["title"], request_revision=group["request_revision"] + 1,
                         retries=group["retries"] + 1, round=0, blocker=None, blocker_kind=None,
                         rechecking=False, pending_asks=[], wider_asked=[])
            self._invalidate_planning(tx, group, {"type": "request_change"})
            group.update(previous_strategy_id=None, strategy_replacements=0,
                         planning_budget={"attempts": 0, "reserved_tokens": 0, "charged_tokens": 0, "active_seconds": 0},
                         planning_active_since=None)
            cause = f"{member['name']} edited the request"
            from_state = group["state"]
            if all(m["joined"] for m in group["members"] if m["required"]):
                ops = self._apply(tx, group, Plan(transitions=[(from_state, "Revising", cause)], draft=True,
                                                  counts_round=False))
            else:
                ops = self._apply(tx, group, Plan(transitions=[(from_state, "Gathering", cause)]))
                ops.append(self._deadline_op(tx, group))
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def set_web_search(self, group_id: str, owner_id: str, enabled: bool):
        """The organizer's switch for this group. Turning it off fences late results; proposal terms stay."""
        return await research_transactions.set_web_search(self, group_id, owner_id, enabled)

    async def research_authorized(self, group_id, *, op=None, owner_id=None):
        return await research_transactions.research_authorized(self, group_id, op=op, owner_id=owner_id)

    async def close(self, group_id: str, owner_id: str):
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            if member["role"] != "organizer" or group["state"] == "Closed":
                raise Conflict("Only the organizer can close the group")
            self._apply(tx, group, Plan(transitions=[(group["state"], "Closed", f"{member['name']} closed the group")]))
            self._save_group(tx, group)
        await run(self.db.transaction())

    async def admit_context_request(self, group_id: str, owner_id: str, body: dict) -> dict:
        """Checks membership, the target, the field, and the asker's rate; stores the request as sent."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            asker = next((m for m in group["members"] if m["owner_id"] == owner_id), None)
            target = next((m for m in group["members"] if m["owner_id"] == body["member"]), None)
            if asker is None or asker.get("withdrawn") or group["state"] in ("Draft", "Closed"):
                raise Conflict("You're not in this group, or it isn't running")
            if target is None or target.get("withdrawn") or target is asker:
                raise Conflict("the request must name another member of this group")
            if body.get("field") and body["field"] not in {f["name"] for f in group["proposal_fields"]}:
                raise Conflict(f"{body['field']} is not a proposal field of this group")
            requests = self.group_ref(group_id).collection("context_requests")
            asked = await requests.where(filter=FieldFilter("asker_id", "==", owner_id)).get(transaction=tx)
            if sum(r.get("at") > now() - timedelta(hours=1) for r in asked) >= MAX_CONTEXT_REQUESTS_PER_HOUR:
                raise RateLimited(f"at most {MAX_CONTEXT_REQUESTS_PER_HOUR} context requests per hour per member")
            record = {"id": uuid.uuid4().hex, "asker_id": owner_id, "asker": asker["name"], "member": target["name"],
                      "agent_id": target["agent_id"], "item": body["item"], "field": body.get("field"),
                      "window_start": body.get("window_start"), "window_end": body.get("window_end"),
                      "status": "sent", "answer": None, "reason": None, "at": now()}
            tx.set(requests.document(record["id"]), record)
            return record
        return await run(self.db.transaction())

    async def record_context_outcome(self, group_id: str, record: dict, status: str, answer: dict | None,
                                     reason: str | None):
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            active = not any(m.get("withdrawn") for m in group["members"]
                             if m["owner_id"] == record["asker_id"] or m["agent_id"] == record["agent_id"])
            released_status, released_answer, released_reason = status, answer, reason
            if not active:
                released_status, released_answer, released_reason = "refused", None, "Membership changed before release"
            tx.update(self.group_ref(group_id).collection("context_requests").document(record["id"]),
                      {"status": released_status, "answer": released_answer, "reason": released_reason, "answered_at": now()})
            asked = record["item"] + (f" on {record['field']}" if record["field"] else "")
            result = {"answered": "answered", "refused": f"refused ({released_reason})",
                      "unavailable": f"no answer ({released_reason})"}[released_status]
            self._event(tx, group, f"{record['asker']} requested {record['member']}'s shared {asked}: {result}",
                        "context_request")
            self._save_group(tx, group)
            return {"status": released_status, "answer": released_answer, "reason": released_reason}
        return await run(self.db.transaction())

    async def record_research(self, op_id, generation, key, result):
        return await research_transactions.record_research(self, op_id, generation, key, result)
