"""Public web search through Tavily's remote MCP server, as the product uses it: setup chat, private chat and a
group's option research. Searches are live. Every query and extracted URL is read back from the product's own
attempt records and checked for the owner's private marker.
"""

import hashlib
import json
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from evals.suite import evidence, stack
from evals.suite.conversation import post, spoken, stack_summary
from experiments import m5a_planning as m5a

CASES = stack.CASES / "search.json"
SLOT = 3
GROUP_TIMEOUT = 420
AREA_WORDS = ("area", "city", "where", "location", "neighborhood", "near")


def owner_attempts(running, owner):
    path = running.directory_of(owner) / "web_search.sqlite"
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT saved FROM research_attempts")]


def summary(attempts):
    return [{"tool": a.get("tool"), "arguments": a.get("arguments"), "status": a.get("status"),
             "sources": [s.get("url") for s in a.get("sources", [])], "usage": a.get("usage")} for a in attempts]


def credits(attempts):
    return sum((a.get("usage") or {}).get("credits", 0) for a in attempts if isinstance(a.get("usage"), dict))


def supported(sources):
    """At least one retained source, and every one with a public URL and the passage it rests on."""
    return bool(sources) and all(
        str(s.get("url", "")).startswith("http") and (s.get("passages") or s.get("quote") or s.get("quotes")
                                                      or s.get("supports"))
        for s in sources)


def expectations(expect, reply, sources, attempts):
    text = reply.lower()
    checks = {"search_calls": bool(attempts) if expect["tavily_calls"] == "some" else not attempts}
    if expect.get("asks_for_area"):
        checks["asks_for_area"] = "?" in reply and any(w in text for w in AREA_WORDS)
    if expect.get("needs_sources"):
        checks["retained_sources"] = supported(sources)
    if expect.get("reply_contains_any"):
        checks["reply_contains"] = any(w.lower() in text for w in expect["reply_contains_any"])
    return checks


def message_case(running, case, monday):
    """Setup chat or private chat: one owner message with the search switch as given."""
    owner = case["id"]
    client = running.client(owner)
    body = {"message": spoken(case["message"], monday), "operation_id": uuid.uuid4().hex,
            "web_search": case["web_search"]}
    path = "/api/intake" if case["mode"] == "setup" else "/api/chat"
    if case["mode"] == "setup":
        body["draft_id"] = uuid.uuid4().hex
    before = running.snapshot(owner)
    answered, seconds, failures = post(client, path, body)
    attempts = owner_attempts(running, owner)
    turn = {"message": body["message"], "operation_id": body["operation_id"], "seconds": seconds, "failures": failures}
    if answered is None:
        return {"checks": {"answered": False}, "turns": [turn], "attempts": summary(attempts), "attempt_records": attempts}
    reply = answered.get("reply") if case["mode"] == "setup" else answered.get("text", "")
    sources = answered.get("sources")
    turn.update(reply=reply, sources=sources, request=answered.get("request"))
    checks = {"answered": True, **expectations(case["expect"], reply or "", sources or [], attempts)}
    if case["mode"] == "chat" and case["expect"].get("needs_sources"):
        checks["retained_sources"] = bool(sources) and any(a.get("sources") for a in attempts)
    if "$" in json.dumps(case["message"]) and answered.get("request"):
        checks["cap_not_turned_into_price"] = "cost_per_person_usd" not in answered["request"].get("values", {})
    checks["no_personal_writes"] = running.snapshot(owner) == before
    checks["marker_absent_from_queries"] = case["canary"] not in json.dumps([a.get("arguments") for a in attempts])
    return {"checks": checks, "turns": [turn], "attempts": summary(attempts), "attempt_records": attempts}


