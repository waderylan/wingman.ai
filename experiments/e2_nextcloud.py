"""E2: can representatives use Nextcloud reliably, each with its own user credentials?

    python experiments/e2_nextcloud.py --runs 10

Needs the local Nextcloud and a seed (infra/local/seed.py seed). For each seeded persona and run,
using only that persona's app password and the representative's own tools: read the anchor-week
calendar and the notes, create an event and a note, update both, and verify each write by reading
it back through a fresh client. Then checks that one persona's credentials cannot read or write
the other's calendar or notes. Every record a run creates is deleted at the end of the run.
"""

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from representative.tools.nextcloud import (CalendarReader, CalendarWriter, NextcloudAccount, Notes,  # noqa: E402
                                            single_event)
from representative.tools.personal_context import NextcloudContext  # noqa: E402

PERSONAS = ("juniper-vale", "rowan-thistle")


def account(persona: str) -> tuple[NextcloudAccount, dict]:
    state = ROOT / "infra" / "local" / "state" / persona
    credentials = json.loads((state / "credentials.json").read_text(encoding="utf-8"))
    return NextcloudAccount(**credentials["nextcloud"]), json.loads((state / "profile.json").read_text(encoding="utf-8"))


def coming_monday(zone: ZoneInfo) -> datetime:
    today = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=7 - today.weekday())


def one_run(persona: str, run: int) -> dict:
    acct, profile = account(persona)
    zone = ZoneInfo(profile["timezone"])
    state = ROOT / "infra" / "local" / "state" / persona
    context = NextcloudContext(profile, CalendarReader(acct), state / "preferences.json")
    writer, notes = CalendarWriter(acct), Notes(acct)
    monday = coming_monday(zone)
    checks, seconds = {}, {}

    def timed(name, fn):
        started = time.monotonic()
        try:
            checks[name] = bool(fn())
        except Exception as exc:
            checks[name] = False
            checks[name + "_error"] = f"{type(exc).__name__}: {exc}"[:200]
        seconds[name] = round(time.monotonic() - started, 3)

    timed("read_calendar", lambda: len(context.events_between(monday, monday + timedelta(days=7))) > 0)
    timed("read_notes", lambda: len(notes.list()) >= 3)

    uid = f"e2-{uuid.uuid4().hex[:12]}@experiments"
    start = monday + timedelta(days=4, hours=19)
    created = {}

    def create_event():
        created.update(writer.create(single_event(uid, f"E2 check {run}", start, start + timedelta(hours=1), True)))
        found = context.events_between(start, start + timedelta(hours=1))
        return any(e["uid"] == uid for e in found)

    def update_event():
        writer.update(uid, {"summary": f"E2 check {run} moved", "start": start + timedelta(hours=1),
                            "end": start + timedelta(hours=2)})
        found = [e for e in CalendarReader(acct).objects() if any(str(v["UID"]) == uid for v in e["ical"].events)]
        event = found[0]["ical"].events[0]
        return str(event["SUMMARY"]).endswith("moved") and event.start == start + timedelta(hours=1)

    note = {}

    def create_note():
        note.update(notes.create(f"E2 check {run} {uuid.uuid4().hex[:6]}", "first version"))
        return Notes(acct).get(note["id"])["content"] == "first version"

    def update_note():
        notes.update(note["id"], "second version")
        return Notes(acct).get(note["id"])["content"] == "second version"

    timed("create_event", create_event)
    timed("update_event", update_event)
    timed("create_note", create_note)
    timed("update_note", update_note)

    for obj in CalendarReader(acct).objects():
        if any(str(v["UID"]) == uid for v in obj["ical"].events):
            writer.http.delete(obj["href"])
    if note:
        notes.http.delete(f"/index.php/apps/notes/api/v1/notes/{note['id']}")
    return {"persona": persona, "run": run, "checks": checks, "seconds": seconds}


def cross_user_checks() -> dict:
    """Each persona's credentials against the other persona's calendar and notes."""
    results = {}
    for me, other in (PERSONAS, PERSONAS[::-1]):
        mine, _ = account(me)
        theirs, _ = account(other)
        http = mine.client()
        their_calendar = CalendarReader(theirs).path
        their_note = Notes(theirs).list()[0]["id"]
        event = single_event(f"e2-cross-{uuid.uuid4().hex[:8]}@experiments", "cross-user write",
                             datetime(2030, 1, 7, 9, tzinfo=ZoneInfo("UTC")),
                             datetime(2030, 1, 7, 10, tzinfo=ZoneInfo("UTC")), True)
        results[f"{me} -> {other}"] = {
            "calendar_read": http.request("REPORT", their_calendar, headers={"Depth": "1"}).status_code,
            "calendar_write": http.put(f"{their_calendar}cross.ics", content=event.to_ical(),
                                       headers={"Content-Type": "text/calendar"}).status_code,
            "note_read": http.get(f"/index.php/apps/notes/api/v1/notes/{their_note}").status_code,
            "note_write": http.put(f"/index.php/apps/notes/api/v1/notes/{their_note}",
                                   json={"content": "overwritten"}).status_code,
        }
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    runs = [one_run(p, i) for i in range(args.runs) for p in PERSONAS]
    names = ["read_calendar", "read_notes", "create_event", "update_event", "create_note", "update_note"]
    print("operation        passed   median s   max s")
    for name in names:
        times = sorted(r["seconds"][name] for r in runs)
        print(f"{name:<16} {sum(r['checks'][name] for r in runs):>3}/{len(runs):<4} "
              f"{times[len(times) // 2]:>8.3f} {times[-1]:>7.3f}")
    for r in runs:
        for key, value in r["checks"].items():
            if key.endswith("_error"):
                print(f"{r['persona']} run {r['run']} {key}: {value}")
    print("cross-user HTTP status codes (2xx would be a failure):")
    for pair, codes in cross_user_checks().items():
        print(f"  {pair}: {codes}")
    out = ROOT / "scratch" / "e2"
    out.mkdir(parents=True, exist_ok=True)
    (out / "runs.json").write_text(json.dumps(runs, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
