"""Seeds the local platform with accounts only: one per persona in data/personas/. It never creates groups.

    python infra/local/seed.py

Runs only against the Firestore emulator (FIRESTORE_EMULATOR_HOST) and the local Nextcloud. It creates
missing accounts and preserves existing groups, credentials and personal records. A persona with a
plug-in config (plugins/<name>/config/<persona>.json) gets no Nextcloud account; its state directory
receives the shifted calendar file instead. Each new default representative account receives
its calendar and notes from data/personas/<id>/. Calendars are shifted by whole
weeks so the anchor week (Monday 2030-01-07) is the coming week. The local demo password of each app
is the persona id.
"""

import hashlib
import json
import os
import secrets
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


def occ(*args: str) -> str:
    return subprocess.run([*COMPOSE, "exec", "-T", "-u", "www-data", "nextcloud", "php", "occ", *args],
                          check=True, capture_output=True, text=True).stdout


def prepare_nextcloud():
    apps = json.loads(occ("app:list", "--output=json"))
    for app in ("calendar", "notes"):
        if app not in apps["enabled"]:
            occ("app:enable" if app in apps["disabled"] else "app:install", app)
    occ("config:app:set", "dav", "create_example_event", "--value=no")


def create_nextcloud_account(user: str, display_name: str) -> tuple[NextcloudAccount, str]:
    admin = (NEXTCLOUD["NEXTCLOUD_ADMIN_USER"], NEXTCLOUD["NEXTCLOUD_ADMIN_PASSWORD"])
    users = f"{NEXTCLOUD_URL}/ocs/v2.php/cloud/users"
    existing = httpx.get(f"{users}/{user}", auth=admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
    if existing.status_code == 200:
        raise SystemExit(f"Nextcloud account {user} exists without local credentials; restore its credentials before seeding")
    if existing.status_code != 404:
        existing.raise_for_status()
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


def agent_config(persona_id: str) -> tuple[dict, str | None]:
    """The persona's agent config and its plug-in directory name, or None for the default representative."""
    for path in sorted((ROOT / "plugins").glob(f"*/config/{persona_id}.json")):
        return load(path), path.parents[1].name
    return load(ROOT / "representative" / "config" / f"{persona_id}.json"), None


def seed():
    emulator = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not emulator:
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set; seed only runs against the emulator")
    personas = sorted(p.name for p in (ROOT / "data" / "personas").iterdir() if (p / "profile.json").exists())
    weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
    prepare_nextcloud()
    db = firestore.Client(project=PROJECT)
    logins = []
    for persona_id in personas:
        persona_dir = ROOT / "data" / "personas" / persona_id
        profile = load(persona_dir / "profile.json")
        require_valid("persona-profile.schema.json", profile, f"{persona_id} profile")
        preferences = load(persona_dir / "preferences.json")
        require_valid("persona-preferences.schema.json", preferences, f"{persona_id} preferences")
        config, plugin = agent_config(persona_id)
        state_dir = ROOT / config["data_dir"]
        if (state_dir / "credentials.json").exists():
            credentials = load(state_dir / "credentials.json")
            expected = hashlib.sha256(credentials["owner_token"].encode()).hexdigest()
            owner = db.collection("owners").document(persona_id)
            current = owner.get().to_dict()
            if current and current["token_hash"] != expected:
                raise SystemExit(f"{persona_id}: local and coordinator credentials differ; restore matching state")
            owner.set({"name": profile["name"], "token_hash": expected, "simulated": True}, merge=True)
            db.collection("agents").document(f"{plugin or 'rep'}-{persona_id}").set({
                "owner_id": persona_id, "a2a_url": config["a2a"]["public_url"],
                "coordinator_token": credentials["coordinator_token"]}, merge=True)
            logins.append((profile["name"], config["owner_page_url"], persona_id))
            continue
        # Local demo only (seed refuses non-emulator Firestore): the sign-in password is the persona id.
        credentials = {"owner_token": secrets.token_urlsafe(32), "owner_password": persona_id,
                       "coordinator_token": secrets.token_urlsafe(32), "session_secret": secrets.token_urlsafe(32)}
        state_dir = ROOT / config["data_dir"]
        state_dir.mkdir(parents=True)
        nextcloud_password = None
        if plugin:
            (state_dir / "calendar.ics").write_bytes(shifted_calendar(persona_dir / "calendar.ics", weeks).to_ical())
        else:
            account, nextcloud_password = create_nextcloud_account(persona_id, f"{profile['name']} (simulated)")
            writer = CalendarWriter(account)
            for event in shifted_calendar(persona_dir / "calendar.ics", weeks).events:
                writer.create(wrap(event))
            for path in sorted((persona_dir / "notes").glob("*.md")):
                Notes(account).create(path.stem.replace("-", " ").capitalize(), path.read_text(encoding="utf-8"))
            credentials["nextcloud"] = {"url": account.url, "user": account.user, "app_password": account.app_password}
        db.collection("owners").document(persona_id).set({
            "name": profile["name"], "token_hash": hashlib.sha256(credentials["owner_token"].encode()).hexdigest(),
            "simulated": True})
        db.collection("agents").document(f"{plugin or 'rep'}-{persona_id}").set({
            "owner_id": persona_id, "a2a_url": config["a2a"]["public_url"],
            "coordinator_token": credentials["coordinator_token"]})
        (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
        (state_dir / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
        (state_dir / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": preferences}, indent=2),
                                                    encoding="utf-8")
        (state_dir / "grants.json").write_text("{}", encoding="utf-8")
        logins.append((profile["name"], config["owner_page_url"], persona_id))

    print(f"Seeded {len(logins)} simulated accounts and no groups; anchor week shifted by {weeks} weeks.")
    for name, url, user in logins:
        print(f"{name}: {url}  demo password: {user}")


if __name__ == "__main__":
    seed()
