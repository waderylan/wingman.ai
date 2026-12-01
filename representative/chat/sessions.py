"""Signed session cookie for the service's one origin: it names the owner, the account's session generation and
an expiry. Signing out raises the generation, so a copied cookie stops working at once. Each session has its
own CSRF token (a signature over the session value)."""

import hashlib
import hmac
import time
from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse

SESSION_SECONDS = 8 * 3600
COOKIE = "owner_session"


def same(left: str, right: str) -> bool:
    """Constant-time comparison of two strings that may hold any characters a client can send."""
    return hmac.compare_digest(left.encode(), right.encode())


class Sessions:
    def __init__(self, secret: bytes, generation: Callable[[str], int | None] = lambda owner_id: 0, secure: bool = False):
        """`generation(owner_id)` is the account's current session generation, or None when it has no account."""
        self.secret = secret
        self.generation = generation
        self.secure = secure

    def sign(self, value: str) -> str:
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def csrf(self, session: str) -> str:
        return self.sign("csrf:" + session)

    def csrf_matches(self, session: str, token: str) -> bool:
        return same(token, self.csrf(session))

    def start(self, response: JSONResponse, owner_id: str):
        value = f"{owner_id}:{self.generation(owner_id)}:{time.time() + SESSION_SECONDS:.0f}"
        response.set_cookie(COOKIE, f"{value}.{self.sign(value)}", httponly=True, samesite="strict",
                            secure=self.secure, max_age=SESSION_SECONDS)

    def read(self, request: Request) -> str | None:
        """The session value `owner_id:generation:expiry` when the cookie is signed by this service, not
        expired, and from the account's current generation."""
        value, _, signature = request.cookies.get(COOKIE, "").rpartition(".")
        parts = value.split(":")
        if len(parts) != 3 or not same(signature, self.sign(value)):
            return None
        owner_id, generation, expiry = parts
        if not (generation.isdigit() and expiry.isdigit() and int(expiry) > time.time()
                and int(generation) == self.generation(owner_id)):
            return None
        return value

    @staticmethod
    def owner_id(session: str) -> str:
        return session.partition(":")[0]
