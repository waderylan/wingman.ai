"""Seeds the local demo from a scenario, or acts in a seeded group as one of its simulated owners.

    python infra/local/seed.py seed [--scenario evals/scenarios/weekend-trip-m1.json]
    python infra/local/seed.py start [--scenario ...]
    python infra/local/seed.py ask --as <persona> --to <persona> --item availability|limit [--field <name>] [--scenario ...]
    python infra/local/seed.py resume --as <persona> [--option <option id>] [--scenario ...]
    python infra/local/seed.py decide --as <persona> --decision approve|reject [--scenario ...]

`start` starts the group as its organizer. `ask` sends a context request to another member's
representative through the coordinator (availability covers the current proposal's window).
`resume` resumes a Blocked group with a supplied option from the scenario, or with the current terms.
`decide` records the owner's decision on the version awaiting it, for a member whose agent is a
plug-in and so has no owner page of this project.

`seed` runs only against the Firestore emulator (FIRESTORE_EMULATOR_HOST) and the local
Nextcloud. It clears the emulator and each member's representative state directory, then writes
owner and agent records, the group in Draft, and each representative's credentials, grant,
profile, and preferences store. Each member's Nextcloud account is deleted and created again,
with its calendar and notes seeded from data/personas/<id>/. A member whose agent is a plug-in
(plugins/<name>/config/<persona>.json) gets no Nextcloud account; its state directory receives
the credentials, grant, profile, preferences, and the shifted calendar file instead.
Each owner's page password also signs them in to the group page as a member.
Dates are shifted by whole weeks so the anchor week (Monday 2030-01-07) is the coming week.
"""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import icalendar
from dotenv import dotenv_values
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app.auth import password_hash  # noqa: E402
from coordinator.app.proposals import term_errors  # noqa: E402
from coordinator.app.schemas import validation_errors  # noqa: E402
from representative.tools.nextcloud import CalendarWriter, NextcloudAccount, Notes, wrap  # noqa: E402

ANCHOR_MONDAY = date(2030, 1, 7)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
PROJECT = os.environ.get("GCP_PROJECT_ID") or "demo-capstone"
NEXTCLOUD = {k: v for k, v in {**dotenv_values(ROOT / ".env"), **os.environ}.items() if k.startswith("NEXTCLOUD_")}
NEXTCLOUD_URL = NEXTCLOUD.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080"
OCS_HEADERS = {"OCS-APIRequest": "true", "Accept": "application/json"}
ADMIN_TIMEOUT = 60  # deleting a user with data can take longer than the httpx default of 5 s
COMPOSE = ["docker", "compose", "--env-file", str(ROOT / ".env"), "-f", str(ROOT / "infra" / "local" / "compose.yaml")]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def require_valid(schema: str, document, label: str):
    errors = validation_errors(schema, document)
    if errors:
        raise SystemExit(f"{label} is invalid: {errors}")


def anchor_shift_weeks(today: date) -> int:
    coming_monday = today + timedelta(days=7 - today.weekday())
    return (coming_monday - ANCHOR_MONDAY).days // 7


def shift_terms(terms: dict, fields: list[dict], weeks: int, zone: ZoneInfo) -> dict:
    shifted = dict(terms)
    for f in fields:
        if f["type"] == "datetime":
            local = datetime.fromisoformat(terms[f["name"]]).astimezone(zone)
            shifted[f["name"]] = (local + timedelta(weeks=weeks)).isoformat()
    return shifted


def occ(*args: str) -> str:
    return subprocess.run([*COMPOSE, "exec", "-T", "-u", "www-data", "nextcloud", "php", "occ", *args],
                          check=True, capture_output=True, text=True).stdout


def prepare_nextcloud():
    apps = json.loads(occ("app:list", "--output=json"))
    for app in ("calendar", "notes"):
        if app not in apps["enabled"]:
            occ("app:enable" if app in apps["disabled"] else "app:install", app)
    occ("config:app:set", "dav", "create_example_event", "--value=no")


