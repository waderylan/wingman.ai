"""Transactional admission and completion of saved planning work and its cumulative budgets.

Each operation uses the lifecycle facade for shared reads, transition writes and outbox records.
External model and network calls remain outside these transactions.
"""

import math
import uuid
from google.cloud.firestore import AsyncTransaction, async_transactional
from coordinator.app.lifecycle_rules import (
    PLANNING_LIMITS, Conflict, terms_digest, Plan, plan_next, missing_information, revise,
)


async def admit_model_attempt(lifecycle, purpose: dict, metadata: dict) -> str:
    """Reserve one physical provider attempt before network I/O, including failed and stale work."""
    attempt_id = uuid.uuid4().hex
    @async_transactional
    async def run(tx):
        group, *_ = await lifecycle._load(tx, purpose["group_id"])
        op = (await lifecycle.db.collection("outbox").document(purpose["op_id"]).get(transaction=tx)).to_dict()
        if (not op or not lifecycle._fenced(op, purpose.get("claim_generation")) or
                not lifecycle._planning_current(group, op) or group["state"] != "Revising"):
            return "stale planning attempt"
        step_ref = lifecycle.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]) if op.get("step_id") else None
        step = (await step_ref.get(transaction=tx)).to_dict() if step_ref else None
        budget = group.setdefault("planning_budget", {"attempts": 0, "reserved_tokens": 0,
                                                     "charged_tokens": 0, "active_seconds": 0})
        reservation = max(1, int(metadata["reservation_tokens"]))
        active = budget.get("active_seconds", 0)
        if group.get("planning_active_since"):
            active += (lifecycle._now() - group["planning_active_since"]).total_seconds()
        limits = group.get("planning_limits", PLANNING_LIMITS)
        reason = ("Planning ran out of tries." if budget["attempts"] >= limits["attempts"] else
                  "Planning ran out of room." if budget["reserved_tokens"] + budget["charged_tokens"] + reservation > limits["tokens"] else
                  "Planning ran out of time." if active >= limits["active_seconds"] else None)
        if reason:
            lifecycle._blocked(tx, group, reason)
            lifecycle._save_group(tx, group)
            return reason
        budget["attempts"] += 1
        budget["reserved_tokens"] += reservation
        tx.set(lifecycle.db.collection("model_calls").document(attempt_id), {
            "id": attempt_id, **purpose, **metadata, "status": "intent", "started_at": lifecycle._now(),
            "reservation_tokens": reservation})
        tx.update(lifecycle.db.collection("outbox").document(purpose["op_id"]),
                  {"model_attempt_ids": [*op.get("model_attempt_ids", []), attempt_id]})
        if step:
            tx.update(step_ref, {"attempt_ids": [*step.get("attempt_ids", []), attempt_id],
                                 "claim_generation": op.get("claim_generation", 0)})
        lifecycle._save_group(tx, group)
        return None
    reason = await run(lifecycle.db.transaction())
    if reason:
        raise Conflict(reason)
    return attempt_id


