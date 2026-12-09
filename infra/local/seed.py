"""Seeds the local platform with accounts only: one per persona in data/personas/. It never creates groups.

    python infra/local/seed.py

Runs only against the Firestore emulator (FIRESTORE_EMULATOR_HOST) and the local Nextcloud. It creates
missing accounts and preserves existing groups, credentials, state, and personal records; an existing
persona is registered in the account store and pointed at the representative service. Each new account is
created through representative/provisioning.py, exactly as at sign-up, so the coordinator must be running
with ENROLLMENT_TOKEN set. A hosted account receives its calendar and notes from data/personas/<id>/.

A persona with a plug-in config (plugins/<name>/config/<persona>.json) becomes a connected account whose agent
is that plug-in, at the config's `a2a.public_url`. Its plug-in files (shifted calendar, profile, preferences,
grants, and a credentials file holding only the groups key and chat key) go to the config's `data_dir`
(infra/local/agents/<persona>); the owner token stays in the service's state directory. A plug-in persona whose
state directory already holds credentials from before connected accounts is moved over in place, keeping its
coordinator records, its keys and its groups. Only personas that already have credentials have their
coordinator records written here directly, because that is migration of existing state, not enrollment. Every
pair of personas becomes accepted friends; a pair that already are friends is left as it is. Calendars are
shifted by whole weeks so the anchor week (Monday 2030-01-07) is the coming week. Every account signs in at the
app URL; the local demo password of each persona is the persona id.

    python infra/local/seed.py --mode cloud

Cloud mode bootstraps the cloud deployment's accounts (docs/Deployment_Topology.md, section 6): the generated
configs in scratch/cloud-deployment/, state in infra/local/cloud-state/ and cloud-agents/, the dedicated Nextcloud
(Compose project capstone-cloud-demo, NEXTCLOUD_URL from .env.cloud) and the production coordinator. It never opens
Firestore: accounts enroll, existing accounts refresh their agent address with their stable keys, and friendships
are requested and accepted, all through the coordinator's authenticated HTTP API. Each persona's password is
DEMO_PASSWORD_<ID> from .env.cloud. A rerun preserves sources, keys, grants and friendships; local credentials the
coordinator does not recognize stop the seed instead of taking over the name.
"""

import argparse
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
from dotenv import load_dotenv
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app.auth import token_hash  # noqa: E402
from coordinator.app.friends import friendship, friendship_id  # noqa: E402
from schemas.validation import validation_errors  # noqa: E402
from representative.accounts import Accounts  # noqa: E402
from representative.json_files import write_json  # noqa: E402
from representative.provisioning import Provisioner, agent_credentials  # noqa: E402
from representative.tools.nextcloud import CalendarWriter, Notes, wrap  # noqa: E402

ANCHOR_MONDAY = date(2030, 1, 7)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
COMPOSE = ["docker", "compose", "--env-file", str(ROOT / ".env"), "-f", str(ROOT / "infra" / "local" / "compose.yaml")]
LEGACY_CREDENTIALS = ("owner_password", "session_secret")
PLUGIN_RPC_PATH = "/a2a/jsonrpc"  # where both plug-ins serve JSON-RPC
SERVICE_FILES = ("credentials.json", "profile.json", "memberships.json", "relay_transcript.jsonl")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def require_valid(schema: str, document, label: str):
    errors = validation_errors(schema, document)
    if errors:
        raise SystemExit(f"{label} is invalid: {errors}")


def anchor_shift_weeks(today: date) -> int:
    coming_monday = today + timedelta(days=7 - today.weekday())
    return (coming_monday - ANCHOR_MONDAY).days // 7


def occ(compose: list[str], *args: str) -> str:
    return subprocess.run([*compose, "exec", "-T", "-u", "www-data", "nextcloud", "php", "occ", *args],
                          check=True, capture_output=True, text=True).stdout


def prepare_nextcloud(compose: list[str]):
    apps = json.loads(occ(compose, "app:list", "--output=json"))
    for app in ("calendar", "notes"):
        if app not in apps["enabled"]:
            occ(compose, "app:enable" if app in apps["disabled"] else "app:install", app)
    occ(compose, "config:app:set", "dav", "create_example_event", "--value=no")


