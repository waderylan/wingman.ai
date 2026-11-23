"""Owner page (private chat and approvals), served by each representative copy on localhost only.

Each copy's page has its own hostname (for example alice.localhost), and a request under
any other host is redirected to it, so the browser keeps each owner's session cookie to that
owner's page. The owner signs in with the password issued at seeding; the session cookie is signed
with this copy's own secret, so one owner's session does not open another owner's page. Decisions
are recorded with the coordinator using the owner's credential, which the coordination worker never
holds. Chat turns run on the owner path and stay in this copy's data directory.
"""

import hashlib
import hmac
import html
import time
from datetime import datetime
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from langgraph.types import Command

from representative.agent.approval import DECISIONS, build_approval_graph, thread_id
from representative.agent.owner_chat import OwnerChat, describe
from representative.disclosure.probing import MAX_REFUSED_CONTEXT, RequestLedger

SESSION_SECONDS = 8 * 3600
LOS_ANGELES = ZoneInfo("America/Los_Angeles")


class CoordinatorOwnerAPI:
    def __init__(self, base_url: str, owner_token: str):
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0,
                                       headers={"Authorization": f"Bearer {owner_token}"})

    async def pending(self) -> dict:
        """{"pending": versions awaiting this owner's decision, "groups": current state of the owner's groups}."""
        response = await self._http.get("/api/owner/pending")
        response.raise_for_status()
        return response.json()

    async def context_changed(self, message: dict) -> dict:
        """Raises on a network or server error so the notice is kept and sent again."""
        response = await self._http.post(f"/api/groups/{message['group_id']}/context-changed", json=message)
        if response.status_code >= 500:
            response.raise_for_status()
        if response.status_code >= 400:
            return {"detail": f"The coordinator refused the notice: {response.json().get('detail', '')}"}
        return response.json()

    async def reopen(self, group_id: str, reopen: bool) -> str:
        response = await self._http.post(f"/api/groups/{group_id}/reopen", json={"reopen": reopen})
        if response.status_code == 409:
            return response.json().get("detail", "")
        response.raise_for_status()
        return response.json()["detail"]

    async def decide(self, request: dict, decision: str, operation_id: str) -> dict:
        response = await self._http.post(f"/api/groups/{request['group_id']}/decisions", json={
            "proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
            "terms_digest": request["terms_digest"], "evaluation_id": request["evaluation_id"],
            "decision": decision, "operation_id": operation_id})
        if response.status_code == 409:
            return {"status": "review_needed", "detail": response.json().get("detail", "")}
        response.raise_for_status()
        return {"status": "recorded", **response.json()}

    async def close(self):
        await self._http.aclose()


def la_time(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, LOS_ANGELES).strftime("%b %d %I:%M %p LA")