async def finish_model_attempt(lifecycle, attempt_id: str, result: dict):
    @async_transactional
    async def run(tx):
        ref = lifecycle.db.collection("model_calls").document(attempt_id)
        record = (await ref.get(transaction=tx)).to_dict()
        if not record or record.get("budget_finished"):
            return
        group, *_ = await lifecycle._load(tx, record["group_id"])
        op = (await lifecycle.db.collection("outbox").document(record["op_id"]).get(transaction=tx)).to_dict()
        usage = result.get("usage") or {}
        incoming = usage.get("prompt_tokens", usage.get("input_tokens"))
        outgoing = usage.get("completion_tokens", usage.get("output_tokens"))
        measured = all(isinstance(value, (int, float)) and not isinstance(value, bool) and
                       math.isfinite(value) and value >= 0 for value in (incoming, outgoing))
        # A 429 refusal arrives before inference and uses no tokens; any other unknown usage keeps the reservation.
        refused = result.get("refused") is True
        usage_unknown = not (measured or refused)
        if record["request_revision"] != group["request_revision"]:
            tx.set(ref, {**result, "budget_finished": True, "finished_at": lifecycle._now(),
                         "usage_unknown": usage_unknown, "superseded": True}, merge=True)
            return
        budget = group["planning_budget"]
        reserved = record["reservation_tokens"]
        budget["reserved_tokens"] -= reserved
        budget["charged_tokens"] += int(incoming + outgoing) if measured else 0 if refused else reserved
        tx.set(ref, {**result, "budget_finished": True, "finished_at": lifecycle._now(), "usage_unknown": usage_unknown,
                     "superseded": not op or not lifecycle._fenced(op, record.get("claim_generation")) or
                     not lifecycle._planning_current(group, op)}, merge=True)
        if budget["charged_tokens"] + budget["reserved_tokens"] > group.get("planning_limits", PLANNING_LIMITS)["tokens"]:
            lifecycle._blocked(tx, group, "Planning ran out of room.")
        lifecycle._save_group(tx, group)
    await run(lifecycle.db.transaction())


