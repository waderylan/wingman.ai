"""Caller authentication: owner bearer tokens, member sign-in sessions for the group page, and Cloud Tasks
OIDC tokens."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.settings import Settings


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "missing bearer credential", headers={"WWW-Authenticate": "Bearer"})
    return token


async def owner_from(request: Request, db: AsyncClient) -> dict:
    """The authenticated owner; identity comes from the credential, never from the request body."""
    found = await db.collection("owners").where(filter=FieldFilter("token_hash", "==", token_hash(_bearer(request)))).get()
    if len(found) != 1:
        raise HTTPException(401, "unknown credential", headers={"WWW-Authenticate": "Bearer"})
    return {"id": found[0].id, **found[0].to_dict()}


SESSION_COOKIE = "member_session"
SESSION_SECONDS = 8 * 3600


def password_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


async def start_session(db: AsyncClient, owner_id: str, password: str) -> str | None:
    """A new member session token if the password matches the one issued to this owner at seeding."""
    owner = (await db.collection("owners").document(owner_id).get()).to_dict() or {}
    if not owner.get("password_hash") or not hmac.compare_digest(
            password_hash(password, owner["password_salt"]), owner["password_hash"]):
        return None
    token = secrets.token_urlsafe(32)
    await db.collection("member_sessions").document(token_hash(token)).set({
        "owner_id": owner_id, "expires_at": datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)})
    return token


async def viewer_from(request: Request, db: AsyncClient) -> dict:
    """The owner behind a bearer credential or a member session cookie (group page)."""
    if request.headers.get("authorization"):
        return await owner_from(request, db)
    token = request.cookies.get(SESSION_COOKIE)
    session = await db.collection("member_sessions").document(token_hash(token)).get() if token else None
    if not session or not session.exists or session.get("expires_at") <= datetime.now(timezone.utc):
        raise HTTPException(401, "sign in as a member of this group")
    owner = await db.collection("owners").document(session.get("owner_id")).get()
    return {"id": owner.id, **owner.to_dict()}


async def member_from(request: Request, db: AsyncClient) -> dict:
    """The caller of a group-page action: an owner bearer credential, or a member session sent from this site.
    The session cookie is SameSite=Strict; a request whose Origin is another site is refused as well."""
    origin = request.headers.get("origin")
    if not request.headers.get("authorization") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "cross-site request")
    return await viewer_from(request, db)


def verify_cloud_task(request: Request, settings: Settings):
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(_bearer(request), google_requests.Request(), audience=settings.public_url)
    except ValueError:
        raise HTTPException(401, "invalid task token")
    if claims.get("email") != settings.tasks_service_account or not claims.get("email_verified"):
        raise HTTPException(403, "task token from an unexpected service account")
