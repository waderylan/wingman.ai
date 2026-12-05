"""Transactional group creation, joining, membership changes and departure history.

Each operation uses the lifecycle facade for shared reads, transition writes and outbox records.
External model and network calls remain outside these transactions.
"""

import asyncio
import copy
import uuid
from datetime import timedelta
from google.api_core.exceptions import Aborted, DeadlineExceeded
from google.cloud.firestore import AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter
from coordinator.app.lifecycle_rules import (
    REQUEST_KEYS, LIMITS, PLANNING_LIMITS, SHARE, Conflict, MembershipBusy, terms_digest, Plan, _names,
    plan_next, revise, reevaluate,
)


DEPARTURE_COLLECTIONS = ("proposals", "evaluations", "decisions", "planner_context", "context_requests",
                         "strategies", "planning_steps")


async def departure_records(lifecycle, tx, group_id):
    """Read mutable shared history before any writes in the departure transaction."""
    records = {}
    for name in DEPARTURE_COLLECTIONS:
        records[name] = await lifecycle.group_ref(group_id).collection(name).get(transaction=tx)
    return records


def save_departure(lifecycle, tx, group, owner_id, records, pending):
    """Freeze mutable history in separate documents, keeping the group snapshot bounded."""
    ref = lifecycle.group_ref(group["id"]).collection("departures").document(owner_id)
    tx.set(ref, {**copy.deepcopy(group), "departure_records": True, "departure_owner_id": owner_id})
    for name, snapshots in records.items():
        for snap in snapshots:
            tx.set(ref.collection(name).document(snap.id), snap.to_dict())
    delivery_keys = ("group_id", "agent_id", "name", "purpose", "status", "attempts", "last_error",
                     "created_at", "message_id", "task_id", "context_id", "proposal_id", "ask")
    for snap in pending:
        record = snap.to_dict()
        if record["purpose"] in ("evaluate", "recheck", "ask"):
            tx.set(ref.collection("outbox").document(snap.id),
                   {k: copy.deepcopy(v) for k, v in record.items() if k in delivery_keys})


def restart_membership_check(lifecycle, tx, group, proposal, pending, rechecks, member_id, action, text):
    """After people were added or removed: cancel unfinished work, drop pending asks and the freshness check, and
    plan again with the current members. Exact terms and approvals stay when the public check still passes."""
    # A replacement with the same operation id starts above every prior worker's claim generation.
    group["operation_generation"] = max([group.get("operation_generation", 0),
        *(s.to_dict().get("claim_generation", 0) for s in pending)]) + 1
    for snap in pending:
        record = snap.to_dict()
        if record["status"] not in ("done", "failed", "superseded"):
            tx.update(snap.reference, {"status": "superseded", "lease_until": None})
    for agent_id in rechecks:
        tx.update(lifecycle.group_ref(group["id"]).collection("evaluations").document(
            f"{group['current_proposal_id']}.recheck.{agent_id}"), {"late": True})
    group["reopen_requests"] = {k: v for k, v in group.get("reopen_requests", {}).items() if k != member_id}
    group["membership_revision"] = group.get("membership_revision", 0) + 1
    group["planning_revision"] = group.get("planning_revision", 0) + 1
    group["active_strategy_id"] = None
    group["previous_strategy_id"] = None
    group["active_step"] = None
    group["planning_trigger"] = {"type": "membership_change", "member": member_id, "action": action}
    group["pending_asks"] = []
    group["pending_request_draft"] = None
    group["membership_check_pending"] = True
    if group.get("planning_active_since"):
        budget = group.setdefault("planning_budget", {"attempts": 0, "reserved_tokens": 0,
                                                     "charged_tokens": 0, "active_seconds": 0})
        budget["active_seconds"] += max(0, (lifecycle._now() - group["planning_active_since"]).total_seconds())
        group["planning_active_since"] = None
        group["planning_deadline_id"] = None
    group["rechecking"] = False
    group["blocker"] = group["blocker_kind"] = None
    if lifecycle._membership_proposal_current(group, proposal):
        tx.update(lifecycle.group_ref(group["id"]).collection("proposals").document(group["current_proposal_id"]),
                  {"status": "current"})
    lifecycle._event(tx, group, text, "membership")
    return lifecycle._membership_work(tx, group, proposal)


