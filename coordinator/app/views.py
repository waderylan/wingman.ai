"""Allow-listed shared records for the group and Home APIs; these functions never mutate state."""

import asyncio
from datetime import datetime

from fastapi import HTTPException
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter
from google.protobuf.timestamp_pb2 import Timestamp

from coordinator.app import planner
from coordinator.app.lifecycle_rules import open_suggestion
from coordinator.app.planning_view import public_planning, public_planning_events
from schemas.research import public_sources

GROUPS_AT_ONCE = 8
SYNC_LOOKBACK_NANOSECONDS = 10 * 1_000_000_000


async def owner_sync(db: AsyncClient, owner: dict, since: str | None = None) -> dict:
    """Changed membership and agreement identifiers, without reading proposal history.

    The checkpoint precedes the query. sync_updated_at is the commit request's millisecond
    REQUEST_TIME, which can precede the commit timestamp, so the query looks back ten seconds
    and each group is then selected by its full-precision commit timestamp. Departed owners
    receive only departure commits newer than their checkpoint; later group activity produces
    no marker. The first read includes legacy groups.
    """
    checkpoint = await db.collection("owners").document(owner["id"]).get()
    query = db.collection("groups").where(filter=FieldFilter("member_owner_ids", "array_contains", owner["id"]))
    if since:
        try:
            cursor = datetime.fromisoformat(since)
            if cursor.tzinfo is None:
                raise ValueError
            stamp = Timestamp()
            try:
                stamp.FromJsonString(since)
            except ValueError:
                stamp.FromDatetime(cursor)
            cursor = DatetimeWithNanoseconds.from_timestamp_pb(stamp)
        except ValueError:
            raise HTTPException(422, "since: use a timezone-aware timestamp") from None
        stamp.FromNanoseconds(stamp.ToNanoseconds() - SYNC_LOOKBACK_NANOSECONDS)
        query = query.where(filter=FieldFilter("sync_updated_at", ">=", DatetimeWithNanoseconds.from_timestamp_pb(stamp)))
    groups, invitations = [], []
    for snap in await query.get():
        if since and snap.update_time.timestamp_pb().ToNanoseconds() < cursor.timestamp_pb().ToNanoseconds():
            continue
        group = snap.to_dict()
        member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
        if member.get("withdrawn") or member.get("removed"):
            if since:
                departure = await db.collection("groups").document(group["id"]).collection("departures").document(owner["id"]).get()
                if (not departure.exists or departure.update_time.timestamp_pb().ToNanoseconds()
                        <= cursor.timestamp_pb().ToNanoseconds()):
                    continue
            groups.append({"id": group["id"], "left": True})
            continue
        groups.append({**{k: group.get(k) for k in ("id", "title", "domain_title", "state", "current_proposal_id")},
                       "members": [{k: m.get(k) for k in ("owner_id", "name", "role")} for m in group["members"]],
                       "left": False})
        if group["state"] != "Closed" and not member["joined"]:
            invitations.append({"group_id": group["id"], "title": group["title"], "domain": group["domain"],
                                "fields": [f["name"] for f in group["proposal_fields"]]})
    return {"groups": groups, "invitations": invitations, "cursor": checkpoint.read_time.rfc3339()}


async def member_view(db: AsyncClient, group_id: str, owner_id: str) -> dict:
    snap = await db.collection("groups").document(group_id).get()
    if not snap.exists or owner_id not in snap.get("member_owner_ids"):
        raise HTTPException(403, "You're not in this group")
    group = snap.to_dict()
    member = next(m for m in group["members"] if m["owner_id"] == owner_id)
    if member.get("withdrawn") or member.get("removed"):
        return await departure_group(db, group_id, owner_id)
    return group


async def departure_group(db: AsyncClient, group_id: str, owner_id: str) -> dict:
    """Departed owners read their saved projection; missing history never exposes live state."""
    group = (await db.collection("groups").document(group_id).collection("departures").document(owner_id).get()).to_dict()
    if group is None:
        raise HTTPException(409, "Your saved group history is unavailable")
    return group


