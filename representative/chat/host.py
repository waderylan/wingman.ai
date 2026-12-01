"""The service's front door, one origin for every account: sign-up, sign-in and sign-out, the built web
app, and every other /api request passed to the signed-in owner's own app.

The session cookie names the owner; a session for an owner that has no running app is refused. Each owner
app checks the session again and holds the CSRF check for changes. Signing out ends every session of the account.
"""

import asyncio
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from representative.accounts import MIN_PASSWORD_LENGTH, USERNAME, Taken, valid_timezone
from representative.chat.sessions import COOKIE, Sessions
from schemas.runtime import source_identity

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
WINDOW = 60
SIGN_INS_PER_USERNAME = 10
SIGN_INS_IN_ALL = 60
SIGN_UPS_IN_ALL = 5


class Limiter:
    """At most `limit` attempts per key in each sliding window."""

    def __init__(self, limit: int, window: float = WINDOW):
        self.limit = limit
        self.window = window
        self.attempts = defaultdict(deque)

    def allow(self, key: str = "") -> bool:
        at = time.monotonic()
        recent = self.attempts[key]
        while recent and recent[0] <= at - self.window:
            recent.popleft()
        if len(recent) >= self.limit:
            return False
        recent.append(at)
        return True

    def forget_idle(self):
        at = time.monotonic()
        for key in [k for k, recent in self.attempts.items() if not recent or recent[-1] <= at - self.window]:
            del self.attempts[key]


class SignIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class SignUp(BaseModel):
    username: str = Field(max_length=64)
    display_name: str = Field(max_length=60)
    password: str = Field(max_length=256)
    timezone: str = Field(max_length=64)


class OwnerApps:
    """Passes the request, unchanged, to the app of the owner the session names."""

    def __init__(self, sessions: Sessions, runtimes):
        self.sessions = sessions
        self.runtimes = runtimes

    async def __call__(self, scope, receive, send):
        session = self.sessions.read(Request(scope))
        runtime = self.runtimes.get(self.sessions.owner_id(session)) if session else None
        if not runtime:
            await JSONResponse({"detail": "sign in"}, status_code=401)(scope, receive, send)
            return
        await runtime.owner_app(scope, receive, send)


def build_host(accounts, sessions: Sessions, runtimes, sign_up, app_url: str, web_dist: Path = WEB_DIST) -> FastAPI:
    """`runtimes` maps owner ids to running owners; `sign_up(profile fields)` provisions and starts a new one."""
    app = FastAPI(title="Representative service", docs_url=None, redoc_url=None, openapi_url=None)
    runtime = source_identity()
    app_host = urlsplit(app_url).netloc
    sign_ins = Limiter(SIGN_INS_PER_USERNAME)
    sign_ins_all = Limiter(SIGN_INS_IN_ALL)
    sign_ups = Limiter(SIGN_UPS_IN_ALL)

    @app.middleware("http")
    async def one_hostname(request: Request, call_next):
        if request.headers.get("host") != app_host:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{app_url.rstrip('/')}{request.url.path}{query}", status_code=307)
        return await call_next(request)

    def signed_in(owner_id: str) -> JSONResponse:
        response = JSONResponse({"signed_in": True})
        sessions.start(response, owner_id)
        return response

    @app.get("/api/hello")
    async def hello():
        return {"runtime": runtime}

    @app.post("/api/signup")
    async def sign_up_route(body: SignUp):
        name = body.display_name.strip()
        if not USERNAME.fullmatch(body.username):
            raise HTTPException(422, "Use 2 to 32 lowercase letters, numbers, or hyphens, starting with a letter")
        if not name:
            raise HTTPException(422, "Enter your name")
        if len(body.password) < MIN_PASSWORD_LENGTH:
            raise HTTPException(422, f"Use at least {MIN_PASSWORD_LENGTH} characters for the password")
        if not valid_timezone(body.timezone):
            raise HTTPException(422, "Unknown timezone")
        if not sign_ups.allow():
            raise HTTPException(429, "Too many sign-ups. Try again in a minute.", headers={"Retry-After": str(WINDOW)})
        try:
            await sign_up(body.username, name, body.password, body.timezone)
        except Taken:
            raise HTTPException(409, "That username is taken") from None
        return signed_in(body.username)

    @app.post("/api/session")
    async def sign_in(body: SignIn):
        sign_ins.forget_idle()
        sign_ins_all.forget_idle()
        if not (sign_ins.allow(body.username.lower()) and sign_ins_all.allow()):
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.",
                                headers={"Retry-After": str(WINDOW)})
        username = body.username.lower()
        if not await asyncio.to_thread(accounts.verify, username, body.password):
            raise HTTPException(401, "Incorrect username or password")
        if username not in runtimes:
            raise HTTPException(503, "Your account is not running yet. Try again shortly.")
        return signed_in(username)

    @app.delete("/api/session")
    async def sign_out(request: Request):
        session = sessions.read(request)
        if not session:
            raise HTTPException(401, "sign in")
        if not sessions.csrf_matches(session, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "missing or wrong CSRF token")
        accounts.end_sessions(sessions.owner_id(session))
        response = JSONResponse({"signed_in": False})
        response.delete_cookie(COOKIE)
        return response

    app.add_route("/api/{path:path}", OwnerApps(sessions, runtimes))

    if (web_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def web_app(path: str):
            file = (web_dist / path).resolve()
            if path and file.is_file() and web_dist.resolve() in file.parents:
                return FileResponse(file)
            return FileResponse(web_dist / "index.html")

    return app
