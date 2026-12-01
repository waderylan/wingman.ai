"""E3 (owner app isolation and the owner write path): is each owner's app reachable only by its owner, do chat
and direct edits take the same path, and does the coordinator see no chat text?

    python infra/local/seed.py   (service stopped), start the coordinator and the representative service, then:
    python experiments/e3_owner_chat.py --coordinator-log <coordinator log file>

Simulated owners over real HTTP and real model calls:
1. Access, on the service's one origin: an owner's username with another owner's password, a session cookie
   carrying another owner's name, a foreign hostname, a change without the CSRF token.
2. Chat as Alice: a busy event and a lowered must-have, held until she confirms; both verified in her records.
3. Parity: in a dinner group awaiting decisions, Alice adds a busy event over the plan directly in the
   Calendar API and Bob adds one by chat; both re-check the group the same way.
4. The coordinator's store (every document, including the planner's model-call ledger) and its log hold
   none of the chat messages, replies, or event titles.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.harness import OwnerApp, agent_config, create, load, view, wait  # noqa: E402
from representative.tools import preferences  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(label: str, passed: bool, detail: str = ""):
    results.append((label, passed, detail))
    print(f"{'PASS' if passed else 'FAIL'}  {label}" + (f"  ({detail[:300]})" if detail else ""))


def state(persona: str, name: str) -> dict:
    return load(ROOT / agent_config(persona)["data_dir"] / name)


def raw_app(persona: str) -> httpx.Client:
    url = httpx.URL(agent_config(persona)["owner_page_url"])
    return httpx.Client(base_url=f"http://127.0.0.1:{url.port}", headers={"Host": f"{url.host}:{url.port}"}, timeout=60)


def access_checks():
    for persona, other in (("alice", "bob"), ("bob", "alice")):
        app = raw_app(persona)
        check(f"{persona}'s account refuses {other}'s password",
              app.post("/api/session", json={"username": persona, "password": other}).status_code == 401)
        own = app.post("/api/session", json={"username": persona, "password": persona})
        cookie = own.headers.get("set-cookie", "")
        check(f"{persona} signs in with a host-only, HttpOnly, SameSite=Strict cookie",
              own.status_code == 200 and "domain=" not in cookie.lower() and "httponly" in cookie.lower()
              and "samesite=strict" in cookie.lower())
        session = own.cookies.get("owner_session")
        foreign = raw_app(other)
        foreign.cookies.set("owner_session", session.replace(f"{persona}:", f"{other}:", 1))
        check(f"{persona}'s session cookie renamed to {other} does not open {other}'s app",
              foreign.get("/api/me").status_code == 401)
        app.cookies = own.cookies
        check(f"{persona}'s session opens {persona}'s records", app.get("/api/me").json()["id"] == persona)
        check(f"a change in {persona}'s app without the CSRF token is refused",
              app.put("/api/sharing", json={"reasons": True, "availability": True, "limits": []}).status_code == 403)
        port = httpx.URL(agent_config(persona)["owner_page_url"]).port
        moved = httpx.get(f"http://127.0.0.1:{port}/", follow_redirects=False)
        check(f"{persona}'s app under 127.0.0.1 redirects to its own hostname",
              moved.status_code == 307 and moved.headers["location"].startswith(agent_config(persona)["owner_page_url"]))


def saturday() -> datetime:
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    return datetime.combine(today + timedelta(days=(5 - today.weekday()) % 7 + 7), datetime.min.time())


SAID = []


def chat(app: OwnerApp, text: str) -> dict:
    SAID.append(text)
    entry = app.send("POST", "/api/chat", {"message": text}).json()
    SAID.append(entry["text"])
    return entry


def chat_as_alice():
    app = OwnerApp("alice")
    day = saturday()
    entry = chat(app, f"Add Cousin Mara's wedding on Saturday {day:%B %d} from 2 pm to 10 pm")
    events = app.get(f"/api/calendar?start={day:%Y-%m-%dT00:00}&end={day:%Y-%m-%dT23:59}")["events"]
    wedding = [e for e in events if "wedding" in e["summary"].lower()]
    check("chat adds the event, busy (not tentative), verified in Nextcloud",
          len(wedding) == 1 and not wedding[0]["tentative"] and any(c["saved"] for c in entry["changes"]),
          json.dumps(wedding))
    check("the saved event keeps the requested 2 pm to 10 pm in the owner's timezone",
          len(wedding) == 1 and datetime.fromisoformat(wedding[0]["start"]).astimezone(ZoneInfo("America/Los_Angeles")).hour == 14
          and datetime.fromisoformat(wedding[0]["end"]).astimezone(ZoneInfo("America/Los_Angeles")).hour == 22,
          json.dumps(wedding))
    before = preferences.current(state("alice", "preferences.json"), "trip-budget-cap")["value"]
    entry = chat(app, "Lower my weekend trip budget cap to $300 per person; it is still a must-have")
    pending = [c for c in entry["changes"] if c.get("pending")]
    stored = preferences.current(state("alice", "preferences.json"), "trip-budget-cap")["value"]
    check("a lowered must-have is not saved before Confirm", pending and stored == before, f"stored {stored}")
    confirm = app.send("POST", f"/api/confirm/{pending[0]['thread_id']}", {"choice": "confirm"})
    rule = preferences.current(state("alice", "preferences.json"), "trip-budget-cap")
    check("after Confirm the must-have is saved for trips only",
          confirm.status_code == 200 and rule["value"] == 300 and rule["domain"] == "plan" and bool(rule.get("scope")), json.dumps(rule))
    bob = state("bob", "preferences.json")["preferences"]
    check("Bob's records are unchanged", not any(p.get("value") == 300 and p["id"] == "trip-budget-cap" for p in bob))
    return wedding[0]["summary"]


def parity() -> list[str]:
    fixture = load(ROOT / "evals" / "scenarios" / "dinner-budget.json")
    group_id = create(fixture)
    group = wait(group_id, "alice", lambda g: g["state"] == "AwaitingOwners")
    terms = next(p for p in group["proposals"] if p["id"] == group["group"]["current_proposal_id"])["terms"]
    version = group["group"]["current_version"]
    title = "Board meeting (direct edit)"
    direct = OwnerApp("alice").send("POST", "/api/calendar", {"id": "e3parity0000001", "summary": title,
                                                             "start": terms["start"], "end": terms["end"]}).json()
    after = wait(group_id, "alice", lambda g: g["current_version"] > version)["group"]
    check("a direct calendar edit tells the group and it re-checks as a new version",
          any("re-checking" in n for n in direct["notices"]) and after["current_version"] == version + 1,
          json.dumps(direct["notices"]))
    settled = wait(group_id, "alice", lambda g: g["state"] in ("AwaitingOwners", "Blocked", "Agreed"))
    current = next(p for p in settled["proposals"] if p["id"] == settled["group"]["current_proposal_id"])["terms"]
    start = datetime.fromisoformat(current["start"]).astimezone(ZoneInfo("America/Denver"))
    entry = chat(OwnerApp("bob"), f"Add Physio on {start:%A %B %d} from {start:%I:%M %p} to "
                                  f"{start + timedelta(hours=1):%I:%M %p} my time")
    check("the same change made in chat goes through the same path and notice",
          any(c["saved"] and c["kind"] == "event" for c in entry["changes"]) and any("re-checking" in n for n in entry["notices"]),
          json.dumps(entry["notices"]))
    return [title, "Physio"]


def documents(db) -> list[str]:
    found = []

    def walk(collection):
        for doc in collection.stream():
            found.append(json.dumps(doc.to_dict(), default=str))
            for sub in doc.reference.collections():
                walk(sub)
    for collection in db.collections():
        walk(collection)
    return found


def scan_coordinator(log_path: Path | None, secrets: list[str]):
    db = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone")
    docs = documents(db)
    planner_calls = [d for d in docs if '"messages"' in d]
    texts = [s for s in secrets if s and len(s) > 6]
    hits = [s for s in texts if any(s in d for d in docs)]
    check(f"none of {len(texts)} chat texts or event titles is in any of {len(docs)} coordinator documents "
          f"({len(planner_calls)} planner model calls)", not hits, json.dumps(hits))
    if log_path:
        raw = log_path.read_bytes()
        log = raw.decode("utf-16" if raw[:2] == b"\xff\xfe" else "utf-8", errors="replace")
        hits = [s for s in texts if s in log]
        check("none of them is in the coordinator log", not hits, json.dumps(hits))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--coordinator-log", type=Path)
    args = parser.parse_args()
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    started = time.monotonic()
    access_checks()
    titles = [chat_as_alice(), *parity()]
    scan_coordinator(args.coordinator_log, SAID + titles)
    print(f"{sum(p for _, p, _ in results)}/{len(results)} checks passed in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
