"""Shared-message retries acquire one durable claim and fence interrupted workers."""

import asyncio
import hashlib
import os
from datetime import timedelta

import httpx
import pytest

from coordinator.app import conversation
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.lifecycle_rules import Conflict, MembershipBusy
from coordinator.tests.groups import created, new_store
from coordinator.tests.test_group_access import as_, client

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


def test_overlapping_messages_execute_once_and_bind_text_and_timezone(client, monkeypatch):
    async def scenario():
        entered, resume = asyncio.Event(), asyncio.Event()
        calls = []

        async def answer(*args, **kwargs):
            calls.append(args[3])
            entered.set()
            await resume.wait()
            return "The request is saved.", None, [], None

        monkeypatch.setattr(conversation, "answer", answer)
        client.app.state.conversation_model = object()
        group_id, _ = await created(client.app.state.lifecycle)
        route = f"/api/groups/{group_id}/messages"
        payload = {"message": "What comes next?", "operation_id": "concurrent-message", "timezone": "UTC"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app), base_url="http://test", headers=as_("a")) as http:
            first = asyncio.create_task(http.post(route, json=payload))
            await entered.wait()
            try:
                assert (await http.post(route, json=payload)).status_code == 503
                assert (await http.post(route, json={**payload, "message": "A different question"})).status_code == 409
                assert (await http.post(route, json={**payload, "timezone": "America/Los_Angeles"})).status_code == 409
            finally:
                resume.set()
            result = await first
            assert result.status_code == 200
            replay = await http.post(route, json=payload)
            assert replay.json() == result.json()
        assert calls == [payload["message"]]
        saved = await client.app.state.lifecycle.group_ref(group_id).collection("conversation").get()
        assert len(saved) == 2
    client.portal.call(scenario)


def test_process_replacement_reclaims_expired_message_and_fences_reply_draft_and_membership():
    async def scenario():
        first, db = await new_store()
        restarted = Lifecycle(db)
        try:
            group_id, _ = await created(first)
            entry = {"id": "recovered-message", "role": "owner", "owner_id": "a", "name": "A", "text": "Add someone"}
            old = await first.claim_conversation(group_id, "a", entry, "UTC", 60)
            assert (await restarted.claim_conversation(group_id, "a", entry, "UTC", 60))["status"] == "busy"
            ref = first.group_ref(group_id).collection("conversation_operations").document(entry["id"])
            await ref.update({"lease_until": first._now() - timedelta(seconds=1)})
            new = await restarted.claim_conversation(group_id, "a", entry, "UTC", 60)
            assert new["generation"] > old["generation"]
            stale_reply = {"id": f"{entry['id']}-reply", "role": "coordinator", "text": "Stale reply",
                           "request_draft": {"request_revision": 1, "research_revision": 0,
                                             "request": {}, "suggested_by": "a"}}
            with pytest.raises(MembershipBusy):
                await first.complete_conversation(group_id, "a", entry["id"], old["generation"], stale_reply)
            with pytest.raises(MembershipBusy):
                await first.change_member(group_id, "a", "remove", "b", entry["id"], old["generation"])
            await first.release_conversation(group_id, entry["id"], old["generation"])
            assert (await ref.get()).get("generation") == new["generation"]
            assert (await ref.get()).get("lease_until") is not None
            state = (await first.group_ref(group_id).get()).to_dict()
            assert not state.get("pending_request_draft")
            assert not next(m for m in state["members"] if m["owner_id"] == "b").get("withdrawn")
            response = {"id": f"{entry['id']}-reply", "role": "coordinator", "text": "Current reply"}
            saved = await restarted.complete_conversation(group_id, "a", entry["id"], new["generation"], response)
            replay = await Lifecycle(db).claim_conversation(group_id, "a", entry, "UTC", 60)
            assert replay["status"] == "done" and replay["response"] == saved
            with pytest.raises(Conflict):
                await Lifecycle(db).claim_conversation(group_id, "a", {**entry, "text": "Different"}, "UTC", 60)
            assert len(await first.group_ref(group_id).collection("conversation").get()) == 2
        finally:
            db.close()
    asyncio.run(scenario())


def test_suppressed_reply_is_a_completed_operation_across_restart():
    async def scenario():
        lifecycle, db = await new_store()
        try:
            group_id, _ = await created(lifecycle)
            entry = {"id": "quiet-message", "role": "owner", "owner_id": "a", "name": "A", "text": "Thanks"}
            claim = await lifecycle.claim_conversation(group_id, "a", entry, None, 60)
            await lifecycle.complete_conversation(group_id, "a", entry["id"], claim["generation"], None)
            replay = await Lifecycle(db).claim_conversation(group_id, "a", entry, None, 60)
            assert replay["status"] == "done" and replay["response"] is None
            assert len(await lifecycle.group_ref(group_id).collection("conversation").get()) == 1
        finally:
            db.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("action,actor,target", [("remove", "a", "b"), ("add", "b", "eve")])
def test_membership_commit_recovers_exact_reply_without_reinterpreting_message(client, monkeypatch, action, actor, target):
    lifecycle = client.app.state.lifecycle
    group_id, _ = client.portal.call(created, lifecycle)
    operation_id = f"interrupted-{action}-member"
    payload = {"message": f"{action} {target}", "operation_id": operation_id}
    message_id = hashlib.sha256(f"{actor}:{operation_id}".encode()).hexdigest()
    route = f"/api/groups/{group_id}/messages"

    async def answer(*args, **kwargs):
        return "", None, [], conversation.MembershipAction(action, target)

    async def interrupted_completion(*args):
        raise RuntimeError("simulated process interruption after membership commit")

    monkeypatch.setattr(conversation, "answer", answer)
    monkeypatch.setattr(lifecycle, "complete_conversation", interrupted_completion)
    client.app.state.conversation_model = object()
    with pytest.raises(RuntimeError, match="after membership commit"):
        client.post(route, headers=as_(actor), json=payload)

    async def persisted():
        receipt = (await lifecycle.group_ref(group_id).collection("membership_changes").document(message_id).get()).to_dict()
        claim = lifecycle.group_ref(group_id).collection("conversation_operations").document(message_id)
        await claim.update({"lease_until": lifecycle._now() - timedelta(seconds=1)})
        return receipt

    receipt = client.portal.call(persisted)
    client.app.state.lifecycle = Lifecycle(client.app.state.db)

    async def no_new_interpretation(*args, **kwargs):
        raise AssertionError("A committed membership change never asks the model to interpret it again")

    monkeypatch.setattr(conversation, "answer", no_new_interpretation)
    recovered = client.post(route, headers=as_(actor), json=payload)
    assert recovered.status_code == 200
    assert recovered.json()["entries"][-1]["text"] == receipt["text"]
    assert client.post(route, headers=as_(actor), json=payload).json() == recovered.json()

    async def saved_counts():
        return (len(await lifecycle.group_ref(group_id).collection("membership_changes").get()),
                len(await lifecycle.group_ref(group_id).collection("conversation").get()))

    assert client.portal.call(saved_counts) == (1, 2)
