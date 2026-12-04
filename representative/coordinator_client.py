"""Owner-authenticated coordinator operations; owner credentials never enter model tools."""

from urllib.parse import quote

import httpx
from fastapi import HTTPException

# Drop idle connections before the coordinator's five-second server timeout.
IDLE_CONNECTION_SECONDS = 2.0

class CoordinatorOwnerAPI:
    """The coordinator's owner API, called with this owner's bearer credential."""

    def __init__(self, base_url: str, owner_token: str):
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0,
                                       limits=httpx.Limits(max_connections=100, max_keepalive_connections=20,
                                                           keepalive_expiry=IDLE_CONNECTION_SECONDS),
                                       headers={"Authorization": f"Bearer {owner_token}"})

    async def _json(self, method: str, path: str, body: dict | None = None) -> dict:
        response = await self._http.request(method, path, json=body,
                                            timeout=300.0 if path.endswith("/messages") else 15.0)
        if response.status_code >= 500:
            response.raise_for_status()
        if response.status_code >= 400:
            raise HTTPException(response.status_code, response.json().get("detail", ""))
        return response.json()

    async def home(self) -> dict:
        return await self._json("GET", "/api/owner/home")

    async def sync(self, since: str | None = None) -> dict:
        """Compact changes for background membership and agreement synchronization."""
        suffix = f"?since={quote(since, safe='')}" if since else ""
        return await self._json("GET", f"/api/owner/sync{suffix}")

    async def users(self) -> dict:
        return await self._json("GET", "/api/users")

    async def friends(self) -> dict:
        return await self._json("GET", "/api/friends")

    async def request_friend(self, username: str) -> dict:
        return await self._json("POST", "/api/friends/requests", {"username": username})

    async def accept_friend(self, username: str) -> dict:
        return await self._json("POST", f"/api/friends/{quote(username, safe='')}/accept")

    async def remove_friend(self, username: str) -> dict:
        return await self._json("DELETE", f"/api/friends/{quote(username, safe='')}")

    async def group(self, group_id: str) -> dict:
        return await self._json("GET", f"/api/groups/{group_id}")

    async def model_calls(self, group_id: str) -> list[dict] | None:
        """The coordinator's model calls for a group, or None when its inspector is off."""
        try:
            return (await self._json("GET", f"/api/groups/{group_id}/model-calls"))["calls"]
        except HTTPException as exc:
            if exc.status_code == 404:
                return None
            raise

    async def create(self, request: dict) -> dict:
        return await self._json("POST", "/api/groups", request)

    async def join(self, group_id: str, operations: list[str]) -> dict:
        return await self._json("POST", f"/api/groups/{group_id}/join", {"operations": operations})

    async def action(self, group_id: str, name: str, body: dict | None = None) -> dict:
        return await self._json("POST", f"/api/groups/{group_id}/{name}", body or {})

    async def context_changed(self, message: dict) -> dict:
        """Retries network and server errors; returns a permanent coordinator refusal as its `detail` alone."""
        try:
            return await self._json("POST", f"/api/groups/{message['group_id']}/context-changed", message)
        except HTTPException as exc:
            return {"detail": exc.detail}

    async def decide(self, request: dict, decision: str, operation_id: str, reason: str | None = None) -> dict:
        response = await self._http.post(f"/api/groups/{request['group_id']}/decisions", json={
            "proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
            "terms_digest": request["terms_digest"], "evaluation_id": request["evaluation_id"],
            "decision": decision, "operation_id": operation_id, **({"reason": reason} if reason else {})})
        if response.status_code == 409:
            return {"status": "review_needed", "detail": response.json().get("detail", "")}
        response.raise_for_status()
        return {"status": "recorded", **response.json()}

    async def close(self):
        await self._http.aclose()
