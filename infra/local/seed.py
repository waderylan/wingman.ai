"""Seeds the local platform with accounts only: one per persona in data/personas/. It never creates groups.

    python infra/local/seed.py

Runs only against the Firestore emulator (FIRESTORE_EMULATOR_HOST) and the local Nextcloud. It creates
missing accounts and preserves existing groups, credentials, state, and personal records; an existing
persona is registered in the account store and pointed at the representative service. A persona with a
plug-in config (plugins/<name>/config/<persona>.json) gets no Nextcloud account and no sign-in on the
service; its state directory receives the shifted calendar file instead. Each new service account is
created through representative/provisioning.py, exactly as at sign-up, so the coordinator must be running
with ENROLLMENT_TOKEN set; it receives its calendar and notes from data/personas/<id>/. Only personas that
already have credentials (and plug-in personas) have their coordinator records written here directly,
because that is migration of existing state, not enrollment. Every pair of personas becomes accepted
friends; a pair that already are friends is left as it is. Calendars are shifted by whole weeks so the anchor week
(Monday 2030-01-07) is the coming week. The local demo password of each persona is the persona id.
"""

import json
import os
import secrets
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
from dotenv import load_dotenv
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app.auth import token_hash  # noqa: E402
from coordinator.app.friends import friendship, friendship_id  # noqa: E402
from coordinator.app.schemas import validation_errors  # noqa: E402
from representative.accounts import Accounts  # noqa: E402
from representative.provisioning import Provisioner  # noqa: E402
from representative.tools.nextcloud import CalendarWriter, Notes, wrap  # noqa: E402

ANCHOR_MONDAY = date(2030, 1, 7)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
COMPOSE = ["docker", "compose", "--env-file", str(ROOT / ".env"), "-f", str(ROOT / "infra" / "local" / "compose.yaml")]
LEGACY_CREDENTIALS = ("owner_password", "session_secret")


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


def plugin_config(persona_id: str) -> tuple[dict, str] | None:
    """The persona's plug-in config and plug-in directory name, or None for a persona the service hosts."""
    for path in sorted((ROOT / "plugins").glob(f"*/config/{persona_id}.json")):
        return load(path), path.parents[1].name
    return None


def register_directly(db, owner_id: str, name: str, credentials: dict, agent_id: str, a2a_url: str):
    """Writes the owner and agent records of a persona whose state already exists."""
    db.collection("owners").document(owner_id).set(
        {"name": name, "token_hash": token_hash(credentials["owner_token"]), "simulated": True}, merge=True)
    db.collection("agents").document(agent_id).set(
        {"owner_id": owner_id, "a2a_url": a2a_url, "coordinator_token": credentials["coordinator_token"]}, merge=True)


def seed_friendships(db, persona_ids: list[str]):
    for index, one in enumerate(persona_ids):
        for other in persona_ids[index + 1:]:
            ref = db.collection("friendships").document(friendship_id(one, other))
            found = ref.get()
            if not found.exists or found.get("status") != "accepted":
                ref.set(friendship(one, other, one, "accepted"))


def check_coordinator_credentials(db, persona_id: str, credentials: dict):
    current = db.collection("owners").document(persona_id).get().to_dict()
    if current and current["token_hash"] != token_hash(credentials["owner_token"]):
        raise SystemExit(f"{persona_id}: local and coordinator credentials differ; restore matching state")


def seed_plugin(persona_id: str, profile: dict, persona_dir: Path, config: dict, plugin: str, db, weeks: int):
    state_dir = ROOT / config["data_dir"]
    if (state_dir / "credentials.json").exists():
        credentials = load(state_dir / "credentials.json")
        check_coordinator_credentials(db, persona_id, credentials)
    else:
        credentials = {"owner_token": secrets.token_urlsafe(32), "owner_password": persona_id,
                       "coordinator_token": secrets.token_urlsafe(32), "session_secret": secrets.token_urlsafe(32)}
        state_dir.mkdir(parents=True)
        (state_dir / "calendar.ics").write_bytes(shifted_calendar(persona_dir / "calendar.ics", weeks).to_ical())
        write_state(state_dir, credentials, profile, load(persona_dir / "preferences.json"))
    register_directly(db, persona_id, profile["name"], credentials, f"{plugin}-{persona_id}", config["a2a"]["public_url"])


def write_state(state_dir: Path, credentials: dict, profile: dict, preferences: list):
    (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
    (state_dir / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
    (state_dir / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": preferences}, indent=2),
                                                encoding="utf-8")
    (state_dir / "grants.json").write_text("{}", encoding="utf-8")


def seed_hosted(persona_id: str, profile: dict, persona_dir: Path, preferences: list, provisioner: Provisioner, db, weeks: int):
    state_dir = provisioner.state_root / persona_id
    if (state_dir / "credentials.json").exists():
        credentials = load(state_dir / "credentials.json")
        check_coordinator_credentials(db, persona_id, credentials)
        register_directly(db, persona_id, profile["name"], credentials, f"rep-{persona_id}", provisioner.agent_url(persona_id))
        if any(key in credentials for key in LEGACY_CREDENTIALS):
            for key in LEGACY_CREDENTIALS:
                credentials.pop(key, None)
            (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
        if not provisioner.accounts.get(persona_id):
            provisioner.accounts.add(persona_id, profile["name"], profile["timezone"], persona_id)
        return

    def load_records(state_dir: Path, account):
        writer = CalendarWriter(account)
        for event in shifted_calendar(persona_dir / "calendar.ics", weeks).events:
            writer.create(wrap(event))
        for path in sorted((persona_dir / "notes").glob("*.md")):
            Notes(account).create(path.stem.replace("-", " ").capitalize(), path.read_text(encoding="utf-8"))
        (state_dir / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": preferences}, indent=2),
                                                    encoding="utf-8")

    provisioner.create(profile, persona_id, populate=load_records)


def seed():
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set; seed only runs against the emulator")
    load_dotenv(ROOT / ".env")
    config = load(ROOT / "representative" / "config" / "service.json")
    state_root = ROOT / config["state_dir"]
    personas = sorted(p.name for p in (ROOT / "data" / "personas").iterdir() if (p / "profile.json").exists())
    weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
    prepare_nextcloud()
    state_root.mkdir(parents=True, exist_ok=True)
    provisioner = Provisioner.from_environment(state_root, config["a2a"]["public_url"], config["coordinator_url"],
                                               Accounts(state_root / "accounts.sqlite"))
    db = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone")
    logins = []
    for persona_id in personas:
        persona_dir = ROOT / "data" / "personas" / persona_id
        profile = load(persona_dir / "profile.json")
        require_valid("persona-profile.schema.json", profile, f"{persona_id} profile")
        preferences = load(persona_dir / "preferences.json")
        require_valid("persona-preferences.schema.json", preferences, f"{persona_id} preferences")
        plugin = plugin_config(persona_id)
        if plugin:
            seed_plugin(persona_id, profile, persona_dir, *plugin, db, weeks)
            logins.append(f"{persona_id}: {plugin[0]['owner_page_url']}  password: {persona_id}")
        else:
            seed_hosted(persona_id, profile, persona_dir, preferences, provisioner, db, weeks)
            logins.append(f"{persona_id}: {config['app_url']}  username: {persona_id}  password: {persona_id}")
    seed_friendships(db, personas)

    print(f"Seeded {len(personas)} simulated accounts, their friendships, and no groups; anchor week shifted by {weeks} weeks.")
    print("\n".join(logins))


if __name__ == "__main__":
    seed()