def history_ref(group_ref, group):
    """Mutable history comes from the departed owner's atomically frozen documents."""
    if group.get("departure_records"):
        return group_ref.collection("departures").document(group["departure_owner_id"])
    return group_ref


async def read(query) -> list:
    """The documents of a query, or none when there is no query to run."""
    return [] if query is None else await query.get()


async def read_document(ref) -> dict | None:
    """The fields of a document, or None when there is no document reference to read."""
    return None if ref is None else (await ref.get()).to_dict()


async def group_view(db: AsyncClient, group_id: str, owner: dict, group: dict, *, inspect: bool) -> dict:
    """Build the member-visible group projection, including the viewer's frozen departure history.

    The caller authenticates the owner and supplies the group returned by member_view. Explicit
    field lists keep private records and model inputs out of this response.
    """
    group_ref = db.collection("groups").document(group_id)
    records_ref = history_ref(group_ref, group)
    legacy_departure = "departure_proposals" in group and not group.get("departure_records")
    left_at = next(m for m in group["members"] if m["owner_id"] == owner["id"]).get("withdrawn_at")
    names = {m["agent_id"]: m["name"] for m in group["members"]} | {m["owner_id"]: m["name"] for m in group["members"]}
    owners = {m["agent_id"]: m["owner_id"] for m in group["members"]}
    (proposal_snaps, evaluation_snaps, decision_snaps, outbox_snaps, event_snaps, answer_snaps, request_snaps,
     strategy_snaps, step_snaps, conversation_snaps) = await asyncio.gather(  # independent reads, made together
        read(None if "departure_proposals" in group else records_ref.collection("proposals").order_by("version")),
        read(None if legacy_departure else records_ref.collection("evaluations")),
        read(None if legacy_departure else records_ref.collection("decisions")),
        read(None if "departure_outbox" in group else records_ref.collection("outbox")
             if group.get("departure_records") else db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id))),
        read(group_ref.collection("events").order_by("seq")),
        read(None if legacy_departure else records_ref.collection("planner_context")),
        read(None if legacy_departure else records_ref.collection("context_requests")),
        read(None if legacy_departure else records_ref.collection("strategies")),
        read(None if legacy_departure else records_ref.collection("planning_steps")),
        read(group_ref.collection("conversation").order_by("at")))
    proposals = {}
    proposal_records = (group["departure_proposals"] if "departure_proposals" in group else
                        [s.to_dict() for s in proposal_snaps])
    for proposal in proposal_records:
        if left_at and proposal["created_at"] > left_at:
            continue
        proposals[proposal["id"]] = {**{k: proposal.get(k) for k in (
            "id", "version", "terms", "terms_digest", "note", "request_revision", "predecessor_id", "status",
            "created_at", "agreed_at")}, "evaluations": [], "decisions": [], "deliveries": []}

    def add(kind: str, record: dict, item: dict):
        """Records of a version created after the proposals were read appear on the next request."""
        if record.get("proposal_id") in proposals:
            proposals[record["proposal_id"]][kind].append(item)

    for e in (s.to_dict() for s in evaluation_snaps):
        if e["agent_id"] not in owners or (left_at and e["received_at"] > left_at):
            continue
        add("evaluations", e, {"name": names[e["agent_id"]], "owner_id": owners[e["agent_id"]],
                              **{k: e.get(k) for k in (
            "purpose", "verdict", "reasons", "received_at", "late", "a2a_task_id", "a2a_context_id",
            "message_id", "grant_revision", "context_revision")}, "skipped": bool(e.get("skipped_by")),
                              **({"reply_text": e["reply_text"]} if inspect and e.get("reply_text") and
                                 owners[e["agent_id"]] == owner["id"] else {})})
    for d in (s.to_dict() for s in decision_snaps):
        if d["owner_id"] not in names or (left_at and d["at"] > left_at):
            continue
        add("decisions", d, {"name": names[d["owner_id"]], "owner_id": d["owner_id"],
                             "decision": d["decision"], "reason": d.get("reason"), "at": d["at"]})
    outbox = (group["departure_outbox"] if "departure_outbox" in group else
              [{**s.to_dict(), "id": s.id} for s in outbox_snaps])
    deliveries = [o for o in outbox if o["purpose"] in ("evaluate", "recheck") and o["agent_id"] in owners
                  and (not left_at or o["created_at"] <= left_at)]
    for o in deliveries:
        add("deliveries", o, {"name": o["name"], "owner_id": owners[o["agent_id"]],
                              **{k: o.get(k) for k in ("purpose", "status", "attempts", "last_error",
                                                       "created_at", "message_id", "task_id", "context_id")},
                              "task_sent": bool(o["task_id"])})
    events = [{k: value for k, value in s.to_dict().items()
               if k in ("seq", "at", "kind", "text", "from_state", "to_state", "strategy_id", "outcome",
                        "proposal_id", "step_id", "sources")}
              for s in event_snaps]
    answers = {s.id: s.to_dict() for s in answer_snaps}
    asks = []
    for op in outbox:
        if op["purpose"] != "ask" or op["agent_id"] not in owners:
            continue
        op_id = op["id"]
        answer = answers.get(op_id, {})
        asks.append({"id": op_id, "member": op["name"], "owner_id": owners[op["agent_id"]],
                     "item": op["ask"]["item"], "field": op["ask"].get("field"),
                     "requested_at": op["created_at"], "at": answer.get("at"),
                     "status": answer.get("status", "pending"),
                     "answer": {k: answer[k] for k in ("busy", "limits") if k in answer}})
    asks.sort(key=lambda a: a["requested_at"])
    shared_busy = [{"member": c["member"], "name": names.get(c["member"], c["member"]), "item": "availability",
                    "status": "answered", "window_start": c.get("window_start"), "window_end": c.get("window_end"),
                    "busy": [{k: b[k] for k in ("start", "end")} for b in c["busy"]]}
                   for c in planner.shared_availability(planner.usable_context(
                       group, [a for a in answers.values() if not left_at or a["at"] <= left_at], set(owners.values())))]
    requests = sorted((s.to_dict() for s in request_snaps
                       if s.to_dict()["agent_id"] in owners), key=lambda r: r["at"])
    public = ("id", "title", "domain", "domain_title", "icon", "proposal_fields", "request_fields", "request",
              "request_revision", "research_revision", "membership_revision", "retries", "state", "blocker", "blocker_kind", "round", "current_proposal_id",
              "current_version", "unknown_fields", "rechecking", "limits", "created_at", "updated_at")
    planning_view = None
    strategies = [snap.to_dict() for snap in strategy_snaps]
    steps = [snap.to_dict() for snap in step_snaps]
    planning_view = public_planning(group, strategies, steps)
    events = public_planning_events(group, events, strategies, steps)
    view = {"viewer": owner["id"], "group": {**{k: group.get(k) for k in public},
                                             "research_revision": group.get("research_revision", 0),
                                             "open_suggestion": open_suggestion(group),
                                             "members": [{k: m.get(k) for k in ("owner_id", "name", "role", "required",
                                                                                "joined", "shares", "withdrawn", "removed")}
                                                         for m in group["members"]]},
            "proposals": list(proposals.values()), "events": events, "planning": planning_view,
            "conversation": [{k: public_sources(v) if k == "sources" else v for k, v in s.to_dict().items() if k in
                              ("id", "role", "owner_id", "name", "text", "at", "sources", "request_draft", "request_revision", "proposal_version", "operation_id")}
                             for s in conversation_snaps],
            "planner_asks": asks, "shared_busy": shared_busy,
            "context_requests": [{**{k: r.get(k) for k in ("id", "asker_id", "asker", "member", "item", "field",
                                                         "window_start", "window_end", "status", "reason", "at",
                                                         "answered_at")},
                                  "owner_id": owners[r["agent_id"]],
                                  "answer": {k: r["answer"][k] for k in ("item", "field", "busy", "limits")
                                             if k in (r.get("answer") or {})}} for r in requests]}
    left_at = next(m for m in group["members"] if m["owner_id"] == owner["id"]).get("withdrawn_at")
    if left_at:
        view["planning"] = None
        for key in ("conversation", "events", "context_requests"):
            view[key] = [item for item in view[key] if item["at"] <= left_at]
        for item in view["context_requests"]:
            if item.get("answered_at") and item["answered_at"] > left_at:
                item.update(answer={}, status="unavailable", reason="Result outside your membership", answered_at=None)
        view["planner_asks"] = [item for item in view["planner_asks"] if item["requested_at"] <= left_at]
        for item in view["planner_asks"]:
            if item.get("at") and item["at"] > left_at:
                item.update(answer={}, status="unavailable", at=None)
        for proposal in view["proposals"]:
            proposal["evaluations"] = [e for e in proposal["evaluations"] if e["received_at"] <= left_at]
            proposal["decisions"] = [d for d in proposal["decisions"] if d["at"] <= left_at]
    return view


