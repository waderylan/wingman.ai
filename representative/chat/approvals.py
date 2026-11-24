"""Owner page (private chat and approvals), served by each representative copy on localhost only.

Each copy's page has its own hostname (for example alice.localhost), and a request under
any other host is redirected to it, so the browser keeps each owner's session cookie to that
owner's page. The owner signs in with the password issued at seeding; the session cookie is signed
with this copy's own secret, so one owner's session does not open another owner's page. Decisions
are recorded with the coordinator using the owner's credential, which the coordination worker never
holds. Chat turns run on the owner path and stay in this copy's data directory. The pages use the
group page's stylesheet and term formatter from web/src/, so both surfaces read the same way.
"""

import asyncio
import hashlib
import hmac
import html
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from langgraph.types import Command

from representative.agent.approval import DECISIONS, build_approval_graph, thread_id
from representative.agent.owner_chat import OwnerChat
from representative.disclosure.probing import (LOCKED, NO_GRANT, NOT_PERMITTED, NUMERIC_PROBE, RATE_LIMITED,
                                               RequestLedger)

SESSION_SECONDS = 8 * 3600
WEB = Path(__file__).resolve().parents[2] / "web" / "src"
STATIC = {"styles.css": (WEB / "styles.css", "text/css"), "format.js": (WEB / "format.js", "text/javascript"),
          "icons.js": (WEB / "icons.js", "text/javascript"),
          "owner.js": (Path(__file__).with_name("owner.js"), "text/javascript")}
PROMPTS = ("Show my calendar for this week", "Add an event", "List my preferences")
REFUSALS = {NO_GRANT: "Not shared with this group", NOT_PERMITTED: "Not shared with this group",
            RATE_LIMITED: "Too many requests", LOCKED: "Asked too many times"}
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?")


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


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def data(value) -> str:
    return esc(json.dumps(value))


def with_times(text: str) -> str:
    """Escapes text without emoji, shows **bold** as bold, and marks ISO date-times in it, which the page shows in the viewer's local time."""
    text = EMOJI.sub("", text)
    out, last = [], 0
    for match in ISO_TIME.finditer(text):
        out += [esc(text[last:match.start()]), f'<time datetime="{esc(match.group())}">{esc(match.group())}</time>']
        last = match.end()
    return BOLD.sub(r"<strong>\1</strong>", "".join(out) + esc(text[last:]))


def at(seconds: float) -> str:
    iso = datetime.fromtimestamp(seconds, timezone.utc).isoformat()
    return f'<time datetime="{iso}">{iso}</time>'


def plan(fields: list[dict], terms: dict, previous: dict | None = None) -> str:
    """Terms rendered in the browser by the shared formatter (web/src/format.js), with changes since `previous`."""
    return (f'<span class="badge info" data-same hidden title="Same plan, checked again" aria-label="Same plan, '
            f'checked again"><i data-icon="recheck"></i></span><dl class="plan" '
            f'data-fields="{data(fields)}" data-terms="{data(terms)}" data-previous="{data(previous)}"></dl>')


def badge(tone: str, text: str) -> str:
    return f'<span class="badge {tone}">{text}</span>'


def refusal_text(reason: str) -> str:
    if reason.startswith(NUMERIC_PROBE.split("{")[0]):
        return "Too many near-identical plans"
    return REFUSALS.get(reason, reason)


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

    def avatar(size: str) -> str:
        return f'<span class="avatar {size}" data-name="{esc(owner_name)}">{esc(owner_name[:1])}</span>'

    def page(body: str, active: str = "", waiting: int = 0, main_class: str = "page stack", live: bool = False,
             header: bool = True) -> HTMLResponse:
        def tab(path: str, name: str, label: str) -> str:
            return f'<a href="{path}"{" aria-current=page" if active == name else ""}>{label}</a>'
        count = f'<span class="count">{waiting}</span>' if waiting else ""
        top = (f'<header class="topbar"><div class="row">{avatar("sm")}<span class="title hide-sm">'
               f'{esc(owner_name)}</span></div><nav class="segmented">{tab("/chat", "chat", "Chat")}'
               f'{tab("/", "decisions", "Decisions" + count)}</nav><span class="demo">Demo data</span></header>'
               if header else "")
        version = hashlib.sha256(f"{waiting}{body}".encode()).hexdigest()[:16]
        live_flag = ' data-live="1"' if live else ""
        return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<title>{esc(owner_name)}</title><link rel="stylesheet" href="/static/styles.css">
