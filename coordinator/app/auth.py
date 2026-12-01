"""Caller authentication: owner bearer tokens, the enrollment credential, and Cloud Tasks OIDC tokens.

People never call the coordinator from a browser. Each person's own representative calls it with
that owner's bearer credential.
"""

import hashlib
import hmac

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


def verify_enrollment(request: Request, settings: Settings):
    """Enrollment is open only to the holder of the configured enrollment credential."""
    if not settings.enrollment_token:
        raise HTTPException(503, "enrollment is not configured")
    if not hmac.compare_digest(_bearer(request).encode(), settings.enrollment_token.encode()):
        raise HTTPException(401, "unknown credential", headers={"WWW-Authenticate": "Bearer"})


def verify_cloud_task(request: Request, settings: Settings):
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(_bearer(request), google_requests.Request(), audience=settings.public_url)
    except ValueError:
        raise HTTPException(401, "invalid task token")
    if claims.get("email") != settings.tasks_service_account or not claims.get("email_verified"):
        raise HTTPException(403, "task token from an unexpected service account")
