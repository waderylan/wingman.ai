"""Owner-visible group summaries derived from recorded checks and human decisions."""

from datetime import datetime
import json
import re

from representative.agent.loop import Tool, ToolInputError, build_tool_loop


async def route_owner_message(model, text: str, views: dict[str, dict], owner_id: str | None = None,
                              task: dict | None = None, history: list[dict] = ()) -> dict | None:
    """Resolve the requested task using owner-local references; recorded group state supplies facts."""
    def route(args):
        if not isinstance(args.get("group_ids"), list) or any(gid not in views for gid in args["group_ids"]):
            raise ToolInputError("select group ids only from the supplied groups")
        access = args["access"]
        if access not in ("read", "group_status", "group_read", "calendar_write", "note_write", "rule_write", "owner_answer", "research"):
            raise ToolInputError("Choose the current owner's read or requested write operation")
        args = {**args, "intent": {"group_status":"group_status", "group_read":"group_question", "rule_write":"rule_change"}.get(access,"personal")}
        if args["intent"] in ("group_status", "group_question"):
            args["access"] = "read"
            exact = [gid for gid, v in views.items() if v["group"]["title"].casefold() in text.casefold()]
            mentioned = {m["owner_id"] for v in views.values() for m in v["group"].get("members", [])
                         if m["owner_id"] != owner_id and any(re.search(r"\b" + re.escape(word) + r"\b", text, re.I)
                             for word in (m["owner_id"], m["name"]))}
            selected = exact or args["group_ids"]
            if mentioned:
                selected = [gid for gid in selected if mentioned & {
                    m["owner_id"] for m in views[gid]["group"].get("members", [])}]
            args = {**args, "group_ids": selected}
            if args["intent"] == "group_status" and not exact and not mentioned and args.get("status_scope", "all") == "all":
                args["group_ids"] = []
        return args

    tool = Tool("route_owner_message", "Choose the requested action for the CURRENT owner message.",
        {"type": "object", "additionalProperties": False, "required": ["group_ids", "access"],
         "properties": {"group_ids": {"type": "array", "items": {"type": "string"}},
                        "access": {"type": "string", "enum": ["read", "group_status", "group_read", "calendar_write", "note_write", "rule_write", "owner_answer", "research"],
                                   "description": "Choose one operation: read personal facts; group_status recorded group progress, checks or approvals; group_read detailed arrangements, explanations or private evidence about a group; calendar_write create/change an event; note_write create/change a note; rule_write store/change a stated rule or preference, including when its group scope still needs clarification; owner_answer answer a listed private judgment; research find public web options/facts/menus/resources. Short replies continue the pending task. A new explicit request starts its own operation."},
                        "only_needing_decision": {"type": "boolean", "default": False,
                            "description": "For group_status, true when the owner asks which plans need their own approval; false for general progress or other people's approvals."},
                        "status_scope": {"type": "string", "enum": ["all", "selected"], "default": "all",
                            "description": "For group_status: all for the owner's plans generally, even if older conversation listed a subset. selected only for an explicitly named group/person or an unambiguous reference to particular groups. All uses current records rather than saved group IDs."}}}, route)
    directory = []
    for gid, view in views.items():
        group = view["group"]
        directory.append({"id": gid, "title": group_title(group, owner_id), "domain": group.get("domain"),
                          "members": [m["name"] for m in group.get("members", [])]})
    result = await build_tool_loop(model, [tool], finish_tool=tool.name, max_turns=4).ainvoke({"messages": [
        {"role": "system", "content": "Choose the current owner's requested operation. Resolve short replies and pronouns using the active task and recent conversation; an explicit new request takes precedence. Use group_status for recorded progress, readiness, checks and approvals: code reads current records and answers directly. Set only_needing_decision true for plans needing this owner's approval. Set status_scope all for questions about the owner's plans generally; saved IDs and earlier answers must not exclude newly added plans. Use selected only for explicitly named groups/people or an unambiguous reference to particular groups, selecting their directory IDs. Use group_read when arrangements, explanations or private evidence require an answer beyond recorded status. Use task.group_ids for an unambiguous continuing group question. Earlier assistant prose cannot establish current group facts. A stated rule requests rule_write even when its scope needs clarification; a status question only reads it. Research searches public sources, with no private record access. Never infer human approval. Call route_owner_message."},
        {"role": "user", "content": json.dumps({"message": text, "groups": directory,
            "active_task": {key: value for key, value in (task or {}).items() if key in (
                "intent", "statement", "pending_question", "group_ids", "rule_statement", "pending_rule", "owner_questions")},
            "recent_conversation": list(history)[-6:]})}]})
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
    if own.get("skipped"):
        return headline + " The organizer skipped your answer, so this plan counts as not working for you."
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
