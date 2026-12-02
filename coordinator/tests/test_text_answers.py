"""An agent that answers EvaluateProposal in text: the request states the reply format, the coordinator builds
the Evaluation from its own request and the answer's verdict and reasons, and an unreadable answer is retried
(Firestore emulator for the dispatcher checks)."""

import asyncio
import json
import os
import re
from types import SimpleNamespace

import pytest
from a2a.helpers import get_data_parts, get_text_parts, new_text_part
from a2a.types import Artifact, Task, TaskState, TaskStatus

from coordinator.app.a2a_client import A2AParticipantClient
from coordinator.tests.groups import evaluating, group, new_store
from coordinator.tests.test_changes import FlakyAgent, dispatcher

emulator = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")

REPLY = """Thanks for checking. Here is what I found.
```json
{"verdict": "objection", "note": "my owner is at the dentist", "reasons": [
  {"category": "schedule_conflict", "field": "start", "detail": "dentist at 9"},
  {"category": "soft_preference", "field": "not_a_field"},
  {"category": "hard_requirement"}]}
```
That is all."""


class TextAgent(FlakyAgent):
    """Completes each task with a text artifact only: the replies in order, the last one repeated."""

    def __init__(self, *replies: str):
        super().__init__(0)
        self.replies = list(replies)

    async def send(self, agent, payload, wait=False):
        task = await super().send(agent, payload, wait)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        task.artifacts[0].parts[0].CopyFrom(new_text_part(reply))
        return task


async def answered_in_text(*replies: str, keep_replies: bool = False, runs: int = 1):
    lifecycle, db = await new_store()
    g, ops = await evaluating(lifecycle)
    d, scheduled = await dispatcher(db, lifecycle, a2a=TextAgent(*replies))
    d.keep_replies = keep_replies
    for _ in range(runs):
        await d.run(ops[0])
    outbox = (await db.collection("outbox").document(ops[0]).get()).to_dict()
    record = await lifecycle.group_ref(g).collection("evaluations").document(ops[0]).get()
    return outbox, record.to_dict() if record.exists else None, d.a2a.sent


@emulator
def test_a_text_answer_becomes_an_evaluation_with_only_its_verdict_and_reason_categories_and_fields():
    outbox, record, [sent] = asyncio.run(answered_in_text(REPLY, keep_replies=True))
    assert outbox["status"] == "done"
    assert (record["verdict"], record["reasons"]) == (
        "objection", [{"category": "schedule_conflict", "field": "start"}, {"category": "soft_preference"},
                      {"category": "hard_requirement"}])
    assert (record["grant_revision"], record["a2a_task_id"]) == (1, "task-1")
    assert re.fullmatch("[0-9a-f]{16}", record["context_revision"]) and record["message_id"] != sent["message_id"]
    assert record["reply_text"] == REPLY and "dentist" not in str({k: v for k, v in record.items() if k != "reply_text"})


@emulator
def test_the_raw_reply_is_kept_only_for_the_inspector():
    _, record, _ = asyncio.run(answered_in_text(REPLY))
    assert record["verdict"] == "objection" and "reply_text" not in record


@emulator
def test_the_last_top_level_object_is_read_not_a_nested_reason():
    reply = ("Erin can't make it. "
             '{"verdict": "objection", "reasons": [{"category": "schedule_conflict", "field": "start"}]}')
    _, record, _ = asyncio.run(answered_in_text(reply))
    assert (record["verdict"], record["reasons"]) == ("objection", [{"category": "schedule_conflict", "field": "start"}])


@emulator
@pytest.mark.parametrize("reply, reason", [
    ("I am free, see you there.", "answer rejected: no JSON object"),
    ('{"verdict": "Erin has chemo Thursday at 7", "reasons": []}', "answer rejected: verdict not allowed"),
    ('{"verdict": "objection", "reasons": [{"category": "Erin has chemo Thursday at 7"}]}',
     "answer rejected: reason not allowed"),
    ('{"verdict": "objection", "reasons": ' + json.dumps([{"category": "hard_requirement"}] * 11) + "}",
     "answer rejected: too many reasons")])
def test_an_unreadable_text_answer_is_asked_again_with_a_new_message(reply, reason):
    readable = '{"verdict": "acceptable", "reasons": []}'
    outbox, record, _ = asyncio.run(answered_in_text(reply, readable))
    assert record is None and (outbox["status"], outbox["attempts"]) == ("pending", 1)
    assert outbox["last_error"] == reason and outbox["task_id"] is None
    outbox, record, (first, second) = asyncio.run(answered_in_text(reply, readable, runs=2))
    assert second["message_id"] != first["message_id"] and outbox["message_id"] == second["message_id"]
    assert outbox["status"] == "done" and (record["verdict"], record["a2a_task_id"]) == ("acceptable", "task-2")


class RecordingClient:
    def __init__(self):
        self.requests = []

    async def send_message(self, request):
        self.requests.append(request)
        yield SimpleNamespace(HasField=lambda name: True, task=Task(
            id="t", context_id="c", status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED)))


def test_only_evaluate_proposal_carries_the_reply_format(monkeypatch):
    client = RecordingClient()

    async def call(self, agent, action):
        return await action(client)

    monkeypatch.setattr(A2AParticipantClient, "_call", call)
    for kind in ("EvaluateProposal", "RequestContext"):
        asyncio.run(A2AParticipantClient().send({}, {"type": kind, "message_id": "m"}))
    evaluate, context = (r.message.parts for r in client.requests)
    assert len(get_data_parts(evaluate)) == 1 and len(get_text_parts(evaluate)) == 1
    assert '"verdict": "acceptable" | "objection"' in get_text_parts(evaluate)[0]
    assert '"category": "schedule_conflict"' in get_text_parts(evaluate)[0]
    assert len(get_data_parts(context)) == 1 and get_text_parts(context) == []
