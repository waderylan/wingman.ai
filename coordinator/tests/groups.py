"""Shared setup for the emulator tests: a study-session group for owners a and b, created through the
lifecycle, joined by both agents, and given a first draft by a fixed planner step instead of a model."""

import uuid
from datetime import datetime, timedelta, timezone

from google.cloud.firestore import AsyncClient

from coordinator.app.lifecycle import Lifecycle
from coordinator.app.proposals import domains

SOON = datetime.now(timezone.utc).replace(microsecond=0, second=0, minute=0) + timedelta(days=3)
SHARES = ["verdict", "reason_categories", "availability"]


def iso(hours: float) -> str:
    return (SOON + timedelta(hours=hours)).isoformat()


def request(**values) -> dict:
    return {"domain": "study-session", "title": "Review", "timezone": "UTC", "details": "", "invitees": ["b"],
            "values": {"topic": "Stats", "earliest": iso(0), "latest": iso(48), "duration_minutes": 60,
                       "fee_per_person_usd": 0, **values}}


def terms(hour: float = 2, **changes) -> dict:
    return {"topic": "Stats", "start": iso(hour), "end": iso(hour + 1), "format": "video_call",
            "fee_per_person_usd": 0, **changes}


def evaluation(op: str, verdict: str = "acceptable", context: str = "0" * 16, reasons=()) -> dict:
    return {"verdict": verdict, "reasons": list(reasons), "grant_revision": 1, "context_revision": context,
            "message_id": f"msg-{op}"}


async def new_store() -> tuple[Lifecycle, AsyncClient]:
    db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
    return Lifecycle(db), db


async def created(lifecycle: Lifecycle) -> tuple[str, list[str]]:
    a = {"id": "a", "name": "A", "agent_id": "rep-a"}
    b = {"id": "b", "name": "B", "agent_id": "rep-b"}
    return await lifecycle.create(a, request(), domains()["study-session"], [b])


async def joined(lifecycle: Lifecycle) -> tuple[str, str]:
    """A created group both agents joined; returns its id and the pending draft op."""
    group_id, _ = await created(lifecycle)
    assert await lifecycle.join(group_id, "a", SHARES) == []
    [draft] = await lifecycle.join(group_id, "b", SHARES)
    return group_id, draft


async def evaluating(lifecycle: Lifecycle, hour: float = 2) -> tuple[str, list[str]]:
    group_id, draft = await joined(lifecycle)
    ops = await lifecycle.record_draft(draft, {"action": "propose", "terms": terms(hour), "note": "first"})
    return group_id, ops


async def group(lifecycle: Lifecycle, group_id: str) -> dict:
    return (await lifecycle.group_ref(group_id).get()).to_dict()


async def proposal(lifecycle: Lifecycle, group_id: str, version: int) -> dict:
    return (await lifecycle.group_ref(group_id).collection("proposals").document(f"{group_id}-v{version}").get()).to_dict()


async def all_evaluate(lifecycle: Lifecycle, group_id: str, version: int, verdicts=("acceptable", "acceptable")):
    for owner, verdict in zip("ab", verdicts):
        op = f"{group_id}-v{version}.evaluate.rep-{owner}"
        await lifecycle.record_evaluation(op, evaluation(op, verdict), "task", "ctx")


async def decide(lifecycle: Lifecycle, group_id: str, owner: str, version: int, decision: str = "approve"):
    p = await proposal(lifecycle, group_id, version)
    return await lifecycle.record_decision(group_id, owner, {
        "proposal_id": p["id"], "proposal_version": version, "terms_digest": p["terms_digest"],
        "evaluation_id": f"msg-{p['id']}.evaluate.rep-{owner}", "decision": decision,
        "operation_id": f"op-{owner}-{version}"})
