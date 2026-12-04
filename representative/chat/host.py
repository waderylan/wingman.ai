"""The service's front door, one origin for every account: sign-up, sign-in and sign-out, connecting a
person's own agent (address, keys, Check), reconnect and the switch to hosted, the built web app, and every
other /api request passed to the signed-in owner's own app.

The session cookie names the owner; a session for an owner that has no running app is refused. Each owner
app checks the session again and holds the CSRF check for changes. Signing out ends every session of the account.
Starting a connect (which reads the agent's card), the username check and sign-up share the sign-up limit; each
connect allows a few Checks.
"""

import asyncio
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from representative.accounts import USERNAME, Taken, valid_timezone
from representative.chat.sessions import COOKIE, Sessions, same
from representative.connected.connect import CHECKS_PER_CONNECT, ConnectError, Connects, check, read_card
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
    representative: Literal["hosted", "connected"] = "hosted"
    connect_id: str | None = Field(default=None, max_length=64)


class Username(BaseModel):
    username: str = Field(max_length=64)


class AgentAddress(BaseModel):
    url: str = Field(max_length=512)
    reconnect: bool = False


class ConnectId(BaseModel):
    connect_id: str = Field(max_length=64)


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


def build_host(accounts, sessions: Sessions, runtimes, sign_up, reconnect, switch, app_url: str,
               web_dist: Path = WEB_DIST, proxy_token: str = "") -> FastAPI:
    """`runtimes` maps owner ids to running owners; `sign_up(username, name, password, timezone, connect)`
    provisions and starts a new one, connected when `connect` is a checked connect. `reconnect(owner_id, connect)`
    and `switch(owner_id)` replace a connected account's representative (representative/service.py).

    With `proxy_token` set (cloud mode), every request must carry it in X-App-Proxy-Token, compared in constant
    time before any other handling: the public website adds it, so a request reaching the owner-API tunnel
    directly is refused even with a valid session cookie. Session and CSRF checks still apply."""
    app = FastAPI(title="Representative service", docs_url=None, redoc_url=None, openapi_url=None)
    runtime = source_identity()
    app_host = urlsplit(app_url).netloc
    sign_ins = Limiter(SIGN_INS_PER_USERNAME)
    sign_ins_all = Limiter(SIGN_INS_IN_ALL)
    sign_ups = Limiter(SIGN_UPS_IN_ALL)
    connects = Connects()

    @app.middleware("http")
    async def one_hostname(request: Request, call_next):
        if proxy_token and not same(request.headers.get("x-app-proxy-token", ""), proxy_token):
            return JSONResponse({"detail": "forbidden"}, status_code=403)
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

    def username_error(username: str):
        if not USERNAME.fullmatch(username):
            raise HTTPException(422, "Use 2 to 32 lowercase letters, numbers, or hyphens, starting with a letter")

    def limited_sign_up():
        if not sign_ups.allow():
            raise HTTPException(429, "Too many attempts. Try again in a minute.", headers={"Retry-After": str(WINDOW)})

    async def finish(connect_id: str | None, owner_id: str | None, operation):
        """Runs the sign-up or reconnect with the connect it claims; a failure releases it for another try."""
        connect = connects.claim(connect_id or "", owner_id)
        if not connect:
            raise HTTPException(422, "Run Check again")
        try:
            await operation(connect)
        except BaseException:
            connects.release(connect_id)
            raise
        connects.used(connect_id)

    @app.post("/api/usernames/check")
    async def username_check(body: Username):
        username_error(body.username)
        limited_sign_up()
        return {"available": accounts.get(body.username) is None}

    @app.post("/api/connect/keys")
    async def connect_keys(body: AgentAddress, request: Request):
        """Reads the agent's card and issues new keys for it; the owner token is kept here and never returned. A
        connect for reconnect belongs to the signed-in connected owner."""
        owner_id = connected_owner(request) if body.reconnect else None
        limited_sign_up()
        try:
            card = await read_card(body.url.strip())
        except ConnectError as exc:
            raise HTTPException(422, str(exc)) from None
        connect_id, connect = connects.start(card, owner_id)
        return {"connect_id": connect_id, "name": card["name"], "chat": card["chat"],
                "groups_key": connect["coordinator_token"], "chat_key": connect["chat_token"]}

    @app.post("/api/connect/check")
    async def connect_check(body: ConnectId):
        connect = connects.get(body.connect_id)
        if not connect:
            raise HTTPException(410, "That took too long. Start again.")
        if connect["checks"] >= CHECKS_PER_CONNECT:
            raise HTTPException(429, "Too many checks. Start again.")
        connect["checks"] += 1
        try:
            await check(connect)
        except ConnectError as exc:
            raise HTTPException(422, str(exc)) from None
        connect["checked"] = True
        return {"connected": True}

    @app.post("/api/signup")
    async def sign_up_route(body: SignUp):
        name = body.display_name.strip()
        username_error(body.username)
        if not name:
            raise HTTPException(422, "Enter your name")
        if not body.password:
            raise HTTPException(422, "Enter a password")
        if not valid_timezone(body.timezone):
            raise HTTPException(422, "Unknown timezone")
        limited_sign_up()

        async def create(connect=None):
            await sign_up(body.username, name, body.password, body.timezone, connect)

        try:
            if body.representative == "connected":
                await finish(body.connect_id, None, create)
            else:
                await create()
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

    def signed_in_owner(request: Request) -> str:
        """The owner of a signed-in session whose CSRF token came with the change."""
        session = sessions.read(request)
        if not session:
            raise HTTPException(401, "sign in")
        if not sessions.csrf_matches(session, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "missing or wrong CSRF token")
        return sessions.owner_id(session)

    def connected_owner(request: Request) -> str:
        owner_id = signed_in_owner(request)
        if accounts.representative(owner_id) != "connected":
            raise HTTPException(404)
        return owner_id

    @app.post("/api/representative/reconnect")
    async def reconnect_route(body: ConnectId, request: Request):
        owner_id = connected_owner(request)
        await finish(body.connect_id, owner_id, lambda connect: reconnect(owner_id, connect))
        return {"connected": True}

    @app.post("/api/representative/switch")
    async def switch_route(request: Request):
        await switch(connected_owner(request))
        return {"representative": "hosted"}

    @app.delete("/api/session")
    async def sign_out(request: Request):
        accounts.end_sessions(signed_in_owner(request))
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
