"""Lifecycle transactions against the Firestore emulator (skipped when FIRESTORE_EMULATOR_HOST is unset)."""

import asyncio
import os
import uuid

import pytest
from google.cloud.firestore import AsyncClient

from coordinator.app.lifecycle import Conflict, Lifecycle

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")

FIELDS = [{"name": "travel_mode", "type": "enum", "values": ["drive", "flight"], "description": "mode"}]
MEMBERS = [{"owner_id": "a", "agent_id": "rep-a", "name": "A", "role": "organizer", "required": True},
           {"owner_id": "b", "agent_id": "rep-b", "name": "B", "role": "participant", "required": True}]


def evaluation(op: str, verdict: str = "acceptable") -> dict:
    return {"verdict": verdict, "reasons": [], "grant_revision": 1, "context_revision": "0" * 16,
            "message_id": f"msg-{op}"}


async def scenario():
    db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
    lifecycle = Lifecycle(db)
    await db.collection("groups").document("g").set({
        "id": "g", "title": "T", "purpose": "P", "proposal_fields": FIELDS, "members": MEMBERS,
        "options": [{"id": "o1", "terms": {"travel_mode": "drive"}}, {"id": "o2", "terms": {"travel_mode": "flight"}}],
        "tried_options": [], "state": "Draft", "round": 0, "current_version": 0, "current_proposal_id": None,
        "rechecking": False, "limits": {"max_revision_rounds": 5, "max_delivery_attempts": 3}})
    with pytest.raises(Conflict):
        await lifecycle.start("g", "b")
    ops = await lifecycle.start("g", "a")
    assert sorted(ops) == ["g-v1.evaluate.rep-a", "g-v1.evaluate.rep-b"]
    for op in ops:
        await lifecycle.record_evaluation(op, evaluation(op), "task", "ctx")
    group = (await lifecycle.group_ref("g").get()).to_dict()
    assert group["state"] == "AwaitingOwners"
    proposal = (await lifecycle.group_ref("g").collection("proposals").document("g-v1").get()).to_dict()
    decision = {"proposal_id": "g-v1", "proposal_version": 1, "terms_digest": proposal["terms_digest"],
                "evaluation_id": "msg-g-v1.evaluate.rep-a", "decision": "approve", "operation_id": "op-a"}

    with pytest.raises(Conflict):
        await lifecycle.record_decision("g", "a", {**decision, "terms_digest": "0" * 64})
    with pytest.raises(Conflict):
        await lifecycle.record_decision("g", "a", {**decision, "evaluation_id": "msg-g-v1.evaluate.rep-b"})
    assert await lifecycle.record_decision("g", "a", decision) == []
    assert await lifecycle.record_decision("g", "a", decision) == []
    with pytest.raises(Conflict):
        await lifecycle.record_decision("g", "a", {**decision, "operation_id": "another"})

    rechecks = await lifecycle.record_decision("g", "b", {**decision, "evaluation_id": "msg-g-v1.evaluate.rep-b",
                                                           "operation_id": "op-b"})
    assert sorted(rechecks) == ["g-v1.recheck.rep-a", "g-v1.recheck.rep-b"]
    await lifecycle.record_evaluation(rechecks[0], evaluation(rechecks[0]), "task", "ctx")
    await lifecycle.record_evaluation(rechecks[1], evaluation(rechecks[1], "objection"), "task", "ctx")
    group = (await lifecycle.group_ref("g").get()).to_dict()
    assert (group["state"], group["current_proposal_id"]) == ("Evaluating", "g-v2")

    retry = await lifecycle.record_delivery_failure("g-v2.evaluate.rep-a", "agent unavailable", permanent=False)
    assert retry == 10.0
    assert await lifecycle.record_delivery_failure("g-v2.evaluate.rep-a", "agent unavailable", permanent=True) is None
    group = (await lifecycle.group_ref("g").get()).to_dict()
    assert group["state"] == "Blocked" and "silence is not approval" in group["blocker"]
    late = await lifecycle.record_evaluation("g-v2.evaluate.rep-b", evaluation("late"), "task", "ctx")
    assert late == []
    assert (await lifecycle.group_ref("g").get()).get("state") == "Blocked"


def test_lifecycle_transactions_against_the_emulator():
    asyncio.run(scenario())