class CloudCoordinator:
    """The production coordinator through its owner-authenticated HTTP API; the cloud seed never opens Firestore."""

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def call(self, method: str, path: str, owner_token: str, **kwargs) -> httpx.Response:
        return httpx.request(method, self.url + path, headers={"Authorization": f"Bearer {owner_token}"}, timeout=60, **kwargs)

    def check_credentials(self, persona_id: str, credentials: dict):
        if self.call("GET", "/api/friends", credentials["owner_token"]).status_code == 401:
            raise SystemExit(f"{persona_id}: the coordinator does not recognize the local credentials; restore matching state")

    def befriend(self, owner_tokens: dict[str, str]):
        """Every pair becomes accepted friends through friend requests; existing friendships are kept."""
        ids = sorted(owner_tokens)
        for index, one in enumerate(ids):
            for other in ids[index + 1:]:
                listing = self.call("GET", "/api/friends", owner_tokens[one]).raise_for_status().json()
                if any(person["id"] == other for person in listing["friends"]):
                    continue
                if any(person["id"] == other for person in listing["incoming"]):
                    self.call("POST", f"/api/friends/{other}/accept", owner_tokens[one]).raise_for_status()
                    continue
                self.call("POST", "/api/friends/requests", owner_tokens[one], json={"username": other}).raise_for_status()
                self.call("POST", f"/api/friends/{one}/accept", owner_tokens[other]).raise_for_status()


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


def plugin_config(persona_id: str, configs: dict | None = None) -> tuple[dict, str] | None:
    """The persona's plug-in config and plug-in directory name, or None for a persona the service hosts."""
    for path in sorted((ROOT / "plugins").glob(f"*/config/{persona_id}.json")):
        return load(ROOT / (configs or {}).get(persona_id, path)), path.parents[1].name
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


def plugin_connect(profile: dict, config: dict, owner_token: str, coordinator_token: str, chat_token: str) -> dict:
    """The connect a sign-up would have after Check. The plug-in is not running while seeding, so its card is
    not read: its JSON-RPC address is the plug-ins' fixed path, and it chats."""
    url = config["a2a"]["public_url"]
    return {"url": url, "rpc_url": url.rstrip("/") + PLUGIN_RPC_PATH, "name": f"{profile['name']}'s representative",
            "chat": True, "owner_token": owner_token, "coordinator_token": coordinator_token, "chat_token": chat_token}


def write_plugin_files(agent_dir: Path, connect: dict, profile: dict, persona_dir: Path, preferences: list, weeks: int):
    """The plug-in's own files; an existing file is kept."""
    agent_dir.mkdir(parents=True, exist_ok=True)
    files = {"credentials.json": lambda: json.dumps({k: connect[k] for k in ("coordinator_token", "chat_token")}, indent=2),
             "profile.json": lambda: json.dumps(profile, indent=2),
             "preferences.json": lambda: json.dumps({"revision": 1, "preferences": preferences}, indent=2),
             "grants.json": lambda: "{}"}
    for name, content in files.items():
        if not (agent_dir / name).exists():
            (agent_dir / name).write_text(content(), encoding="utf-8")
    if not (agent_dir / "calendar.ics").exists():
        (agent_dir / "calendar.ics").write_bytes(shifted_calendar(persona_dir / "calendar.ics", weeks).to_ical())


def seed_plugin(persona_id: str, profile: dict, persona_dir: Path, preferences: list, config: dict, plugin: str,
                provisioner: Provisioner, db, weeks: int, check, password: str):
    """`db` is the emulator client, or None in cloud mode; `check(persona_id, credentials)` refuses credentials
    the coordinator does not hold."""
    agent_dir = ROOT / config["data_dir"]
    state_dir = provisioner.state_root / persona_id
    account = provisioner.accounts.get(persona_id)
    if account:
        if provisioner.accounts.representative(persona_id) == "connected":
            path = state_dir / "credentials.json"
            credentials = load(path)
            check(persona_id, credentials)
            connect = plugin_connect(profile, config, credentials["owner_token"], credentials["coordinator_token"],
                                     credentials.get("chat_token"))
            provisioner.coordinator.replace_agent(persona_id, connect["url"], connect["coordinator_token"])
            write_json(path, {**credentials, **agent_credentials(connect)})
        return
    if (state_dir / "credentials.json").exists():
        if db is None:
            raise SystemExit(f"{persona_id}: credentials exist without an account; restore matching state")
        migrate_plugin(persona_id, profile, persona_dir, preferences, config, plugin, provisioner, db, weeks)
        return
    if (agent_dir / "credentials.json").exists():  # a seed stopped after writing the plug-in's files
        keys = load(agent_dir / "credentials.json")
    else:
        keys = {"coordinator_token": secrets.token_urlsafe(32), "chat_token": secrets.token_urlsafe(32)}
    connect = plugin_connect(profile, config, secrets.token_urlsafe(32), keys["coordinator_token"], keys["chat_token"])
    write_plugin_files(agent_dir, connect, profile, persona_dir, preferences, weeks)
    provisioner.create_connected(profile, password, connect)


