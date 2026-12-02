"""One owner's app: a JSON API behind the service's host app (chat/host.py), which signs people in and passes
each /api request to the app of the owner its session names.

This app checks again that the session belongs to its owner, and every change needs the session's CSRF
token from /api/me. The app is an account part, the same for every account (session, Home, friends, groups,
decisions, New group, inspector), plus one representative part: hosted (chat/hosted_routes.py) or connected
(representative/connected/). A route the account's part lacks answers 404. Group operations go to the
coordinator with the owner's credential, which no agent or worker holds. Owner decisions run through the
durable approval graph (agent/approval.py).
"""

import asyncio
import logging
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import JSONResponse
from langgraph.types import Command
from pydantic import BaseModel, Field

from representative.agent.approval import DECISIONS, build_approval_graph, thread_id
from representative.agent.intake import Intake, STARTERS
from representative.agent.loop import ToolInputError
from representative.agent.membership import Membership
from representative.agent.progress import Progress
from representative.chat.inspector import Inspector
from representative.disclosure.gate import load_grants

# The coordinator's server (uvicorn) closes a connection idle for 5 s, which is also the poll interval. The
# client drops its idle connections well before that, so no request goes out on a closing connection.
IDLE_CONNECTION_SECONDS = 2.0
log = logging.getLogger(__name__)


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


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    draft_id: str | None = Field(default=None, max_length=32)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    request: dict | None = None
    date_only: list[str] = Field(default_factory=list, max_length=10)
    web_search: bool = False


class WebSearch(BaseModel):
    enabled: bool


class FriendRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class Start(BaseModel):
    starter: str = Field(pattern="^(plan|ideas|message|check)$")
    draft_id: str = Field(pattern="^[A-Za-z0-9]{8,32}$")
    operation_id: str = Field(pattern="^[A-Za-z0-9-]{8,64}$")


class Decision(BaseModel):
    proposal_id: str = Field(max_length=128)
    decision: str
    reason: str | None = Field(default=None, pattern="^(day|time|other)$")


