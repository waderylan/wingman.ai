"""The plug-in owner's approvals app and auto-join, using only the coordinator's owner API.

Served on localhost under the owner's own hostname (for example dave.localhost:9204). The owner signs in
with the password issued at seeding, sees what waits for a decision, and approves or declines; the
decision goes to the coordinator with the owner's bearer credential. Invitations are joined with the
plug-in's grant: verdict and reason categories (it answers no context requests).
"""

import hashlib
import hmac
import json
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from schemas.runtime import source_identity

SESSION_SECONDS = 8 * 3600
PAGE = Path(__file__).with_name("owner.html")
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
OPERATIONS = ["verdict", "reason_categories"]
SIGN_IN_LIMIT = 10
SIGN_IN_WINDOW = 60
# The coordinator's server (uvicorn) closes a connection idle for 5 s, which is also the poll interval. The
# client drops its idle connections well before that, so no request goes out on a closing connection.
IDLE_CONNECTION_SECONDS = 2.0


class Coordinator:
    def __init__(self, base_url: str, owner_token: str):
        self.http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0,
                                      limits=httpx.Limits(max_connections=100, max_keepalive_connections=20,
                                                          keepalive_expiry=IDLE_CONNECTION_SECONDS),
                                      headers={"Authorization": f"Bearer {owner_token}"})

    async def call(self, method: str, path: str, body: dict | None = None) -> dict:
        response = await self.http.request(method, path, json=body,
                                           timeout=300.0 if path.endswith("/messages") else 15.0)
        if response.status_code >= 400:
            raise HTTPException(response.status_code, response.json().get("detail", ""))
        return response.json()


def join_invitations(coordinator: Coordinator, grants_path: Path):
    """Writes this agent's grant for each new group and reports the operation names."""
    def save(grants):
        temp = grants_path.with_suffix(".tmp")
        temp.write_text(json.dumps(grants, indent=2), encoding="utf-8")
        temp.replace(grants_path)

    async def step():
        home = await coordinator.call("GET", "/api/owner/home")
        grants = json.loads(grants_path.read_text(encoding="utf-8")) if grants_path.exists() else {}
        for gid, grant in list(grants.items()):
            if grant.get("pending_withdraw"):
                await coordinator.call("POST", f"/api/groups/{gid}/withdraw", {})
                grants[gid].pop("pending_withdraw", None)
                save(grants)
        pending = {gid: g["domain"] for gid, g in grants.items() if g.get("pending_operations")}
        invitations = {i["group_id"]: i["domain"] for i in home["invitations"]}
        for group_id, domain in (pending | invitations).items():
            previous = grants.get(group_id)
            if previous and previous.get("withdrawn"):
                continue
            grant = previous or {"revision": 0, "operations": [], "revoked": True, "domain": domain}
            grants[group_id] = {**grant, "pending_operations": OPERATIONS}
            save(grants)
            try:
                await coordinator.call("POST", f"/api/groups/{group_id}/join", {"operations": OPERATIONS})
            except HTTPException as exc:
                if 400 <= exc.status_code < 500:
                    if previous:
                        grants[group_id] = {k: v for k, v in previous.items() if k != "pending_operations"}
                    else:
                        grants.pop(group_id)
                    save(grants)
                raise
            latest = json.loads(grants_path.read_text(encoding="utf-8"))
            if latest.get(group_id, {}).get("withdrawn"):
                continue
            grants = latest
            grants[group_id] = {"revision": grant["revision"] + 1, "operations": OPERATIONS,
                                "revoked": False, "domain": domain}
            save(grants)
    return step


class Password(BaseModel):
    password: str = Field(max_length=256)


class Decision(BaseModel):
    group_id: str = Field(max_length=128)
    proposal_id: str = Field(max_length=128)
    decision: str
    reason: str | None = Field(default=None, pattern="^(day|time|other)$")


class Reopen(BaseModel):
    group_id: str = Field(max_length=128)
    reopen: bool


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


