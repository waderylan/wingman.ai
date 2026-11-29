"""Owner path: joins the groups the owner is invited to, with the owner's default sharing.

Invited members join automatically. For each invitation seen on the coordinator's home listing, this
writes the group grant locally (the permission record stays with the agent, spec section 6) and reports
only its operation names to the coordinator. The owner edits the defaults in Rules and a group's sharing
in that group's menu; a change raises the grant revision and is reported the same way.
"""

import asyncio
import json
import httpx
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from representative.disclosure.gate import load_grants

DEFAULT_SHARING = {"reasons": True, "availability": True, "limits": []}


class Membership:
    def __init__(self, coordinator, grants_path: Path, sharing_path: Path):
        self.coordinator = coordinator
        self.grants_path = grants_path
        self.sharing_path = sharing_path
        self._lock = asyncio.Lock()

    def defaults(self) -> dict:
        if not self.sharing_path.exists():
            return dict(DEFAULT_SHARING)
        return {**DEFAULT_SHARING, **json.loads(self.sharing_path.read_text(encoding="utf-8"))}

    def save_defaults(self, sharing: dict):
        self.sharing_path.write_text(json.dumps({k: sharing[k] for k in DEFAULT_SHARING}, indent=2), encoding="utf-8")

    def operations(self, sharing: dict, fields: list[str]) -> list[str]:
        ops = ["verdict"] + ["reason_categories"] * bool(sharing["reasons"]) + ["availability"] * bool(sharing["availability"])
        return ops + [f"limit:{f}" for f in sharing["limits"] if f in fields]

    def _save(self, grants: dict):
        temp = self.grants_path.with_suffix(".tmp")
        temp.write_text(json.dumps(grants, indent=2), encoding="utf-8")
        temp.replace(self.grants_path)

    async def _publish(self, group_id: str, operations: list[str], domain: str):
        grants = load_grants(self.grants_path)
        previous = grants.get(group_id)
        grant = previous or {"revision": 0, "operations": [], "revoked": True, "domain": domain}
        grants[group_id] = {**grant, "pending_operations": operations}
        self._save(grants)
        try:
            await self.coordinator.join(group_id, operations)
        except HTTPException as exc:
            if 400 <= exc.status_code < 500:
                if previous:
                    grants[group_id] = {k: v for k, v in previous.items() if k != "pending_operations"}
                else:
                    grants.pop(group_id)
                self._save(grants)
            raise
        grants[group_id] = {"revision": grant["revision"] + 1, "operations": operations,
                            "revoked": False, "domain": domain}
        self._save(grants)

    async def sync(self, home: dict) -> list[str]:
        """Joins every group on the home listing this agent has not joined yet; returns their IDs."""
        async with self._lock:
            joined = []
            for group_id, grant in load_grants(self.grants_path).items():
                if grant.get("pending_withdraw"):
                    try:
                        await self._withdraw(group_id)
                    except (httpx.HTTPError, HTTPException):
                        continue
                    continue
                if "pending_operations" in grant:
                    await self._publish(group_id, grant["pending_operations"], grant["domain"])
                    joined.append(group_id)
            for invitation in home.get("invitations", []):
                group_id = invitation["group_id"]
                if group_id in load_grants(self.grants_path):
                    continue
                operations = self.operations(self.defaults(), invitation["fields"])
                await self._publish(group_id, operations, invitation["domain"])
                joined.append(group_id)
            return joined

    async def share(self, group_id: str, operations: list[str]):
        """The owner changes what one group may receive."""
        async with self._lock:
            grant = load_grants(self.grants_path).get(group_id)
            if grant is None:
                raise KeyError(group_id)
            if grant.get("withdrawn"):
                raise HTTPException(409, "You have left this group")
            await self._publish(group_id, operations, grant["domain"])

    async def _withdraw(self, group_id):
        await self.coordinator.action(group_id, "withdraw")
        grants = load_grants(self.grants_path)
        grants[group_id].pop("pending_withdraw", None)
        self._save(grants)

    async def withdraw(self, group_id: str):
        async with self._lock:
            grants = load_grants(self.grants_path)
            grant = grants.get(group_id)
            if grant is None:
                raise KeyError(group_id)
            grants[group_id] = {**{k: v for k, v in grant.items() if k != "pending_operations"},
                "revision": grant["revision"] + 1, "operations": [], "revoked": True,
                "withdrawn": True, "withdrawn_at": datetime.now(timezone.utc).isoformat(), "pending_withdraw": True}
            self._save(grants)
            try:
                await self._withdraw(group_id)
            except (httpx.HTTPError, HTTPException):
                return {"left": group_id, "notification_pending": True}
            return {"left": group_id, "notification_pending": False}