def build_owner_app(profile: dict, sessions, coordinator: CoordinatorOwnerAPI, checkpointer, intake: Intake,
                    membership: Membership, domains: dict, part, inspector: Inspector | None = None) -> FastAPI:
    """`part` is the representative part (chat/hosted_routes.Hosted or connected/runtime.Connected); `membership`
    keeps which groups the owner joined or left. `inspector` is set only when the service config turns the
    under-the-hood inspector on."""
    progress = Progress()
    intake.progress = progress
    graph = build_approval_graph(coordinator.decide, checkpointer)
    app = FastAPI(title=f"{profile['name']}", docs_url=None, redoc_url=None, openapi_url=None)

    def active_group(group_id):
        if load_grants(membership.grants_path).get(group_id, {}).get("withdrawn"):
            raise HTTPException(409, "You left this group")

    @app.exception_handler(httpx.HTTPError)
    async def coordinator_down(request: Request, exc: httpx.HTTPError):
        return JSONResponse({"detail": "offline"}, status_code=503)

    def owner(request: Request) -> str:
        """The signed-in session of this owner; a change also needs this session's CSRF token in X-CSRF-Token."""
        session = sessions.read(request)
        if not session or sessions.owner_id(session) != profile["id"]:
            raise HTTPException(401, "sign in")
        if request.method != "GET" and not sessions.csrf_matches(session, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "missing or wrong CSRF token")
        return session

    part.add_routes(app, owner, progress)

    @app.get("/api/me")
    async def me(request: Request):
        session = owner(request)
        return {"id": profile["id"], "name": profile["name"], "timezone": profile["timezone"],
                "csrf": sessions.csrf(session), "simulated": profile["simulated"], "inspect": inspector is not None,
                "representative": part.representative}

    @app.get("/api/progress/{operation_id}")
    async def turn_progress(operation_id: str, request: Request):
        """The current step of this owner's chat or setup turn, while it runs."""
        owner(request)
        return progress.get(operation_id)

    @app.get("/api/domains")
    async def domain_list(request: Request):
        owner(request)
        return {"domains": list(domains.values())}

    @app.get("/api/users")
    async def users(request: Request):
        owner(request)
        return await coordinator.users()

    @app.get("/api/friends")
    async def friends(request: Request):
        owner(request)
        return await coordinator.friends()

    @app.post("/api/friends/requests")
    async def request_friend(body: FriendRequest, request: Request):
        owner(request)
        return await coordinator.request_friend(body.username.strip().lower())

    @app.post("/api/friends/{username}/accept")
    async def accept_friend(username: str, request: Request):
        owner(request)
        return await coordinator.accept_friend(username)

    @app.delete("/api/friends/{username}")
    async def remove_friend(username: str, request: Request):
        owner(request)
        return await coordinator.remove_friend(username)

    async def approvals(home: dict) -> list[dict]:
        """Each pending decision gets a durable approval thread; returns the threads that wait for the owner,
        including decisions not sent yet."""
        current = set()
        for item in home["pending"]:
            if load_grants(membership.grants_path).get(item["group_id"], {}).get("withdrawn"):
                continue
            if any(q["proposal_id"] == item["proposal_id"] for q in part.questions(item["group_id"])):
                continue
            config = {"configurable": {"thread_id": thread_id(item)}}
            current.add(thread_id(item))
            if not (await graph.aget_state(config)).values:
                await graph.ainvoke({"request": item}, config)
        waiting = []
        seen = set()
        async for checkpoint in checkpointer.alist(None):
            seen.add(checkpoint.config["configurable"]["thread_id"])
        for tid in seen:
            state = await graph.aget_state({"configurable": {"thread_id": tid}})
            if (state.next == ("ask",) and tid in current) or state.next == ("submit",):
                waiting.append({**state.values["request"], "thread_id": tid,
                                "unsent": state.next == ("submit",)})
        return waiting

    @app.get("/api/home")
    async def home(request: Request):
        owner(request)
        try:
            data = await coordinator.home()
            data["friend_requests"] = (await coordinator.friends())["incoming"]
        except httpx.HTTPError:
            data = None
        if data:
            await membership.sync(data)
            data["approvals"] = await approvals(data)
            grants = load_grants(membership.grants_path)
            for group in data["groups"]:
                group["left"] = group.get("left") or grants.get(group["id"], {}).get("withdrawn", False)
            data["pending"] = [item for item in data["pending"] if not grants.get(item["group_id"], {}).get("withdrawn")]
        return {**(data or {"groups": [], "pending": [], "reopen": [], "approvals": [],
                                      "friend_requests": []}), "offline": data is None,
                "starters": [{"id": key, "question": question} for key, question in STARTERS.items()],
                **await part.home_extras((data or {}).get("groups", []))}

    @app.post("/api/groups")
    async def create_group(request: Request):
        owner(request)
        body = await request.json()
        draft_id = body.pop("draft_id", None)
        created = await coordinator.create({**body, "timezone": profile["timezone"]})
        if isinstance(draft_id, str):
            try:
                intake.link_group(created["id"], draft_id)
            except OSError:  # the group exists either way; only its link to the setup chat is lost
                log.exception("could not link group %s to its setup chat", created["id"])
        return created

    @app.get("/api/groups/{group_id}")
    async def group(group_id: str, request: Request):
        owner(request)
        view = await coordinator.group(group_id)
        grant = load_grants(membership.grants_path).get(group_id, {})
        if grant.get("withdrawn"):
            next(m for m in view["group"]["members"] if m["owner_id"] == profile["id"])["withdrawn"] = True
            view["withdrawal_pending"] = bool(grant.get("pending_withdraw"))
        pid = view["group"]["current_proposal_id"]
        state = await graph.aget_state({"configurable": {"thread_id": f"{group_id}:{pid}"}}) if pid else None
        view["my_decision"] = None
        view.update(await part.group_extras(group_id, pid))
        view["planning_chat"] = intake.has_planning_chat(group_id)
        if state and state.values:
            view["my_decision"] = {"waiting": state.next == ("ask",), "unsent": state.next == ("submit",),
                                   "decision": state.values.get("decision"),
                                   "outcome": state.values.get("outcome"), "request": state.values["request"]}
        return view

    @app.get("/api/groups/{group_id}/planning-chat")
    async def planning_chat(group_id: str, request: Request):
        owner(request)
        entries = intake.planning_chat(group_id)
        if not entries:
            raise HTTPException(404, "No planning chat")
        return {"entries": entries}

    @app.post("/api/groups/{group_id}/messages")
    async def message_group(group_id: str, body: Message, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, "messages", {"message": body.message,
            "operation_id": body.operation_id, "timezone": profile["timezone"]})

    @app.post("/api/groups/{group_id}/request-drafts/{draft_id}/apply")
    async def apply_group_request(group_id: str, draft_id: str, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, f"request-drafts/{draft_id}/apply")

    async def correction_view(group_id: str) -> dict:
        active_group(group_id)
        view = await coordinator.group(group_id)
        group = view["group"]
        if not any(m["owner_id"] == profile["id"] and m["role"] == "organizer" for m in group["members"]):
            raise HTTPException(403, "Only the organizer can edit the request")
        if group["state"] in ("Agreed", "Closed"):
            raise HTTPException(409, "This plan is already agreed, so the request can't change")
        return view

    def other_members(view: dict) -> list[dict]:
        return [{"id": m["owner_id"], "name": m["name"]} for m in view["group"]["members"]
                if m["owner_id"] != profile["id"]]

    @app.get("/api/groups/{group_id}/intake")
    async def correction_draft(group_id: str, request: Request):
        owner(request)
        view = await correction_view(group_id)
        return {**intake.seed_group(view), "people": other_members(view)}

    @app.post("/api/groups/{group_id}/intake")
    async def correction_turn(group_id: str, body: Message, request: Request):
        owner(request)
        view = await correction_view(group_id)
        seed = intake.seed_group(view)
        if body.draft_id and body.draft_id != seed["draft_id"]:
            raise HTTPException(409, "The request changed. Review the latest version.")
        # Membership is fixed, so people who are no longer friends stay valid and named in this group's edit.
        friends = (await coordinator.users())["users"]
        known = {u["id"] for u in friends}
        users = [*friends, *(p for p in other_members(view) if p["id"] not in known)]
        result = await intake.reply(seed["draft_id"], body.message, users,
            request=body.request, date_only=body.date_only, operation_id=body.operation_id,
            web_search=body.web_search)
        if result.get("retryable"):
            raise HTTPException(503, result["reply"])
        return {**result, "request_revision": seed["request_revision"], "research_revision": seed["research_revision"]}

    @app.post("/api/groups/{group_id}/decide")
    async def decide(group_id: str, body: Decision, request: Request):
        owner(request)
        active_group(group_id)
        if body.decision not in DECISIONS:
            raise HTTPException(422, "approve or reject")
        if body.decision == "approve" and any(q["proposal_id"] == body.proposal_id for q in part.questions(group_id)):
            raise HTTPException(409, "Answer the question first, then approve.")
        config = {"configurable": {"thread_id": f"{group_id}:{body.proposal_id}"}}
        state = await graph.aget_state(config)
        if state.next == ("ask",):
            reason = body.reason if body.decision == "reject" else None
            await graph.ainvoke(Command(resume={"decision": body.decision, "reason": reason}), config)
        elif state.next == ("submit",):
            await graph.ainvoke(None, config)
        else:
            raise HTTPException(409, "There's nothing to approve right now")
        return {"outcome": (await graph.aget_state(config)).values.get("outcome")}

    @app.post("/api/groups/{group_id}/web-search")
    async def group_web_search(group_id: str, body: WebSearch, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, "web-search", {"enabled": body.enabled})

    @app.post("/api/groups/{group_id}/{action}")
    async def group_action(group_id: str, action: str, request: Request):
        owner(request)
        if action == "withdraw":
            try:
                return await membership.withdraw(group_id)
            except KeyError:
                raise HTTPException(404, "You're not in this group")
        active_group(group_id)
        if action not in ("reopen", "resume", "retry", "close"):
            raise HTTPException(404)
        body = await request.json() if action in ("reopen", "retry") else {}
        if action == "retry":
            if "request" in body:
                body = {**body, "request": {**body["request"], "timezone": profile["timezone"]}}
            else:
                body = {**body, "timezone": profile["timezone"]}
        return await coordinator.action(group_id, action, body)

    @app.post("/api/intake/start")
    async def intake_start(body: Start, request: Request):
        owner(request)
        try:
            return await intake.start(body.draft_id, body.starter)
        except ToolInputError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/api/intake")
    async def intake_turn(body: Message, request: Request):
        owner(request)
        try:
            result = await intake.reply(body.draft_id, body.message, (await coordinator.users())["users"],
                request=body.request, date_only=body.date_only, operation_id=body.operation_id,
                web_search=body.web_search)
            if result.get("retryable"):
                raise HTTPException(503, result["reply"])
            return result
        except ToolInputError as exc:
            raise HTTPException(422, str(exc))

    def inspecting(request: Request):
        owner(request)
        if inspector is None:
            raise HTTPException(404)

    @app.get("/api/turns/{operation_id}/details")
    async def turn_details(request: Request, operation_id: str = PathParam(pattern="^[A-Za-z0-9-]{8,64}$"),
                           draft_id: str | None = Query(default=None, pattern="^[A-Za-z0-9]{1,64}$")):
        inspecting(request)
        return {"steps": await asyncio.to_thread(inspector.turn, operation_id, draft_id)}

    @app.get("/api/groups/{group_id}/details")
    async def group_details(group_id: str, request: Request):
        """The coordinator's calls for the group (members only) and this owner's own representative's calls."""
        inspecting(request)
        coordinator_calls = await coordinator.model_calls(group_id)
        return {"coordinator": coordinator_calls, "representative": await asyncio.to_thread(inspector.group, group_id)}

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def missing(path: str):
        """A route this account's representative part lacks answers 404, whatever the method."""
        raise HTTPException(404)

    return app