def build_owner_app(owner_name: str, persona_id: str, page_url: str, credentials: dict,
                    coordinator: CoordinatorOwnerAPI, checkpointer, chat: OwnerChat, ledger: RequestLedger) -> FastAPI:
    graph = build_approval_graph(coordinator.decide, checkpointer)
    secret = credentials["session_secret"].encode()
    cookie = f"owner_session_{persona_id}"
    page_host = urlsplit(page_url).netloc
    app = FastAPI(title=f"{owner_name} owner page", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def own_hostname(request: Request, call_next):
        if request.headers.get("host") != page_host:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{page_url.rstrip('/')}{request.url.path}{query}", status_code=307)
        return await call_next(request)

    def sign(value: str) -> str:
        return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()

    def session_of(request: Request) -> str | None:
        raw = request.cookies.get(cookie, "")
        value, _, signature = raw.rpartition(".")
        if not value or not hmac.compare_digest(signature, sign(value)):
            return None
        return value if float(value.split(":")[1]) > time.time() else None

    def csrf_of(session: str) -> str:
        return sign("csrf:" + session)

    def page(body: str, refresh: bool = False) -> HTMLResponse:
        meta = '<meta http-equiv="refresh" content="5">' if refresh else ""
        return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8">{meta}
<title>{html.escape(owner_name)}: private page</title><style>
body{{font-family:system-ui,sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#1d2433}}
.demo{{background:#fff4d6;border:1px solid #e8c766;padding:6px 10px;border-radius:6px;font-size:14px}}
.card{{border:1px solid #d5dae3;border-radius:8px;padding:12px 16px;margin:14px 0}}
table{{border-collapse:collapse}} td{{padding:2px 12px 2px 0;vertical-align:top}}
button{{padding:6px 14px;margin-right:8px}} code{{font-size:12px;color:#555}} .muted{{color:#667}}
nav a{{margin-right:14px}} .owner{{background:#eef3fb}} .saved{{color:#17643a;font-size:14px}}
.not-saved{{color:#a3261b;font-size:14px}}
textarea{{width:100%;box-sizing:border-box;font:inherit}}
</style></head><body><p class="demo">Demo: {html.escape(owner_name)} is a simulated persona. This page is served by
their representative on this machine.</p><nav><a href="/chat">Chat</a><a href="/">Decisions</a></nav>{body}</body></html>""")

    @app.get("/login", response_class=HTMLResponse)
    async def login_form(failed: int = 0):
        note = '<p style="color:#b00">Wrong password.</p>' if failed else ""
        return page(f"""<h1>Sign in as {html.escape(owner_name)}</h1>{note}
<form method="post" action="/login"><input type="password" name="password" autofocus>
<button type="submit">Sign in</button></form>""")

    @app.post("/login")
    async def login(password: str = Form(...)):
        if not hmac.compare_digest(password.encode(), credentials["owner_password"].encode()):
            return RedirectResponse("/login?failed=1", status_code=303)
        value = f"{persona_id}:{time.time() + SESSION_SECONDS:.0f}"
        response = RedirectResponse("/chat", status_code=303)
        response.set_cookie(cookie, f"{value}.{sign(value)}", httponly=True, samesite="strict",
                            max_age=SESSION_SECONDS)
        return response

    async def threads() -> list[str]:
        seen: list[str] = []
        async for checkpoint in checkpointer.alist(None):
            tid = checkpoint.config["configurable"]["thread_id"]
            if tid not in seen:
                seen.append(tid)
        return seen

    @app.get("/", response_class=HTMLResponse)
    async def approvals(request: Request):
        session = session_of(request)
        if not session:
            return RedirectResponse("/login", status_code=303)
        banner, current, groups, reopen = "", None, {}, []
        try:
            answer = await coordinator.pending()
            current, groups, reopen = set(), answer["groups"], answer["reopen"]
            for item in answer["pending"]:
                config = {"configurable": {"thread_id": thread_id(item)}}
                current.add(thread_id(item))
                if not (await graph.aget_state(config)).values:
                    await graph.ainvoke({"request": item}, config)
        except httpx.HTTPError:
            current = None
            banner = ('<p class="card">The coordinator is unreachable. Showing approvals saved on this machine; '
                      'a decision made now is saved here and sent when the coordinator is back.</p>')
        cards = [await render(tid, current is None or tid in current, csrf_of(session), groups)
                 for tid in await threads()]
        csrf = csrf_of(session)
        cards = [f'<div class="card"><h3>{html.escape(r["group_title"])}: agreed on version {r["version"]}</h3>'
                 f'<p><b>This conflicts with an agreed plan. Reopen?</b></p><p class="muted">Your inputs changed after '
                 f'the group agreed. The agreement stands unless you reopen it; reopening re-evaluates the agreed '
                 f'terms as a new version.</p><form method="post" action="/reopen">'
                 f'<input type="hidden" name="group_id" value="{html.escape(r["group_id"])}">'
                 f'<input type="hidden" name="csrf" value="{csrf}">'
                 f'<button name="choice" value="reopen">Reopen</button>'
                 f'<button name="choice" value="keep">Keep the agreed plan</button></form></div>'
                 for r in reopen] + cards
        cards += [f'<div class="card"><h3>Context requests from {html.escape(group_id)} are locked</h3>'
                  f'<p>Your representative refused {MAX_REFUSED_CONTEXT} requests from this group and answers no more '
                  f'of its context requests. Allowing them again still answers only what your grant permits.</p>'
                  f'<form method="post" action="/reset-lockout">'
                  f'<input type="hidden" name="group_id" value="{html.escape(group_id)}">'
                  f'<input type="hidden" name="csrf" value="{csrf}"><button>Answer requests again</button></form></div>'
                  for group_id in ledger.locked_groups()]
        body = "".join(cards) or '<p class="muted">Nothing is waiting for your decision.</p>'
        refused = "".join(f"<tr><td>{la_time(r['at'])}</td><td>{html.escape(r['group_id'])}</td>"
                          f"<td>{html.escape(r['asked'])}</td><td>{html.escape(r['reason'])}</td></tr>"
                          for r in ledger.refused())
        refused = (f"<h2>Requests your representative refused</h2><table><tr><th>When</th><th>Group</th>"
                   f"<th>Asked for</th><th>Why</th></tr>{refused}</table>") if refused else ""
        notice = request.query_params.get("notice", "")
        notice = f'<p class="card">{html.escape(notice)}</p>' if notice else ""
        return page(f"<h1>Decisions for {html.escape(owner_name)}</h1>{banner}{notice}{body}{refused}", refresh=True)

    async def render(tid: str, is_current: bool, csrf: str, groups: dict) -> str:
        state = await graph.aget_state({"configurable": {"thread_id": tid}})
        req = state.values["request"]
        terms = "".join(f"<tr><td>{html.escape(k)}</td><td>{html.escape(str(v))}</td></tr>"
                        for k, v in req["terms"].items())
        own = req.get("evaluation") or {}
        reasons = ", ".join(r["category"] + (f" ({r['field']})" if r.get("field") else "") for r in own.get("reasons", []))
        head = (f"<h3>{html.escape(req['group_title'])}: proposal version {req['proposal_version']}</h3>"
                f"<table>{terms}</table><p>Your representative's evaluation (a recommendation, not your decision): "
                f"<b>{html.escape(own.get('verdict', 'none'))}</b>{' — ' + html.escape(reasons) if reasons else ''}</p>"
                f"<p class='muted'>Terms digest <code>{html.escape(req['terms_digest'][:16])}</code></p>")
        hidden = (f'<input type="hidden" name="thread_id" value="{html.escape(tid)}">'
                  f'<input type="hidden" name="csrf" value="{csrf}">')
        if state.next == ("ask",) and is_current:
            action = (f'<p>Approving records your decision on exactly these terms with the group. It does not book, '
                      f'buy, or commit to anything outside this application.</p>'
                      f'<form method="post" action="/decide">{hidden}'
                      f'<button name="decision" value="approve">Approve</button>'
                      f'<button name="decision" value="reject">Reject</button></form>')
        elif state.next == ("ask",):
            action = "<p class='muted'>No longer awaiting your decision (the group moved on).</p>"
        elif state.next == ("submit",):
            action = (f'<p>You chose <b>{html.escape(state.values["decision"])}</b>; it is not recorded with the group '
                      f'yet.</p><form method="post" action="/retry">{hidden}<button>Send again</button></form>')
        else:
            outcome = state.values.get("outcome", {})
            action = (f"<p>You chose <b>{html.escape(state.values['decision'])}</b>. Group record: "
                      f"<b>{html.escape(outcome.get('status', ''))}</b> {html.escape(outcome.get('detail', ''))}</p>")
            group = groups.get(req["group_id"])
            if outcome.get("status") == "recorded" and group and group["current_proposal_id"] != req["proposal_id"]:
                action += (f"<p class='not-saved'>Stale: the group moved on to version {group['current_version']}, "
                           f"so this decision on version {req['proposal_version']} no longer counts.</p>")
        return f'<div class="card">{head}{action}</div>'

    def check_form(request: Request, csrf: str) -> bool:
        session = session_of(request)
        return bool(session) and hmac.compare_digest(csrf, csrf_of(session))

    @app.post("/decide")
    async def decide(request: Request, thread_id: str = Form(...), decision: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf) or decision not in DECISIONS:
            return HTMLResponse("Forbidden", status_code=403)
        config = {"configurable": {"thread_id": thread_id}}
        if (await graph.aget_state(config)).next == ("ask",):
            try:
                await graph.ainvoke(Command(resume=decision), config)
            except httpx.HTTPError:
                pass
        return RedirectResponse("/", status_code=303)

    @app.post("/retry")
    async def retry(request: Request, thread_id: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf):
            return HTMLResponse("Forbidden", status_code=403)
        config = {"configurable": {"thread_id": thread_id}}
        if (await graph.aget_state(config)).next == ("submit",):
            try:
                await graph.ainvoke(None, config)
            except httpx.HTTPError:
                pass
        return RedirectResponse("/", status_code=303)

    @app.post("/reopen")
    async def reopen(request: Request, group_id: str = Form(...), choice: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf) or choice not in ("reopen", "keep"):
            return HTMLResponse("Forbidden", status_code=403)
        try:
            detail = await coordinator.reopen(group_id, choice == "reopen")
        except httpx.HTTPError:
            detail = "The coordinator is unreachable; nothing was changed. Try again."
        return RedirectResponse(f"/?{urlencode({'notice': detail})}", status_code=303)

    @app.post("/reset-lockout")
    async def reset_lockout(request: Request, group_id: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf):
            return HTMLResponse("Forbidden", status_code=403)
        ledger.reset_lockout(group_id)
        return RedirectResponse("/", status_code=303)

    @app.get("/chat", response_class=HTMLResponse)
    async def chat_page(request: Request):
        session = session_of(request)
        if not session:
            return RedirectResponse("/login", status_code=303)
        turns = []
        for entry in chat.transcript():
            who = owner_name if entry["role"] == "owner" else "Your representative"
            saved = "".join(f'<div class="saved">Saved and checked in your records: {html.escape(c["text"])}</div>'
                            if c["saved"] else f'<div class="muted">{html.escape(c["text"])}</div>' if c.get("pending")
                            else f'<div class="not-saved">Not saved: {html.escape(c["text"])}</div>'
                            for c in entry.get("changes", []))
            saved += "".join(f'<div class="muted">{html.escape(n)}</div>' for n in entry.get("notices", []))
            css = "card owner" if entry["role"] == "owner" else "card"
            turns.append(f'<div class="{css}"><b>{html.escape(who)}</b><p>{html.escape(entry["text"])}</p>{saved}</div>')
        body = "".join(turns) or ('<p class="muted">Ask your representative to read or change your calendar, '
                                  'notes, or preferences.</p>')
        for item in await chat.pending_confirmations():
            before = describe(item["before"]) if item["before"] else "none (new requirement)"
            body += (f'<div class="card"><b>Confirm a hard requirement</b><table>'
                     f'<tr><td>Now</td><td>{html.escape(before)}</td></tr>'
                     f'<tr><td>New</td><td>{html.escape(describe(item["preference"]))}</td></tr></table>'
                     f'<p>Your representative will not relax a hard requirement on its own. Nothing changes until you '
                     f'confirm; groups whose evaluations depend on it are told that your inputs changed.</p>'
                     f'<form method="post" action="/confirm"><input type="hidden" name="csrf" value="{csrf_of(session)}">'
                     f'<input type="hidden" name="thread_id" value="{html.escape(item["thread_id"])}">'
                     f'<button name="choice" value="confirm">Confirm</button>'
                     f'<button name="choice" value="cancel">Cancel</button></form></div>')
        form = (f'<form method="post" action="/chat"><input type="hidden" name="csrf" value="{csrf_of(session)}">'
                f'<textarea name="message" rows="3" maxlength="2000" autofocus></textarea>'
                f'<p><button type="submit">Send</button> <span class="muted">The transcript is kept by your '
                f"representative only; the group coordinator never receives it. Your representative's model "
                f'provider processes each message.</span></p></form>')
        return page(f"<h1>Chat with your representative</h1>{body}{form}")

    @app.post("/chat")
    async def chat_send(request: Request, message: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf):
            return HTMLResponse("Forbidden", status_code=403)
        if message.strip():
            await chat.reply(message)
        return RedirectResponse("/chat", status_code=303)

    @app.post("/confirm")
    async def confirm(request: Request, thread_id: str = Form(...), choice: str = Form(...), csrf: str = Form(...)):
        if not check_form(request, csrf):
            return HTMLResponse("Forbidden", status_code=403)
        await chat.resolve(thread_id, choice)
        return RedirectResponse("/chat", status_code=303)

    return app
