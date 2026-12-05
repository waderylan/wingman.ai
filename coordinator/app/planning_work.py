"""Execute saved planning and research after the dispatcher claims an outbox operation.

The dispatcher owns delivery claims and retries. These functions collect current evidence, call
models outside transactions and submit results through the lifecycle's fenced completion operations.
"""

import copy
import hashlib
import json
from google.cloud.firestore_v1 import FieldFilter
from coordinator.app import planner
from coordinator.app.conversation import when_text
from coordinator.app.lifecycle import now
from coordinator.app.model_client import ModelError
from schemas.validation import schema
from schemas.proposals import domains, with_free_costs, without_empty_estimates
from schemas.research import research_criteria, prepare_research
from shared.web_search import Tavily, SearchUnavailable, discover_options


async def _draft(dispatcher, op_id: str, group: dict, op: dict | None = None):
    op = op or (await dispatcher.db.collection("outbox").document(op_id).get()).to_dict()
    if group["request"].get("web_search") and op.get("stage") not in ("binding", "membership"):
        try:
            group = await dispatcher._research(op_id, group, op)
        except (SearchUnavailable, ModelError, ValueError):
            await dispatcher._failed(op_id, "Public search could not complete; your request is saved", permanent=False, op=op)
            return
        if group is None:
            return
    await dispatcher._strategy_draft(op_id, op, group)


async def _research(dispatcher, op_id, group, op):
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
    ref = dispatcher.lifecycle.group_ref(group["id"]).collection("research_calls")
    records = sorted((s.to_dict() for s in await ref.get()), key=lambda r: r["retrieved_at"])
    cached = {r["id"]: r for r in records}
    async def save(record):
        await ref.document(record["attempt_id"]).set(record)
    search = Tavily(cached=cached, save=save,
                    authorize=lambda: dispatcher.lifecycle.research_authorized(group["id"], op={**op, "id": op_id}))
    correction_turn = 0
    async def complete_json(messages, schema):
        nonlocal correction_turn
        purpose = {**dispatcher._model_purpose(op_id, op, group, "research"), "correction_turn": correction_turn}
        correction_turn += 1
        answer = await dispatcher.model.complete_json(messages, schema, purpose)
        return json.loads(answer.text)
    result = await discover_options(search, domain, request, complete_json)
    if domain["research"]["choices_field"] and not result["choices"]:
        if result["question"]:
            await dispatcher._record_rejection(op_id, "research", correction_turn - 1, ["No options: " + result["question"]])
        await dispatcher.enqueue_all(await dispatcher.lifecycle.record_draft(op_id, {
            "action": "stop", "reason": planner.no_options_blocker(group)}, op.get("claim_generation")))
        return None
    saved = await dispatcher.lifecycle.record_research(op_id, op.get("claim_generation"), key, result)
    return saved


def _model_purpose(op_id, op, group, purpose):
    return {"group_id": group["id"], "op_id": op_id, "request_revision": group["request_revision"],
            "planning_revision": op.get("planning_revision", 0), "claim_generation": op.get("claim_generation", 0),
            "purpose": purpose, "strategy_id": op.get("strategy_id"), "step_id": op.get("step_id")}


async def _record_rejection(dispatcher, op_id, purpose, correction_turn, errors):
    """Keeps the planner's rejected-answer reasons on that answer's model call record."""
    calls = [(s.reference, s.to_dict()) for s in
             await dispatcher.db.collection("model_calls").where(filter=FieldFilter("op_id", "==", op_id)).get()]
    calls = [(ref, call) for ref, call in calls if call.get("purpose") == purpose
             and call.get("correction_turn") == correction_turn and call.get("status") == "completed"]
    if calls:
        ref, _ = max(calls, key=lambda pair: pair[1]["at"])
        await ref.set({"rejected": errors}, merge=True)