async def owner_home(db: AsyncClient, owner: dict) -> dict:
    """Read this owner's groups and exact proposals currently eligible for their decision.

    Each group's records are read together, and a few groups at a time.
    """
    snaps = await db.collection("groups").where(
        filter=FieldFilter("member_owner_ids", "array_contains", owner["id"])).get()
    slots = asyncio.Semaphore(GROUPS_AT_ONCE)

    async def read_group(snap) -> dict:
        async with slots:
            group = snap.to_dict()
            member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
            if member.get("withdrawn") or member.get("removed"):
                try:
                    group = await departure_group(db, group["id"], owner["id"])
                except HTTPException as exc:
                    if exc.status_code == 409:
                        return None
                    raise
            return await home_entry(db, owner, group)

    entries = await asyncio.gather(*(read_group(snap) for snap in snaps))
    entries = [entry for entry in entries if entry is not None]
    groups = [e["group"] for e in entries]
    groups.sort(key=lambda g: g["updated_at"], reverse=True)
    return {"groups": groups, "pending": [e["pending"] for e in entries if e["pending"]],
            "reopen": [e["reopen"] for e in entries if e["reopen"]],
            "invitations": [e["invitation"] for e in entries if e["invitation"]]}


async def current_proposal(group_ref, group: dict, pid: str | None) -> dict | None:
    if "departure_proposals" in group:
        return next((p for p in group["departure_proposals"] if p["id"] == pid), None)
    return await read_document(history_ref(group_ref, group).collection("proposals").document(pid) if pid else None)


