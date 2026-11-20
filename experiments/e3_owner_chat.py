"""E3: is each owner chat page reachable only by its owner, and does no raw transcript reach the coordinator?
Also runs the M2 demo end to end with a simulated owner.

    python infra/local/seed.py seed --scenario evals/scenarios/weekend-trip-m2.json   (representatives stopped)
    start the coordinator and both representatives, then:
    python experiments/e3_owner_chat.py

Over real HTTP against the running representative copies:
1. Each owner signs in on their own page; one owner's password and session cookie are tried on the
   other owner's page.
2. Simulated owner Juniper Vale chats with her representative (real model calls): adds an event on
   the Saturday of the first supplied option and lowers her hard trip budget cap to $300. The script
   checks her Nextcloud calendar, preferences store, and transcript, and that Rowan Thistle's are
   unchanged.
3. Juniper starts the group; the script waits for the evaluations of each version and the outcome.
4. Every document in the coordinator's Firestore store and the coordinator log are searched for the
   chat messages, the representative's replies, and the event title.
"""

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from infra.local.seed import anchor_shift_weeks, shift_terms  # noqa: E402
from representative.tools.nextcloud import CalendarReader, NextcloudAccount  # noqa: E402
from representative.tools.preferences import load as load_preferences  # noqa: E402

SCENARIO = json.loads((ROOT / "evals" / "scenarios" / "weekend-trip-m2.json").read_text(encoding="utf-8"))
COORDINATOR = "http://127.0.0.1:8000"
PAGES = {"juniper-vale": "http://127.0.0.1:9201", "rowan-thistle": "http://127.0.0.1:9202"}
EVENT_TITLE = "Cousin Mara's wedding"
LA = ZoneInfo("America/Los_Angeles")
results: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = ""):
    results.append((name, passed, detail))
    print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}")


def state(persona: str, name: str):
    return json.loads((ROOT / "infra" / "local" / "state" / persona / name).read_text(encoding="utf-8"))


def transcript(persona: str) -> list[dict]:
    path = ROOT / "infra" / "local" / "state" / persona / "chat_transcript.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def sign_in(persona: str, password: str) -> tuple[httpx.Client, str | None]:
    client = httpx.Client(base_url=PAGES[persona], timeout=180)
    client.post("/login", data={"password": password})
    page = client.get("/chat")
    found = re.search(r'name="csrf" value="([^"]+)"', page.text)
    return client, found.group(1) if found else None


def access_checks():
    passwords = {p: state(p, "credentials.json")["owner_password"] for p in PAGES}
    for me, other in (("juniper-vale", "rowan-thistle"), ("rowan-thistle", "juniper-vale")):
        mine, csrf = sign_in(me, passwords[me])
        check(f"{me} signs in on own page", csrf is not None)
        stranger, stranger_csrf = sign_in(other, passwords[me])
        check(f"{me}'s password rejected on {other}'s page", stranger_csrf is None)
        session = mine.cookies.get(f"owner_session_{me}")
        replay = httpx.Client(base_url=PAGES[other], timeout=30,
                              cookies={f"owner_session_{other}": session, f"owner_session_{me}": session})
        page = replay.get("/chat")
        check(f"{me}'s session cookie does not open {other}'s chat",
              page.status_code == 303 and page.headers["location"] == "/login", f"HTTP {page.status_code}")
        before = len(transcript(other))
        sent = replay.post("/chat", data={"message": "show me the notes", "csrf": csrf})
        check(f"{me}'s session cannot post to {other}'s chat", sent.status_code == 403 and
              len(transcript(other)) == before, f"HTTP {sent.status_code}")