async def change_member(lifecycle, group_id, owner_id, action, target_id, operation_id, conversation_generation=None):
    """Apply an authenticated member's invitation or the organizer's removal, once per chat operation."""
    from coordinator.app.friends import friendship_id
    @async_transactional
    async def run(tx):
        group, _, rechecks, _ = await lifecycle._load(tx, group_id)
        if conversation_generation is not None:
            from coordinator.app.conversation_transactions import require_claim
            await require_claim(lifecycle, tx, group_id, operation_id, conversation_generation)
        actor = lifecycle._member(group, owner_id)
        if group["state"] == "Closed":
            raise Conflict("This group is closed")
        proposal = ((await lifecycle.group_ref(group_id).collection("proposals").document(group["current_proposal_id"])
                     .get(transaction=tx)).to_dict()) if group.get("current_proposal_id") else None
        receipt_ref = lifecycle.group_ref(group_id).collection("membership_changes").document(operation_id)
        receipt = (await receipt_ref.get(transaction=tx)).to_dict()
        identity = {"owner_id": owner_id, "action": action, "target": target_id}
        if receipt:
            if any(receipt.get(k) != v for k, v in identity.items()):
                raise Conflict("This message already made a different membership change")
            pending = await lifecycle.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
            return [s.id for s in pending if s.to_dict()["status"] == "pending"], receipt["text"]
        target = next((m for m in group["members"] if m["owner_id"] == target_id), None)
        if action == "add":
            if target:
                raise Conflict("Someone who left cannot rejoin this group" if target.get("withdrawn") else
                               f"{target['name']} is already in this group")
            from schemas.validation import schema
            maximum = schema("group-request.schema.json")["properties"]["invitees"]["maxItems"] + 1
            if sum(not m.get("withdrawn") for m in group["members"]) >= maximum:
                raise Conflict(f"This group already has {maximum} people")
            friend = (await lifecycle.db.collection("friendships").document(friendship_id(owner_id, target_id)).get(transaction=tx)).to_dict()
            if not friend or friend.get("status") != "accepted":
                raise Conflict("You can only add your accepted friends")
            person = (await lifecycle.db.collection("owners").document(target_id).get(transaction=tx)).to_dict()
            agents = await lifecycle.db.collection("agents").where(filter=FieldFilter("owner_id", "==", target_id)).get(transaction=tx)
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
        pending = await lifecycle.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
        departing_records = await departure_records(lifecycle, tx, group_id) if action == "remove" else {}
        if action == "add":
            group["members"].append(target)
            group["member_owner_ids"].append(target_id)
            text = f"{actor['name']} added {target['name']}. Waiting for them to join and check the plan."
        else:
            target.update(required=False, withdrawn=True, removed=True, withdrawn_at=lifecycle._now(), joined=False, shares=[])
            save_departure(lifecycle, tx, group, target_id, departing_records, pending)
            text = f"{actor['name']} removed {target['name']}. Everyone else's approvals still stand."
        ops = restart_membership_check(lifecycle, tx, group, proposal, pending, rechecks, target_id, action, text)
        tx.set(receipt_ref, {**identity, "text": text, "at": lifecycle._now()})
        lifecycle._save_group(tx, group)
        return ops, text
    lock = lifecycle._membership_locks.setdefault(group_id, asyncio.Lock())
    try:
        async with lock:
            return await run(lifecycle.db.transaction())
    except (Aborted, DeadlineExceeded) as exc:
        raise MembershipBusy from exc
    except ValueError as exc:
        if isinstance(exc.__cause__, Aborted):
            raise MembershipBusy from exc
        raise