def day_suggestion(group: dict, found: dict) -> dict:
    """The request moved to the nearest clear day, with the conversation line that offers it to the organizer."""
    roles, _ = planner.time_fields(group)
    organizer = next(m for m in group["members"] if m["role"] == "organizer")
    request = {**copy.deepcopy(group["request"]), "domain": group["domain"],
               "invitees": [m["owner_id"] for m in group["members"] if m is not organizer and not m.get("withdrawn")]}
    first, last = (t.isoformat() for t in found["window"])
    request["values"][roles["window_earliest"]], request["values"][roles["window_latest"]] = first, last
    when = when_text(first, last, found["window"][0].tzinfo)
    return {"request": request, "text": f"Everyone who shares a calendar looks clear {when}. "
                                        f"{organizer['name']} can apply that change to check it with everyone."}


async def _stop(dispatcher, group, versions, context, reason, finish):
    """Ends planning with `reason`. When only time is in the way, first asks members who share availability
    about the days around the request, then offers the organizer the nearest clear day as a suggested change."""
    if planner.time_cause(group, versions):
        wide = planner.unwidened(group, context, now())
        if wide:
            await finish({"action": "ask", "asks": [{"member": m, "item": "availability", "wide": True} for m in wide]})
            return
        found = planner.alternative_day(group, versions, context, now())
        if found:
            await finish({"action": "stop", "reason": reason, "suggestion": day_suggestion(group, found)})
            return
    await finish({"action": "stop", "reason": reason})