def migrate_plugin(persona_id: str, profile: dict, persona_dir: Path, preferences: list, config: dict, plugin: str,
                   provisioner: Provisioner, db, weeks: int):
    """Moves a plug-in persona that was registered directly, with the plug-in sharing the service's state
    directory, to a connected account: the plug-in's files move to its own directory, its grants become the
    account's membership record, and the owner token stays only in the service's credentials. Its coordinator
    records and groups are kept. Each step can run again after an interruption."""
    agent_dir = ROOT / config["data_dir"]
    state_dir = provisioner.state_root / persona_id
    credentials = load(state_dir / "credentials.json")
    check_coordinator_credentials(db, persona_id, credentials)
    agent_dir.mkdir(parents=True, exist_ok=True)
    for entry in state_dir.iterdir():
        if entry.name not in SERVICE_FILES and not (agent_dir / entry.name).exists():
            shutil.move(str(entry), str(agent_dir / entry.name))
    if (agent_dir / "grants.json").exists() and not (state_dir / "memberships.json").exists():
        shutil.copyfile(agent_dir / "grants.json", state_dir / "memberships.json")
    plugin_keys = load(agent_dir / "credentials.json") if (agent_dir / "credentials.json").exists() else {}
    connect = plugin_connect(profile, config, credentials["owner_token"], credentials["coordinator_token"],
                             plugin_keys.get("chat_token") or credentials.get("chat_token") or secrets.token_urlsafe(32))
    (agent_dir / "credentials.json").write_text(json.dumps(
        {"coordinator_token": connect["coordinator_token"], "chat_token": connect["chat_token"]}, indent=2), encoding="utf-8")
    write_plugin_files(agent_dir, connect, profile, persona_dir, preferences, weeks)
    (state_dir / "credentials.json").write_text(json.dumps({"owner_token": connect["owner_token"], **agent_credentials(connect)},
                                                           indent=2), encoding="utf-8")
    if not (state_dir / "relay_transcript.jsonl").exists():
        (state_dir / "relay_transcript.jsonl").write_text("", encoding="utf-8")
    register_directly(db, persona_id, profile["name"], connect, f"{plugin}-{persona_id}", connect["url"])
    provisioner.accounts.add(persona_id, profile["name"], profile["timezone"], persona_id, representative="connected")


def seed_hosted(persona_id: str, profile: dict, persona_dir: Path, preferences: list, provisioner: Provisioner, db,
                weeks: int, check, password: str):
    state_dir = provisioner.state_root / persona_id
    if (state_dir / "credentials.json").exists():
        credentials = load(state_dir / "credentials.json")
        check(persona_id, credentials)
        if db is None:  # cloud: refresh the enrolled address through the enrollment API, with the same keys
            if not provisioner.accounts.get(persona_id):
                raise SystemExit(f"{persona_id}: credentials exist without an account; restore matching state")
            provisioner.coordinator.replace_agent(persona_id, provisioner.agent_url(persona_id), credentials["coordinator_token"])
            return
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

    provisioner.create(profile, password, populate=load_records)


def refresh_signed_up(owner_id: str, provisioner: Provisioner, check, configs: dict):
    """Points the coordinator at the current address of an account signed up through the website: the hosted
    address, or for a connected account whose agent runs on this laptop (it has a config), that agent's tunnel.
    Any other connected account's address is its own agent's, so it is left alone."""
    path = provisioner.state_root / owner_id / "credentials.json"
    if provisioner.accounts.representative(owner_id) == "hosted":
        url = provisioner.agent_url(owner_id)
    elif owner_id in configs:
        url = load(ROOT / configs[owner_id])["a2a"]["public_url"]
    else:
        return
    credentials = load(path)
    check(owner_id, credentials)
    provisioner.coordinator.replace_agent(owner_id, url, credentials["coordinator_token"])
    if "agent" in credentials:
        agent = {**credentials["agent"], "url": url, "rpc_url": url.rstrip("/") + PLUGIN_RPC_PATH}
        write_json(path, {**credentials, "agent": agent})