def reset_nextcloud_account(user: str, display_name: str) -> tuple[NextcloudAccount, str]:
    """Deletes and recreates the user; returns its app-password account and its web login password."""
    admin = (NEXTCLOUD["NEXTCLOUD_ADMIN_USER"], NEXTCLOUD["NEXTCLOUD_ADMIN_PASSWORD"])
    users = f"{NEXTCLOUD_URL}/ocs/v2.php/cloud/users"
    deleted = httpx.delete(f"{users}/{user}", auth=admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
    if deleted.status_code not in (200, 404):
        deleted.raise_for_status()
    login_password = secrets.token_urlsafe(12)
    httpx.post(users, auth=admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT,
               data={"userid": user, "password": login_password, "displayName": display_name}).raise_for_status()
    response = httpx.get(f"{NEXTCLOUD_URL}/ocs/v2.php/core/getapppassword", auth=(user, login_password),
                         headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
    response.raise_for_status()
    return NextcloudAccount(NEXTCLOUD_URL, user, response.json()["ocs"]["data"]["apppassword"]), login_password


def shifted_calendar(ics_path: Path, weeks: int) -> icalendar.Calendar:
    calendar = icalendar.Calendar.from_ical(ics_path.read_bytes())
    for event in calendar.events:
        if any(k in event for k in ("RDATE", "EXDATE", "RECURRENCE-ID")) or "UNTIL" in event.get("RRULE", {}):
            raise SystemExit(f"{ics_path}: seeding shifts DTSTART and DTEND only; {event['UID']} needs more")
        for prop in ("DTSTART", "DTEND"):
            if prop in event:
                shifted = event[prop].dt + timedelta(weeks=weeks)
                event.pop(prop)
                event.add(prop, shifted)
    return calendar


def seed_calendar(account: NextcloudAccount, ics_path: Path, weeks: int) -> int:
    writer = CalendarWriter(account)
    events = shifted_calendar(ics_path, weeks).events
    for event in events:
        writer.create(wrap(event))
    return len(events)


def member_config(member: dict) -> dict:
    if member.get("plugin"):
        return load(ROOT / "plugins" / member["plugin"] / "config" / f"{member['persona']}.json")
    return load(ROOT / "representative" / "config" / f"{member['persona']}.json")


def seed_notes(account: NextcloudAccount, notes_dir: Path) -> int:
    notes = Notes(account)
    paths = sorted(notes_dir.glob("*.md"))
    for path in paths:
        notes.create(path.stem, path.read_text(encoding="utf-8"))
    return len(paths)


def seed(scenario_path: Path):
    emulator = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not emulator:
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set; seed only runs against the emulator")
    scenario = load(scenario_path)
    require_valid("scenario.schema.json", scenario, scenario_path.name)
    domain = load(ROOT / "domains" / f"{scenario['domain']}.json")
    require_valid("domain.schema.json", domain, f"domain {scenario['domain']}")
    fields = domain["proposal_fields"]
    weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
    options = [{"id": o["id"], "terms": shift_terms(o["terms"], fields, weeks, ZoneInfo(scenario["timezone"]))}
               for o in scenario["options"]]
    for option in options:
        if term_errors(fields, option["terms"]):
            raise SystemExit(f"option {option['id']}: {term_errors(fields, option['terms'])}")

    for member in scenario["members"]:
        state_dir = ROOT / member_config(member)["data_dir"]
        try:
            if state_dir.exists():
                shutil.rmtree(state_dir)
        except PermissionError:
            raise SystemExit(f"{state_dir} is in use; stop the representatives before seeding")
    prepare_nextcloud()
    httpx.delete(f"http://{emulator}/emulator/v1/projects/{PROJECT}/databases/(default)/documents").raise_for_status()
    db = firestore.Client(project=PROJECT)
    members, logins = [], []
    for member in scenario["members"]:
        persona_id = member["persona"]
        persona_dir = ROOT / "data" / "personas" / persona_id
        profile = load(persona_dir / "profile.json")
        require_valid("persona-profile.schema.json", profile, f"{persona_id} profile")
        preferences = load(persona_dir / "preferences.json")
        require_valid("persona-preferences.schema.json", preferences, f"{persona_id} preferences")
        config = member_config(member)
        # Local demo only (seed refuses non-emulator Firestore): the sign-in password is the persona id.
        credentials = {"owner_token": secrets.token_urlsafe(32), "owner_password": persona_id,
                       "coordinator_token": secrets.token_urlsafe(32), "session_secret": secrets.token_urlsafe(32)}
        state_dir = ROOT / config["data_dir"]
        state_dir.mkdir(parents=True)
        if member.get("plugin"):
            (state_dir / "calendar.ics").write_bytes(shifted_calendar(persona_dir / "calendar.ics", weeks).to_ical())
            nextcloud_password, events, notes = None, None, None
        else:
            account, nextcloud_password = reset_nextcloud_account(persona_id, f"{profile['name']} (simulated)")
            events = seed_calendar(account, persona_dir / "calendar.ics", weeks)
            notes = seed_notes(account, persona_dir / "notes")
            credentials["nextcloud"] = {"url": account.url, "user": account.user, "app_password": account.app_password}
        agent_id = f"{member.get('plugin', 'rep')}-{persona_id}"
        salt = secrets.token_hex(16)
        db.collection("owners").document(persona_id).set({
            "name": profile["name"], "token_hash": hashlib.sha256(credentials["owner_token"].encode()).hexdigest(),
            "password_salt": salt, "password_hash": password_hash(credentials["owner_password"], salt),
            "simulated": True})
        db.collection("agents").document(agent_id).set({
            "owner_id": persona_id, "a2a_url": config["a2a"]["public_url"],
            "coordinator_token": credentials["coordinator_token"]})

        (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
        (state_dir / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
        (state_dir / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": preferences}, indent=2),
                                                    encoding="utf-8")
        (state_dir / "grants.json").write_text(json.dumps(
            {scenario["id"]: {**member["grant"], "revoked": False}}, indent=2), encoding="utf-8")

        members.append({"owner_id": persona_id, "agent_id": agent_id, "name": profile["name"],
                        "role": member["role"], "required": member["required"],
                        "grant_revision": member["grant"]["revision"]})
        logins.append((profile["name"], config.get("owner_page_url"), credentials["owner_password"], persona_id,
                       nextcloud_password, events, notes, member.get("plugin")))

    group_ref = db.collection("groups").document(scenario["id"])
    group_ref.set({
        "id": scenario["id"], "title": scenario["title"], "purpose": scenario["purpose"],
        "domain_title": domain["title"], "proposal_fields": fields, "options": options, "tried_options": [],
        "members": members, "member_owner_ids": [m["owner_id"] for m in members], "state": "Draft",
        "round": 0, "current_version": 0, "current_proposal_id": None, "rechecking": False, "blocker": None,
        "limits": scenario["limits"], "agreement_rule": scenario["agreement_rule"], "simulated": True,
        "event_seq": 1, "revision": 1, "updated_at": datetime.now(LOS_ANGELES)})
    group_ref.collection("events").document("000001").set({
        "seq": 1, "at": datetime.now(LOS_ANGELES), "kind": "setup",
        "text": f"group created from scenario {scenario['id']} with simulated personas"})

    print(f"Seeded group {scenario['id']} (Draft); anchor week shifted by {weeks} weeks.")
    print(f"Group page (members sign in with their user and password): http://127.0.0.1:8010/groups/{scenario['id']}")
    for option in options:
        print(f"Supplied option {option['id']}: {json.dumps(option['terms'])}")
    for name, page_url, password, user, nextcloud_password, events, notes, plugin in logins:
        if plugin:
            print(f"{name} (simulated): agent plugins/{plugin}  user: {user}  password: {password}  "
                  f"(decisions: seed.py decide --as {user})")
            continue
        print(f"{name} (simulated): owner page {page_url}/chat  user: {user}  password: {password}")
        print(f"  Nextcloud {NEXTCLOUD_URL}  user: {user}  password: {nextcloud_password}  "
              f"(seeded {events} events, {notes} notes)")


def as_owner(scenario: dict, persona: str, method: str, path: str, body: dict | None = None) -> httpx.Response:
    """Calls the coordinator with the persona's owner credential, as its representative's owner page does."""
    config = member_config(next(m for m in scenario["members"] if m["persona"] == persona))
    credentials = load(ROOT / config["data_dir"] / "credentials.json")
    return httpx.request(method, f"{config['coordinator_url']}{path}", json=body, timeout=60,
                         headers={"Authorization": f"Bearer {credentials['owner_token']}"})


def start(scenario: dict, args):
    organizer = next(m for m in scenario["members"] if m["role"] == "organizer")
    response = as_owner(scenario, organizer["persona"], "POST", f"/api/groups/{scenario['id']}/start")
    print(response.status_code, response.json())


def ask(scenario: dict, args):
    body = {"member": args.to, "item": args.item, "field": args.field}
    if args.item == "availability":
        view = as_owner(scenario, args.as_, "GET", f"/api/groups/{scenario['id']}").json()
        proposal = next(p for p in view["proposals"] if p["id"] == view["group"]["current_proposal_id"])
        fields = load(ROOT / "domains" / f"{scenario['domain']}.json")["proposal_fields"]
        roles = {f.get("role"): f["name"] for f in fields}
        body.update(window_start=proposal["terms"][roles["window_start"]], window_end=proposal["terms"][roles["window_end"]])
    response = as_owner(scenario, args.as_, "POST", f"/api/groups/{scenario['id']}/context-requests", body)
    print(response.status_code, json.dumps(response.json()))


def resume(scenario: dict, args):
    body = {}
    if args.option:
        fields = load(ROOT / "domains" / f"{scenario['domain']}.json")["proposal_fields"]
        weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
        option = next(o for o in scenario["options"] if o["id"] == args.option)
        body["option"] = {"id": option["id"],
                          "terms": shift_terms(option["terms"], fields, weeks, ZoneInfo(scenario["timezone"]))}
    response = as_owner(scenario, args.as_, "POST", f"/api/groups/{scenario['id']}/resume", body)
    print(response.status_code, response.json())


def decide(scenario: dict, args):
    pending = as_owner(scenario, args.as_, "GET", "/api/owner/pending").json()["pending"]
    item = next((p for p in pending if p["group_id"] == scenario["id"]), None)
    if item is None:
        raise SystemExit(f"nothing in {scenario['id']} is awaiting a decision from {args.as_}")
    print(f"Version {item['proposal_version']}: {json.dumps(item['terms'])}")
    print(f"Agent's evaluation (a recommendation): {json.dumps(item['evaluation'])}")
    response = as_owner(scenario, args.as_, "POST", f"/api/groups/{scenario['id']}/decisions", {
        "proposal_id": item["proposal_id"], "proposal_version": item["proposal_version"],
        "terms_digest": item["terms_digest"], "evaluation_id": item["evaluation_id"], "decision": args.decision,
        "operation_id": f"seed-decide-{item['proposal_id']}-{args.as_}"})
    print(response.status_code, response.json())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["seed", "start", "ask", "resume", "decide"])
    parser.add_argument("--scenario", type=Path, default=ROOT / "evals" / "scenarios" / "weekend-trip-m1.json")
    parser.add_argument("--as", dest="as_", help="persona acting as owner (ask, resume, decide)")
    parser.add_argument("--to", help="persona whose representative is asked (ask)")
    parser.add_argument("--item", choices=["availability", "limit"])
    parser.add_argument("--field")
    parser.add_argument("--option", help="supplied option id from the scenario (resume)")
    parser.add_argument("--decision", choices=["approve", "reject"], default="approve", help="decide")
    args = parser.parse_args()
    if args.command == "seed":
        seed(args.scenario)
    else:
        {"start": start, "ask": ask, "resume": resume, "decide": decide}[args.command](load(args.scenario), args)


if __name__ == "__main__":
    main()