async def record_strategy(lifecycle, op_id: str, result: dict, claim_generation: int) -> list[str]:
    from coordinator.app.planning import strategy_changed
    @async_transactional
    async def run(tx):
        ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await ref.get(transaction=tx)).to_dict()
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if not lifecycle._fenced(op, claim_generation):
            return []
        if not lifecycle._planning_current(group, op) or group["state"] != "Revising":
            tx.update(ref, {"status": "superseded", "lease_until": None})
            return []
        if not lifecycle._work_allowed(tx, group):
            tx.update(ref, {"status": "superseded", "lease_until": None})
            lifecycle._save_group(tx, group)
            return []
        previous = group.get("previous_strategy_id")
        prior = ((await lifecycle.group_ref(group["id"]).collection("strategies").document(previous)
                  .get(transaction=tx)).to_dict()) if previous else None
        execution = "initial" if prior is None else "revised" if strategy_changed(group, prior, result) else "continued"
        tx.update(ref, {"status": "done", "lease_until": None})
        replacements = group.get("strategy_replacements", 0)
        if replacements > group.get("planning_limits", PLANNING_LIMITS)["replacements"]:
            lifecycle._blocked(tx, group, "Planning stopped after too many restarts.")
            lifecycle._save_group(tx, group)
            return []
        group["strategy_revision"] = group.get("strategy_revision", 0) + 1
        group["strategy_replacements"] = replacements
        strategy_id = f"{group['id']}.r{group['request_revision']}.s{group['strategy_revision']}"
        strategy = {**result, "id": strategy_id, "revision": group["strategy_revision"],
                    "execution": execution,
                    "request_revision": group["request_revision"], "predecessor_id": previous,
                    "source_op_id": op_id, "model_attempt_ids": op.get("model_attempt_ids", []),
                    "trigger": group.get("planning_trigger"), "created_at": lifecycle._now()}
        tx.set(lifecycle.group_ref(group["id"]).collection("strategies").document(strategy_id), strategy)
        group["active_strategy_id"] = strategy_id
        lifecycle._event(tx, group, "Planning a revision" if previous else "Planning the proposal", "planning",
                    strategy_id=strategy_id, outcome="generated", execution=execution)
        ops = [lifecycle._strategy_step(tx, group, strategy, 0)]
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def invalidate_strategy(lifecycle, op_id: str, claim_generation: int, reason: str,
                              conflicts: list[dict] | None = None) -> list[str]:
    @async_transactional
    async def run(tx):
        ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await ref.get(transaction=tx)).to_dict()
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if not lifecycle._fenced(op, claim_generation):
            return []
        if not lifecycle._planning_current(group, op) or group["state"] != "Revising":
            tx.update(ref, {"status": "superseded", "lease_until": None})
            return []
        if not lifecycle._work_allowed(tx, group):
            tx.update(ref, {"status": "superseded", "lease_until": None})
            lifecycle._save_group(tx, group)
            return []
        tx.update(ref, {"status": "superseded", "lease_until": None})
        trigger = {"type": reason, "id": op.get("step_id", op_id)}
        if conflicts:
            trigger["conflicts"] = conflicts
            tx.update(lifecycle.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                      {"status": "done", "result": {"status": "mismatch", "conflicts": conflicts},
                       "completed_at": lifecycle._now(), "claim_generation": claim_generation})
        lifecycle._invalidate_planning(tx, group, trigger)
        ops = [lifecycle._draft_op(tx, group)] if group["state"] == "Revising" else []
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_verification(lifecycle, op_id: str, claim_generation: int) -> list[str]:
    from coordinator.app import planning
    @async_transactional
    async def run(tx):
        ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await ref.get(transaction=tx)).to_dict()
        group, evaluations, rechecks, decisions = await lifecycle._load(tx, op["group_id"])
        strategy = (await lifecycle.group_ref(group["id"]).collection("strategies")
                    .document(op["strategy_id"]).get(transaction=tx)).to_dict()
        proposal = (await lifecycle.group_ref(group["id"]).collection("proposals")
                    .document(op["proposal_id"]).get(transaction=tx)).to_dict()
        context = [s.to_dict() for s in await lifecycle.group_ref(group["id"]).collection("planner_context").get(transaction=tx)]
        if not lifecycle._fenced(op, claim_generation):
            return []
        if (group["state"] != "Evaluating" or not lifecycle._planning_current(group, op) or
                op["proposal_id"] != group.get("current_proposal_id")):
            tx.update(ref, {"status": "superseded", "lease_until": None})
            return []
        if not lifecycle._work_allowed(tx, group):
            tx.update(ref, {"status": "superseded", "lease_until": None})
            lifecycle._save_group(tx, group)
            return []
        result = planning.verify_strategy(group, strategy, proposal, evaluations, context, list(decisions.values()))
        if result["status"] == "waiting":
            tx.update(ref, {"lease_until": None})
            return []
        tx.update(ref, {"status": "done", "lease_until": None})
        tx.update(lifecycle.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                  {"status": "done", "result": result, "completed_at": lifecycle._now(),
                   "proposal_id": proposal["id"], "evaluation_ids": [e["message_id"] for e in evaluations.values()],
                   "claim_generation": claim_generation})
        group["planning_revision"] = group.get("planning_revision", 0) + 1
        lifecycle._event(tx, group, "Checks complete; waiting for decisions" if result["ready_for_owner_review"] else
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
        ops = lifecycle._apply(tx, group, plan) if plan else []
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_public_check(lifecycle, op_id, generation, terms, result):
    from coordinator.app.consistency import check_key
    from schemas.proposals import domains
    @async_transactional
    async def run(tx):
        op = (await lifecycle.db.collection("outbox").document(op_id).get(transaction=tx)).to_dict()
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if not lifecycle._fenced(op, generation) or not lifecycle._planning_current(group, op) or group["state"] != "Revising":
            raise Conflict("The public check no longer belongs to current planning")
        key = check_key(domains()[group["domain"]], group["request"], terms, members=group["members"])
        tx.set(lifecycle.group_ref(group["id"]).collection("public_checks").document(key), {
            **result, "id": key, "request_revision": group["request_revision"],
            "terms_digest": terms_digest(terms), "op_id": op_id, "at": lifecycle._now()})
    await run(lifecycle.db.transaction())


async def record_draft(lifecycle, op_id: str, result: dict, claim_generation: int | None = None) -> list[str]:
    """Applies one planner step: a validated proposal, asks for shared context, or a stop."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not lifecycle._fenced(op, claim_generation):
            return []
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if result["action"] == "propose" and lifecycle._planning_current(group, op) and group["state"] == "Revising":
            from coordinator.app.proposals import bound_errors
            errors = bound_errors(group, group["request"], result["terms"])
            if errors:
                raise Conflict("Invalid proposal: " + "; ".join(errors))
            if not await lifecycle._has_public_check(tx, group, result["terms"]):
                raise Conflict("A current public requirement check is required")
        tx.update(op_ref, {"status": "done", "lease_until": None})
        if (group["state"] != "Revising" or op["draft_key"] != group.get("draft_key") or
                not lifecycle._planning_current(group, op)):
            lifecycle._save_group(tx, group)
            return []
        if not lifecycle._work_allowed(tx, group):
            lifecycle._save_group(tx, group)
            return []
        ops: list[str] = []
        action = result["action"]
        if action == "propose":
            group["planner_retry"] = None
            version = group["current_version"] + 1
            ops = lifecycle._apply(tx, group, Plan(
                transitions=[("Revising", "Evaluating", f"Plan {version} is ready for checks")],
                new_terms={"terms": result["terms"], "note": result["note"]}, counts_round=False))
            if op.get("strategy_id"):
                tx.update(lifecycle.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                          {"status": "done", "completed_at": lifecycle._now(), "proposal_id": group["current_proposal_id"],
                           "claim_generation": op.get("claim_generation", 0),
                           "result": {"status": "installed", "choice_skips": result.get("choice_skips", [])}})
                group["active_step"] = op["step_index"] + 1
        elif action == "ask":
            names = {m["owner_id"]: m for m in group["members"]}
            labels = {f["name"]: f["label"].lower() for f in group["proposal_fields"]}
            for i, ask in enumerate(result["asks"]):
                member = names[ask["member"]]
                ops.append(lifecycle._op(tx, f"{op_id}.ask{i}", group, "ask", member["agent_id"], member["name"],
                                    ask=ask, draft_key=group["draft_key"]))
                item = (f"limit on {labels.get(ask['field'], 'the plan')}" if ask["item"] == "limit"
                        else "busy times")
                lifecycle._event(tx, group, f"Asked {member['name']} for their {item}.", "ask")
                tx.set(lifecycle.group_ref(group["id"]).collection("planning_steps").document(f"{op_id}.ask{i}"),
                       {"id": f"{op_id}.ask{i}", "action": "ask", "mandatory": True, "status": "pending",
                        "request_revision": group["request_revision"], "parameters": ask, "created_at": lifecycle._now()})
            group["asks_this_round"] = group.get("asks_this_round", 0) + len([a for a in result["asks"] if not a.get("wide")])
            group["wider_asked"] = sorted({*group.get("wider_asked", []), *(a["member"] for a in result["asks"] if a.get("wide"))})
            group["pending_asks"] = ops
        elif action == "invalid":
            labels = {f["name"]: f["label"].lower() for f in group["proposal_fields"]}
            stuck = list(dict.fromkeys(labels[e.split(":")[0]] for e in result.get("errors", []) if e.split(":")[0] in labels))
            text = (f"Couldn't work out the {' and '.join(stuck)} for a new plan. Try again." if stuck
                    else "Couldn't come up with a plan. Try again.")
            group["planner_retry"] = lifecycle._planner_retry(op)
            lifecycle._apply(tx, group, Plan(transitions=[("Revising", "Blocked", text)], blocker=("planner", text)))
        else:
            # A stop reason is always a sentence built by code from fixed templates, never model text.
            text = result.get("reason") or "No plan fits the request. Change the request to try again."
            if "unknown_fields" in result:
                group["unknown_fields"] = result["unknown_fields"]
            lifecycle._apply(tx, group, Plan(transitions=[("Revising", "Blocked", text)], blocker=("no_plan", text)))
            if result.get("suggestion"):
                lifecycle._suggest(tx, group, op_id, result["suggestion"])
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())


async def record_ask(lifecycle, op_id: str, outcome: dict, claim_generation: int | None = None) -> list[str]:
    """Stores a planner ask's outcome for the next draft; when the round's asks are all done, drafts again."""
    @async_transactional
    async def run(tx: AsyncTransaction):
        op_ref = lifecycle.db.collection("outbox").document(op_id)
        op = (await op_ref.get(transaction=tx)).to_dict()
        if not lifecycle._fenced(op, claim_generation):
            return []
        group, *_ = await lifecycle._load(tx, op["group_id"])
        strategy = None
        if op.get("strategy_id"):
            strategy = (await lifecycle.group_ref(group["id"]).collection("strategies")
                        .document(op["strategy_id"]).get(transaction=tx)).to_dict()
        tx.update(op_ref, {"status": "done", "lease_until": None})
        if (op["draft_key"] != group.get("draft_key") or group["state"] != "Revising" or
                op.get("request_revision", group["request_revision"]) != group["request_revision"] or
                (op.get("strategy_id") and op["strategy_id"] != group.get("active_strategy_id"))):
            # The plan or request moved on, but a member's shared busy times are still a fact about the calendar:
            # keep them under the revision they were asked for, so a later request covering that window can use them.
            if outcome["status"] == "answered" and op["ask"]["item"] == "availability" and any(
                    m["agent_id"] == op["agent_id"] and not m.get("withdrawn") for m in group["members"]):
                tx.set(lifecycle.group_ref(group["id"]).collection("planner_context").document(op_id), {
                    "id": op_id, "group_id": group["id"], "agent_id": op["agent_id"], "member": op["ask"]["member"],
                    "item": "availability", "field": None, "strategy_id": None, "source_step": None,
                    "source_step_index": None, "request_revision": op.get("request_revision", group["request_revision"]),
                    "at": lifecycle._now(), **outcome})
            return []
        if not lifecycle._work_allowed(tx, group):
            lifecycle._save_group(tx, group)
            return []
        member = next(m for m in group["members"] if m["agent_id"] == op["agent_id"])
        if outcome["status"] == "answered":
            for key in ("grant_revision", "context_revision"):
                if key in outcome:
                    member[key] = outcome[key]
            if outcome.get("context_revision"):
                group.setdefault("member_context_revisions", {})[member["owner_id"]] = outcome["context_revision"]
        tx.set(lifecycle.group_ref(group["id"]).collection("planner_context").document(op_id), {
            "id": op_id, "group_id": group["id"], "strategy_id": op.get("strategy_id"),
            "source_step": str(op["step_index"]) if "step_index" in op else None,
            "source_step_index": op.get("step_index"), "agent_id": op["agent_id"],
            "member": op["ask"]["member"], "item": op["ask"]["item"], "field": op["ask"].get("field"),
            "request_revision": group["request_revision"], "at": lifecycle._now(), **outcome})
        group["planning_revision"] = group.get("planning_revision", 0) + 1
        lifecycle._event(tx, group, f"{op['name']} {outcome['status']} the request for "
                               f"{op['ask']['item']}", "ask")
        ops: list[str] = []
        group["pending_asks"] = [o for o in group.get("pending_asks", []) if o != op_id]
        if strategy:
            tx.update(lifecycle.group_ref(group["id"]).collection("planning_steps").document(op["step_id"]),
                      {"status": "done", "completed_at": lifecycle._now(), "context_id": op_id, "result": outcome,
                       "claim_generation": op.get("claim_generation", 0)})
            if outcome["status"] == "answered":
                ops.append(lifecycle._strategy_step(tx, group, strategy, op["step_index"] + 1))
            else:
                lifecycle._invalidate_planning(tx, group, {"type": "ask", "id": op_id,
                                                    "status": outcome["status"]})
                ops.append(lifecycle._draft_op(tx, group))
        elif group["state"] == "Revising" and op["draft_key"] == group.get("draft_key") and not group["pending_asks"]:
            ops.append(lifecycle._draft_op(tx, group))
        if not strategy:
            tx.update(lifecycle.group_ref(group["id"]).collection("planning_steps").document(op_id),
                      {"status": "done", "context_id": op_id, "completed_at": lifecycle._now(), "result": outcome,
                       "claim_generation": op.get("claim_generation", 0)})
        lifecycle._save_group(tx, group)
        return ops
    return await run(lifecycle.db.transaction())