async def record_membership_check(lifecycle, op_id, claim_generation, check):
    """Keep exact terms and approvals when current membership still satisfies the public request."""
    @async_transactional
    async def run(tx):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not op or not lifecycle._fenced(op, claim_generation):
            return []
        group, evaluations, rechecks, decisions = await lifecycle._load(tx, op["group_id"])
        proposal = ((await lifecycle.group_ref(group["id"]).collection("proposals").document(op["proposal_id"])
                     .get(transaction=tx)).to_dict()) if op.get("proposal_id") else None
        if (group["state"] != "Revising" or not lifecycle._planning_current(group, op)
                or not group.get("membership_check_pending")):
            tx.update(op_ref, {"status": "superseded", "lease_until": None})
            return []
        tx.update(op_ref, {"status": "done", "lease_until": None})
        group.pop("membership_check_pending", None)
        if check["status"] != "consistent" or not lifecycle._membership_proposal_current(group, proposal):
            # The check's reason stays in the saved check; the visible text is fixed.
            plan = revise(group, group["state"], "The group changed")
            ops = lifecycle._apply(tx, group, plan)
        else:
            group["state"] = "Evaluating"
            missing = [m for m in group["members"] if m["required"] and m["agent_id"] not in evaluations]
            ops = [lifecycle._op(tx, f"{group['current_proposal_id']}.evaluate.{m['agent_id']}", group,
                            "evaluate", m["agent_id"], m["name"]) for m in missing]
            plan = plan_next(group, evaluations, rechecks, decisions)
            if plan:
                ops += lifecycle._apply(tx, group, plan)
                if group["state"] == "AwaitingOwners":
                    following = plan_next(group, evaluations, rechecks, decisions)
                    if following:
                        ops += lifecycle._apply(tx, group, following)
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def withdraw(lifecycle, group_id: str, owner_id: str) -> list[str]:
    """A member leaves. Before agreement, a participant's departure is handled like an organizer's removal: planning
    continues with the others. The organizer leaving stops planning; after agreement the plan stands."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, _, rechecks, _ = await lifecycle._load(tx, group_id)
        member = next((m for m in group["members"] if m["owner_id"] == owner_id), None)
        if member is None:
            raise Conflict("You're not in this group")
        if member.get("withdrawn"):
            return []
        pending = await lifecycle.db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get(transaction=tx)
        records = await departure_records(lifecycle, tx, group_id)
        continuing = member["role"] != "organizer" and group["state"] not in ("Agreed", "Closed")
        proposal = ((await lifecycle.group_ref(group_id).collection("proposals").document(group["current_proposal_id"])
                     .get(transaction=tx)).to_dict()) if continuing and group.get("current_proposal_id") else None
        member.update(withdrawn=True, withdrawn_at=lifecycle._now(), joined=False, shares=[])
        save_departure(lifecycle, tx, group, owner_id, records, pending)
        if continuing:
            member["required"] = False
            text = f"{member['name']} left the group. Everyone else's approvals still stand."
            ops = restart_membership_check(lifecycle, tx, group, proposal, pending, rechecks, owner_id, "leave", text)
            lifecycle._save_group(tx, group)
            return ops
        group["reopen_requests"] = {k: v for k, v in group.get("reopen_requests", {}).items() if k != owner_id}
        if group["state"] not in ("Agreed", "Closed"):
            lifecycle._invalidate_planning(tx, group, {"type": "withdrawal", "member": owner_id})
        for snap in pending:
            record = snap.to_dict()
            if record["purpose"] == "agreed" and record["agent_id"] != member["agent_id"]:
                continue  # the agreed plan stands for everyone else
            if record["status"] not in ("done", "failed", "superseded"):
                tx.update(snap.reference, {"status": "superseded", "lease_until": None})
        if group["state"] not in ("Agreed", "Closed"):
            text = f"{member['name']} left the group. Planning stops."
            lifecycle._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", text)], blocker=("withdrawal", text)))
        else:
            text = f"{member['name']} left the group" + (". The agreed plan stands." if group["state"] == "Agreed" else "")
            lifecycle._event(tx, group, text, "withdrawal")
        lifecycle._save_group(tx, group)
        return []
    return await run(lifecycle.db.transaction())


async def create(lifecycle, organizer: dict, request: dict, domain: dict, invitees: list[dict],
                 operation_id: str | None = None) -> tuple[str, list[str]]:
    """Creates a group from a validated request: Draft and start are one action, so it opens in Gathering.
    `organizer` and each of `invitees` are {"id", "name", "agent_id"}."""
    group_id = (f"group-{terms_digest({'owner': organizer['id'], 'operation': operation_id})[:32]}" if operation_id
                else f"{domain['id']}-{uuid.uuid4().hex[:8]}")
    original_digest = terms_digest(request)

    @async_transactional
    async def run(tx: AsyncTransaction):
        if operation_id:
            receipt = await lifecycle.creation_receipt(organizer["id"], operation_id, request, transaction=tx)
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
                 "created_at": lifecycle._now()}
        lifecycle._event(tx, group, f"{organizer['name']} created the group", "transition", from_state="Draft",
                    to_state="Gathering")
        group["state"] = "Gathering"
        ops = [lifecycle._deadline_op(tx, group)]
        lifecycle._save_group(tx, group)
        return ops
    return group_id, await run(lifecycle.db.transaction())


async def join(lifecycle, group_id: str, owner_id: str, operations: list[str]) -> list[str]:
    """A member's agent joins with the operations its owner's grant permits (names only; the grant stays
    with the agent). Joining again updates the shared operations."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, *_ = await lifecycle._load(tx, group_id)
        member = lifecycle._member(group, owner_id, required=False)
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
            proposal = (await lifecycle.group_ref(group_id).collection("proposals")
                        .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
        member.update(joined=True, shares=sorted(set(operations)))
        lifecycle._event(tx, group, f"{member['name']} {'joined' if first else 'updated sharing'}", "join")
        ops = []
        if group.get("membership_check_pending") and first:
            ops = lifecycle._membership_work(tx, group, proposal)
        elif group["state"] == "Gathering" and all(m["joined"] for m in group["members"] if m["required"]):
            ops = lifecycle._apply(tx, group, Plan(transitions=[("Gathering", "Revising",
                                                            "Everyone joined; planning the first plan")], draft=True))
        elif changed and group["state"] == "Revising":
            lifecycle._invalidate_planning(tx, group, {"type": "sharing_change", "member": owner_id})
            group["pending_asks"] = []
            ops = [lifecycle._draft_op(tx, group)]
        elif changed and group["state"] in ("Evaluating", "AwaitingOwners"):
            lifecycle._invalidate_planning(tx, group, {"type": "sharing_change", "member": owner_id})
            ops = lifecycle._apply(tx, group, reevaluate(group, proposal, f"{member['name']} updated sharing"))
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_deadline(lifecycle, op_id: str, claim_generation: int | None = None):
    @async_transactional
    async def run(tx: AsyncTransaction):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not lifecycle._fenced(op, claim_generation):
            return
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if op.get("deadline_kind") == "planning" and op_id == group.get("planning_deadline_id"):
            used = group.get("planning_budget", {}).get("active_seconds", 0)
            if group.get("planning_active_since"):
                used += (lifecycle._now() - group["planning_active_since"]).total_seconds()
            remaining = group.get("planning_limits", PLANNING_LIMITS)["active_seconds"] - used
            if remaining > 0:
                tx.update(op_ref, {"not_before": lifecycle._now() + timedelta(seconds=remaining), "lease_until": None})
                return remaining
            lifecycle._blocked(tx, group, "Planning ran out of time.")
            lifecycle._save_group(tx, group)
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
            lifecycle._apply(tx, group, Plan(transitions=[("Gathering", "Blocked", text)], blocker=("join", text)))
            lifecycle._save_group(tx, group)
    await run(lifecycle.db.transaction())
