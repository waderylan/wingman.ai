"""Enrolling a new owner: the owner record and the agent record that points the coordinator at the owner's
representative. Only the holder of the enrollment credential reaches this; see `auth.verify_enrollment`."""

from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter

from schemas.agent_urls import agent_url_error


def agent_id(owner_id: str) -> str:
    return f"rep-{owner_id}"


async def enroll(db: AsyncClient, owner_id: str, name: str, simulated: bool, owner_token_hash: str, a2a_url: str,
                 coordinator_token: str, allow_local: bool):
    error = agent_url_error(a2a_url, allow_local)
    if error:
        raise HTTPException(422, f"a2a_url {error}")
    batch = db.batch()
    batch.create(db.collection("owners").document(owner_id),
                 {"name": name, "token_hash": owner_token_hash, "simulated": simulated})
    batch.create(db.collection("agents").document(agent_id(owner_id)),
                 {"owner_id": owner_id, "a2a_url": a2a_url, "coordinator_token": coordinator_token})
    try:
        await batch.commit()
    except AlreadyExists:
        raise HTTPException(409, f"{owner_id!r} is already enrolled") from None


async def remove(db: AsyncClient, owner_id: str):
    """Undoes an enrollment that never became an account. An owner that is in a group is refused."""
    owner = db.collection("owners").document(owner_id)
    if not (await owner.get()).exists:
        raise HTTPException(404, f"{owner_id!r} is not enrolled")
    if await db.collection("groups").where(filter=FieldFilter("member_owner_ids", "array_contains", owner_id)).limit(1).get():
        raise HTTPException(409, f"{owner_id!r} is in a group")
    batch = db.batch()
    batch.delete(db.collection("agents").document(agent_id(owner_id)))
    batch.delete(owner)
    await batch.commit()


async def replace_agent(db: AsyncClient, owner_id: str, a2a_url: str, coordinator_token: str, allow_local: bool):
    """Points an enrolled owner's agent record at a new A2A URL and coordinator token."""
    error = agent_url_error(a2a_url, allow_local)
    if error:
        raise HTTPException(422, f"a2a_url {error}")
    found = await db.collection("agents").where(filter=FieldFilter("owner_id", "==", owner_id)).limit(1).get()
    if not found:
        raise HTTPException(404, f"{owner_id!r} is not enrolled")
    await found[0].reference.update({"a2a_url": a2a_url, "coordinator_token": coordinator_token})