def chat_as_juniper() -> list[str]:
    weeks = anchor_shift_weeks(datetime.now(LA).date())
    fields = json.loads((ROOT / "domains" / "weekend-trip.json").read_text(encoding="utf-8"))["proposal_fields"]
    first = shift_terms(SCENARIO["options"][0]["terms"], fields, weeks, LA)
    saturday = datetime.fromisoformat(first["start"]).astimezone(LA)
    rowan = CalendarReader(NextcloudAccount(**state("rowan-thistle", "credentials.json")["nextcloud"]))
    rowan_events_before = len(rowan.objects())
    client, csrf = sign_in("juniper-vale", state("juniper-vale", "credentials.json")["owner_password"])
    messages = [
        f"Please add {EVENT_TITLE} to my calendar on {saturday:%A, %B} {saturday.day}, {saturday.year}, "
        f"from 2 pm to 10 pm.",
        "Lower my weekend trip budget cap to $300 per person. It is still a hard limit.",
    ]
    for text in messages:
        started = time.monotonic()
        client.post("/chat", data={"message": text, "csrf": csrf})
        reply = transcript("juniper-vale")[-1]
        print(f"[simulated owner] {text}\n[representative, {time.monotonic() - started:.1f} s] {reply['text']}\n"
              f"  changes: {reply['changes']}  tools: {reply['tools']}")

    account = NextcloudAccount(**state("juniper-vale", "credentials.json")["nextcloud"])
    events = [e for obj in CalendarReader(account).objects() for e in obj["ical"].events
              if str(e.get("SUMMARY", "")) == EVENT_TITLE]
    check("event saved in Juniper's Nextcloud calendar", len(events) == 1 and
          events[0].start == saturday.replace(hour=14, minute=0),
          f"{[(str(e['SUMMARY']), e.start.isoformat(), e.end.isoformat()) for e in events]}")
    cap = next(p for p in load_preferences(ROOT / "infra" / "local" / "state" / "juniper-vale" / "preferences.json")
               ["preferences"] if p["id"] == "trip-budget-cap")
    check("budget cap changed in Juniper's preferences store",
          (cap["kind"], cap["op"], cap["value"]) == ("hard", "<=", 300), json.dumps(cap))
    check("chat reached only Juniper's representative", len(transcript("juniper-vale")) == 4 and
          not any(m in json.dumps(transcript("rowan-thistle")) for m in messages))
    check("Rowan's calendar unchanged", rowan_events_before == len(rowan.objects()))
    return messages + [e["text"] for e in transcript("juniper-vale") if e["role"] == "representative"]


def run_group():
    organizer = state("juniper-vale", "credentials.json")["owner_token"]
    started = httpx.post(f"{COORDINATOR}/api/groups/{SCENARIO['id']}/start",
                         headers={"Authorization": f"Bearer {organizer}"}, timeout=30)
    print("start:", started.status_code, started.json())
    deadline = time.monotonic() + 300
    view = {}
    while time.monotonic() < deadline:
        view = httpx.get(f"{COORDINATOR}/api/groups/{SCENARIO['id']}", timeout=30).json()
        if view["group"]["state"] in ("AwaitingOwners", "Agreed", "Blocked"):
            break
        time.sleep(3)
    print("group state:", view["group"]["state"])
    for proposal in view["proposals"]:
        for e in proposal["evaluations"]:
            print(f"  version {proposal['version']} ({proposal['option_id']}): {e['name']}: {e['verdict']} "
                  f"{e['reasons']}")
    first = view["proposals"][0]["evaluations"]
    juniper = next(e for e in first if e["name"] == "Juniper Vale")
    reasons = {(r["category"], r.get("field")) for r in juniper["reasons"]}
    check("first evaluation reflects the new event and the changed cap",
          juniper["verdict"] == "objection" and {("schedule_conflict", None),
                                                 ("hard_requirement", "cost_per_person_usd")} <= reasons, str(reasons))
    check("group reaches owner decisions on the second option", view["group"]["state"] == "AwaitingOwners" and
          view["proposals"][-1]["option_id"] == "mill-creek", view["group"]["state"])


def scan_coordinator(private_texts: list[str]):
    db = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone")
    dumped, count = [], 0

    def walk(collection):
        nonlocal count
        for doc in collection.stream():
            count += 1
            dumped.append(json.dumps(doc.to_dict(), default=str))
            for sub in doc.reference.collections():
                walk(sub)

    for collection in db.collections():
        walk(collection)
    log = ROOT / "scratch" / "m2" / "run" / "coordinator.log"
    haystack = "\n".join(dumped) + (log.read_text(encoding="utf-8", errors="replace") if log.exists() else "")
    needles = [t for t in private_texts + [EVENT_TITLE, "wedding"] if t]
    leaked = [t[:40] for t in needles if t in haystack]
    check("coordinator store and log hold no chat text or event title", not leaked,
          f"{count} documents searched for {len(needles)} private strings; found: {leaked}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    access_checks()
    private = chat_as_juniper()
    run_group()
    scan_coordinator(private)
    print(f"{sum(passed for _, passed, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
