"""Transactional participant evaluations, exact owner decisions and freshness changes.

Each operation uses the lifecycle facade for shared reads, transition writes and outbox records.
External model and network calls remain outside these transactions.
"""

from google.cloud.firestore import AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter
from schemas.proposals import unresolved_fields
from coordinator.app.lifecycle_rules import (MISSING_TASK_RESEND_SECONDS, MISSING_TASK_RESENDS, REEVALUATED_STATES,
                                             REPLY_TEXT_KEPT, Conflict, Plan, plan_next, revise)


async def record_evaluation(lifecycle, op_id: str, evaluation: dict, task_id: str, context_id: str,
                            claim_generation: int | None = None, reply_text: str | None = None) -> list[str]:
    @async_transactional
    async def run(tx: AsyncTransaction):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not lifecycle._fenced(op, claim_generation):
            return []
        group, evaluations, rechecks, decisions = await lifecycle._load(tx, op["group_id"])
        current = (op["proposal_id"] == group.get("current_proposal_id") and group["state"] in ("Evaluating", "AwaitingOwners")
                   and op.get("request_revision") == group["request_revision"]
                   and op.get("membership_revision", group.get("membership_revision", 0)) == group.get("membership_revision", 0)
                   and (op["purpose"] == "recheck") == bool(group.get("rechecking")))
        if current and op["purpose"] == "recheck":
            proposal = (await lifecycle.group_ref(group["id"]).collection("proposals")
                        .document(op["proposal_id"]).get(transaction=tx)).to_dict()
            if not await lifecycle._has_public_check(tx, group, proposal["terms"]):
                raise Conflict("The cost needs another look. The organizer can fix it with Edit request.")
        strategy = None
        if current and op["purpose"] == "evaluate" and group.get("active_strategy_id"):
            strategy = (await lifecycle.group_ref(group["id"]).collection("strategies")
                        .document(group["active_strategy_id"]).get(transaction=tx)).to_dict()
        if current and not lifecycle._work_allowed(tx, group):
            current = False
        record = {"agent_id": op["agent_id"], "proposal_id": op["proposal_id"],
                  "proposal_version": op["proposal_version"], "purpose": op["purpose"],
                  "verdict": evaluation["verdict"], "reasons": evaluation["reasons"],
                  "grant_revision": evaluation["grant_revision"],
                  "context_revision": evaluation["context_revision"], "message_id": evaluation["message_id"],
                  "a2a_task_id": task_id, "a2a_context_id": context_id, "received_at": lifecycle._now(),
                  "late": not current}
        skip = (group.get("skipped_answers") or {}).get(
            next(m["owner_id"] for m in group["members"] if m["agent_id"] == op["agent_id"]))
        if (skip and skip["request_revision"] == group["request_revision"] and op["purpose"] == "evaluate"
                and record["verdict"] == "owner_input_required"):
            # The organizer stopped waiting for this member, so a later plan's question is not waited on either.
            record.update(verdict="objection", reasons=[{"category": "hard_requirement"}], skipped_by=skip["by"])
        if reply_text is not None:
            record["reply_text"] = reply_text[:REPLY_TEXT_KEPT]
        tx.set(lifecycle.group_ref(group["id"]).collection("evaluations").document(op_id), record)
        tx.update(op_ref, {"status": "done", "lease_until": None})
        reasons = ", ".join(r["category"] + (f" on {r['field']}" if r.get("field") else "")
                            for r in evaluation["reasons"])
        label = "freshness check" if op["purpose"] == "recheck" else "evaluation"
        lifecycle._event(tx, group, f"{label} from {op['name']} on version "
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
                    ops = [lifecycle._strategy_step(tx, group, strategy, group["active_step"])]
            else:
                plan = plan_next(group, evaluations, rechecks, decisions)
                if plan:
                    ops = lifecycle._apply(tx, group, plan)
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_decision(lifecycle, group_id: str, owner_id: str, body: dict) -> list[str]:
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, evaluations, rechecks, decisions = await lifecycle._load(tx, group_id)
        member = lifecycle._member(group, owner_id)
        existing = decisions.get(owner_id)
        if existing and existing["proposal_id"] == body["proposal_id"]:
            if existing["operation_id"] == body["operation_id"]:
                return []
            raise Conflict("You've already decided on this plan")
        proposal = (await lifecycle.group_ref(group_id).collection("proposals")
                    .document(body["proposal_id"]).get(transaction=tx)).to_dict() or {}
        evaluation = evaluations.get(member["agent_id"])
        if body["decision"] == "approve" and not await lifecycle._has_public_check(tx, group, proposal.get("terms", {})):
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
                    "operation_id": body["operation_id"], "at": lifecycle._now()}
        if body["decision"] == "reject" and body.get("reason"):
            decision["reason"] = body["reason"]
        tx.set(lifecycle.group_ref(group_id).collection("decisions").document(f"{body['proposal_id']}.{owner_id}"),
               decision)
        verb = "approved" if body["decision"] == "approve" else "declined"
        lifecycle._event(tx, group, f"{member['name']} {verb} version {proposal['version']}", "decision")
        decisions[owner_id] = decision
        plan = plan_next(group, evaluations, rechecks, decisions)
        ops = lifecycle._apply(tx, group, plan) if plan else []
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def skip_answer(lifecycle, group_id: str, organizer_id: str, member_owner_id: str) -> list[str]:
    """The organizer stops waiting for a member's answer to a private question. The member's check counts as an
    objection and planning moves on; the question and the note behind it stay private to the member."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, evaluations, rechecks, decisions = await lifecycle._load(tx, group_id)
        organizer = lifecycle._member(group, organizer_id)
        if organizer["role"] != "organizer":
            raise Conflict("Only the organizer can skip an answer.")
        member = lifecycle._member(group, member_owner_id)
        evaluation = evaluations.get(member["agent_id"])
        if (group["state"] != "AwaitingOwners" or group.get("rechecking") or evaluation is None
                or evaluation["verdict"] != "owner_input_required"):
            raise Conflict(f"{member['name']} isn't being asked anything right now.")
        where = FieldFilter("proposal_id", "==", group["current_proposal_id"])
        [saved] = [s for s in await lifecycle.group_ref(group_id).collection("evaluations").where(filter=where)
                   .get(transaction=tx) if s.get("agent_id") == member["agent_id"] and not s.get("late")
                   and s.get("purpose") == "evaluate"]
        tx.update(saved.reference, {"verdict": "objection", "reasons": [{"category": "hard_requirement"}],
                                    "skipped_by": organizer_id})
        group.setdefault("skipped_answers", {})[member_owner_id] = {"by": organizer_id,
                                                                    "request_revision": group["request_revision"]}
        version = group["current_version"]
        lifecycle._event(tx, group, f"{organizer['name']} stopped waiting for {member['name']}'s answer "
                                    f"on version {version}", "decision")
        plan = revise(group, "AwaitingOwners", f"version {version}: {member['name']}'s answer was skipped, "
                                               "so it counts as an objection")
        ops = lifecycle._apply(tx, group, plan)
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_delivery_failure(lifecycle, op_id: str, error: str, permanent: bool,
                                  claim_generation: int | None = None,
                                  missing_task: bool = False, new_request: bool = False) -> float | None:
    """Returns the retry delay in seconds, or None when the dispatch gave up. A missing task is sent again with
    the same message; the first such resend per dispatch uses no delivery attempt, so a participant restart
    that also made earlier attempts fail does not block the group. `new_request` (an unreadable answer) asks
    again with a new message."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not lifecycle._fenced(op, claim_generation):
            return None
        group, *_ = await lifecycle._load(tx, op["group_id"])
        resends = op.get("missing_task_resends", 0)
        if missing_task and op.get("outbound_message") and resends < MISSING_TASK_RESENDS:
            tx.update(op_ref, {"status": "pending", "polls": 0, "lease_until": None, "last_error": error,
                               "task_id": None, "context_id": None, "missing_task_resends": resends + 1})
            target = "the planner" if op["purpose"] == "draft" else f"{op['name']}"
            lifecycle._event(tx, group, f"{target}'s agent lost the task; sending it again", "delivery")
            lifecycle._save_group(tx, group)
            return MISSING_TASK_RESEND_SECONDS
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
        lifecycle._event(tx, group, text + ("" if gave_up else f"; retrying in {delay:.0f} s"), "delivery")
        if op["purpose"] == "draft":
            current = group["state"] == "Revising" and op["draft_key"] == group.get("draft_key")
            blocker = ("planner", "Couldn't put a plan together right now. Try again.")
        else:
            current = op["proposal_id"] == group.get("current_proposal_id") and group["state"] in ("Evaluating", "AwaitingOwners")
            blocker = ("offline", f"Couldn't get {op['name']}'s check. Try again.")
        if gave_up and current:
            if op["purpose"] == "draft":
                group["planner_retry"] = lifecycle._planner_retry(op)
            lifecycle._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", blocker[1])],
                                        blocker=blocker))
        lifecycle._save_group(tx, group)
        return delay
    return await run(lifecycle.db.transaction())


