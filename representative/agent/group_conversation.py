"""Owner-visible group summaries derived from recorded checks and human decisions."""

from datetime import datetime
import json
import re

from representative.agent.loop import Tool, ToolInputError, build_tool_loop


async def route_owner_message(model, text: str, views: dict[str, dict], owner_id: str | None = None,
                              task: dict | None = None, history: list[dict] = ()) -> dict | None:
    """Resolve the requested task using owner-local references; recorded group state supplies facts."""
    def route(args):
        if args.get("intent") not in ("group_question", "rule_change", "personal"):
            raise ToolInputError("choose one supported intent")
        if not isinstance(args.get("group_ids"), list) or any(gid not in views for gid in args["group_ids"]):
            raise ToolInputError("select group ids only from the supplied groups")
        access = args["access"]
        if access not in ("read", "calendar_write", "note_write", "rule_write", "owner_answer"):
            raise ToolInputError("Choose the current owner's read or requested write operation")
        if access == "read" and args["intent"] == "rule_change":
            args = {**args, "intent": "personal"}
        if access == "rule_write":
            args = {**args, "intent": "rule_change"}
        args = {**args, "access": "read" if args["intent"] == "group_question" else access}
        if args["intent"] == "group_question":
            exact = [gid for gid, v in views.items() if v["group"]["title"].casefold() in text.casefold()]
            mentioned = {m["owner_id"] for v in views.values() for m in v["group"].get("members", [])
                         if m["owner_id"] != owner_id and any(re.search(r"\b" + re.escape(word) + r"\b", text, re.I)
                             for word in (m["owner_id"], m["name"]))}
            selected = exact or args["group_ids"]
            if mentioned:
                selected = [gid for gid in selected if mentioned & {
                    m["owner_id"] for m in views[gid]["group"].get("members", [])}]
            args = {**args, "group_ids": selected}
        return args

    tool = Tool("route_owner_message", "Choose the requested action for the CURRENT owner message.",
        {"type": "object", "additionalProperties": False, "required": ["intent", "group_ids", "access"],
         "properties": {"intent": {"type": "string", "enum": ["group_question", "rule_change", "personal"]},
                        "group_ids": {"type": "array", "items": {"type": "string"}},
                        "access": {"type": "string", "enum": ["read", "calendar_write", "note_write", "rule_write", "owner_answer"],
                                   "description": "The operation requested by the CURRENT owner message, using the active task only to resolve references. Status questions and requests to show saved information are read. A clarification continues its pending write. owner_answer supplies a judgment to a listed private owner question; it never approves terms."}}}, route)
    directory = []
    for gid, view in views.items():
        group = view["group"]
        current = next((p for p in view.get("proposals", []) if p["id"] == group.get("current_proposal_id")), {})
        directory.append({"id": gid, "title": group_title(group, owner_id), "domain": group.get("domain"),
                          "members": [m["name"] for m in group.get("members", [])]})
    result = await build_tool_loop(model, [tool], finish_tool=tool.name, max_turns=4).ainvoke({"messages": [
        {"role": "system", "content": "Route the owner's requested task. Resolve short replies and pronouns using the active task and recent conversation. group_question covers group progress, approvals, terms and explanations. Use task.group_ids for an unambiguous continuing question. Select only directory groups. Earlier assistant prose cannot establish current group facts. rule_change includes an answer to a pending rule-scope question or a correction to a pending rule. A status question does not re-save a rule. personal covers calendar, notes and other tasks, including corrections to their selected records. Never infer human approval. Call route_owner_message."},
        {"role": "user", "content": json.dumps({"message": text, "groups": directory,
            "active_task": task or {}, "recent_conversation": list(history)[-6:]})}]})
    return result.get("result")


def names(items: list[str]) -> str:
    return " and ".join(items) if len(items) < 3 else ", ".join(items[:-1]) + " and " + items[-1]


def group_title(group: dict, owner_id: str | None) -> str:
    members, domain_title = group.get("members", []), group.get("domain_title")
    if not owner_id or not members or not domain_title:
        return group["title"]
    conventional = f"{domain_title} with {names([m['name'] for m in members if m.get('role') != 'organizer'])}"
    if group["title"] != conventional:
        return group["title"]
    return f"{domain_title} with {names([m['name'] for m in members if m['owner_id'] != owner_id])}"


def group_reply(view: dict, owner_id: str, zone) -> str:
    group = view["group"]
    current = next((p for p in view.get("proposals", []) if p["id"] == group.get("current_proposal_id")), None)
    required = [m for m in group["members"] if m.get("required", True)]
    approved = {d["owner_id"] for d in (current or {}).get("decisions", []) if d["decision"] == "approve"}
    waiting = [m["name"] for m in required if m["owner_id"] not in approved]
    state = group["state"]
    if state == "Agreed":
        progress = "everyone has approved the current plan"
    elif state == "AwaitingOwners":
        progress = ("waiting for " + names(waiting) + " to approve" if waiting
                    else "owner approvals are recorded; final checks are running")
    elif state == "Blocked":
        progress = group.get("blocker") or "no plan fits the current request"
    elif state == "Gathering":
        joining = [m["name"] for m in required if not m.get("joined")]
        progress = "waiting for " + names(joining) + " to join" if joining else "preparing the first plan"
    else:
        progress = {"Revising": "preparing a revised plan", "Evaluating": "checks are still running",
                    "Closed": "this group is closed"}.get(state, "no plan is ready")
    dates = []
    for field in group.get("proposal_fields", []):
        if field.get("role") != "window_start" or current is None:
            continue
        try:
            at = datetime.fromisoformat(current["terms"][field["name"]]).astimezone(zone)
            dates.append(at.strftime("%A, %b %d at %I:%M %p %Z").replace(" 0", " "))
        except (KeyError, TypeError, ValueError):
            pass
    headline = group_title(group, owner_id) + (f" on {dates[0]}" if dates else "") + f": {progress}."
    evidence = view.get("private_evidence") or {}
    if evidence.get("context_changed"):
        return headline + " Your information has changed since the last check."
    evaluations = [e for e in (current or {}).get("evaluations", [])
                   if e.get("owner_id") == owner_id and not e.get("late")]
    evaluations.sort(key=lambda e: e.get("purpose") == "recheck")
    own = evaluations[-1] if evaluations else None
    if own is None:
        return headline + (" Your check is still pending." if current else "")
    if own["verdict"] == "acceptable":
        return headline + " Your check found no objection."
    if own["verdict"] == "unknown":
        return headline + " Your check could not confirm this plan."
    if own["verdict"] == "owner_input_required":
        return headline + " Your check needs your review."
    labels = {f["name"]: f.get("label", f["name"]) for f in group.get("proposal_fields", [])}
    reasons = []
    for reason in own.get("reasons", []):
        label = labels.get(reason.get("field"), "the terms")
        reasons.append({"schedule_conflict": "a calendar conflict", "hard_requirement": f"a must-have on {label}",
                        "missing_information": "missing information", "soft_preference": "a preference conflict",
                        "tentative_conflict": "a tentative calendar conflict"}.get(reason["category"], "an unresolved check"))
    return headline + " Your check found " + names(list(dict.fromkeys(reasons)) or ["an objection"]) + "."