async def home_entry(db: AsyncClient, owner: dict, group: dict) -> dict:
    """One group's row on Home, with its invitation, reopen question and the proposal waiting for the owner, if any."""
    member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
    if (member.get("withdrawn") or member.get("removed")) and "departure_proposals" not in group and not group.get("departure_records"):
        group = await departure_group(db, group["id"], owner["id"])
        member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
    group_ref = db.collection("groups").document(group["id"])
    pid = group.get("current_proposal_id")
    records_ref = history_ref(group_ref, group)
    legacy_departure = "departure_proposals" in group and not group.get("departure_records")
    current, evaluation_snaps, decision_snaps = await asyncio.gather(
        current_proposal(group_ref, group, pid),
        read(records_ref.collection("evaluations").where(filter=FieldFilter("proposal_id", "==", pid)) if pid and not legacy_departure else None),
        read(records_ref.collection("decisions").where(filter=FieldFilter("proposal_id", "==", pid)) if pid and not legacy_departure else None))
    current_evaluations = [s.to_dict() for s in evaluation_snaps]
    current_decisions = [s.to_dict() for s in decision_snaps]
    names = {m["agent_id"]: m for m in group["members"] if m["required"] and not m.get("withdrawn")}
    active_owners = {m["owner_id"] for m in names.values()}
    shared_evaluations = [{"owner_id": names[e["agent_id"]]["owner_id"], "name": names[e["agent_id"]]["name"],
                           **{k: e.get(k) for k in ("purpose", "verdict", "reasons", "late")},
                           "skipped": bool(e.get("skipped_by"))}
                          for e in current_evaluations if not e.get("late") and e["agent_id"] in names
                          and (not member.get("withdrawn_at") or e["received_at"] <= member["withdrawn_at"])]
    shared_decisions = [{"owner_id": d["owner_id"], "decision": d["decision"], "reason": d.get("reason")}
                        for d in current_decisions if d["owner_id"] in active_owners
                        and (not member.get("withdrawn_at") or d["at"] <= member["withdrawn_at"])]
    required = [m for m in group["members"] if m["required"]]
    if group["state"] == "Gathering":
        waiting = [m["name"] for m in required if not m["joined"]]
    elif group["state"] == "Evaluating" or group.get("rechecking"):
        purpose = "recheck" if group.get("rechecking") else "evaluate"
        checked = {e["owner_id"] for e in shared_evaluations if e["purpose"] == purpose}
        waiting = [m["name"] for m in required if m["owner_id"] not in checked]
    elif group["state"] == "AwaitingOwners":
        decided = {d["owner_id"] for d in shared_decisions}
        waiting = [m["name"] for m in required if m["owner_id"] not in decided]
    else:
        waiting = []
    entry = {"invitation": None, "reopen": None, "pending": None,
             "group": {**{k: group.get(k) for k in ("id", "title", "domain", "domain_title", "icon", "state", "blocker",
                                                    "blocker_kind", "current_version", "current_proposal_id",
                                                    "rechecking", "updated_at", "proposal_fields")},
                       "terms": current["terms"] if current else None,
                       "suggested_request": bool(member["role"] == "organizer" and open_suggestion(group)),
                       "evaluations": shared_evaluations, "decisions": shared_decisions, "waiting_on": waiting,
                       "left": bool(member.get("withdrawn")),
                       "members": [{k: m.get(k) for k in ("owner_id", "name", "role", "joined", "withdrawn", "removed")} for m in group["members"]],
                       "organizer": next(m["owner_id"] for m in group["members"] if m["role"] == "organizer")}}
    if group["state"] != "Closed" and not member["joined"] and not member.get("withdrawn"):
        entry["invitation"] = {"group_id": group["id"], "title": group["title"], "domain": group["domain"],
                               "fields": [f["name"] for f in group["proposal_fields"]]}
    if (not member.get("withdrawn") and group["state"] == "Agreed"
            and group.get("reopen_requests", {}).get(owner["id"]) == pid):
        entry["reopen"] = {"group_id": group["id"], "group_title": group["title"], "version": group["current_version"],
                           "fields": group["proposal_fields"], "terms": current["terms"]}
    if group["state"] != "AwaitingOwners" or group.get("rechecking") or not member["required"] or member.get("withdrawn"):
        return entry
    if (await group_ref.collection("decisions").document(f"{pid}.{owner['id']}").get()).exists:
        return entry
    previous_id = current.get("predecessor_id")
    previous, evaluation = await asyncio.gather(
        read_document(group_ref.collection("proposals").document(previous_id) if previous_id else None),
        read_document(group_ref.collection("evaluations").document(f"{pid}.evaluate.{member['agent_id']}")))
    if evaluation["verdict"] not in ("acceptable", "unknown"):
        return entry
    entry["pending"] = {"group_id": group["id"], "group_title": group["title"], "proposal_id": pid,
                        "proposal_version": current["version"], "terms": current["terms"],
                        "terms_digest": current["terms_digest"], "evaluation_id": evaluation["message_id"],
                        "evaluation": {"verdict": evaluation["verdict"], "reasons": evaluation["reasons"]},
                        "fields": group["proposal_fields"], "previous_terms": previous["terms"] if previous else None}
    return entry