async def record_context_change(lifecycle, group_id: str, owner_id: str, body: dict) -> tuple[list[str], str]:
    """Handles a ContextChanged from a member's representative; returns new work and a short outcome."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, evaluations, rechecks, _ = await lifecycle._load(tx, group_id)
        member = lifecycle._member(group, owner_id)
        if group["state"] == "Revising":
            if body["proposal_id"] != group.get("current_proposal_id"):
                return [], "No current planning inputs are affected."
            revisions = group.setdefault("member_context_revisions", {})
            if revisions.get(owner_id) == body["context_revision"]:
                return [], "The current information is already recorded."
            revisions[owner_id] = body["context_revision"]
            member["context_revision"] = body["context_revision"]
            lifecycle._invalidate_planning(tx, group, {"type": "context_change", "member": owner_id})
            group["pending_asks"] = []
            ops = [lifecycle._draft_op(tx, group)]
            lifecycle._save_group(tx, group)
            return ops, "Planning now uses the updated information."
        own = rechecks.get(member["agent_id"]) or evaluations.get(member["agent_id"])
        may_recheck = group["state"] in REEVALUATED_STATES or (group["state"] == "Blocked" and group.get("blocker_kind") == "check")
        if (not may_recheck or body["proposal_id"] != group.get("current_proposal_id")
                or own is None or own["context_revision"] == body["context_revision"]):
            return [], "Nothing about the current plan is affected."
        if group["state"] == "Agreed":
            group["reopen_requests"] = {**group.get("reopen_requests", {}), owner_id: group["current_proposal_id"]}
            lifecycle._event(tx, group, f"{member['name']}'s information changed "
                                   f"after agreement on version {group['current_version']}; the agreement stands "
                                   f"unless {member['name']} confirms reopening", "reopen")
            lifecycle._save_group(tx, group)
            return [], "This conflicts with an agreed plan."
        return await lifecycle._reevaluate(tx, group, f"version {group['current_version']}: {member['name']}'s "
                                                 "information changed")
    return await run(lifecycle.db.transaction())


async def reopen(lifecycle, group_id: str, owner_id: str, confirmed: bool) -> tuple[list[str], str]:
    """The owner whose inputs changed after Agreed confirms reopening the group, or keeps the agreed plan."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, *_ = await lifecycle._load(tx, group_id)
        requests = group.get("reopen_requests", {})
        if group["state"] != "Agreed" or requests.get(owner_id) != group["current_proposal_id"]:
            raise Conflict("Nothing is waiting for you to reopen.")
        member = lifecycle._member(group, owner_id, required=False)
        group["reopen_requests"] = {k: v for k, v in requests.items() if k != owner_id}
        version = group["current_version"]
        if confirmed:
            return await lifecycle._reevaluate(tx, group, f"version {version}: {member['name']} confirmed reopening "
                                                     "the agreed plan after their inputs changed")
        lifecycle._event(tx, group, f"{member['name']} kept the agreed plan", "reopen")
        lifecycle._save_group(tx, group)
        return [], "The agreed plan stands."
    return await run(lifecycle.db.transaction())


async def resume(lifecycle, group_id: str, owner_id: str) -> list[str]:
    """Any required member tries a Blocked group again without changing the request: the same terms after an
    agent was offline, otherwise a new draft (or a new wait for joins)."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        group, *_ = await lifecycle._load(tx, group_id)
        member = lifecycle._member(group, owner_id)
        if group["state"] != "Blocked":
            raise Conflict("There's nothing to retry right now.")
        if any(m.get("withdrawn") and m["required"] for m in group["members"]):
            raise Conflict("Someone left the group, so planning can't continue.")
        cause = f"{member['name']} tried again"
        if group.get("blocker_kind") in ("offline", "check") and group.get("current_proposal_id"):
            proposal = (await lifecycle.group_ref(group_id).collection("proposals")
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
        ops = lifecycle._apply(tx, group, plan)
        if group.get("blocker_kind") == "planner":
            ops.append(lifecycle._draft_op(tx, group, group.get("planner_retry")))
        group["blocker"] = group["blocker_kind"] = None
        if group["state"] == "Gathering":
            ops.append(lifecycle._deadline_op(tx, group))
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())