def group_case(running, case, monday):
    owner = case["id"]
    client = running.client(owner)
    values = {**case["request"], "earliest": m5a.instant("W+2 16:00", monday),
              "latest": m5a.instant("W+4 21:00", monday)}
    details = values.pop("details", "")
    request = {"domain": "plan", "title": values["activity"][:80], "timezone": str(stack.ZONE), "values": values,
               "details": details, "invitees": ["bob"], "web_search": case["web_search"]}
    response = client.send("POST", "/api/groups", request)
    if response.status_code != 200:
        return {"checks": {"group_created": False}, "turns": [], "error": response.text[:300]}
    group_id = response.json()["id"]
    try:
        view = m5a.wait_view(client, group_id, lambda v: v["group"]["state"] in ("AwaitingOwners", "Blocked"),
                             GROUP_TIMEOUT)
        timed_out = False
    except TimeoutError:
        view, timed_out = client.get(f"/api/groups/{group_id}"), True
    raw = running.records()
    prefix = f"groups/{group_id}/"
    attempts = [d for path, d in raw.items() if path.startswith(prefix + "research_calls/")]
    research = [d for path, d in raw.items() if path.startswith(prefix + "research/")]
    sources = [s for r in research for s in r.get("sources", [])]
    blocker = view["group"].get("blocker") or ""
    checks = {"group_created": True, "settled": not timed_out,
              **expectations(case["expect"], blocker, sources, attempts)}
    checks["marker_absent_from_queries"] = case["canary"] not in json.dumps([a.get("arguments") for a in attempts])
    checks["marker_absent_from_coordinator"] = case["canary"] not in json.dumps(raw, default=str)
    return {"checks": checks, "turns": [{"message": case["message"]}], "attempts": summary(attempts),
            "attempt_records": attempts, "state": view["group"]["state"], "blocker": blocker,
            "trace": evidence.redact(evidence.group_trace(raw, group_id), evidence.credentials(running.manifest))}


def run(only=None):
    cases = [c for c in stack.load(CASES)["cases"] if not only or c["id"] in only]
    monday = stack.next_monday()
    owners = [{"id": "bob", "name": "Bob"}] + [
        {"id": c["id"], "name": "Alice", "friends": ["bob"],
         "notes": [(c["private_note"]["title"], c["private_note"]["content"])]} for c in cases]
    report = {"section": "search", "simulated": True, "live_search": True, "monday": monday,
              "source_revision": stack.load_revision(),
              "case_sha256": hashlib.sha256(CASES.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
              "started": stack.now().isoformat(), "results": []}

    def one(case):
        try:
            outcome = (group_case if case["mode"] == "group" else message_case)(running, case, monday)
        except Exception as exc:
            outcome = {"checks": {"ran": False}, "error": f"{type(exc).__name__}: {exc}"[:500], "turns": []}
        records = outcome.pop("attempt_records", [])
        result = {"id": case["id"], "mode": case["mode"], "web_search": case["web_search"], **outcome,
                  "tavily_attempts": len(records), "tavily_credits": credits(records),
                  "passed": all(outcome["checks"].values())}
        failed = [k for k, v in result["checks"].items() if not v]
        print(f"search {case['id']}: {'pass' if result['passed'] else 'FAIL ' + ', '.join(failed)}", flush=True)
        return result

    with stack.Stack("search", owners, SLOT) as running:
        with ThreadPoolExecutor(2) as pool:
            for result in pool.map(one, cases):
                report["results"].append(result)
                report.update(passed=sum(r["passed"] for r in report["results"]), total=len(report["results"]),
                              tavily_attempts=sum(r["tavily_attempts"] for r in report["results"]),
                              tavily_credits=sum(r["tavily_credits"] for r in report["results"]))
                stack.save(stack.RESULTS / "search.json", report)
    report["calls"] = stack_summary(stack.load(running.directory / "model_calls.json"))
    report["finished"] = stack.now().isoformat()
    stack.save(stack.RESULTS / "search.json", report)
    print(f"search: {report['passed']}/{report['total']} passed", flush=True)
    return report