async def _strategy_draft(dispatcher, op_id, op, group):
    """Execute one saved synthesis or binding step and submit only a validated, current result."""
    if op.get("stage") == "membership":
        await dispatcher._membership_check(op_id, op, group)
        return
    from coordinator.app import planning
    versions, context = await dispatcher._history(group)
    generation = op["claim_generation"]
    async def finish(result):
        await dispatcher.enqueue_all(await dispatcher.lifecycle.record_draft(op_id, result, generation))
    stop = planner.deterministic_stop(group, versions, context)
    if stop:
        await _stop(dispatcher, group, versions, context, stop, finish)
        return
    if op.get("stage") == "binding":
        strategy = (await dispatcher.lifecycle.group_ref(group["id"]).collection("strategies")
                    .document(op["strategy_id"]).get()).to_dict()
        if planning.binding_dependency_errors(group, strategy, context):
            await dispatcher.enqueue_all(await dispatcher.lifecycle.invalidate_strategy(op_id, generation, "dependency_expired"))
            return
        # Dependencies must still be answered under the current request and sharing publication.
        for prior in strategy["steps"][:op["step_index"]]:
            if prior["action"] == "ask" and not any(c.get("status") == "answered" and
                    c.get("strategy_id") == strategy["id"] and c["member"] == prior["ask"]["member"] and
                    c["item"] == prior["ask"]["item"] and c.get("field") == prior["ask"].get("field") for c in context):
                await dispatcher.enqueue_all(await dispatcher.lifecycle.invalidate_strategy(op_id, generation, "dependency_expired"))
                return
        conflicts = planning.binding_conflicts(group, strategy, versions)
        if conflicts:
            await dispatcher.enqueue_all(await dispatcher.lifecycle.invalidate_strategy(
                op_id, generation, "binding_mismatch", conflicts))
            return
        messages = planning.binding_messages(group, strategy, versions, context, now())
        schema = planning.binding_schema(group)
        validate = lambda output: planning.binding_errors(group, output, strategy, versions, context)
        purpose = "binding"
    else:
        asked = [c for c in context if c.get("draft_round") == group["round"]]
        busy = [m for m in planner.unasked_busy(group, versions, context) if not any(
            c["member"] == m and c["item"] == "availability" and c.get("status") == "refused" and not c.get("wide")
            for c in context)]
        consumed = max(len(asked), group.get("asks_this_round", 0))
        if busy and consumed < planner.MAX_ASKS:
            await finish({"action": "ask", "asks": [{"member": member, "item": "availability"}
                          for member in busy[:planner.MAX_ASKS - consumed]]})
            return
        previous = None
        if group.get("previous_strategy_id"):
            previous = (await dispatcher.lifecycle.group_ref(group["id"]).collection("strategies")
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
            answer = await dispatcher.model.complete_json(messages, schema,
                {**dispatcher._model_purpose(op_id, op, group, purpose), "correction_turn": correction_turn})
        except ModelError as exc:
            await dispatcher._failed(op_id, f"planner model unavailable ({exc.cause})", permanent=False, op=op)
            return
        output, errors = planner.parse(answer.text)
        if purpose == "binding" and not errors and isinstance(output.get("terms"), dict):
            output["terms"] = with_free_costs(group["proposal_fields"],
                                              without_empty_estimates(group["proposal_fields"], output["terms"]))
        errors = errors or validate(output)
        if not errors and purpose == "binding":
            from coordinator.app.consistency import (allows_proposal, check_public_plan, required_spending_terms,
                                                     without_doubted_prices)
            async def complete_check(messages, schema, attempt):
                checked = await dispatcher.model.complete_json(messages, schema,
                    {**dispatcher._model_purpose(op_id, op, group, "public_consistency"),
                     "binding_turn": correction_turn, "correction_turn": attempt})
                return json.loads(checked.text)
            definition = domains()[group["domain"]]
            check = await check_public_plan(definition, group["request"], output["terms"], complete_check,
                                            members=group["members"])
            # Required spending the draft left out is corrected in the terms and checked again, not a conflict.
            corrected = required_spending_terms(definition, group["request"], output["terms"], check)
            if corrected and not validate({**output, "terms": corrected}):
                output["terms"] = corrected
                check = await check_public_plan(definition, group["request"], corrected, complete_check,
                                                members=group["members"])
            # A price the check disputes becomes unknown and the plan goes on, rather than stopping it.
            unpriced = without_doubted_prices(check, group["proposal_fields"], output["terms"])
            if unpriced and not validate({**output, "terms": unpriced}):
                output["terms"] = unpriced
                check = await check_public_plan(definition, group["request"], unpriced, complete_check,
                                                members=group["members"])
            await dispatcher.lifecycle.record_public_check(op_id, generation, output["terms"], check)
            if check["status"] == "uncertain" and not allows_proposal(check, group["proposal_fields"], output["terms"]):
                from schemas.proposals import unresolved_fields
                await dispatcher._record_rejection(op_id, purpose, correction_turn, [
                    "Public requirements uncertain: " + json.dumps(check, ensure_ascii=False)])
                await finish({"action": "stop", "reason": planner.unconfirmed_blocker(group, check["field"]),
                              "unknown_fields": unresolved_fields(group["proposal_fields"], output["terms"])})
                return
            elif check["status"] == "conflict" and not allows_proposal(check, group["proposal_fields"], output["terms"]):
                last_conflict = check
                errors = ["Public requirements conflict: " + json.dumps(check, ensure_ascii=False)]
        if not errors:
            break
        await dispatcher._record_rejection(op_id, purpose, correction_turn, errors[:6])
        messages += [{"role": "assistant", "content": answer.text}, {"role": "user", "content":
                     "Rejected: " + "; ".join(errors[:6]) + ". Return one corrected JSON object."}]
        output = None
    if not output:
        await finish({"action": "stop", "reason": planner.unconfirmed_blocker(group, last_conflict["field"])} if last_conflict
                     else {"action": "invalid", "errors": errors})
    elif output["action"] == "stop":
        await _stop(dispatcher, group, versions, context, planner.unresolved_reason(group, versions), finish)
    elif purpose == "synthesis":
        await dispatcher.enqueue_all(await dispatcher.lifecycle.record_strategy(op_id, output, generation))
    else:
        result = planner.clean(output)
        result["choice_skips"] = planning.binding_choice_skips(group, output, strategy, versions, context)
        await finish(result)


async def _membership_check(dispatcher, op_id, op, group):
    from coordinator.app.consistency import check_public_plan
    proposal = (await dispatcher.lifecycle.group_ref(group["id"]).collection("proposals")
                .document(group["current_proposal_id"]).get()).to_dict()
    async def complete(messages, schema, attempt):
        response = await dispatcher.model.complete_json(messages, schema,
            {**dispatcher._model_purpose(op_id, op, group, "public_consistency"), "correction_turn": attempt})
        return json.loads(response.text)
    check = await check_public_plan(domains()[group["domain"]], group["request"], proposal["terms"], complete,
                                    members=group["members"])
    await dispatcher.lifecycle.record_public_check(op_id, op["claim_generation"], proposal["terms"], check)
    await dispatcher.enqueue_all(await dispatcher.lifecycle.record_membership_check(op_id, op["claim_generation"], check))
