"""Background synchronization reads changes without traversing historical proposals."""

import os
from datetime import timedelta

import pytest
from google.cloud.firestore import SERVER_TIMESTAMP

from coordinator.app.views import owner_sync
from coordinator.tests.test_group_access import as_, client
from coordinator.tests.groups import request

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


def test_background_sync_returns_only_changes_and_retries_commit_time_ties(client):
    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    first = client.get("/api/owner/sync", headers=as_("b")).json()
    assert [item["group_id"] for item in first["invitations"]] == [group_id]
    [entry] = first["groups"]
    assert {k: entry[k] for k in ("id", "title", "state", "current_proposal_id", "left")} == {
        "id": group_id, "title": request()["title"], "state": "Gathering", "current_proposal_id": None, "left": False}
    idle = client.get("/api/owner/sync", headers=as_("b"), params={"since": first["cursor"]}).json()
    assert idle["groups"] == [] and idle["invitations"] == []
    assert client.post(f"/api/groups/{group_id}/join", headers=as_("b"), json={"operations": ["verdict"]}).status_code == 200
    joined = client.get("/api/owner/sync", headers=as_("b"), params={"since": idle["cursor"]}).json()
    assert joined["groups"][0]["id"] == group_id and joined["invitations"] == []

    async def tie():
        ref = client.app.state.db.collection("groups").document(group_id)
        saved = (await ref.get()).to_dict()
        at = saved["sync_updated_at"].isoformat()
        return await owner_sync(client.app.state.db, {"id": "b"}, at)
    assert client.portal.call(tie)["groups"][0]["id"] == group_id


def test_background_sync_retains_legacy_groups_and_returns_only_departure_tombstones(client):
    async def legacy():
        db = client.app.state.db
        await db.collection("groups").document("legacy").set({
            "id": "legacy", "title": "Visible title", "state": "Agreed", "current_proposal_id": "v1",
            "member_owner_ids": ["a", "b"], "members": [{"owner_id": "a", "joined": True},
                {"owner_id": "b", "joined": False, "withdrawn": True}], "domain": "plan", "proposal_fields": []})
    client.portal.call(legacy)
    departed = client.get("/api/owner/sync", headers=as_("b")).json()
    assert departed["groups"] == [{"id": "legacy", "left": True}]
    assert departed["invitations"] == []
    assert client.get("/api/owner/sync", headers=as_("eve")).json()["groups"] == []
    assert client.get("/api/owner/sync").status_code == 401
    assert client.get("/api/owner/sync", headers=as_("a"), params={"since": "2030-01-07"}).status_code == 422


def test_background_sync_never_reads_proposal_history_and_includes_writes_during_checkpoint(client, monkeypatch):
    async def scenario():
        db = client.app.state.db
        group = {"id": "agreed", "title": "A plan", "state": "Agreed", "current_proposal_id": "v1",
                 "member_owner_ids": ["a"], "members": [{"owner_id": "a", "joined": True}],
                 "domain": "plan", "proposal_fields": [], "sync_updated_at": SERVER_TIMESTAMP}
        await db.collection("groups").document("agreed").set(group)
        from google.cloud.firestore_v1.async_document import AsyncDocumentReference
        original_get = AsyncDocumentReference.get
        changed = False

        async def get(ref, *args, **kwargs):
            nonlocal changed
            assert not any(f"/{name}/" in ref.path for name in ("proposals", "evaluations", "decisions"))
            saved = await original_get(ref, *args, **kwargs)
            if ref.path == "owners/a" and not changed:
                changed = True
                await db.collection("groups").document("agreed").update({
                    "title": "Changed during sync", "sync_updated_at": SERVER_TIMESTAMP})
            return saved

        monkeypatch.setattr(AsyncDocumentReference, "get", get)
        first = await owner_sync(db, {"id": "a"})
        assert first["groups"][0]["title"] == "Changed during sync"
        next_read = await owner_sync(db, {"id": "a"}, first["cursor"])
        assert next_read["groups"][0]["title"] == "Changed during sync"
    client.portal.call(scenario)


