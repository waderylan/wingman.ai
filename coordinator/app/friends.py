"""Friendships between owners. A friendship is one document whose id is the two owner ids, sorted and joined
with an underscore (owner ids never contain one). It is `requested` by one owner until the other accepts."""

import re
from datetime import timedelta

from fastapi import HTTPException
from google.cloud.firestore import AsyncClient, async_transactional
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.lifecycle import now

OWNER_ID = re.compile(r"[a-z0-9-]{1,32}")
MAX_FRIEND_REQUESTS_PER_HOUR = 20


def friendship_id(a: str, b: str) -> str:
    return "_".join(sorted((a, b)))


def friendship(a: str, b: str, requested_by: str, status: str) -> dict:
    stamp = now()
    return {"owner_ids": sorted((a, b)), "requested_by": requested_by, "status": status,
            "created_at": stamp, "updated_at": stamp}


def _ref(db: AsyncClient, a: str, b: str):
    return db.collection("friendships").document(friendship_id(a, b))


async def _owner(db: AsyncClient, owner_id: str) -> dict | None:
    if not OWNER_ID.fullmatch(owner_id):
        return None
    snap = await db.collection("owners").document(owner_id).get()
    return {"id": owner_id, "name": snap.get("name")} if snap.exists else None


async def listing(db: AsyncClient, owner_id: str) -> dict:
    """The owner's accepted friends, requests received, and requests sent, each as {id, name} sorted by name."""
    out = {"friends": [], "incoming": [], "outgoing": []}
    for snap in await db.collection("friendships").where(
            filter=FieldFilter("owner_ids", "array_contains", owner_id)).get():
        record = snap.to_dict()
        other = await _owner(db, next(i for i in record["owner_ids"] if i != owner_id))
        if other:
            out["friends" if record["status"] == "accepted"
                else "outgoing" if record["requested_by"] == owner_id else "incoming"].append(other)
    return {key: sorted(people, key=lambda p: p["name"]) for key, people in out.items()}


async def _charge_request(db: AsyncClient, owner_id: str):
    """Counts one friend request attempt, found or not, against the owner's hourly limit; the attempt times
    are stored in the coordinator store so the limit survives restarts."""
    ref = db.collection("friend_request_limits").document(owner_id)

    @async_transactional
    async def run(tx):
        snap = await ref.get(transaction=tx)
        cutoff = now() - timedelta(hours=1)
        recent = [at for at in (snap.get("attempts") if snap.exists else []) if at > cutoff]
        if len(recent) >= MAX_FRIEND_REQUESTS_PER_HOUR:
            raise HTTPException(429, "You've sent a lot of friend requests. Try again in a little while.")
        tx.set(ref, {"attempts": recent + [now()]})
    await run(db.transaction())


async def request(db: AsyncClient, owner_id: str, username: str) -> dict:
    """Asks `username` to be friends; someone who already asked the caller becomes a friend at once.
    Asking again while waiting changes nothing. Every attempt counts toward `MAX_FRIEND_REQUESTS_PER_HOUR`."""
    await _charge_request(db, owner_id)
    if username == owner_id:
        raise HTTPException(422, "You can't add yourself")
    other = await _owner(db, username)
    if not other:
        raise HTTPException(404, f"No user named {username!r}")
    ref = _ref(db, owner_id, username)

    @async_transactional
    async def run(tx):
        snap = await ref.get(transaction=tx)
        found = snap.to_dict() if snap.exists else None
        if not found:
            tx.set(ref, friendship(owner_id, username, owner_id, "requested"))
            return "requested"
        if found["status"] == "accepted":
            raise HTTPException(409, f"You and {other['name']} are already friends")
        if found["requested_by"] == owner_id:
            return "requested"
        tx.update(ref, {"status": "accepted", "updated_at": now()})
        return "accepted"
    return {"status": await run(db.transaction()), "friend": other}


async def accept(db: AsyncClient, owner_id: str, username: str) -> dict:
    """Accepts the request `username` sent to the caller."""
    other = await _owner(db, username)
    if not other:
        raise HTTPException(404, f"No friend request from {username!r}")
    ref = _ref(db, owner_id, username)

    @async_transactional
    async def run(tx):
        snap = await ref.get(transaction=tx)
        found = snap.to_dict() if snap.exists else None
        if not found or found["status"] == "requested" and found["requested_by"] == owner_id:
            raise HTTPException(404, f"No friend request from {username!r}")
        if found["status"] == "requested":
            tx.update(ref, {"status": "accepted", "updated_at": now()})
    await run(db.transaction())
    return {"friend": other}


async def remove(db: AsyncClient, owner_id: str, username: str) -> dict:
    """Ends a friendship, declines a request received, or cancels a request sent."""
    ref = _ref(db, owner_id, username) if OWNER_ID.fullmatch(username) else None
    if not ref or not (await ref.get()).exists:
        raise HTTPException(404, f"No friend or request for {username!r}")
    await ref.delete()
    return {"removed": username}