def build_owner_app(name: str, persona: str, page_url: str, credentials: dict, coordinator: Coordinator,
                    timezone: str = "America/Los_Angeles", commitments=None, private_evaluation=None,
                    grants_path: Path | None = None) -> FastAPI:
    secret = credentials["session_secret"].encode()
    cookie = f"owner_session_{persona}"
    host = urlsplit(page_url).netloc
    app = FastAPI(title=name, docs_url=None, redoc_url=None, openapi_url=None)
    sign_ins = deque()
    runtime = source_identity()

    def active_group(group_id):
        if grants_path and grants_path.exists() and json.loads(grants_path.read_text(encoding="utf-8")).get(group_id, {}).get("withdrawn"):
            raise HTTPException(409, "You have left this group")

    @app.middleware("http")
    async def own_hostname(request: Request, call_next):
        if request.headers.get("host") != host:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{page_url.rstrip('/')}{request.url.path}{query}", status_code=307)
        return await call_next(request)

    def sign(value: str) -> str:
        return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()

    def session(request: Request) -> str:
        value, _, signature = request.cookies.get(cookie, "").rpartition(".")
        if not value or not hmac.compare_digest(signature, sign(value)) or float(value.split(":")[1]) < time.time():
            raise HTTPException(401, "sign in")
        if request.method != "GET" and not hmac.compare_digest(request.headers.get("x-csrf-token", ""),
                                                               sign("csrf:" + value)):
            raise HTTPException(403, "missing or wrong CSRF token")
        return value

    @app.get("/")
    async def page():
        built = WEB_DIST / "participant.html"
        return FileResponse(built if built.exists() else PAGE, media_type="text/html")

    @app.get("/groups/{group_id}")
    async def group_page(group_id: str):
        return await page()

    if (WEB_DIST / "assets").exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/api/hello")
    async def hello():
        return {"name": name, "runtime": runtime}

    @app.get("/api/me")
    async def me(request: Request):
        value = session(request)
        return {"id": persona, "name": name, "timezone": timezone, "csrf": sign("csrf:" + value)}

    @app.post("/api/session")
    async def sign_in(body: Password):
        at = time.monotonic()
        while sign_ins and sign_ins[0] <= at - SIGN_IN_WINDOW:
            sign_ins.popleft()
        if len(sign_ins) >= SIGN_IN_LIMIT:
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.",
                                headers={"Retry-After": str(SIGN_IN_WINDOW)})
        sign_ins.append(at)
        if not hmac.compare_digest(body.password.encode(), credentials["owner_password"].encode()):
            raise HTTPException(401, "wrong password")
        value = f"{persona}:{time.time() + SESSION_SECONDS:.0f}"
        response = JSONResponse({"signed_in": True})
        response.set_cookie(cookie, f"{value}.{sign(value)}", httponly=True, samesite="strict", max_age=SESSION_SECONDS)
        return response

    @app.get("/api/home")
    async def home(request: Request):
        value = session(request)
        data = await coordinator.call("GET", "/api/owner/home")
        return {**data, "name": name, "csrf": sign("csrf:" + value)}

    @app.delete("/api/session")
    async def sign_out(request: Request):
        session(request)
        response = JSONResponse({"signed_in": False})
        response.delete_cookie(cookie)
        return response

    @app.get("/api/groups/{group_id}")
    async def group_view(group_id: str, request: Request):
        session(request)
        view = await coordinator.call("GET", f"/api/groups/{group_id}")
        home = await coordinator.call("GET", "/api/owner/home")
        view["my_decision"] = {"waiting": any(p["group_id"] == group_id and
            p["proposal_id"] == view["group"]["current_proposal_id"] for p in home["pending"])}
        if private_evaluation:
            view["private_evidence"] = private_evaluation(group_id, view["group"].get("current_proposal_id"))
        if commitments:
            view["calendar_sync"] = commitments.status(group_id)
        return view

    @app.post("/api/groups/{group_id}/messages")
    async def message_group(group_id: str, body: Message, request: Request):
        session(request)
        active_group(group_id)
        return await coordinator.call("POST", f"/api/groups/{group_id}/messages",
                                      {"message": body.message, "timezone": timezone})

    @app.post("/api/groups/{group_id}/request-drafts/{draft_id}/apply")
    async def apply_request(group_id: str, draft_id: str, request: Request):
        session(request)
        active_group(group_id)
        return await coordinator.call("POST", f"/api/groups/{group_id}/request-drafts/{draft_id}/apply", {})

    @app.post("/api/groups/{group_id}/resume")
    async def resume(group_id: str, request: Request):
        session(request)
        active_group(group_id)
        return await coordinator.call("POST", f"/api/groups/{group_id}/resume")

    @app.post("/api/groups/{group_id}/withdraw")
    async def withdraw(group_id: str, request: Request):
        session(request)
        if grants_path is None:
            raise HTTPException(503, "Group permissions are unavailable")
        grants = json.loads(grants_path.read_text(encoding="utf-8"))
        if group_id not in grants:
            raise HTTPException(404, "not a member")
        grant = grants[group_id]
        grants[group_id] = {**{k: v for k, v in grant.items() if k != "pending_operations"},
            "revision": grant["revision"] + 1, "operations": [], "revoked": True,
            "withdrawn": True, "pending_withdraw": True}
        temporary = grants_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(grants), encoding="utf-8")
        temporary.replace(grants_path)
        await coordinator.call("POST", f"/api/groups/{group_id}/withdraw", {})
        return {"left": group_id}

    @app.post("/api/decide")
    async def decide(body: Decision, request: Request):
        session(request)
        active_group(body.group_id)
        if body.decision not in ("approve", "reject"):
            raise HTTPException(422, "approve or reject")
        home = await coordinator.call("GET", "/api/owner/home")
        item = next((p for p in home["pending"] if p["group_id"] == body.group_id
                     and p["proposal_id"] == body.proposal_id), None)
        if item is None:
            raise HTTPException(409, "this version no longer waits for your decision")
        why = {"reason": body.reason} if body.decision == "reject" and body.reason else {}
        return await coordinator.call("POST", f"/api/groups/{body.group_id}/decisions", {
            "proposal_id": item["proposal_id"], "proposal_version": item["proposal_version"],
            "terms_digest": item["terms_digest"], "evaluation_id": item["evaluation_id"],
            "decision": body.decision, "operation_id": f"{item['proposal_id']}:{persona}", **why})

    @app.post("/api/reopen")
    async def reopen(body: Reopen, request: Request):
        session(request)
        active_group(body.group_id)
        return await coordinator.call("POST", f"/api/groups/{body.group_id}/reopen", {"reopen": body.reopen})

    return app