def test_departure_delta_is_emitted_once_and_later_group_changes_are_hidden(client, monkeypatch):
    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    initial = client.get("/api/owner/sync", headers=as_("b")).json()
    lifecycle = client.app.state.lifecycle
    server_now = lifecycle._now()
    monkeypatch.setattr(lifecycle, "_now", lambda: server_now - timedelta(days=1))
    assert client.post(f"/api/groups/{group_id}/withdraw", headers=as_("b")).status_code == 200
    departed = client.get("/api/owner/sync", headers=as_("b"), params={"since": initial["cursor"]}).json()
    assert departed["groups"] == [{"id": group_id, "left": True}]
    assert client.get("/api/owner/sync", headers=as_("b"), params={"since": departed["cursor"]}).json()["groups"] == []
    assert client.post(f"/api/groups/{group_id}/close", headers=as_("a")).status_code == 200
    hidden = client.get("/api/owner/sync", headers=as_("b"), params={"since": departed["cursor"]}).json()
    assert hidden["groups"] == hidden["invitations"] == []


def test_departure_commit_timestamp_tie_and_nanosecond_boundary(client):
    async def scenario():
        from google.protobuf.timestamp_pb2 import Timestamp
        lifecycle = client.app.state.lifecycle
        from coordinator.tests.groups import created
        group_id, _ = await created(lifecycle)
        await lifecycle.withdraw(group_id, "b")
        snap = await lifecycle.group_ref(group_id).collection("departures").document("b").get()
        at = snap.update_time
        assert (await owner_sync(client.app.state.db, {"id": "b"}, at.rfc3339()))["groups"] == []
        before = Timestamp()
        before.FromNanoseconds(at.timestamp_pb().ToNanoseconds() - 1)
        delta = await owner_sync(client.app.state.db, {"id": "b"}, before.ToJsonString())
        assert delta["groups"] == [{"id": group_id, "left": True}]
    client.portal.call(scenario)


def test_departure_committing_during_checkpoint_is_not_missed(client, monkeypatch):
    async def scenario():
        from google.cloud.firestore_v1.async_document import AsyncDocumentReference
        from coordinator.tests.groups import created
        lifecycle = client.app.state.lifecycle
        group_id, _ = await created(lifecycle)
        initial = await owner_sync(client.app.state.db, {"id": "b"})
        original_get = AsyncDocumentReference.get
        changed = False

        async def get(ref, *args, **kwargs):
            nonlocal changed
            snap = await original_get(ref, *args, **kwargs)
            if ref.path == "owners/b" and not changed:
                changed = True
                await lifecycle.withdraw(group_id, "b")
            return snap

        monkeypatch.setattr(AsyncDocumentReference, "get", get)
        raced = await owner_sync(client.app.state.db, {"id": "b"}, initial["cursor"])
        assert raced["groups"] == [{"id": group_id, "left": True}]
        retried = await owner_sync(client.app.state.db, {"id": "b"}, raced["cursor"])
        assert retried["groups"] == [{"id": group_id, "left": True}]
        assert (await owner_sync(client.app.state.db, {"id": "b"}, retried["cursor"]))["groups"] == []
    client.portal.call(scenario)


def test_missing_legacy_departure_snapshot_does_not_report_later_activity(client):
    async def scenario():
        db = client.app.state.db
        ref = db.collection("groups").document("legacy-departure")
        await ref.set({"id": ref.id, "member_owner_ids": ["b"],
                       "members": [{"owner_id": "b", "withdrawn": True}], "sync_updated_at": SERVER_TIMESTAMP})
        initial = await owner_sync(db, {"id": "b"})
        assert initial["groups"] == [{"id": ref.id, "left": True}]
        await ref.update({"title": "Activity after departure", "sync_updated_at": SERVER_TIMESTAMP})
        assert (await owner_sync(db, {"id": "b"}, initial["cursor"]))["groups"] == []
    client.portal.call(scenario)
