"""Group coordination lifecycle (tech spec sections 11 and 12).

Every operation reads, decides, and writes in one Firestore transaction. A transition and
the outbox records for the work it creates are written together; the caller enqueues the
returned operation IDs after the transaction commits. Outbox purposes: `evaluate` and `recheck`
(EvaluateProposal over A2A), `draft` (one planner step), `ask` (a planner RequestContext over A2A),
`agreed` (a best-effort PlanAgreed notice over A2A) and `deadline` (the join timeout).
"""

import asyncio
import hashlib
import copy
import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from weakref import WeakValueDictionary

from google.api_core.exceptions import Aborted, DeadlineExceeded
from google.cloud.firestore import AsyncClient, AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter
from schemas.proposals import unresolved_fields

TERMINAL_STATES = ("Agreed", "Blocked", "Closed")
REEVALUATED_STATES = ("Evaluating", "AwaitingOwners", "Agreed")
REPLY_TEXT_KEPT = 2000
REQUEST_KEYS = ("title", "timezone", "values", "details", "web_search", "research")
MAX_CONTEXT_REQUESTS_PER_HOUR = 10
LIMITS = {"max_revision_rounds": 5, "max_delivery_attempts": 3, "max_request_retries": 3,
          "join_timeout_seconds": 300}
PLANNING_LIMITS = {"attempts": 48, "tokens": 500000, "active_seconds": 1800, "replacements": 5}
SHARE = re.compile(r"^(verdict|reason_categories|availability|limit:[a-z][a-z0-9_]{0,63})$")


class Conflict(Exception):
    """The request does not match current state (stale version, wrong state, or not permitted)."""


class RateLimited(Exception):
    pass


class MembershipBusy(Exception):
    """A membership transaction could not finish; the same operation can be retried."""


def terms_digest(terms: dict) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Plan:
    transitions: list[tuple[str, str, str]] = field(default_factory=list)
    new_terms: dict | None = None  # {"terms", "note"}
    draft: bool = False
    recheck: bool = False
    blocker: tuple[str, str] | None = None  # (kind, text)
    agreed: bool = False
    counts_round: bool = True


def open_suggestion(group: dict) -> dict | None:
    """The suggested request change that still waits for the organizer."""
    pending = group.get("pending_request_draft")
    current = (pending and group["state"] not in ("Agreed", "Closed")
               and pending["request_revision"] == group["request_revision"]
               and pending.get("research_revision", 0) == group.get("research_revision", 0))
    return {"id": pending["id"], "suggested_by": pending.get("suggested_by")} if current else None


def _names(members: list[dict]) -> str:
    return " and ".join(m["name"] for m in members)


def _categories(evaluations: dict, members: list[dict]) -> str:
    words = {"schedule_conflict": "busy then", "tentative_conflict": "tentative then",
             "hard_requirement": "must-have", "soft_preference": "wish", "missing_information": "needs information"}
    found = sorted({words[r["category"]]
                    for m in members for r in evaluations[m["agent_id"]]["reasons"]})
    return ", ".join(found) or "no reason shared"


