"""Signed session cookie for the service's one origin: it names the owner and an expiry, and each session has
its own CSRF token (a signature over the session value)."""

import hashlib
import hmac
import time

from fastapi import Request
from fastapi.responses import JSONResponse

SESSION_SECONDS = 8 * 3600
COOKIE = "owner_session"


class Sessions:
    def __init__(self, secret: bytes, secure: bool = False):
        self.secret = secret
        self.secure = secure

    def sign(self, value: str) -> str:
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def csrf(self, session: str) -> str:
        return self.sign("csrf:" + session)

    def start(self, response: JSONResponse, owner_id: str):
        value = f"{owner_id}:{time.time() + SESSION_SECONDS:.0f}"
        response.set_cookie(COOKIE, f"{value}.{self.sign(value)}", httponly=True, samesite="strict",
                            secure=self.secure, max_age=SESSION_SECONDS)

    def read(self, request: Request) -> str | None:
        """The session value `owner_id:expiry` when the cookie is signed by this service and not expired."""
        value, _, signature = request.cookies.get(COOKIE, "").rpartition(".")
        if not value or not hmac.compare_digest(signature, self.sign(value)):
            return None
        return value if float(value.rpartition(":")[2]) > time.time() else None

    @staticmethod
    def owner_id(session: str) -> str:
        return session.rpartition(":")[0]
