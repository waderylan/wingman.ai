"""Transactional public-search authority and source evidence for a group's current request.

Each operation uses the lifecycle facade for shared reads, transition writes and outbox records.
External model and network calls remain outside these transactions.
"""

from google.cloud.firestore import async_transactional
from coordinator.app.lifecycle_rules import Conflict


async def set_web_search(lifecycle, group_id: str, owner_id: str, enabled: bool):
    """The organizer's switch for this group. Turning it off fences late results; proposal terms stay."""
    @async_transactional
    async def run(tx):
        group, *_ = await lifecycle._load(tx, group_id)
        member = lifecycle._member(group, owner_id)
        if member["role"] != "organizer":
            raise Conflict("Only the organizer can turn web search on or off")
        if enabled and group["state"] in ("Agreed", "Closed"):
            raise Conflict("Web search can't change once a group is agreed or closed.")
        ops = []
        if group["request"].get("web_search", False) != enabled:
            group["request"]["web_search"] = enabled
            group["research_revision"] = group.get("research_revision", 0) + 1
            group["pending_request_draft"] = None
            lifecycle._event(tx, group, f"{member['name']} turned web search {'on' if enabled else 'off'}", "research")
            if group["state"] == "Revising":
                lifecycle._invalidate_planning(tx, group, {"type": "research_permission"})
                group["pending_asks"] = []
                ops.append(lifecycle._draft_op(tx, group))
            lifecycle._save_group(tx, group)
        return ops, group.get("research_revision", 0)
    return await run(lifecycle.db.transaction())


async def research_authorized(lifecycle, group_id, *, op=None, owner_id=None):
    snap = await lifecycle.group_ref(group_id).get()
    if not snap.exists:
        return False
    group = snap.to_dict()
    if not group["request"].get("web_search") or group["state"] in ("Agreed", "Closed"):
        return False
    if owner_id is not None and not any(m["owner_id"] == owner_id and not m.get("withdrawn") for m in group["members"]):
        return False
    if op is not None:
        current = (await lifecycle.db.collection("outbox").document(op["id"]).get()).to_dict()
        return (current is not None and lifecycle._fenced(current, op.get("claim_generation"))
                and lifecycle._planning_current(group, current) and group["state"] == "Revising")
    return True


async def record_research(lifecycle, op_id, generation, key, result):
    from schemas.proposals import domains
    from schemas.research import merge_options, prepare_research, validate_result, validate_research, public_sources
    validate_result(result)
    @async_transactional
    async def run(tx):
        op = (await lifecycle.db.collection("outbox").document(op_id).get(transaction=tx)).to_dict()
        group, *_ = await lifecycle._load(tx, op["group_id"])
        if not lifecycle._fenced(op, generation) or not lifecycle._planning_current(group, op) or group["state"] != "Revising":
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
        no_options = bool(config["choices_field"]) and not result["choices"]
        if no_options or result["status"] == "complete" or (result["choices"] and result["sources"]):
            group["research_keys"] = (group.get("research_keys", []) + [key])[-30:]
        tx.set(lifecycle.group_ref(group["id"]).collection("research").document(key), {**result, "at": lifecycle._now(),
               "request_revision": group["request_revision"], "op_id": op_id})
        text = (f"Couldn't find options online for {group['title']}. Planning from the request." if no_options
                else "Checked public sources" if result["sources"] else "Didn't find any options")
        lifecycle._event(tx, group, text, "research", sources=public_sources(result["sources"]))
        lifecycle._save_group(tx, group)
        return group
    saved = await run(lifecycle.db.transaction())
    return (await lifecycle.group_ref(saved["id"]).get()).to_dict()