def seed(mode: str = "local"):
    cloud = mode == "cloud"
    if cloud:
        if os.environ.get("FIRESTORE_EMULATOR_HOST"):
            raise SystemExit("Cloud mode uses the production coordinator only; unset FIRESTORE_EMULATOR_HOST")
        load_dotenv(ROOT / ".env.cloud", override=True)
    elif not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set; seed only runs against the emulator")
    load_dotenv(ROOT / ".env")
    configs = {}
    if cloud:
        configs = {name: f"scratch/cloud-deployment/{name}.json" for name in ("hosted", "dave", "erin", "rob")}
        compose = ["docker", "compose", "-p", "capstone-cloud-demo", "--env-file", str(ROOT / ".env"),
                   "-f", str(ROOT / "infra" / "local" / "cloud-nextcloud.yaml")]
    else:
        compose = COMPOSE
        if (ROOT / "scratch/tunnels/cloudflared.json").exists():
            result = subprocess.run(["powershell", "-NoProfile", "-File", str(ROOT / "infra/local/tunnels.ps1"),
                                     "-Action", "Config"], check=True, capture_output=True, text=True)
            configs = json.loads(result.stdout)
    config = load(ROOT / configs.get("hosted", "representative/config/service.json"))
    state_root = ROOT / config["state_dir"]
    personas = sorted(p.name for p in (ROOT / "data" / "personas").iterdir() if (p / "profile.json").exists())
    weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
    prepare_nextcloud(compose)
    state_root.mkdir(parents=True, exist_ok=True)
    accounts = Accounts(state_root / "accounts.sqlite")
    signed_up = sorted(set(accounts.usernames()) - set(personas))
    provisioner = Provisioner.from_environment(state_root, config["a2a"]["public_url"], config["coordinator_url"], accounts)
    if cloud:
        db, coordinator = None, CloudCoordinator(config["coordinator_url"])
        check = coordinator.check_credentials
    else:
        db = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone")
        check = lambda persona_id, credentials: check_coordinator_credentials(db, persona_id, credentials)  # noqa: E731
    logins = []
    for persona_id in personas:
        persona_dir = ROOT / "data" / "personas" / persona_id
        profile = load(persona_dir / "profile.json")
        require_valid("persona-profile.schema.json", profile, f"{persona_id} profile")
        preferences = load(persona_dir / "preferences.json")
        require_valid("persona-preferences.schema.json", preferences, f"{persona_id} preferences")
        password = persona_id
        if cloud:
            password = os.environ.get(f"DEMO_PASSWORD_{persona_id.upper()}", "")
            if not password:
                raise SystemExit(f"Set DEMO_PASSWORD_{persona_id.upper()} in .env.cloud")
        plugin = plugin_config(persona_id, configs)
        if plugin:
            seed_plugin(persona_id, profile, persona_dir, preferences, *plugin, provisioner, db, weeks, check, password)
        else:
            seed_hosted(persona_id, profile, persona_dir, preferences, provisioner, db, weeks, check, password)
        logins.append(f"{persona_id}: {config['app_url']}  username: {persona_id}  "
                      + ("password: DEMO_PASSWORD_" + persona_id.upper() + " in .env.cloud" if cloud else f"password: {persona_id}")
                      + ("  (connected)" if plugin else ""))
    if cloud:
        for owner_id in signed_up:  # accounts made through the website keep their records; only their address moves
            refresh_signed_up(owner_id, provisioner, check, configs)
        coordinator.befriend({persona_id: load(state_root / persona_id / "credentials.json")["owner_token"]
                              for persona_id in personas})
    else:
        seed_friendships(db, personas)

    print(f"Seeded {len(personas)} simulated accounts, their friendships, and no groups; anchor week shifted by {weeks} weeks.")
    print("\n".join(logins))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("local", "cloud"), default="local")
    seed(parser.parse_args().mode)