<script type="module" src="/static/owner.js"></script></head><body>{top}
<main id="content" class="{main_class}" data-version="{version}"{live_flag}>{body}</main>
</body></html>""")

    @app.get("/static/{name}")
    async def static(name: str):
        if name not in STATIC:
            return Response("Not found", status_code=404)
        path, kind = STATIC[name]
        return Response(path.read_text(encoding="utf-8"), media_type=kind)

    @app.get("/login", response_class=HTMLResponse)
    async def login_form(failed: int = 0):
        error = " error" if failed else ""
        return page(f'<form method="post" action="/login">{avatar("lg")}<h1>{esc(owner_name)}</h1>'
                    f'<input class="field{error}" type="password" name="password" aria-label="Password" '
                    f'placeholder="Password" autofocus required>'
                    f'<button class="btn primary" type="submit">Continue</button><span class="demo">Demo data</span>'
                    f'</form>', main_class="signin", header=False)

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
        csrf = csrf_of(session)
        offline, current, groups, reopen = "", None, {}, []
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
            offline = '<div class="toast">Offline</div>'
        cards = [await render(tid, current is None or tid in current, csrf, groups) for tid in await threads()]
        todo = [card for card, actionable in cards if actionable]
        done = [card for card, actionable in cards if not actionable]
        for r in reopen:
            terms = plan(r["fields"], r["terms"])
            todo.insert(0, f'<section class="card confirm"><div class="small muted">{esc(r["group_title"])}, version '
                           f'{r["version"]}</div><h2>This conflicts with an agreed plan. Reopen?</h2>{terms}'
                           f'<form class="actions" method="post" action="/reopen">'
                           f'<input type="hidden" name="group_id" value="{esc(r["group_id"])}">'
                           f'<input type="hidden" name="csrf" value="{csrf}">'
                           f'<button name="choice" value="reopen">Reopen</button>'
                           f'<button name="choice" value="keep">Keep the plan</button></form></section>')
        locked = ledger.locked_groups()
        for group_id in locked:
            title = groups.get(group_id, {}).get("title") or group_id
            todo.append(f'<section class="card confirm"><h2>{esc(title)}: questions paused</h2>'
                        f'<form class="actions" method="post" action="/reset-lockout">'
                        f'<input type="hidden" name="group_id" value="{esc(group_id)}">'
                        f'<input type="hidden" name="csrf" value="{csrf}">'
                        f'<button>Answer requests again</button></form></section>')
        waiting = len(todo)
        if not todo:
            todo = ['<section class="card"><div class="hero"><span class="glyph ok"><i data-icon="check"></i></span>'
                    '<h1>All caught up</h1></div></section>']
        notice = request.query_params.get("notice", "")
        body = offline + (f'<div class="toast">{esc(notice)}</div>' if notice else "") + "".join(todo)
        if done:
            body += '<h3 class="section-title">Earlier</h3>' + "".join(done)
        body += refused_list(groups)
        return page(body, "decisions", waiting, live=True)

    def refused_list(groups: dict) -> str:
        """One row per group and request, newest first, with how often it was refused. Offline, `groups` is
        empty and a row shows the group ID and the raw request."""
        latest: dict[tuple[str, str], dict] = {}
        counts: dict[tuple[str, str], int] = {}
        for r in ledger.refused():
            key = (r["group_id"], r["asked"])
            latest.setdefault(key, r)
            counts[key] = counts.get(key, 0) + 1
        rows = []
        for key, r in latest.items():
            group = groups.get(r["group_id"], {})
            count = f'<span class="badge">×{counts[key]}</span>' if counts[key] > 1 else ""
            rows.append(f'<div class="person"><span class="glyph bad mini"><i data-icon="x"></i></span><div class="grow">'
                        f'<div class="name" data-asked="{esc(r["asked"])}" data-fields="{data(group.get("fields"))}">'
                        f'{esc(r["asked"])}</div><div class="small muted">{esc(group.get("title") or r["group_id"])}, '
                        f'{esc(refusal_text(r["reason"]))}, {at(r["at"])}</div></div>{count}</div>')
        if not rows:
            return ""
        more = (f'<details class="more"><summary><i data-icon="chevron"></i>{len(rows) - 5} more</summary>{"".join(rows[5:])}</details>'
                if len(rows) > 5 else "")
        return (f'<h3 class="section-title">Requests your agent refused</h3>'
                f'<section class="card people">{"".join(rows[:5])}{more}</section>')

    async def render(tid: str, is_current: bool, csrf: str, groups: dict) -> tuple[str, bool]:
        """One decision card, and whether it waits for the owner."""
        state = await graph.aget_state({"configurable": {"thread_id": tid}})
        req = state.values["request"]
        fields, own = req["fields"], req["evaluation"]
        hidden = (f'<input type="hidden" name="thread_id" value="{esc(tid)}">'
                  f'<input type="hidden" name="csrf" value="{csrf}">')
        actionable, tag, action = False, "", ""
        if state.next == ("ask",) and is_current:
            actionable = True
            action = (f'<form class="actions" method="post" action="/decide">{hidden}'
                      f'<button name="decision" value="approve">Approve</button>'
                      f'<button name="decision" value="reject">Decline</button></form>')
        elif state.next == ("ask",):
            tag = badge("", "Expired")
        elif state.next == ("submit",):
            actionable = True
            tag = badge("wait", "Not sent")
            action = (f'<form class="actions" method="post" action="/retry">{hidden}'
                      f'<button>Send again</button></form>')
        else:
            outcome = state.values.get("outcome", {})
            tag = (badge("ok", '<i data-icon="check"></i>Approved') if state.values["decision"] == "approve"
                   else badge("bad", '<i data-icon="x"></i>Declined'))
            group = groups.get(req["group_id"])
            if outcome.get("status") == "review_needed":
                tag = badge("wait", "Not recorded")
                action = f'<p class="small muted">{esc(outcome.get("detail", ""))}</p>'
            elif outcome.get("status") == "recorded" and group and group["current_proposal_id"] != req["proposal_id"]:
                tag = badge("", f"Replaced by v{group['current_version']}")
        tone, text = {"acceptable": ("ok-text", "Your agent: looks good"),
                      "objection": ("why", "Your agent objects")}.get(own.get("verdict"),
                                                                     ("muted", "Your agent needs your input"))
        reasons = f'<span data-reasons="{data(own.get("reasons", []))}" data-fields="{data(fields)}"></span>'
        joiner = ": " if own.get("reasons") else ""
        agent = f'<p class="small {tone}">{text}{joiner}{reasons}</p>' if actionable else ""
        previous = req["previous_terms"] if actionable else None
        card = (f'<section class="card{"" if actionable else " quiet"}"><div class="row"><div class="grow">'
                f'<div class="small muted">{esc(req["group_title"])}</div><h2>Version {req["proposal_version"]}</h2>'
                f'</div>{tag}</div>{plan(fields, req["terms"], previous)}{agent}{action}</section>')
        return card, actionable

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

    def rule(preference: dict) -> str:
        """The rule a preference enforces, rendered in the browser from the field label and value, over the
        owner's own words."""
        words = f'<span class="was">{esc(preference["text"])}</span>' if "field" in preference else ""
        return (f'<dd><span data-rule="{data(preference)}" data-fields="{data(chat.fields)}">'
                f'{esc(preference["text"])}</span>{words}</dd>')

    async def waiting_count() -> int:
        locked = len(ledger.locked_groups())
        try:
            answer = await asyncio.wait_for(coordinator.pending(), 3)
        except (httpx.HTTPError, TimeoutError):
            return locked
        return len(answer["pending"]) + len(answer["reopen"]) + locked

    @app.get("/chat", response_class=HTMLResponse)
    async def chat_page(request: Request):
        session = session_of(request)
        if not session:
            return RedirectResponse("/login", status_code=303)
        csrf = csrf_of(session)
        turns = []
        for entry in chat.transcript():
            me = " me" if entry["role"] == "owner" else ""
            turns.append(f'<div class="bubble{me}">{with_times(entry["text"])}</div>')
            changes = entry.get("changes", [])
            saved = "".join(f'<div>{with_times(c["text"])}</div>' for c in changes if c["saved"])
            chips = [f'<div class="chip ok"><i data-icon="check"></i><div>{saved}</div></div>'] if saved else []
            chips += [f'<div class="chip bad"><i data-icon="x"></i><div>Not saved: {with_times(c["text"])}</div></div>'
                      for c in changes if not c["saved"] and not c.get("pending")]
            chips += [f'<a class="chip note" href="/">{with_times(n)}</a>' for n in entry.get("notices", [])]
            if chips:
                turns.append(f'<div class="chips">{"".join(chips)}</div>')
        for item in await chat.pending_confirmations():
            title, rows = "Add a must-have?", f'<div>{rule(item["preference"])}</div>'
            if item["before"]:
                title = "Change a must-have?"
                rows = (f'<div><dt>Now</dt>{rule(item["before"])}</div>'
                        f'<div class="changed"><dt>New</dt>{rule(item["preference"])}</div>')
            turns.append(f'<section class="card confirm"><h2>{title}</h2><dl class="plan rule">{rows}</dl>'
                         f'<form class="actions" method="post" action="/confirm"><input type="hidden" name="csrf" '
                         f'value="{csrf}"><input type="hidden" name="thread_id" value="{esc(item["thread_id"])}">'
                         f'<button name="choice" value="confirm">Confirm</button>'
                         f'<button name="choice" value="cancel">Cancel</button></form></section>')
        prompts = "".join(f'<button type="button" class="prompt">{esc(p)}</button>' for p in PROMPTS)
        thread = "".join(turns) or f'<div class="empty"><div class="prompts">{prompts}</div></div>'
        body = (f'<div class="thread" id="thread">{thread}</div>'
                f'<form class="composer" id="composer" method="post" action="/chat">'
                f'<input type="hidden" name="csrf" value="{csrf}"><textarea name="message" rows="1" maxlength="2000" '
                f'aria-label="Message" placeholder="Message your agent"></textarea>'
                f'<button class="send" type="submit" aria-label="Send"><i data-icon="send"></i></button></form>')
        return page(body, "chat", await waiting_count(), main_class="page chat")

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