def plan_next(group: dict, evaluations: dict, rechecks: dict, decisions: dict) -> Plan | None:
    """Decides the next step from the inputs recorded for the current proposal; None means keep waiting."""
    required = [m for m in group["members"] if m["required"]]
    state, version = group["state"], group["current_version"]
    withdrawn = [m for m in required if m.get("withdrawn")]
    if withdrawn and state not in ("Agreed", "Closed"):
        text = f"{_names(withdrawn)} left the group. Planning stops."
        return Plan(transitions=[(state, "Blocked", text)], blocker=("withdrawal", text))
    if state == "Evaluating":
        if any(m["agent_id"] not in evaluations for m in required):
            return None
        objecting = [m for m in required if evaluations[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: objection from {_names(objecting)} "
                                        f"({_categories(evaluations, objecting)})")
        asking = _asking(evaluations, required)
        if asking:
            return Plan(transitions=[(state, "AwaitingOwners",
                                      f"version {version}: waiting for {_names(asking)} to answer a question")])
        if group.get("unknown_fields"):
            return missing_information(group, state)
        unresolved = [m for m in required if evaluations[m["agent_id"]]["verdict"] == "unknown"]
        if unresolved:
            text = f"Still need information from {_names(unresolved)}. Try again when it's available."
            return Plan(transitions=[(state, "Blocked", text)], blocker=("check", text))
        return Plan(transitions=[(state, "AwaitingOwners",
                                  f"version {version}: checks complete; "
                                  f"waiting for decisions from {_names(required)}")])
    if state == "AwaitingOwners":
        if group.get("unknown_fields") and not _asking(evaluations, required):
            return missing_information(group, state)
        rejecting = [m for m in required if decisions.get(m["owner_id"], {}).get("decision") == "reject"]
        if rejecting:
            return revise(group, state, f"version {version}: declined by {_names(rejecting)}")
        if any(decisions.get(m["owner_id"], {}).get("decision") != "approve" for m in required):
            return None
        if not group.get("rechecking"):
            return Plan(recheck=True)
        if any(m["agent_id"] not in rechecks for m in required):
            return None
        objecting = [m for m in required if rechecks[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: freshness check found an objection from "
                                        f"{_names(objecting)} ({_categories(rechecks, objecting)})")
        unresolved = [m for m in required if rechecks[m["agent_id"]]["verdict"] != "acceptable"]
        if unresolved:
            text = f"Still need information from {_names(unresolved)} before this can be agreed."
            return Plan(transitions=[(state, "Blocked", text)], blocker=("check", text))
        return Plan(transitions=[(state, "Agreed", f"version {version}: approved by {_names(required)}; "
                                                   "freshness checks found no objection")], agreed=True)
    return None


def _asking(evaluations: dict, members: list[dict]) -> list[dict]:
    """Members whose representative waits for their answer before it can judge the plan."""
    return [m for m in members if evaluations.get(m["agent_id"], {}).get("verdict") == "owner_input_required"]


def missing_information(group: dict, state: str) -> Plan:
    labels = {f["name"]: f.get("label", f["name"]) for f in group["proposal_fields"]}
    missing = " and ".join(labels[name].lower() for name in group["unknown_fields"])
    organizer = next(m["name"] for m in group["members"] if m["role"] == "organizer")
    text = f"The plan has no {missing} yet. {organizer} can add it in Edit request."
    return Plan(transitions=[(state, "Blocked", text)], blocker=("information", text))


def _out_of_rounds(group: dict, from_state: str, cause: str) -> Plan | None:
    if group["round"] < group["limits"]["max_revision_rounds"]:
        return None
    text = f"No plan worked after {group['limits']['max_revision_rounds']} tries. Change the request to try again."
    return Plan(transitions=[(from_state, "Blocked", f"{cause}. {text}")], blocker=("no_plan", text))


def revise(group: dict, from_state: str, cause: str) -> Plan:
    """Hands the objection to the planner for a new draft, unless the round limit is reached."""
    return _out_of_rounds(group, from_state, cause) or Plan(
        transitions=[(from_state, "Revising", f"{cause}; planning a revision")], draft=True)


def reevaluate(group: dict, proposal: dict, cause: str) -> Plan:
    """A new version with the current terms, so earlier evaluations and approvals no longer count."""
    state, version = group["state"], group["current_version"]
    return _out_of_rounds(group, state, cause) or Plan(
        transitions=[(state, "Revising", cause),
                     ("Revising", "Evaluating", f"version {version + 1} re-evaluates the terms of version "
                                                f"{version}; decisions on version {version} no longer count")],
        new_terms={"terms": proposal["terms"], "note": proposal.get("note", "")})


class Lifecycle:
    def __init__(self, db: AsyncClient):
        self.db = db
        self._membership_locks = WeakValueDictionary()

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
        attempt_id = uuid.uuid4().hex
        @async_transactional
        async def run(tx):
            group, *_ = await self._load(tx, purpose["group_id"])
            op = (await self.db.collection("outbox").document(purpose["op_id"]).get(transaction=tx)).to_dict()
            if (not op or not self._fenced(op, purpose.get("claim_generation")) or
                    not self._planning_current(group, op) or group["state"] != "Revising"):
                return "stale planning attempt"
            step_ref = self.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]) if op.get("step_id") else None
            step = (await step_ref.get(transaction=tx)).to_dict() if step_ref else None
            budget = group.setdefault("planning_budget", {"attempts": 0, "reserved_tokens": 0,
                                                         "charged_tokens": 0, "active_seconds": 0})
            reservation = max(1, int(metadata["reservation_tokens"]))
            active = budget.get("active_seconds", 0)
            if group.get("planning_active_since"):
                active += (now() - group["planning_active_since"]).total_seconds()
            limits = group.get("planning_limits", PLANNING_LIMITS)
            reason = ("Planning ran out of tries." if budget["attempts"] >= limits["attempts"] else
                      "Planning ran out of room." if budget["reserved_tokens"] + budget["charged_tokens"] + reservation > limits["tokens"] else
                      "Planning ran out of time." if active >= limits["active_seconds"] else None)
            if reason:
                self._blocked(tx, group, reason)
                self._save_group(tx, group)
                return reason
            budget["attempts"] += 1
            budget["reserved_tokens"] += reservation
            tx.set(self.db.collection("model_calls").document(attempt_id), {
                "id": attempt_id, **purpose, **metadata, "status": "intent", "started_at": now(),
                "reservation_tokens": reservation})
            tx.update(self.db.collection("outbox").document(purpose["op_id"]),
                      {"model_attempt_ids": [*op.get("model_attempt_ids", []), attempt_id]})
            if step:
                tx.update(step_ref, {"attempt_ids": [*step.get("attempt_ids", []), attempt_id],
                                     "claim_generation": op.get("claim_generation", 0)})
            self._save_group(tx, group)
            return None
        reason = await run(self.db.transaction())
        if reason:
            raise Conflict(reason)
        return attempt_id

    async def finish_model_attempt(self, attempt_id: str, result: dict):
        @async_transactional
        async def run(tx):
            ref = self.db.collection("model_calls").document(attempt_id)
            record = (await ref.get(transaction=tx)).to_dict()
            if not record or record.get("budget_finished"):
                return
            group, *_ = await self._load(tx, record["group_id"])
            op = (await self.db.collection("outbox").document(record["op_id"]).get(transaction=tx)).to_dict()
            usage = result.get("usage") or {}
            incoming = usage.get("prompt_tokens", usage.get("input_tokens"))
            outgoing = usage.get("completion_tokens", usage.get("output_tokens"))
            measured = all(isinstance(value, (int, float)) and not isinstance(value, bool) and
                           math.isfinite(value) and value >= 0 for value in (incoming, outgoing))
            if record["request_revision"] != group["request_revision"]:
                tx.set(ref, {**result, "budget_finished": True, "finished_at": now(),
                             "usage_unknown": not measured, "superseded": True}, merge=True)
                return
            budget = group["planning_budget"]
            reserved = record["reservation_tokens"]
            budget["reserved_tokens"] -= reserved
            budget["charged_tokens"] += int(incoming + outgoing) if measured else reserved
            tx.set(ref, {**result, "budget_finished": True, "finished_at": now(), "usage_unknown": not measured,
                         "superseded": not op or not self._fenced(op, record.get("claim_generation")) or
                         not self._planning_current(group, op)}, merge=True)
            if budget["charged_tokens"] + budget["reserved_tokens"] > group.get("planning_limits", PLANNING_LIMITS)["tokens"]:
                self._blocked(tx, group, "Planning ran out of room.")
            self._save_group(tx, group)
        await run(self.db.transaction())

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
        tx.set(self.group_ref(group["id"]), group)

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

    async def change_member(self, group_id, owner_id, action, target_id, operation_id):
        """Apply an authenticated member's invitation or the organizer's removal, once per chat operation."""
        from coordinator.app.friends import friendship_id
        @async_transactional
        async def run(tx):
            group, _, rechecks, _ = await self._load(tx, group_id)
            actor = self._member(group, owner_id)
            if group["state"] == "Closed":
                raise Conflict("This group is closed")
            proposal = ((await self.group_ref(group_id).collection("proposals").document(group["current_proposal_id"])
                         .get(transaction=tx)).to_dict()) if group.get("current_proposal_id") else None
            reusable = self._membership_proposal_current(group, proposal)
            receipt_ref = self.group_ref(group_id).collection("membership_changes").document(operation_id)
            receipt = (await receipt_ref.get(transaction=tx)).to_dict()
            identity = {"owner_id": owner_id, "action": action, "target": target_id}
            if receipt:
                if any(receipt.get(k) != v for k, v in identity.items()):
                    raise Conflict("This message already made a different membership change")
                pending = await self.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
                return [s.id for s in pending if s.to_dict()["status"] == "pending"], receipt["text"]
            target = next((m for m in group["members"] if m["owner_id"] == target_id), None)
            if action == "add":
                if target:
                    raise Conflict("Someone who left cannot rejoin this group" if target.get("withdrawn") else
                                   f"{target['name']} is already in this group")
                from coordinator.app.schemas import schema
                maximum = schema("group-request.schema.json")["properties"]["invitees"]["maxItems"] + 1
                if sum(not m.get("withdrawn") for m in group["members"]) >= maximum:
                    raise Conflict(f"This group already has {maximum} people")
                friend = (await self.db.collection("friendships").document(friendship_id(owner_id, target_id)).get(transaction=tx)).to_dict()
                if not friend or friend.get("status") != "accepted":
                    raise Conflict("You can only add your accepted friends")
                person = (await self.db.collection("owners").document(target_id).get(transaction=tx)).to_dict()
                agents = await self.db.collection("agents").where(filter=FieldFilter("owner_id", "==", target_id)).get(transaction=tx)
                if not person or not agents:
                    raise Conflict("That person has no representative")
                target = {"owner_id": target_id, "agent_id": agents[0].id, "name": person["name"],
                          "role": "participant", "required": True, "joined": False, "shares": []}
            elif action == "remove":
                if actor["role"] != "organizer":
                    raise Conflict("Only the organizer can remove people")
                if not target or target.get("withdrawn"):
                    raise Conflict("That person is not in this group")
                if target["role"] == "organizer":
                    raise Conflict("The organizer can leave through Leave group")
            else:
                raise Conflict("Unknown membership change")
            pending = await self.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
            departing_proposals = ([s.to_dict() for s in await self.group_ref(group_id).collection("proposals").get(transaction=tx)]
                                   if action == "remove" else [])
            # A replacement with the same operation id starts above every prior worker's claim generation.
            group["operation_generation"] = max([group.get("operation_generation", 0),
                *(s.to_dict().get("claim_generation", 0) for s in pending)]) + 1
            for snap in pending:
                record = snap.to_dict()
                if record["status"] not in ("done", "failed", "superseded"):
                    tx.update(snap.reference, {"status": "superseded", "lease_until": None})
            for agent_id in rechecks:
                tx.update(self.group_ref(group_id).collection("evaluations").document(
                    f"{group['current_proposal_id']}.recheck.{agent_id}"), {"late": True})
            if action == "add":
                group["members"].append(target)
                group["member_owner_ids"].append(target_id)
                text = f"{actor['name']} added {target['name']}. Waiting for them to join and check the plan."
            else:
                target.update(required=False, withdrawn=True, removed=True, withdrawn_at=now(), joined=False, shares=[])
                snapshot = {k: copy.deepcopy(v) for k, v in group.items() if k != "members"}
                snapshot["members"] = copy.deepcopy(group["members"])
                snapshot["departure_proposals"] = departing_proposals
                delivery_keys = ("group_id", "agent_id", "name", "purpose", "status", "attempts", "last_error",
                                 "created_at", "message_id", "task_id", "context_id", "proposal_id", "ask")
                snapshot["departure_outbox"] = [{k: v for k, v in record.items() if k in (*delivery_keys, "id")}
                    for record in ({**s.to_dict(), "id": s.id} for s in pending) if record["purpose"] in ("evaluate", "recheck", "ask")]
                tx.set(self.group_ref(group_id).collection("departures").document(target_id), snapshot)
                text = f"{actor['name']} removed {target['name']}. Everyone else's approvals still stand."
            group["reopen_requests"] = {k: v for k, v in group.get("reopen_requests", {}).items() if k != target_id}
            group["membership_revision"] = group.get("membership_revision", 0) + 1
            group["planning_revision"] = group.get("planning_revision", 0) + 1
            group["active_strategy_id"] = None
            group["previous_strategy_id"] = None
            group["active_step"] = None
            group["planning_trigger"] = {"type": "membership_change", "member": target_id, "action": action}
            group["pending_asks"] = []
            group["pending_request_draft"] = None
            group["membership_check_pending"] = True
            if group.get("planning_active_since"):
                budget = group.setdefault("planning_budget", {"attempts": 0, "reserved_tokens": 0,
                                                             "charged_tokens": 0, "active_seconds": 0})
                budget["active_seconds"] += max(0, (now() - group["planning_active_since"]).total_seconds())
                group["planning_active_since"] = None
                group["planning_deadline_id"] = None
            group["rechecking"] = False
            group["blocker"] = group["blocker_kind"] = None
            if reusable:
                tx.update(self.group_ref(group_id).collection("proposals").document(group["current_proposal_id"]), {"status": "current"})
            self._event(tx, group, text, "membership")
            ops = self._membership_work(tx, group, proposal)
            tx.set(receipt_ref, {**identity, "text": text, "at": now()})
            self._save_group(tx, group)
            return ops, text
        lock = self._membership_locks.setdefault(group_id, asyncio.Lock())
        try:
            async with lock:
                return await run(self.db.transaction())
        except (Aborted, DeadlineExceeded) as exc:
            raise MembershipBusy from exc
        except ValueError as exc:
            if isinstance(exc.__cause__, Aborted):
                raise MembershipBusy from exc
            raise

    async def record_membership_check(self, op_id, claim_generation, check):
        """Keep exact terms and approvals when current membership still satisfies the public request."""
        @async_transactional
        async def run(tx):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not op or not self._fenced(op, claim_generation):
                return []
            group, evaluations, rechecks, decisions = await self._load(tx, op["group_id"])
            proposal = ((await self.group_ref(group["id"]).collection("proposals").document(op["proposal_id"])
                         .get(transaction=tx)).to_dict()) if op.get("proposal_id") else None
            if (group["state"] != "Revising" or not self._planning_current(group, op)
                    or not group.get("membership_check_pending")):
                tx.update(op_ref, {"status": "superseded", "lease_until": None})
                return []
            tx.update(op_ref, {"status": "done", "lease_until": None})
            group.pop("membership_check_pending", None)
            if check["status"] != "consistent" or not self._membership_proposal_current(group, proposal):
                plan = revise(group, group["state"], check.get("question") or check.get("reason") or
                              "The changed group needs a revised plan")
                ops = self._apply(tx, group, plan)
            else:
                group["state"] = "Evaluating"
                missing = [m for m in group["members"] if m["required"] and m["agent_id"] not in evaluations]
                ops = [self._op(tx, f"{group['current_proposal_id']}.evaluate.{m['agent_id']}", group,
                                "evaluate", m["agent_id"], m["name"]) for m in missing]
                plan = plan_next(group, evaluations, rechecks, decisions)
                if plan:
                    ops += self._apply(tx, group, plan)
                    if group["state"] == "AwaitingOwners":
                        following = plan_next(group, evaluations, rechecks, decisions)
                        if following:
                            ops += self._apply(tx, group, following)
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def withdraw(self, group_id: str, owner_id: str):
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = next((m for m in group["members"] if m["owner_id"] == owner_id), None)
            if member is None:
                raise Conflict("You're not in this group")
            if member.get("withdrawn"):
                return
            pending = await self.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
            member.update(withdrawn=True, withdrawn_at=now(), joined=False, shares=[])
            group["reopen_requests"] = {k: v for k, v in group.get("reopen_requests", {}).items() if k != owner_id}
            if group["state"] not in ("Agreed", "Closed"):
                self._invalidate_planning(tx, group, {"type": "withdrawal", "member": owner_id})
            for snap in pending:
                record = snap.to_dict()
                if record["purpose"] == "agreed" and record["agent_id"] != member["agent_id"]:
                    continue  # the agreed plan stands for everyone else
                if record["status"] not in ("done", "failed", "superseded"):
                    tx.update(snap.reference, {"status": "superseded", "lease_until": None})
            if group["state"] not in ("Agreed", "Closed"):
                text = f"{member['name']} left the group. Planning stops."
                self._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", text)], blocker=("withdrawal", text)))
            else:
                text = f"{member['name']} left the group" + (". The agreed plan stands." if group["state"] == "Agreed" else "")
                self._event(tx, group, text, "withdrawal")
            self._save_group(tx, group)
        await run(self.db.transaction())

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
        group_id = (f"group-{terms_digest({'owner': organizer['id'], 'operation': operation_id})[:32]}" if operation_id
                    else f"{domain['id']}-{uuid.uuid4().hex[:8]}")
        original_digest = terms_digest(request)

        @async_transactional
        async def run(tx: AsyncTransaction):
            if operation_id:
                receipt = await self.creation_receipt(organizer["id"], operation_id, request, transaction=tx)
                if receipt:
                    return receipt[1]
            members = [{"owner_id": p["id"], "agent_id": p["agent_id"], "name": p["name"],
                        "role": "organizer" if p is organizer else "participant", "required": True,
                        "joined": False, "shares": []} for p in [organizer, *invitees]]
            group = {"id": group_id, "title": request["title"], "domain": domain["id"],
                     "creation_request_digest": original_digest,
                     "planning_revision": 0,
                     "planning_limits": dict(PLANNING_LIMITS),
                     "domain_title": domain["title"], "icon": domain["icon"],
                     "proposal_fields": domain["proposal_fields"], "request_fields": domain["request_fields"],
                     "request": {k: request[k] for k in REQUEST_KEYS if k in request},
                     "request_revision": 1, "research_revision": 0, "retries": 0, "members": members,
                     "member_owner_ids": [m["owner_id"] for m in members], "state": "Draft", "round": 0,
                     "current_version": 0, "current_proposal_id": None, "rechecking": False, "blocker": None,
                     "blocker_kind": None, "limits": dict(LIMITS), "agreement_rule": "unanimous",
                     "created_at": now()}
            self._event(tx, group, f"{organizer['name']} created the group", "transition", from_state="Draft",
                        to_state="Gathering")
            group["state"] = "Gathering"
            ops = [self._deadline_op(tx, group)]
            self._save_group(tx, group)
            return ops
        return group_id, await run(self.db.transaction())

    async def join(self, group_id: str, owner_id: str, operations: list[str]) -> list[str]:
        """A member's agent joins with the operations its owner's grant permits (names only; the grant stays
        with the agent). Joining again updates the shared operations."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = self._member(group, owner_id, required=False)
            if group["state"] == "Closed" and not member["joined"]:
                raise Conflict("This group is closed")
            fields = {f["name"] for f in group["proposal_fields"]}
            if any(not SHARE.match(op) or (op.startswith("limit:") and op[6:] not in fields) for op in operations):
                raise Conflict("unknown operation in shares")
            first = not member["joined"]
            changed = member.get("shares", []) != sorted(set(operations))
            proposal = None
            if group.get("current_proposal_id") and ((changed and group["state"] in ("Evaluating", "AwaitingOwners"))
                    or (first and group.get("membership_check_pending"))):
                proposal = (await self.group_ref(group_id).collection("proposals")
                            .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
            member.update(joined=True, shares=sorted(set(operations)))
            self._event(tx, group, f"{member['name']} {'joined' if first else 'updated sharing'}", "join")
            ops = []
            if group.get("membership_check_pending") and first:
                ops = self._membership_work(tx, group, proposal)
            elif group["state"] == "Gathering" and all(m["joined"] for m in group["members"] if m["required"]):
                ops = self._apply(tx, group, Plan(transitions=[("Gathering", "Revising",
                                                                "Everyone joined; planning the first plan")], draft=True))
            elif changed and group["state"] == "Revising":
                self._invalidate_planning(tx, group, {"type": "sharing_change", "member": owner_id})
                group["pending_asks"] = []
                ops = [self._draft_op(tx, group)]
            elif changed and group["state"] in ("Evaluating", "AwaitingOwners"):
                self._invalidate_planning(tx, group, {"type": "sharing_change", "member": owner_id})
                ops = self._apply(tx, group, reevaluate(group, proposal, f"{member['name']} updated sharing"))
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_deadline(self, op_id: str, claim_generation: int | None = None):
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not self._fenced(op, claim_generation):
                return
            group, *_ = await self._load(tx, op["group_id"])
            if op.get("deadline_kind") == "planning" and op_id == group.get("planning_deadline_id"):
                used = group.get("planning_budget", {}).get("active_seconds", 0)
                if group.get("planning_active_since"):
                    used += (now() - group["planning_active_since"]).total_seconds()
                remaining = group.get("planning_limits", PLANNING_LIMITS)["active_seconds"] - used
                if remaining > 0:
                    tx.update(op_ref, {"not_before": now() + timedelta(seconds=remaining), "lease_until": None})
                    return remaining
                self._blocked(tx, group, "Planning ran out of time.")
                self._save_group(tx, group)
            tx.update(op_ref, {"status": "done", "lease_until": None})
            membership_current = (op["membership_revision"] == group.get("membership_revision", 0)
                                  if "membership_revision" in op else
                                  op.get("planning_revision", 0) == group.get("planning_revision", 0))
            if (group["state"] == "Gathering" and op.get("request_revision", group["request_revision"]) == group["request_revision"]
                    and membership_current
                    and op.get("join_deadline_seq", 0) == group.get("join_deadline_seq", 0)):
                missing = [m for m in group["members"] if m["required"] and not m["joined"]]
                text = f"{_names(missing)} hasn't joined yet" if len(missing) == 1 else \
                    f"{_names(missing)} haven't joined yet"
                self._apply(tx, group, Plan(transitions=[("Gathering", "Blocked", text)], blocker=("join", text)))
                self._save_group(tx, group)
        await run(self.db.transaction())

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
        from coordinator.app.planning import strategy_changed
        @async_transactional
        async def run(tx):
            ref = self.db.collection("outbox").document(op_id)
            op = (await ref.get(transaction=tx)).to_dict()
            group, *_ = await self._load(tx, op["group_id"])
            if not self._fenced(op, claim_generation):
                return []
            if not self._planning_current(group, op) or group["state"] != "Revising":
                tx.update(ref, {"status": "superseded", "lease_until": None})
                return []
            if not self._work_allowed(tx, group):
                tx.update(ref, {"status": "superseded", "lease_until": None})
                self._save_group(tx, group)
                return []
            previous = group.get("previous_strategy_id")
            prior = ((await self.group_ref(group["id"]).collection("strategies").document(previous)
                      .get(transaction=tx)).to_dict()) if previous else None
            execution = "initial" if prior is None else "revised" if strategy_changed(group, prior, result) else "continued"
            tx.update(ref, {"status": "done", "lease_until": None})
            replacements = group.get("strategy_replacements", 0)
            if replacements > group.get("planning_limits", PLANNING_LIMITS)["replacements"]:
                self._blocked(tx, group, "Planning stopped after too many restarts.")
                self._save_group(tx, group)
                return []
            group["strategy_revision"] = group.get("strategy_revision", 0) + 1
            group["strategy_replacements"] = replacements
            strategy_id = f"{group['id']}.r{group['request_revision']}.s{group['strategy_revision']}"
            strategy = {**result, "id": strategy_id, "revision": group["strategy_revision"],
                        "execution": execution,
                        "request_revision": group["request_revision"], "predecessor_id": previous,
                        "source_op_id": op_id, "model_attempt_ids": op.get("model_attempt_ids", []),
                        "trigger": group.get("planning_trigger"), "created_at": now()}
            tx.set(self.group_ref(group["id"]).collection("strategies").document(strategy_id), strategy)
            group["active_strategy_id"] = strategy_id
            self._event(tx, group, "Planning a revision" if previous else "Planning the proposal", "planning",
                        strategy_id=strategy_id, outcome="generated", execution=execution)
            ops = [self._strategy_step(tx, group, strategy, 0)]
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def invalidate_strategy(self, op_id: str, claim_generation: int, reason: str,
                                  conflicts: list[dict] | None = None) -> list[str]:
        @async_transactional
        async def run(tx):
            ref = self.db.collection("outbox").document(op_id)
            op = (await ref.get(transaction=tx)).to_dict()
            group, *_ = await self._load(tx, op["group_id"])
            if not self._fenced(op, claim_generation):
                return []
            if not self._planning_current(group, op) or group["state"] != "Revising":
                tx.update(ref, {"status": "superseded", "lease_until": None})
                return []
            if not self._work_allowed(tx, group):
                tx.update(ref, {"status": "superseded", "lease_until": None})
                self._save_group(tx, group)
                return []
            tx.update(ref, {"status": "superseded", "lease_until": None})
            trigger = {"type": reason, "id": op.get("step_id", op_id)}
            if conflicts:
                trigger["conflicts"] = conflicts
                tx.update(self.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                          {"status": "done", "result": {"status": "mismatch", "conflicts": conflicts},
                           "completed_at": now(), "claim_generation": claim_generation})
            self._invalidate_planning(tx, group, trigger)
            ops = [self._draft_op(tx, group)] if group["state"] == "Revising" else []
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_verification(self, op_id: str, claim_generation: int) -> list[str]:
        from coordinator.app import planning
        @async_transactional
        async def run(tx):
            ref = self.db.collection("outbox").document(op_id)
            op = (await ref.get(transaction=tx)).to_dict()
            group, evaluations, rechecks, decisions = await self._load(tx, op["group_id"])
            strategy = (await self.group_ref(group["id"]).collection("strategies")
                        .document(op["strategy_id"]).get(transaction=tx)).to_dict()
            proposal = (await self.group_ref(group["id"]).collection("proposals")
                        .document(op["proposal_id"]).get(transaction=tx)).to_dict()
            context = [s.to_dict() for s in await self.group_ref(group["id"]).collection("planner_context").get(transaction=tx)]
            if not self._fenced(op, claim_generation):
                return []
            if (group["state"] != "Evaluating" or not self._planning_current(group, op) or
                    op["proposal_id"] != group.get("current_proposal_id")):
                tx.update(ref, {"status": "superseded", "lease_until": None})
                return []
            if not self._work_allowed(tx, group):
                tx.update(ref, {"status": "superseded", "lease_until": None})
                self._save_group(tx, group)
                return []
            result = planning.verify_strategy(group, strategy, proposal, evaluations, context, list(decisions.values()))
            if result["status"] == "waiting":
                tx.update(ref, {"lease_until": None})
                return []
            tx.update(ref, {"status": "done", "lease_until": None})
            tx.update(self.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                      {"status": "done", "result": result, "completed_at": now(),
                       "proposal_id": proposal["id"], "evaluation_ids": [e["message_id"] for e in evaluations.values()],
                       "claim_generation": claim_generation})
            group["planning_revision"] = group.get("planning_revision", 0) + 1
            self._event(tx, group, "Checks complete; waiting for decisions" if result["ready_for_owner_review"] else
                        "Checks found an unresolved objection", "planning", strategy_id=strategy["id"],
                        proposal_id=proposal["id"], step_id=op["step_id"], outcome=result["status"])
            verdicts = {e["verdict"] for e in evaluations.values()}
            if result["ready_for_owner_review"] or ("owner_input_required" in verdicts and "objection" not in verdicts):
                plan = plan_next(group, evaluations, rechecks, decisions)
            elif group.get("unknown_fields") and not any(e["verdict"] == "objection" for e in evaluations.values()):
                plan = missing_information(group, group["state"])
            else:
                group["planning_trigger"] = {"type": "verification", "id": op["step_id"], **result}
                plan = revise(group, group["state"], f"version {group['current_version']}: checks require a revision")
            ops = self._apply(tx, group, plan) if plan else []
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_public_check(self, op_id, generation, terms, result):
        from coordinator.app.consistency import check_key
        from schemas.proposals import domains
        @async_transactional
        async def run(tx):
            op = (await self.db.collection("outbox").document(op_id).get(transaction=tx)).to_dict()
            group, *_ = await self._load(tx, op["group_id"])
            if not self._fenced(op, generation) or not self._planning_current(group, op) or group["state"] != "Revising":
                raise Conflict("The public check no longer belongs to current planning")
            key = check_key(domains()[group["domain"]], group["request"], terms, members=group["members"])
            tx.set(self.group_ref(group["id"]).collection("public_checks").document(key), {
                **result, "id": key, "request_revision": group["request_revision"],
                "terms_digest": terms_digest(terms), "op_id": op_id, "at": now()})
        await run(self.db.transaction())

    async def _has_public_check(self, tx, group, terms):
        from coordinator.app.consistency import allows_proposal, check_key
        from schemas.proposals import domains
        key = check_key(domains()[group["domain"]], group["request"], terms, members=group["members"])
        check = (await self.group_ref(group["id"]).collection("public_checks").document(key).get(transaction=tx)).to_dict()
        return bool(check and check["request_revision"] == group["request_revision"]
                    and allows_proposal(check, group["proposal_fields"], terms))

    async def record_draft(self, op_id: str, result: dict, claim_generation: int | None = None) -> list[str]:
        """Applies one planner step: a validated proposal, asks for shared context, or a stop."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not self._fenced(op, claim_generation):
                return []
            group, *_ = await self._load(tx, op["group_id"])
            if result["action"] == "propose" and self._planning_current(group, op) and group["state"] == "Revising":
                from coordinator.app.proposals import bound_errors
                errors = bound_errors(group, group["request"], result["terms"])
                if errors:
                    raise Conflict("Invalid proposal: " + "; ".join(errors))
                if not await self._has_public_check(tx, group, result["terms"]):
                    raise Conflict("A current public requirement check is required")
            tx.update(op_ref, {"status": "done", "lease_until": None})
            if (group["state"] != "Revising" or op["draft_key"] != group.get("draft_key") or
                    not self._planning_current(group, op)):
                self._save_group(tx, group)
                return []
            if not self._work_allowed(tx, group):
                self._save_group(tx, group)
                return []
            ops: list[str] = []
            action = result["action"]
            if action == "propose":
                group["planner_retry"] = None
                version = group["current_version"] + 1
                ops = self._apply(tx, group, Plan(
                    transitions=[("Revising", "Evaluating", f"Plan {version} is ready for checks")],
                    new_terms={"terms": result["terms"], "note": result["note"]}, counts_round=False))
                if op.get("strategy_id"):
                    tx.update(self.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                              {"status": "done", "completed_at": now(), "proposal_id": group["current_proposal_id"],
                               "claim_generation": op.get("claim_generation", 0),
                               "result": {"status": "installed", "choice_skips": result.get("choice_skips", [])}})
                    group["active_step"] = op["step_index"] + 1
            elif action == "ask":
                names = {m["owner_id"]: m for m in group["members"]}
                for i, ask in enumerate(result["asks"]):
                    member = names[ask["member"]]
                    ops.append(self._op(tx, f"{op_id}.ask{i}", group, "ask", member["agent_id"], member["name"],
                                        ask=ask, draft_key=group["draft_key"]))
                    self._event(tx, group, f"Requested {member['name']}'s shared "
                                           f"{ask['item']}{' on ' + ask['field'] if ask.get('field') else ''}", "ask")
                    tx.set(self.group_ref(group["id"]).collection("planning_steps").document(f"{op_id}.ask{i}"),
                           {"id": f"{op_id}.ask{i}", "action": "ask", "mandatory": True, "status": "pending",
                            "request_revision": group["request_revision"], "parameters": ask, "created_at": now()})
                group["asks_this_round"] = group.get("asks_this_round", 0) + len(ops)
                group["pending_asks"] = ops
            elif action == "invalid":
                labels = {f["name"]: f["label"].lower() for f in group["proposal_fields"]}
                stuck = list(dict.fromkeys(labels[e.split(":")[0]] for e in result.get("errors", []) if e.split(":")[0] in labels))
                text = (f"Couldn't work out the {' and '.join(stuck)} for a new plan. Try again." if stuck
                        else "Couldn't come up with a plan. Try again.")
                group["planner_retry"] = self._planner_retry(op)
                self._apply(tx, group, Plan(transitions=[("Revising", "Blocked", text)], blocker=("planner", text)))
            else:
                text = result.get("reason") or "No plan fits the request"
                if "unknown_fields" in result:
                    group["unknown_fields"] = result["unknown_fields"]
                self._apply(tx, group, Plan(transitions=[("Revising", "Blocked", text)], blocker=("no_plan", text)))
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_ask(self, op_id: str, outcome: dict, claim_generation: int | None = None) -> list[str]:
        """Stores a planner ask's outcome for the next draft; when the round's asks are all done, drafts again."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not self._fenced(op, claim_generation):
                return []
            group, *_ = await self._load(tx, op["group_id"])
            strategy = None
            if op.get("strategy_id"):
                strategy = (await self.group_ref(group["id"]).collection("strategies")
                            .document(op["strategy_id"]).get(transaction=tx)).to_dict()
            tx.update(op_ref, {"status": "done", "lease_until": None})
            if (op["draft_key"] != group.get("draft_key") or group["state"] != "Revising" or
                    op.get("request_revision", group["request_revision"]) != group["request_revision"] or
                    (op.get("strategy_id") and op["strategy_id"] != group.get("active_strategy_id"))):
                return []
            if not self._work_allowed(tx, group):
                self._save_group(tx, group)
                return []
            member = next(m for m in group["members"] if m["agent_id"] == op["agent_id"])
            if outcome["status"] == "answered":
                for key in ("grant_revision", "context_revision"):
                    if key in outcome:
                        member[key] = outcome[key]
                if outcome.get("context_revision"):
                    group.setdefault("member_context_revisions", {})[member["owner_id"]] = outcome["context_revision"]
            tx.set(self.group_ref(group["id"]).collection("planner_context").document(op_id), {
                "id": op_id, "group_id": group["id"], "strategy_id": op.get("strategy_id"),
                "source_step": str(op["step_index"]) if "step_index" in op else None,
                "source_step_index": op.get("step_index"), "agent_id": op["agent_id"],
                "member": op["ask"]["member"], "item": op["ask"]["item"], "field": op["ask"].get("field"),
                "request_revision": group["request_revision"], "at": now(), **outcome})
            group["planning_revision"] = group.get("planning_revision", 0) + 1
            self._event(tx, group, f"{op['name']} {outcome['status']} the request for "
                                   f"{op['ask']['item']}", "ask")
            ops: list[str] = []
            group["pending_asks"] = [o for o in group.get("pending_asks", []) if o != op_id]
            if strategy:
                tx.update(self.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                          {"status": "done", "completed_at": now(), "context_id": op_id, "result": outcome,
                           "claim_generation": op.get("claim_generation", 0)})
                if outcome["status"] == "answered":
                    ops.append(self._strategy_step(tx, group, strategy, op["step_index"] + 1))
                else:
                    self._invalidate_planning(tx, group, {"type": "ask", "id": op_id,
                                                        "status": outcome["status"]})
                    ops.append(self._draft_op(tx, group))
            elif group["state"] == "Revising" and op["draft_key"] == group.get("draft_key") and not group["pending_asks"]:
                ops.append(self._draft_op(tx, group))
            if not strategy:
                tx.update(self.group_ref(group["id"]).collection("planning_steps").document(op_id),
                          {"status": "done", "context_id": op_id, "completed_at": now(), "result": outcome,
                           "claim_generation": op.get("claim_generation", 0)})
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_evaluation(self, op_id: str, evaluation: dict, task_id: str, context_id: str,
                                claim_generation: int | None = None, reply_text: str | None = None) -> list[str]:
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not self._fenced(op, claim_generation):
                return []
            group, evaluations, rechecks, decisions = await self._load(tx, op["group_id"])
            current = (op["proposal_id"] == group.get("current_proposal_id") and group["state"] in ("Evaluating", "AwaitingOwners")
                       and op.get("request_revision") == group["request_revision"]
                       and op.get("membership_revision", group.get("membership_revision", 0)) == group.get("membership_revision", 0)
                       and (op["purpose"] == "recheck") == bool(group.get("rechecking")))
            if current and op["purpose"] == "recheck":
                proposal = (await self.group_ref(group["id"]).collection("proposals")
                            .document(op["proposal_id"]).get(transaction=tx)).to_dict()
                if not await self._has_public_check(tx, group, proposal["terms"]):
                    raise Conflict("The cost needs another look. The organizer can fix it with Edit request.")
            strategy = None
            if current and op["purpose"] == "evaluate" and group.get("active_strategy_id"):
                strategy = (await self.group_ref(group["id"]).collection("strategies")
                            .document(group["active_strategy_id"]).get(transaction=tx)).to_dict()
            if current and not self._work_allowed(tx, group):
                current = False
            record = {"agent_id": op["agent_id"], "proposal_id": op["proposal_id"],
                      "proposal_version": op["proposal_version"], "purpose": op["purpose"],
                      "verdict": evaluation["verdict"], "reasons": evaluation["reasons"],
                      "grant_revision": evaluation["grant_revision"],
                      "context_revision": evaluation["context_revision"], "message_id": evaluation["message_id"],
                      "a2a_task_id": task_id, "a2a_context_id": context_id, "received_at": now(),
                      "late": not current}
            if reply_text is not None:
                record["reply_text"] = reply_text[:REPLY_TEXT_KEPT]
            tx.set(self.group_ref(group["id"]).collection("evaluations").document(op_id), record)
            tx.update(op_ref, {"status": "done", "lease_until": None})
            reasons = ", ".join(r["category"] + (f" on {r['field']}" if r.get("field") else "")
                                for r in evaluation["reasons"])
            label = "freshness check" if op["purpose"] == "recheck" else "evaluation"
            self._event(tx, group, f"{label} from {op['name']} on version "
                                   f"{op['proposal_version']}: {evaluation['verdict']}"
                                   + (f" ({reasons})" if reasons else "") + ("" if current else " [late; history only]"),
                        "evaluation")
            ops: list[str] = []
            if current:
                (rechecks if op["purpose"] == "recheck" else evaluations)[op["agent_id"]] = record
                member = next(m for m in group["members"] if m["agent_id"] == op["agent_id"])
                member.update(grant_revision=evaluation["grant_revision"], context_revision=evaluation["context_revision"])
                group.setdefault("member_context_revisions", {})[member["owner_id"]] = evaluation["context_revision"]
                group["planning_revision"] = group.get("planning_revision", 0) + 1
                if strategy:
                    required = [m["agent_id"] for m in group["members"] if m["required"]]
                    if all(a in evaluations for a in required):
                        ops = [self._strategy_step(tx, group, strategy, group["active_step"])]
                else:
                    plan = plan_next(group, evaluations, rechecks, decisions)
                    if plan:
                        ops = self._apply(tx, group, plan)
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_decision(self, group_id: str, owner_id: str, body: dict) -> list[str]:
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, evaluations, rechecks, decisions = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            existing = decisions.get(owner_id)
            if existing and existing["proposal_id"] == body["proposal_id"]:
                if existing["operation_id"] == body["operation_id"]:
                    return []
                raise Conflict("You've already decided on this plan")
            proposal = (await self.group_ref(group_id).collection("proposals")
                        .document(body["proposal_id"]).get(transaction=tx)).to_dict() or {}
            evaluation = evaluations.get(member["agent_id"])
            if body["decision"] == "approve" and not await self._has_public_check(tx, group, proposal.get("terms", {})):
                raise Conflict("The cost needs another look. The organizer can fix it with Edit request.")
            if body["decision"] == "approve" and unresolved_fields(group["proposal_fields"], proposal.get("terms", {})):
                raise Conflict("The cost isn't known yet. The organizer needs to add it before anyone approves.")
            if body["decision"] == "approve" and evaluation and evaluation["verdict"] != "acceptable":
                raise Conflict("This plan still needs more information before anyone can approve it.")
            if (group["state"] != "AwaitingOwners" or group.get("rechecking")
                    or body["proposal_id"] != group.get("current_proposal_id")
                    or body["proposal_version"] != proposal.get("version")
                    or body["terms_digest"] != proposal.get("terms_digest")
                    or proposal.get("request_revision") != group["request_revision"]
                    or proposal.get("status") != "current"
                    or evaluation is None or body["evaluation_id"] != evaluation["message_id"]):
                raise Conflict("This plan changed before your decision. Look at the latest one.")
            decision = {"owner_id": owner_id, "group_id": group_id, "proposal_id": body["proposal_id"],
                        "proposal_version": proposal["version"], "terms_digest": proposal["terms_digest"],
                        "evaluation_id": body["evaluation_id"], "decision": body["decision"],
                        "operation_id": body["operation_id"], "at": now()}
            if body["decision"] == "reject" and body.get("reason"):
                decision["reason"] = body["reason"]
            tx.set(self.group_ref(group_id).collection("decisions").document(f"{body['proposal_id']}.{owner_id}"),
                   decision)
            verb = "approved" if body["decision"] == "approve" else "declined"
            self._event(tx, group, f"{member['name']} {verb} version {proposal['version']}", "decision")
            decisions[owner_id] = decision
            plan = plan_next(group, evaluations, rechecks, decisions)
            ops = self._apply(tx, group, plan) if plan else []
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_delivery_failure(self, op_id: str, error: str, permanent: bool,
                                      claim_generation: int | None = None,
                                      missing_task: bool = False, new_request: bool = False) -> float | None:
        """Returns the retry delay in seconds, or None when the dispatch gave up. A missing task is sent again with
        the same message; `new_request` (an unreadable answer) asks again with a new message."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if not self._fenced(op, claim_generation):
                return None
            group, *_ = await self._load(tx, op["group_id"])
            attempts = op["attempts"] + 1
            limit = group["limits"]["max_delivery_attempts"]
            gave_up = permanent or attempts >= limit
            delay = None if gave_up else 10.0 * 3 ** (attempts - 1)
            changes = {"status": "failed" if gave_up else "pending", "attempts": attempts, "polls": 0,
                       "lease_until": None, "last_error": error}
            if missing_task and op.get("outbound_message"):
                changes.update(task_id=None, context_id=None)
            if new_request:
                changes.update(task_id=None, context_id=None, outbound_message=None)
            tx.update(op_ref, changes)
            target = "the planner" if op["purpose"] == "draft" else f"{op['name']}"
            text = f"delivery to {target} failed (attempt {attempts} of {limit}): {error}"
            self._event(tx, group, text + ("" if gave_up else f"; retrying in {delay:.0f} s"), "delivery")
            if op["purpose"] == "draft":
                current = group["state"] == "Revising" and op["draft_key"] == group.get("draft_key")
                blocker = ("planner", "Couldn't put a plan together right now. Try again.")
            else:
                current = op["proposal_id"] == group.get("current_proposal_id") and group["state"] in ("Evaluating", "AwaitingOwners")
                blocker = ("offline", f"Couldn't get {op['name']}'s check. Try again.")
            if gave_up and current:
                if op["purpose"] == "draft":
                    group["planner_retry"] = self._planner_retry(op)
                self._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", blocker[1])],
                                            blocker=blocker))
            self._save_group(tx, group)
            return delay
        return await run(self.db.transaction())

    async def record_context_change(self, group_id: str, owner_id: str, body: dict) -> tuple[list[str], str]:
        """Handles a ContextChanged from a member's representative; returns new work and a short outcome."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, evaluations, rechecks, _ = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            if group["state"] == "Revising":
                if body["proposal_id"] != group.get("current_proposal_id"):
                    return [], "No current planning inputs are affected."
                revisions = group.setdefault("member_context_revisions", {})
                if revisions.get(owner_id) == body["context_revision"]:
                    return [], "The current information is already recorded."
                revisions[owner_id] = body["context_revision"]
                member["context_revision"] = body["context_revision"]
                self._invalidate_planning(tx, group, {"type": "context_change", "member": owner_id})
                group["pending_asks"] = []
                ops = [self._draft_op(tx, group)]
                self._save_group(tx, group)
                return ops, "Planning now uses the updated information."
            own = rechecks.get(member["agent_id"]) or evaluations.get(member["agent_id"])
            may_recheck = group["state"] in REEVALUATED_STATES or (group["state"] == "Blocked" and group.get("blocker_kind") == "check")
            if (not may_recheck or body["proposal_id"] != group.get("current_proposal_id")
                    or own is None or own["context_revision"] == body["context_revision"]):
                return [], "Nothing about the current plan is affected."
            if group["state"] == "Agreed":
                group["reopen_requests"] = {**group.get("reopen_requests", {}), owner_id: group["current_proposal_id"]}
                self._event(tx, group, f"{member['name']}'s information changed "
                                       f"after agreement on version {group['current_version']}; the agreement stands "
                                       f"unless {member['name']} confirms reopening", "reopen")
                self._save_group(tx, group)
                return [], "This conflicts with an agreed plan."
            return await self._reevaluate(tx, group, f"version {group['current_version']}: {member['name']}'s "
                                                     "information changed")
        return await run(self.db.transaction())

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
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            requests = group.get("reopen_requests", {})
            if group["state"] != "Agreed" or requests.get(owner_id) != group["current_proposal_id"]:
                raise Conflict("Nothing is waiting for you to reopen.")
            member = self._member(group, owner_id, required=False)
            group["reopen_requests"] = {k: v for k, v in requests.items() if k != owner_id}
            version = group["current_version"]
            if confirmed:
                return await self._reevaluate(tx, group, f"version {version}: {member['name']} confirmed reopening "
                                                         "the agreed plan after their inputs changed")
            self._event(tx, group, f"{member['name']} kept the agreed plan", "reopen")
            self._save_group(tx, group)
            return [], "The agreed plan stands."
        return await run(self.db.transaction())

    async def resume(self, group_id: str, owner_id: str) -> list[str]:
        """Any required member tries a Blocked group again without changing the request: the same terms after an
        agent was offline, otherwise a new draft (or a new wait for joins)."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            if group["state"] != "Blocked":
                raise Conflict("There's nothing to retry right now.")
            if any(m.get("withdrawn") and m["required"] for m in group["members"]):
                raise Conflict("Someone left the group, so planning can't continue.")
            cause = f"{member['name']} tried again"
            if group.get("blocker_kind") in ("offline", "check") and group.get("current_proposal_id"):
                proposal = (await self.group_ref(group_id).collection("proposals")
                            .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
                plan = Plan(transitions=[("Blocked", "Evaluating", f"{cause}; version {group['current_version'] + 1} "
                                                                   "re-evaluates the same terms")],
                            new_terms={"terms": proposal["terms"], "note": proposal.get("note", "")},
                            counts_round=False)
            elif not all(m["joined"] for m in group["members"] if m["required"]):
                plan = Plan(transitions=[("Blocked", "Gathering", cause)])
            elif group.get("blocker_kind") == "planner":
                plan = Plan(transitions=[("Blocked", "Revising", cause)], counts_round=False)
            else:
                raise Conflict("No plan fit this request. The organizer can edit it.")
            ops = self._apply(tx, group, plan)
            if group.get("blocker_kind") == "planner":
                ops.append(self._draft_op(tx, group, group.get("planner_retry")))
            group["blocker"] = group["blocker_kind"] = None
            if group["state"] == "Gathering":
                ops.append(self._deadline_op(tx, group))
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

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
            at = now()
            if group.get("conversation_at") and at <= group["conversation_at"]:
                at = group["conversation_at"] + timedelta(microseconds=1)
            entry["at"] = at
            entry["request_revision"] = group["request_revision"]
            entry["proposal_version"] = group["current_version"]
            group["conversation_at"] = at
            draft = entry.get("request_draft")
            if (draft and draft["request_revision"] == group["request_revision"]
                    and draft.get("research_revision", 0) == group.get("research_revision", 0)):
                group["pending_request_draft"] = {"id": entry["id"], "request_revision": group["request_revision"],
                                                   "research_revision": group.get("research_revision", 0),
                                                   "proposal_version": group["current_version"],
                                                   "suggested_by": draft.get("suggested_by")}
            tx.set(self.group_ref(group_id).collection("conversation").document(entry["id"]), entry)
            self._save_group(tx, group)
            return entry
        return await run(self.db.transaction())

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
                         rechecking=False, pending_asks=[])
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
        @async_transactional
        async def run(tx):
            group, *_ = await self._load(tx, group_id)
            member = self._member(group, owner_id)
            if member["role"] != "organizer":
                raise Conflict("Only the organizer can turn web search on or off")
            if enabled and group["state"] in ("Agreed", "Closed"):
                raise Conflict("Web search can't change once a group is agreed or closed.")
            ops = []
            if group["request"].get("web_search", False) != enabled:
                group["request"]["web_search"] = enabled
                group["research_revision"] = group.get("research_revision", 0) + 1
                group["pending_request_draft"] = None
                self._event(tx, group, f"{member['name']} turned web search {'on' if enabled else 'off'}", "research")
                if group["state"] == "Revising":
                    self._invalidate_planning(tx, group, {"type": "research_permission"})
                    group["pending_asks"] = []
                    ops.append(self._draft_op(tx, group))
                self._save_group(tx, group)
            return ops, group.get("research_revision", 0)
        return await run(self.db.transaction())

    async def research_authorized(self, group_id, *, op=None, owner_id=None):
        snap = await self.group_ref(group_id).get()
        if not snap.exists:
            return False
        group = snap.to_dict()
        if not group["request"].get("web_search") or group["state"] in ("Agreed", "Closed"):
            return False
        if owner_id is not None and not any(m["owner_id"] == owner_id and not m.get("withdrawn") for m in group["members"]):
            return False
        if op is not None:
            current = (await self.db.collection("outbox").document(op["id"]).get()).to_dict()
            return (current is not None and self._fenced(current, op.get("claim_generation"))
                    and self._planning_current(group, current) and group["state"] == "Revising")
        return True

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
        from schemas.proposals import domains
        from schemas.research import merge_options, prepare_research, validate_result, validate_research, public_sources
        validate_result(result)
        @async_transactional
        async def run(tx):
            op = (await self.db.collection("outbox").document(op_id).get(transaction=tx)).to_dict()
            group, *_ = await self._load(tx, op["group_id"])
            if not self._fenced(op, generation) or not self._planning_current(group, op) or group["state"] != "Revising":
                raise Conflict("Research no longer belongs to the current request")
            if not group["request"].get("web_search"):
                raise Conflict("Web search is off for this request")
            if key in group.get("research_keys", []):
                return group
            config = domains()[group["domain"]]["research"]
            group["request"] = prepare_research(domains()[group["domain"]], group["request"])
            research = group["request"]["research"]
            if config["choices_field"]:
                current = group["request"]["values"].get(config["choices_field"], [])
                group["request"]["values"][config["choices_field"]] = merge_options(current, result["choices"], research)
            research["sources"] = (research.get("sources", []) + result["sources"])[-30:]
            research["status"] = result["status"]
            validate_research(research)
            if result["status"] == "complete" or (result["choices"] and result["sources"]):
                group["research_keys"] = (group.get("research_keys", []) + [key])[-30:]
            tx.set(self.group_ref(group["id"]).collection("research").document(key), {**result, "at": now(),
                   "request_revision": group["request_revision"], "op_id": op_id})
            self._event(tx, group, "Checked public sources" if result["sources"] else "Didn't find any options", "research",
                        sources=public_sources(result["sources"]))
            self._save_group(tx, group)
            return group
        return await run(self.db.transaction())
