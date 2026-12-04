"""Departed owners retain frozen history without falling back to current group data."""

import asyncio
import copy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from coordinator.app import views
from coordinator.app.membership import departure_snapshot


class Records:
    def __init__(self, rows, path=""):
        self.rows, self.path = rows, path

    def collection(self, name):
        return Records(self.rows, f"{self.path}/{name}".strip("/"))

    document = collection

    def where(self, **kwargs):
        return self

    async def get(self):
        if self.path == "groups":
            return [self.snapshot(value) for key, value in self.rows.items() if key.count("/") == 1]
        return self.snapshot(self.rows.get(self.path))

    @staticmethod
    def snapshot(value):
        return SimpleNamespace(exists=value is not None, to_dict=lambda: copy.deepcopy(value),
                               get=lambda key: value[key])


def group(group_id="g", *, withdrawn=True, removed=False):
    return {"id": group_id, "state": "Agreed", "member_owner_ids": ["alice"],
            "members": [{"owner_id": "alice", "name": "Alice", "withdrawn": withdrawn,
                         "removed": removed}], "current_proposal_id": None,
            "updated_at": datetime.now(timezone.utc)}


@pytest.mark.parametrize("removed", [False, True])
def test_departed_member_selects_frozen_members_and_state(removed):
    async def scenario():
        frozen = {**group(removed=removed), "departure_proposals": [], "departure_outbox": []}
        live = copy.deepcopy(frozen)
        live["members"].append({"owner_id": "bob", "name": "Private later member"})
        live["state"] = "Closed"
        db = Records({"groups/g": live, "groups/g/departures/alice": frozen})
        selected = await views.member_view(db, "g", "alice")
        assert selected == frozen
        assert selected["state"] == "Agreed"
        assert [m["owner_id"] for m in selected["members"]] == ["alice"]
    asyncio.run(scenario())


def test_missing_departure_snapshot_refuses_group_and_keeps_other_home_entries(monkeypatch):
    async def scenario():
        db = Records({"groups/g": group(), "groups/current": group("current", withdrawn=False)})
        with pytest.raises(HTTPException) as error:
            await views.member_view(db, "g", "alice")
        assert error.value.status_code == 409
        read_ids = []

        async def home_entry(db, owner, selected):
            read_ids.append(selected["id"])
            return {"group": selected, "pending": None, "reopen": None, "invitation": None}

        monkeypatch.setattr(views, "home_entry", home_entry)
        home = await views.owner_home(db, {"id": "alice"})
        assert read_ids == ["current"]
        assert [item["id"] for item in home["groups"]] == ["current"]
    asyncio.run(scenario())


def test_departure_snapshot_copies_mutable_metadata():
    original = group()
    proposals = [{"id": "v1", "status": "current", "terms": {"plan": "At departure"}}]
    delivery = {"purpose": "evaluate", "status": "pending", "attempts": 1, "private": "excluded"}
    pending = [SimpleNamespace(id="op1", to_dict=lambda: copy.deepcopy(delivery))]
    frozen = departure_snapshot(original, proposals, pending)
    original["members"].append({"owner_id": "bob"})
    proposals[0]["status"] = "superseded"
    delivery["attempts"] = 3
    assert len(frozen["members"]) == 1
    assert frozen["departure_proposals"][0]["status"] == "current"
    assert frozen["departure_outbox"] == [{"id": "op1", "purpose": "evaluate", "status": "pending", "attempts": 1}]
