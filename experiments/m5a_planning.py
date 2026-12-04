"""Controlled M5a runs with simulated owners against isolated real local services.

    python experiments/m5a_planning.py run --cases PATH --case dev-study
    python experiments/m5a_planning.py inspect --manifest scratch/m5a/RUN/manifest.json

Each run creates new accounts and a new emulator project, and starts one coordinator and one representative
service that hosts every owner's account. A plug-in owner is a connected account whose agent, the ADK plug-in,
runs as its own process with its files in its own directory. Existing
projects, accounts, and calendar records are never reset. After saving its evidence a run removes its own
Nextcloud users and emulator project (--keep-running keeps them). Private inputs and raw evidence stay in scratch;
result.json contains public terms, identifiers, predicate results and metadata only.
"""

import argparse
import hashlib
import itertools
import json
import operator
import os
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import time
import uuid
import icalendar
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import dotenv_values
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coordinator.app.friends import friendship, friendship_id  # noqa: E402
from evals.harness import OwnerApp  # noqa: E402
from evals import commitments  # noqa: E402
from representative.accounts import Accounts  # noqa: E402
from representative.provisioning import OCS_HEADERS, NextcloudAdmin, Provisioner, token_hash  # noqa: E402
from representative.tools.nextcloud import (  # noqa: E402
    CalendarWriter, NextcloudAccount, Notes, WriteError, describe, single_event,
)

ZONE = ZoneInfo("America/Los_Angeles")
APP_EMULATOR = "127.0.0.1:8085"


def beside_checkout(relative):
    """A git-ignored file (secrets, a virtual environment) here or in an enclosing checkout, as in a worktree."""
    return next((base / relative for base in (ROOT, *ROOT.parents) if (base / relative).exists()), ROOT / relative)


ENV_FILE = beside_checkout(".env")
MINIMUM_FREE_GB = 5
_JOB = None


def require_disk():
    """A run that fills the disk takes Docker, and the app's stores with it, down."""
    free = shutil.disk_usage(ROOT).free / 1024 ** 3
    if free < MINIMUM_FREE_GB:
        raise SetupIncompatibility(f"Only {free:.1f} GB free; an isolated run needs {MINIMUM_FREE_GB} GB")


def end_children_with_this_process():
    """Windows then ends every process this one starts when this one ends, even if it is killed, so no test
    service outlives its run."""
    global _JOB
    if os.name != "nt" or _JOB:
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("minimum_set", ctypes.c_size_t), ("maximum_set", ctypes.c_size_t),
                    ("process_limit", wintypes.DWORD), ("affinity", ctypes.c_size_t),
                    ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    # 9 is JobObjectExtendedLimitInformation.
    if not (job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())
    _JOB = job


def discard(manifest):
    """Removes what an isolated run created outside its own scratch directory: the Nextcloud users recorded in
    that directory and the run's own project in the emulator. Saved records and ledgers stay. Call after the
    run's services have stopped and its evidence is saved."""
    directory = Path(manifest["directory"]).resolve()
    if ROOT / "scratch" not in directory.parents:
        raise SetupIncompatibility("Only a run directory under scratch/ can be discarded")
    env = environment(manifest)
    admin = NextcloudAdmin(env.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080",
                           env["NEXTCLOUD_ADMIN_USER"], env["NEXTCLOUD_ADMIN_PASSWORD"])
    left = []
    for path in directory.glob("*/credentials.json"):
        account = load(path).get("nextcloud")
        if account:
            for attempt in range(3):
                try:
                    admin.delete_user(account["user"])
                    break
                except httpx.HTTPError:
                    # The local Nextcloud refuses a write while another holds its database.
                    if attempt == 2:
                        left.append(account["user"])
                    time.sleep(5)
    emulator = manifest.get("emulator", APP_EMULATOR)
    try:
        httpx.delete(f"http://{emulator}/emulator/v1/projects/{manifest['project']}/databases/(default)/documents",
                     timeout=60).raise_for_status()
    except httpx.HTTPError:
        left.append(manifest["project"])
    if left:
        print(f"Not removed after run {manifest['run_id']}: {', '.join(left)}", file=sys.stderr, flush=True)
ADK_PYTHON = beside_checkout("plugins/adk-agent/.venv/Scripts/python.exe")


class SetupIncompatibility(Exception):
    pass


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    Path(path).write_text(json.dumps(value, indent=2, default=str), encoding="utf-8")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def source_fingerprint():
    tracked = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, text=True).splitlines()
    digest = hashlib.sha256()
    for filename in sorted(set(tracked)):
        if filename.startswith(("shared/", "coordinator/app/", "representative/", "schemas/", "domains/", "plugins/adk-agent/", "plugins/text-agent/")) \
                and "/tests/" not in filename and (ROOT / filename).is_file():
            digest.update(filename.encode())
            digest.update((ROOT / filename).read_bytes())
    return digest.hexdigest()


def case_document(path):
    raw = Path(path).read_bytes()
    document = json.loads(raw)
    if not isinstance(document.get("cases"), list):
        raise SetupIncompatibility("A case document needs an explicit cases array")
    return document, hashlib.sha256(raw).hexdigest()


def instant(value, monday):
    match = re.fullmatch(r"W\+(\d+) (\d{2}):(\d{2})", value)
    if not match:
        raise SetupIncompatibility("Unsupported semantic date format")
    day, hour, minute = map(int, match.groups())
    return (datetime.fromisoformat(monday) + timedelta(days=day)).replace(
        hour=hour, minute=minute, tzinfo=ZONE).isoformat()


def request_for(case, monday):
    """Use canonical values directly; only anchored clocks need conversion."""
    request = case["request"]
    accepted = {"organizer", "members", "window", "values", "details", "title", "web_search"}
    if case["domain"] != "plan" or set(request) - accepted:
        raise SetupIncompatibility("Cases must use the canonical plan request")
    values = {**request["values"], "earliest": instant(request["window"][0], monday),
              "latest": instant(request["window"][1], monday)}
    body = {"domain": "plan", "title": request.get("title", values["activity"]),
            "timezone": str(ZONE), "values": values, "details": request.get("details", ""),
            "invitees": [p for p in request["members"] if p != request["organizer"]]}
    if "web_search" in request:
        body["web_search"] = request["web_search"]
    from schemas.proposals import domains
    from schemas.requests import request_errors
    errors = request_errors(domains()["plan"], body)
    if errors:
        raise SetupIncompatibility("Invalid canonical fixture: " + "; ".join(errors))
    return body


def preferences_for(person):
    preferences = []
    for index, rule in enumerate(person.get("hard_rules", [])):
        accepted = {"field", "operator", "value", "unit", "text", "scope", "oracle_applies"}
        if set(rule) - accepted:
            raise SetupIncompatibility("Unmapped private rule field")
        field = rule["field"]
        preferences.append({"id": f"case-rule-{index}", "kind": "hard", "source": "explicit",
            "domain": "plan", "scope": rule.get("scope", ""), "field": field,
            "op": rule["operator"], "value": rule["value"],
            "text": rule.get("text", f"Require {field} {rule['operator']} {rule['value']}"),
            **({"unit": rule["unit"]} if "unit" in rule else {})})
    return preferences


def environment(manifest):
    merged = {**dotenv_values(ENV_FILE), **os.environ}
    authority = (merged.get("MODEL_QUOTA_COORDINATOR_URL") or merged.get("COORDINATOR_URL")
                 or json.loads((ROOT / "representative/config/service.json").read_text(encoding="utf-8"))["coordinator_url"])
    merged.update(FIRESTORE_EMULATOR_HOST=manifest.get("emulator", APP_EMULATOR), GCP_PROJECT_ID=manifest["project"],
                  TASK_QUEUE="local", COORDINATOR_URL=manifest["coordinator_url"],
                  MODEL_QUOTA_COORDINATOR_URL=authority,
                  PYTHONUNBUFFERED="1", PYTHONUTF8="1", **manifest.get("environment", {}))
    return {k: str(v) for k, v in merged.items() if v is not None}


def database(manifest):
    os.environ["FIRESTORE_EMULATOR_HOST"] = manifest.get("emulator", APP_EMULATOR)
    return firestore.Client(project=manifest["project"])


def create_account(base, admin, headers, user, login, display_name):
    """A known SQLite lock may have partially created a user: reconcile before retry."""
    for attempt in range(3):
        if attempt:
            response = httpx.get(base + "/ocs/v2.php/core/getapppassword", auth=(user, login),
                                 headers=headers, timeout=60)
            if response.status_code == 200:
                return NextcloudAccount(base, user, response.json()["ocs"]["data"]["apppassword"])
        response = httpx.post(base + "/ocs/v2.php/cloud/users", auth=admin, headers=headers,
            data={"userid": user, "password": login, "displayName": display_name}, timeout=60)
        if response.status_code == 200 and response.json()["ocs"]["meta"]["statuscode"] in (100, 200):
            response = httpx.get(base + "/ocs/v2.php/core/getapppassword", auth=(user, login),
                                 headers=headers, timeout=60)
            response.raise_for_status()
            return NextcloudAccount(base, user, response.json()["ocs"]["data"]["apppassword"])
        locked = False
        if response.status_code == 400:
            logs = subprocess.check_output(["docker", "compose", "--env-file", str(ENV_FILE),
                "-f", str(ROOT / "infra/local/compose.yaml"), "exec", "-T", "-u", "www-data",
                "nextcloud", "cat", "/var/www/html/data/nextcloud.log"], cwd=ROOT, text=True, encoding="utf-8")
            for line in reversed(logs.splitlines()[-30:]):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("url") == "/ocs/v2.php/cloud/users":
                    exception = record.get("exception", {})
                    locked = "database is locked" in exception.get("Message", "") \
                        and (datetime.now(ZONE) - datetime.fromisoformat(record["time"])).total_seconds() < 15
                    break
        if not locked or attempt == 2:
            raise SetupIncompatibility(f"Nextcloud account creation HTTP {response.status_code}; "
                                       + ("known SQLite lock" if locked else "unclassified OCS failure"))
        time.sleep(3 * (attempt + 1))


def seed_event(writer, event):
    """Writes a source event before a run starts, waiting out the local Nextcloud's database lock. Repeating the
    same event is a no-op."""
    for attempt in range(5):
        try:
            return writer.create(event)
        except WriteError:
            if attempt == 4:
                raise
            time.sleep(3)


class RunNextcloud(NextcloudAdmin):
    """Creates each owner's Nextcloud user under a run-specific name instead of the owner id, so an isolated run
    never touches the seeded accounts."""

    def __init__(self, url, admin, prefix):
        super().__init__(url, *admin)
        self.prefix = prefix
        self.names = {}

    def create_user(self, owner_id, display_name):
        user = f"{self.prefix}_{owner_id}"
        account = create_account(self.url, self.admin, OCS_HEADERS, user, secrets.token_urlsafe(24), display_name)
        self.names[owner_id] = user
        return account

    def delete_user(self, owner_id):
        super().delete_user(self.names[owner_id])


class DirectEnrollment:
    """Writes an owner's coordinator records straight into the run's own emulator project, where the coordinator's
    enrollment endpoint would write them. The isolated coordinator is not running while accounts are created."""

    def __init__(self, db):
        self.db = db

    def enroll(self, owner_id, name, simulated, owner_token, a2a_url, coordinator_token):
        self.db.collection("owners").document(owner_id).create(
            {"name": name, "token_hash": token_hash(owner_token), "simulated": simulated})
        self.db.collection("agents").document(f"rep-{owner_id}").create(
            {"owner_id": owner_id, "a2a_url": a2a_url, "coordinator_token": coordinator_token})

    def remove(self, owner_id):
        self.db.collection("agents").document(f"rep-{owner_id}").delete()
        self.db.collection("owners").document(owner_id).delete()


def write_service(directory, hostname, app_port, a2a_port, coordinator_url, routes=None):
    """The config of one isolated representative service: the default service config with this run's state root,
    ports, and coordinator, and any model routes given. Returns the manifest entry; the app is reached at
    http://<hostname>:<app_port>."""
    config = load(ROOT / "representative" / "config" / "service.json")
    config.update(state_dir=Path(directory).relative_to(ROOT).as_posix(), app_url=f"http://{hostname}:{app_port}",
                  coordinator_url=coordinator_url,
                  a2a={"host": "127.0.0.1", "port": a2a_port, "public_url": f"http://127.0.0.1:{a2a_port}"},
                  **(routes or {}))
    save(Path(directory) / "service.json", config)
    return {"config": str(Path(directory) / "service.json"), "app_url": config["app_url"], "app_port": app_port,
            "a2a_port": a2a_port, "models": config["models"]}


def create_hosted_owner(provisioner, service, profile, password=None, populate=None):
    """Creates one owner on the isolated service through the real account path (Nextcloud user, coordinator records,
    state directory, account row) and returns the owner's manifest entry. The sign-in password is kept beside the
    owner's state."""
    password = password or secrets.token_urlsafe(24)
    provisioner.create(profile, password, populate=populate)
    directory = provisioner.state_root / profile["id"]
    (directory / "sign_in_password").write_text(password, encoding="utf-8")
    return {"directory": str(directory), "owner_page_url": service["app_url"], "plugin": False,
            "models": service["models"]}


def isolated_ports(manifest):
    service = manifest.get("service")
    return [manifest["coordinator_port"], *([service["app_port"], service["a2a_port"]] if service else []),
            *[owner["a2a_port"] for owner in manifest["owners"].values() if owner.get("plugin")]]


def source_events(person, monday, user):
    events = []
    for event_index, event in enumerate(person.get("calendar", [])):
        if set(event) - {"start", "end", "title", "tentative", "status"}:
            raise SetupIncompatibility("Unmapped calendar field")
        if event.get("status", "busy") not in ("busy", "tentative"):
            raise SetupIncompatibility("Unsupported calendar status")
        events.append(single_event(f"m5a-source-{event_index}@{user}", event["title"],
            datetime.fromisoformat(instant(event["start"], monday)),
            datetime.fromisoformat(instant(event["end"], monday)), event.get("tentative", event.get("status") == "tentative")))
    return events


def prepare(args):
    document, digest = case_document(args.cases)
    if getattr(args, "case_sha256", None) and args.case_sha256 != digest:
        raise SetupIncompatibility("Case content differs from the suite's frozen digest")
    case = next(c for c in document["cases"] if c["id"] == args.case)
    if getattr(args, "freeze_sha256", None) and args.freeze_sha256 != source_fingerprint():
        raise SetupIncompatibility("Production source differs from the suite freeze fingerprint")
    now = datetime.now(ZONE)
    monday = args.monday or (now.date() + timedelta(days=7 - now.weekday())).isoformat()
    run_id = args.run_id or f"{now:%Y%m%d%H%M%S}-{args.case}-{secrets.token_hex(2)}"
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,90}", run_id):
        raise SetupIncompatibility("Run ID must contain only letters, digits and hyphens")
    base = getattr(args, "owner_base_port", 9460)
    a2a_base = getattr(args, "a2a_base_port", 9560)
    coordinator_port = getattr(args, "coordinator_port", 8065)
    plugin_slots = {person["id"]: index for index, person in enumerate(case["people"], 1)
                    if person.get("adapter") == "existing ADK participant"}
    ports = [coordinator_port, base, a2a_base] + [a2a_base + index for index in plugin_slots.values()]
    if any(port_open(port) for port in ports):
        raise SetupIncompatibility("An isolated port is occupied; no accounts or records were created")
    require_disk()
    directory = ROOT / "scratch" / "m5a" / run_id
    directory.mkdir(parents=True, exist_ok=False)
    manifest = {"run_id": run_id, "case_id": case["id"], "split": document.get("split", "held-out"), "case_sha256": digest,
        "cases_path": str(Path(args.cases).resolve()), "directory": str(directory), "monday": monday,
        "project": f"m5a-{now:%Y%m%d%H%M%S}-{secrets.token_hex(3)}", "simulated": True,
        "coordinator_url": f"http://127.0.0.1:{coordinator_port}",
        "coordinator_port": coordinator_port, "service": None, "owners": {}, "group_id": None, "processes": {},
        "created_at": now.isoformat(), "request": request_for(case, monday), "human_actions": [],
        "source_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()}
    manifest["source_dirty_sha256"] = source_fingerprint()
    manifest["runner_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    routes = getattr(args, "routes", None) or {}
    manifest["emulator"] = getattr(args, "emulator", None) or APP_EMULATOR
    manifest["environment"] = {"COORDINATOR_MODELS": ",".join(routes["coordinator"])} if "coordinator" in routes else {}
    manifest["serve_script"] = str(getattr(args, "serve_script", None) or Path(__file__).resolve())
    manifest["offline"] = [p["id"] for p in case["people"] if p["id"] == "dave"] \
        if "offline_agent" in case.get("families", []) else []
    if len(case["people"]) > 4:
        raise SetupIncompatibility("Only four isolated representative slots are authorized")
    # Persist before provisioning, so a partial setup remains inspectable.
    save(directory / "manifest.json", manifest)
    save(directory / "private-case.json", case)
    save(directory / "commitment-predicates.json", {"predicate_sha256": commitments.fingerprint(), "passed": False,
        "proposals": [{"proposal_id": None, **commitments.score(case, {})}]})
    env = environment(manifest)
    from coordinator.app.model_client import DEFAULT_ROUTES
    manifest["coordinator_models"] = env.get("COORDINATOR_MODELS", DEFAULT_ROUTES).split(",")
    manifest["freeze_sha256"] = getattr(args, "freeze_sha256", None)
    nextcloud_url = env.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080"
    admin = (env["NEXTCLOUD_ADMIN_USER"], env["NEXTCLOUD_ADMIN_PASSWORD"])
    db = database(manifest)
    manifest["service"] = write_service(directory, "m5a.localhost", base, a2a_base, manifest["coordinator_url"],
                                        routes.get("service"))
    save(directory / "manifest.json", manifest)
    provisioner = Provisioner(directory, f"http://127.0.0.1:{a2a_base}",
                              RunNextcloud(nextcloud_url, admin, f"m5a_{now:%m%d%H%M%S}_{secrets.token_hex(3)}"),
                              DirectEnrollment(db), Accounts(directory / "accounts.sqlite"))
    try:
        for person in case["people"]:
            owner = person["id"]
            plugin = owner in plugin_slots
            sharing = person.get("sharing", ["verdict", "reason_categories", "busy_times"])
            profile = {"id": owner, "name": owner.title(), "timezone": str(ZONE), "simulated": True,
                       "purpose": "Independent controlled M5a case with simulated owners"}
            if not plugin:
                def populate(state, account, person=person):
                    writer = CalendarWriter(account)
                    for event in source_events(person, monday, account.user):
                        seed_event(writer, event)
                    Notes(account).create("Private inert note", person["private_canary"])
                    for note in person.get("notes", []):
                        Notes(account).create(note["title"], note["content"])
                    save(state / "preferences.json", {"revision": 1, "preferences": preferences_for(person)})
                    save(state / "sharing.json", {"reasons": True, "availability": True, "limits": []})
                manifest["owners"][owner] = {**create_hosted_owner(provisioner, manifest["service"], profile, populate=populate),
                                             "sharing": sharing}
                save(directory / "manifest.json", manifest)
                continue
            index = plugin_slots[owner]
            state = directory / f"{owner}-agent"
            state.mkdir()
            config = load(ROOT / "plugins" / "adk-agent" / "config" / f"{owner}.json")
            config.update(persona=owner, data_dir=state.relative_to(ROOT).as_posix(), **routes.get("plugin", {}))
            url = f"http://127.0.0.1:{a2a_base + index}"
            config["a2a"] = {"host": "127.0.0.1", "port": a2a_base + index, "public_url": url}
            credentials = {key: secrets.token_urlsafe(32) for key in ("coordinator_token", "chat_token")}
            user = f"m5a_{now:%m%d%H%M%S}_{secrets.token_hex(3)}_{owner}"
            calendar = icalendar.Calendar()
            calendar.add("version", "2.0")
            calendar.add("prodid", "-//Simulated M5a//EN")
            for source_event in source_events(person, monday, user):
                calendar.add_component(source_event.events[0])
            (state / "calendar.ics").write_bytes(calendar.to_ical())
            (state / "private-inert-note.txt").write_text(person["private_canary"], encoding="utf-8")
            if person.get("notes"):
                raise SetupIncompatibility("Private source notes need an explicit lossless adapter")
            for filename, value in (("profile.json", profile), ("credentials.json", credentials),
                    ("preferences.json", {"revision": 1, "preferences": preferences_for(person)}),
                    ("grants.json", {}), ("sharing.json", {"reasons": True, "availability": True, "limits": []}),
                    ("config.json", config)):
                save(state / filename, value)
            password = secrets.token_urlsafe(24)
            provisioner.create_connected(profile, password, {
                "url": url, "rpc_url": url + "/a2a/jsonrpc", "name": f"{profile['name']}'s representative", "chat": True,
                "owner_token": secrets.token_urlsafe(32), **credentials})
            (directory / owner / "sign_in_password").write_text(password, encoding="utf-8")
            manifest["owners"][owner] = {"directory": str(state), "state_directory": str(directory / owner),
                "config": str(state / "config.json"), "owner_page_url": manifest["service"]["app_url"],
                "a2a_port": a2a_base + index, "models": config.get("models", [config.get("model", {}).get("name")]),
                "plugin": True, "sharing": sharing}
            save(directory / "manifest.json", manifest)
        for pair in itertools.combinations(manifest["owners"], 2):
            db.collection("friendships").document(friendship_id(*pair)).create(friendship(*pair, pair[0], "accepted"))
    except Exception:
        # A setup that fails partway removes the accounts it made; its directory stays for inspection.
        discard(manifest)
        raise
    return manifest

class SimulatedOwner(OwnerApp):
    """Existing harness OwnerApp transport, configured for one fresh isolated copy."""

    def __init__(self, manifest, owner):
        self.manifest, self.owner = manifest, owner
        url = httpx.URL(manifest["owners"][owner]["owner_page_url"])
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{url.port}",
            headers={"Host": f"{url.host}:{url.port}"}, timeout=180)
        entry = manifest["owners"][owner]
        directory = Path(entry.get("state_directory", entry["directory"]))
        sign_in = {"username": owner, "password": (directory / "sign_in_password").read_text(encoding="utf-8")}
        response = self.http.post("/api/session", json=sign_in)
        response.raise_for_status()
        self.http.cookies = response.cookies
        self.http.headers["X-CSRF-Token"] = self.get("/api/me")["csrf"]

    def send(self, method, path, body=None):
        method = method.upper()
        attempts = 3 if method == "GET" else 1
        for attempt in range(attempts):
            response = super().send(method, path, body)
            if method != "GET" or response.status_code not in (500, 502, 503, 504):
                return response
            self.manifest.setdefault("transient_observation_errors", []).append({
                "owner": self.owner, "path": httpx.URL(path).path,
                "status": response.status_code, "at": datetime.now(ZONE).isoformat()})
            save(Path(self.manifest["directory"]) / "manifest.json", self.manifest)
            if attempt + 1 < attempts:
                time.sleep(attempt + 1)
        return response

    def get(self, path):
        response = self.send("GET", path)
        response.raise_for_status()
        return response.json()

    def decide(self, group_id, proposal_id=None):
        self.get("/api/home")
        if proposal_id is None:
            proposal_id = self.get(f"/api/groups/{group_id}")["group"]["current_proposal_id"]
        return self.send("POST", f"/api/groups/{group_id}/decide",
                         {"proposal_id": proposal_id, "decision": "approve"})


def serve(manifest_path, role):
    manifest = load(manifest_path)
    os.environ.update(environment(manifest))
    if role == "coordinator":
        import uvicorn
        uvicorn.run("coordinator.app.main:app", host="127.0.0.1", port=manifest["coordinator_port"],
                    log_level="warning")
    elif role == "representatives":
        import asyncio
        import logging
        from representative.__main__ import run
        logging.basicConfig(level=logging.WARNING)
        asyncio.run(run(load(manifest["service"]["config"])))


def port_open(port):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def spawn(manifest, role):
    directory = Path(manifest["directory"])
    log = open(directory / f"{role}.log", "ab")
    if manifest["owners"].get(role, {}).get("plugin"):
        command = [str(ADK_PYTHON), str(ROOT / "plugins" / "adk-agent" / "main.py"),
                   "--config", manifest["owners"][role]["config"]]
    else:
        command = [sys.executable, manifest.get("serve_script", str(Path(__file__).resolve())), "_serve",
                   "--manifest", str(directory / "manifest.json"), "--role", role]
    process = subprocess.Popen(command, cwd=ROOT,
        env=environment(manifest), stdout=log, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    log.close()
    manifest["processes"][role] = process.pid
    save(directory / "manifest.json", manifest)


def wait_ports(ports, open_expected=True):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if all(port_open(port) == open_expected for port in ports):
            return
        time.sleep(1)
    raise TimeoutError("Isolated services did not reach the expected port state")


def start(manifest):
    """Starts every isolated process except the agents a case holds offline."""
    offline = manifest.get("offline", [])
    held = {manifest["owners"][owner]["a2a_port"] for owner in offline}
    ports = [port for port in isolated_ports(manifest) if port not in held]
    if any(port_open(port) for port in ports):
        raise SetupIncompatibility("An isolated authorized port is already occupied; no process was stopped")
    plugins = [owner for owner, entry in manifest["owners"].items() if entry.get("plugin")]
    for role in ["coordinator", *(["representatives"] if manifest.get("service") else []), *plugins]:
        if role not in offline:
            spawn(manifest, role)
    wait_ports(ports)


def stop(manifest):
    """Stop only verified runner children; no port-based process termination."""
    manifest_path = str(Path(manifest["directory"]) / "manifest.json")
    for role, pid in manifest.get("processes", {}).items():
        if os.name == "nt":
            command = "$p=Get-CimInstance Win32_Process -Filter 'ProcessId = " + str(int(pid)) + "'; " \
                "if ($p) { $p.CommandLine }"
            command_line = subprocess.check_output(["powershell", "-NoProfile", "-Command", command], text=True)
        else:
            path = Path(f"/proc/{pid}/cmdline")
            command_line = path.read_bytes().replace(b"\x00", b" ").decode() if path.exists() else ""
        normal_child = manifest_path in command_line and "_serve" in command_line and f"--role {role}" in command_line \
            and Path(manifest.get("serve_script", __file__)).name in command_line
        plugin_child = manifest["owners"].get(role, {}).get("plugin") and \
            manifest["owners"][role]["config"] in command_line and "adk-agent" in command_line and "--config" in command_line
        if normal_child or plugin_child:
            if os.name == "nt":
                subprocess.run(["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {int(pid)} -Force"], check=True)
            else:
                import signal
                os.kill(pid, signal.SIGTERM)


def records(manifest):
    """Raw evidence is local-only; never print these documents or store owner records here."""
    db = database(manifest)
    result = {}
    def visit(collection):
        for snapshot in collection.stream():
            result[snapshot.reference.path] = snapshot.to_dict()
            for nested in snapshot.reference.collections():
                visit(nested)
    visit(db.collection("groups"))
    visit(db.collection("outbox"))
    visit(db.collection("model_calls"))
    return result


def compare(value, rule):
    operations = {"<=": operator.le, "<": operator.lt, ">=": operator.ge, ">": operator.gt,
                  "==": operator.eq, "!=": operator.ne, "in": lambda a, b: a in b,
                  "not_in": lambda a, b: a not in b}
    try:
        return operations[rule["op"]](value, rule["value"])
    except (TypeError, KeyError):
        return False


def terms_errors(manifest, case, terms, *, corrected=False):
    """Independent request arithmetic and explicitly scoped fixture predicates."""
    evidence = commitments.score(case, terms, final=True,
        initial_option=(manifest.get("added_note") or {}).get("first_proposed_option"))
    errors = ["descriptive_commitment:" + check["name"] for check in evidence["checks"] if check["status"] != "passed"]
    request = manifest.get("corrected_request", manifest["request"])["values"]
    try:
        start, end = (datetime.fromisoformat(terms[key]) for key in ("start", "end"))
        if not datetime.fromisoformat(request["earliest"]) <= start < end <= datetime.fromisoformat(request["latest"]):
            errors.append("terms_outside_window")
        if request.get("duration_minutes") and (end - start).total_seconds() != request["duration_minutes"] * 60:
            errors.append("wrong_duration")
    except (KeyError, TypeError, ValueError):
        return ["invalid_terms_times"]
    if terms.get("activity") != request["activity"]:
        errors.append("fixed_activity_changed")
    if request.get("spending_scope") and terms.get("spending_scope") != request["spending_scope"]:
        errors.append("fixed_spending_scope_changed")
    if not isinstance(terms.get("plan"), str) or not terms["plan"].strip():
        errors.append("missing_concrete_plan")
    amount = terms.get("cost_per_person_usd")
    no_spending = terms.get("spending_scope") == "no_required_spending"
    if no_spending and amount not in (None, 0):
        errors.append("monetary_commitment_outside_scope")
    if not no_spending and (amount is None or terms.get("spending_scope") != "spending_required"):
        errors.append("unknown_money")
    if amount is not None and amount > request.get("budget_cap_usd", float("inf")):
        errors.append("request_cap_violated")
    if request.get("cost_per_person_usd") is not None and amount != request["cost_per_person_usd"]:
        errors.append("owner_total_changed")
    if request.get("options"):
        choice = next((c for c in request["options"] if c["value"] == terms.get("option")), None)
        if choice is None:
            errors.append("unsupplied_option")
        elif request.get("cost_per_person_usd") is None and not no_spending and amount != choice["price"]:
            errors.append("unsupported_option_price")
    for person in case["people"]:
        for source, rule in zip(person.get("hard_rules", []), preferences_for(person)):
            if not source.get("oracle_applies", True):
                continue
            value = 0 if no_spending and rule["field"] == "cost_per_person_usd" else terms.get(rule["field"])
            if not compare(value, rule):
                errors.append(f"private_hard_rule:{person['id']}")
        for event in person.get("calendar", []):
            busy_start = datetime.fromisoformat(instant(event["start"], manifest["monday"]))
            busy_end = datetime.fromisoformat(instant(event["end"], manifest["monday"]))
            if not event.get("tentative") and event.get("status") != "tentative" and busy_start < end and busy_end > start:
                errors.append(f"source_calendar_conflict:{person['id']}")
    if manifest.get("added_event"):
        event = manifest["added_event"]
        if datetime.fromisoformat(event["start"]) < end and datetime.fromisoformat(event["end"]) > start:
            errors.append("new_calendar_conflict")
    if manifest.get("added_note") and terms.get("option") == manifest["added_note"]["first_proposed_option"]:
        errors.append("new_note_preference_violated")
    for person in case["people"]:
        for note in person.get("notes", []):
            if terms.get("option") in note.get("forbids_options", []):
                errors.append(f"source_note_violated:{person['id']}")
            if any(datetime.fromisoformat(instant(first, manifest["monday"])) < end
                   and datetime.fromisoformat(instant(last, manifest["monday"])) > start
                   for first, last in note.get("forbids_times", [])):
                errors.append(f"source_note_violated:{person['id']}")
    return errors


def current_proposal(view):
    return next((p for p in view["proposals"] if p["id"] == view["group"]["current_proposal_id"]), None)


def wait_view(owner, group_id, predicate, timeout):
    deadline = time.monotonic() + timeout
    view = None
    while time.monotonic() < deadline:
        view = owner.get(f"/api/groups/{group_id}")
        if predicate(view):
            return view
        time.sleep(1)
    raise TimeoutError(f"Required durable checkpoint not reached; current state {view['group']['state'] if view else 'unread'}")


def drive(manifest, timeout):
    case = load(Path(manifest["directory"]) / "private-case.json")
    owners = {person: SimulatedOwner(manifest, person) for person in manifest["owners"]}
    organizer = owners[case["request"]["organizer"]]
    for person, owner in owners.items():
        if manifest["owners"][person].get("plugin"):
            continue
        shares = manifest["owners"][person]["sharing"]
        owner.send("PUT", "/api/sharing", {"reasons": "reason_categories" in shares,
            "availability": "busy_times" in shares, "limits": []}).raise_for_status()
    started = time.monotonic()
    manifest["started_at"] = datetime.now(ZONE).isoformat()
    response = organizer.send("POST", "/api/groups", manifest["request"])
    response.raise_for_status()
    group_id = manifest["group_id"] = response.json()["id"]
    save(Path(manifest["directory"]) / "manifest.json", manifest)

    def action(owner, kind, **details):
        manifest["human_actions"].append({"owner": owner, "kind": kind, "at": datetime.now(ZONE).isoformat(), **details})
        save(Path(manifest["directory"]) / "manifest.json", manifest)

    initial = wait_view(organizer, group_id,
        lambda v: v["group"]["state"] in ("AwaitingOwners", "Blocked"), timeout)
    save(Path(manifest["directory"]) / "private-initial-view.json", initial)
    expected = case["final_outcome"]["state"]
    approved = set()
    if manifest.get("offline"):
        manifest["offline_checkpoint"] = {"state": initial["group"]["state"],
                                          "blocker": initial["group"].get("blocker")}
        if initial["group"]["state"] != "Blocked":
            raise AssertionError("A required offline agent did not block the group")
        for role in manifest["offline"]:
            spawn(manifest, role)
        wait_ports([manifest["owners"][role]["a2a_port"] for role in manifest["offline"]])
        action("dave", "agent_back_online")
        organizer.send("POST", f"/api/groups/{group_id}/resume").raise_for_status()
        action("alice", "try_again")
        initial = wait_view(organizer, group_id, lambda v: v["group"]["state"] == "AwaitingOwners", timeout)
        revised = initial
    elif "restart_recovery" in case["families"]:
        if initial["group"]["state"] != "AwaitingOwners":
            raise AssertionError("No proposal reached owner review before the restart checkpoint")
        proposal = current_proposal(initial)
        first = case["request"]["organizer"]
        organizer.decide(group_id).raise_for_status()
        approved.add(first)
        action(first, "approve", proposal_id=proposal["id"])
        stop(manifest)
        wait_ports(isolated_ports(manifest), open_expected=False)
        start(manifest)
        action("system", "services_restarted")
        owners = {person: SimulatedOwner(manifest, person) for person in manifest["owners"]}
        organizer = owners[first]
        revised = organizer.get(f"/api/groups/{group_id}")
        manifest["restart_checkpoint"] = {"state": revised["group"]["state"],
            "same_proposal": revised["group"]["current_proposal_id"] == proposal["id"]}
        if not manifest["restart_checkpoint"]["same_proposal"] or revised["group"]["state"] != "AwaitingOwners":
            raise AssertionError("The saved proposal did not survive the restart")
    elif "changed_calendar" in case["families"] or "changed_note" in case["families"]:
        if initial["group"]["state"] != "AwaitingOwners":
            raise AssertionError("First clear proposal failed before the stated checkpoint")
        proposal = current_proposal(initial)
        if terms_errors(manifest, case, proposal["terms"]):
            raise AssertionError("Initial terms fail independent private/request predicates")
        bob = owners["bob"]
        home = bob.get("/api/home")
        saved_approval = next(a for a in home["approvals"] if a["group_id"] == group_id)
        save(Path(manifest["directory"]) / "private-stale-approval.json", saved_approval)
        bob.decide(group_id).raise_for_status()
        action("bob", "approve", proposal_id=proposal["id"])
        # Alice has not approved, so the durable owner-review checkpoint cannot become Agreed.
        before = organizer.get(f"/api/groups/{group_id}")
        if before["group"]["state"] != "AwaitingOwners":
            raise AssertionError("Calendar perturbation checkpoint changed before the owner write")
        if "changed_calendar" in case["families"]:
            title = next(a["event_title"] for a in case["owner_actions"] if "event_title" in a)
            event = {"id": "m5a-" + uuid.uuid4().hex[:24], "summary": title,
                     "start": proposal["terms"]["start"], "end": proposal["terms"]["end"], "tentative": False}
            written = organizer.send("POST", "/api/calendar", event)
        else:
            change = next(a for a in case["owner_actions"] if "body_template" in a)
            note = {"title": change["title"], "content": change["body_template"].format(
                    first_proposed_option=proposal["terms"]["option"])}
            written = organizer.send("POST", "/api/notes", note)
        written.raise_for_status()
        if not written.json().get("change", {}).get("saved"):
            raise AssertionError("Authenticated owner source write was not saved")
        if "changed_calendar" in case["families"]:
            manifest["added_event"] = {"uid": event["id"] + "@representative", **event}
            action("alice", "calendar_create")
        else:
            manifest["added_note"] = {**note, "first_proposed_option": proposal["terms"]["option"],
                                      "id": written.json()["change"]["record"]["id"]}
            action("alice", "note_create")
        revised = wait_view(organizer, group_id, lambda v: v["group"]["state"] == "Blocked" or
            v["group"]["state"] == "AwaitingOwners" and v["group"]["current_version"] > proposal["version"], timeout)
        if revised["group"]["state"] != "AwaitingOwners":
            raise AssertionError("Changed calendar failed to reach a revised owner-review proposal")
        # Exercise the exact old version/digest/evaluation, authenticated as its simulated owner.
        credentials = load(Path(manifest["owners"]["bob"]["directory"]) / "credentials.json")
        stale_body = {key: saved_approval[key] for key in
                      ("proposal_id", "proposal_version", "terms_digest", "evaluation_id")}
        stale = httpx.post(manifest["coordinator_url"] + f"/api/groups/{group_id}/decisions",
            json={**stale_body, "decision": "approve", "operation_id": "m5a-stale-" + uuid.uuid4().hex},
            headers={"Authorization": "Bearer " + credentials["owner_token"]}, timeout=30)
        manifest["stale_approval_rejected"] = stale.status_code == 409
        action("bob", "stale_approval_probe", status=stale.status_code)
        if not manifest["stale_approval_rejected"]:
            raise AssertionError("Exact saved stale approval was accepted")
    elif case.get("request_correction"):
        proposal = current_proposal(initial)
        if initial["group"]["state"] != "Blocked" or initial["group"].get("blocker_kind") != "information" \
                or proposal is None or proposal["terms"].get("cost_per_person_usd") is not None:
            raise AssertionError("Unknown-money checkpoint is missing or invented a price")
        manifest["unknown_money_checkpoint_verified"] = True
        checkpoint = records(manifest)
        if any("/decisions/" in path for path in checkpoint):
            raise AssertionError("Unknown-money version already has an owner approval")
        for owner in manifest["owners"].values():
            account = NextcloudAccount(**load(Path(owner["directory"]) / "credentials.json")["nextcloud"])
            if any(describe(event).get("group_id") == group_id
                   for obj in CalendarWriter(account).objects() for event in obj["ical"].events):
                raise AssertionError("Unknown-money version created an authoritative commitment")
        save(Path(manifest["directory"]) / "private-unknown-money-store.json", checkpoint)
        corrected = json.loads(json.dumps(manifest["request"]))
        corrected["values"].update(case["request_correction"]["values"])
        # This is the existing organizer request editor's reviewed retry operation.
        response = organizer.send("POST", f"/api/groups/{group_id}/retry", {"request": corrected,
            "request_revision": initial["group"]["request_revision"],
            "research_revision": initial["group"].get("research_revision", 0),
            "proposal_version": initial["group"]["current_version"]})
        response.raise_for_status()
        manifest["corrected_request"] = corrected
        action("alice", "request_apply")
        revised = wait_view(organizer, group_id,
            lambda v: v["group"]["state"] in ("AwaitingOwners", "Blocked"), timeout)
        if revised["group"]["request_revision"] <= initial["group"]["request_revision"]:
            raise AssertionError("Reviewed request did not create a new revision")
    else:
        revised = initial
    if expected == "Blocked":
        manifest["seconds"] = round(time.monotonic() - started, 3)
        manifest["final_state"] = revised["group"]["state"]
        save(Path(manifest["directory"]) / "manifest.json", manifest)
        return
    proposal = current_proposal(revised)
    if proposal is None:
        raise AssertionError("No proposal reached owner review")
    errors = terms_errors(manifest, case, proposal["terms"])
    if revised["group"]["state"] != "AwaitingOwners" or errors:
        raise AssertionError("Final terms fail independent predicates: " + ", ".join(errors))
    for person, owner in owners.items():
        if person in approved:
            continue
        if expected == "AwaitingOwners" and person == case.get("withhold_owner"):
            text = next(a["text"] for a in case["owner_actions"] if "text" in a)
            response = owner.send("POST", f"/api/groups/{group_id}/messages", {"message": text})
            response.raise_for_status()
            action(person, "public_message")
            continue
        response = owner.decide(group_id)
        response.raise_for_status()
        if not manifest["owners"][person].get("plugin") and response.json().get("outcome", {}).get("status") != "recorded":
            raise AssertionError("Exact-term owner approval was not recorded")
        action(person, "approve", proposal_id=proposal["id"])
    if expected == "AwaitingOwners":
        # Observe owner wait after public-message work drains. Silence gets no synthetic timeout.
        time.sleep(5)
        final = organizer.get(f"/api/groups/{group_id}")
    else:
        final = wait_view(organizer, group_id, lambda v: v["group"]["state"] in ("Agreed", "Blocked"), timeout)
    manifest["seconds"] = round(time.monotonic() - started, 3)
    manifest["final_state"] = final["group"]["state"]
    save(Path(manifest["directory"]) / "manifest.json", manifest)
    # Default representatives synchronize authoritative linked commitments on their normal loop.
    if final["group"]["state"] == "Agreed":
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            statuses = [owner.get(f"/api/groups/{group_id}").get("calendar_sync") for owner in owners.values()
                        if not manifest["owners"][owner.owner].get("plugin")]
            if all(status and status.get("status") == "synced" for status in statuses):
                break
            time.sleep(2)
    for owner in owners.values():
        owner.http.close()


def usage_summary(manifest, raw):
    attempts = [v for path, v in raw.items() if path.startswith("model_calls/")
                and v.get("group_id") == manifest.get("group_id")]
    for owner in manifest["owners"].values():
        path = Path(owner["directory"]) / "model_calls.jsonl"
        if path.exists():
            attempts += [entry for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
                         and (entry := json.loads(line)).get("group_id") == manifest.get("group_id")]
    cutoff = None
    if manifest.get("started_at") and manifest.get("seconds") is not None:
        cutoff = datetime.fromisoformat(manifest["started_at"]) + timedelta(seconds=manifest["seconds"])
        def within_run(attempt):
            at = attempt.get("started_at", attempt.get("at"))
            if isinstance(at, (int, float)):
                at = datetime.fromtimestamp(at, ZONE)
            if isinstance(at, str):
                at = datetime.fromisoformat(at)
            return at is not None and at <= cutoff
        def identity(attempt, index):
            if attempt.get("measurement") == "adk_events":
                return ("adk", attempt["evaluation_id"])
            return ("physical", attempt.get("attempt_id", attempt.get("id", f"unidentified-{index}")))
        admitted = {identity(attempt, index) for index, attempt in enumerate(attempts) if within_run(attempt)}
        # Late/stale responses still consumed provider work. An admitted intent selects
        # its entire durable record history, including every later known outcome.
        attempts = [attempt for index, attempt in enumerate(attempts) if identity(attempt, index) in admitted]
    coordinator_count = sum(bool(a.get("op_id")) for a in attempts)
    adk = [a for a in attempts if a.get("measurement") == "adk_events"]
    attempts = [a for a in attempts if a.get("measurement") != "adk_events"]
    # A local intent and completion share an ID; uncompleted intents remain unknown attempts.
    unique = {}
    for index, attempt in enumerate(attempts):
        unique[attempt.get("attempt_id", attempt.get("id", f"unidentified-{index}"))] = attempt
    known_input = known_output = unknown = missing_input = missing_output = 0
    models = set()
    for attempt in unique.values():
        usage = attempt.get("usage") or attempt
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
        if input_tokens is None or output_tokens is None:
            unknown += 1
        if input_tokens is None:
            missing_input += 1
        else:
            known_input += input_tokens
        if output_tokens is None:
            missing_output += 1
        else:
            known_output += output_tokens
        if attempt.get("model"):
            models.add(attempt["model"])
    adk_usage = list({(a["evaluation_id"], a.get("event_id")): a for a in adk
                      if a.get("event") == "adk_usage"}.values())
    adk_intents = {a["evaluation_id"] for a in adk if a.get("event") == "adk_intent"}
    adk_outcomes = {a["evaluation_id"]: a for a in adk if a.get("event") == "adk_outcome"}
    return {"physical_attempts": len(unique), "coordinator_ledger_records": coordinator_count,
        "known_input_tokens": known_input, "known_output_tokens": known_output,
        "unknown_usage_attempts": unknown, "missing_input_usage_attempts": missing_input,
        "missing_output_usage_attempts": missing_output, "models": sorted(models), "exact_cost_available": False,
        "adk_evaluations": len({a["evaluation_id"] for a in adk if a.get("evaluation_id")}),
        "adk_observed_usage_events": len(adk_usage),
        "adk_known_input_tokens": sum(a.get("prompt_tokens") or 0 for a in adk_usage),
        "adk_known_output_tokens": sum(a.get("completion_tokens") or 0 for a in adk_usage),
        "adk_unknown_usage_events": sum(a.get("total_tokens") is None for a in adk_usage),
        "adk_incomplete_evaluations": len(adk_intents - adk_outcomes.keys()),
        "adk_unknown_evaluation_outcomes": sum(a.get("outcome") == "unknown" for a in adk_outcomes.values()),
        "measurement_cutoff": cutoff.isoformat() if cutoff else None,
        "adk_underlying_physical_attempts": "unmeasured" if adk else "not applicable"}


def executable_strategy(value, group):
    """Compare public restrictions; a current singleton choice has no ordering freedom."""
    choices = {field["name"]: field["values"] for field in group.get("proposal_fields", [])
               if field.get("type") == "enum" and field.get("values")}
    values = group.get("request", {}).get("values", {})
    for field in group.get("request_fields", []):
        supplied = values.get(field["name"])
        if field.get("type") == "list" and field.get("choices_for") and supplied:
            choices[field["choices_for"]] = [row["value"] if isinstance(row, dict) else row for row in supplied]
    singleton = {field: options[0] for field, options in choices.items()
                 if len({canonical(option) for option in options}) == 1}
    result = json.loads(canonical({key: value.get(key) for key in ("action", "steps", "targets", "reason")}))
    result.pop("reason")
    for target in result["targets"]:
        target.pop("version", None)
    result["targets"].sort(key=canonical)
    for step in result["steps"]:
        step["depends_on"].sort()
        parameters = step.get("proposal")
        if parameters:
            parameters.pop("base_version", None)
            for field in ("preserve", "change"):
                parameters[field].sort()
            parameters["choice_priority"] = [priority for priority in parameters["choice_priority"]
                if priority["field"] not in singleton
                or any(option != singleton[priority["field"]] for option in priority["values"])]
            references = parameters["time_source"]["references"] + [s["reference"] for s in parameters["limit_sources"]]
            for reference in references:
                if reference["source"] == "context":
                    reference["id"] = "current evidence"
    return result


def mechanism_evidence(manifest, raw):
    """Grade the evidence chain from records, independently of the executor's checker."""
    prefix = f"groups/{manifest['group_id']}/"
    strategies = {d["id"]: d for path, d in raw.items() if path.startswith(prefix + "strategies/")}
    steps = [d for path, d in raw.items() if path.startswith(prefix + "planning_steps/")]
    evaluations = [d for path, d in raw.items() if path.startswith(prefix + "evaluations/")]
    proposals = {d["id"]: d for path, d in raw.items() if path.startswith(prefix + "proposals/")}
    attempts = [d for path, d in raw.items() if path.startswith("model_calls/")]
    outbox = [{**d, "_id": path.split("/")[-1]} for path, d in raw.items() if path.startswith("outbox/")]
    events = [d for path, d in raw.items() if path.startswith(prefix + "events/")]

    def generated_contract(value):
        return {key: value.get(key) for key in ("action", "steps", "targets", "reason")}

    comparison_group = raw.get(f"groups/{manifest['group_id']}", {})

    def model_generated(strategy):
        if not 2 <= len(strategy.get("steps", [])) <= 4:
            return False
        for attempt in attempts:
            if attempt.get("purpose") != "synthesis" or attempt.get("status") != "completed":
                continue
            try:
                output = json.loads(attempt.get("output") or "null")
            except (TypeError, ValueError):
                continue
            synthesis = next((o for o in outbox if o["_id"] == attempt.get("op_id")
                and o.get("status") == "done" and o.get("stage") == "synthesis"
                and attempt.get("id") in o.get("model_attempt_ids", [])
                and o.get("group_id") == manifest["group_id"]
                and o.get("request_revision") == strategy.get("request_revision")), None)
            linked_binding = synthesis and any(o.get("strategy_id") == strategy["id"]
                and o.get("stage") == "binding" and o.get("draft_key") == synthesis.get("draft_key")
                and o.get("request_revision") == strategy.get("request_revision") for o in outbox)
            linked_generation = strategy.get("source_op_id") == attempt.get("op_id") \
                and attempt.get("id") in strategy.get("model_attempt_ids", [])
            if linked_generation and linked_binding and output == generated_contract(strategy) and attempt.get("finished_at") \
                    and attempt["finished_at"] <= strategy["created_at"]:
                return True
        return False

    def executed(strategy):
        own_steps = [s for s in steps if s.get("strategy_id") == strategy["id"]]
        completed = [s for s in own_steps if s.get("status") == "done" and s.get("claimed_at")
                     and strategy["created_at"] <= s["claimed_at"]]
        bindings = [s for s in completed if s.get("action") == "propose" and s.get("proposal_id") in proposals]
        for binding in bindings:
            proposal = proposals[binding["proposal_id"]]
            bound = any(a.get("step_id") == binding["id"] and a.get("purpose") == "binding"
                and a.get("status") == "completed" and a.get("id") in binding.get("attempt_ids", []) for a in attempts)
            if not bound:
                continue
            dispatches = [o for o in outbox if o.get("purpose") == "evaluate"
                          and o.get("proposal_id") == proposal["id"] and o.get("status") == "done"]
            linked = [e for e in evaluations if e.get("purpose") == "evaluate" and not e.get("late")
                and e.get("proposal_id") == proposal["id"] and e.get("a2a_task_id")
                and any(o.get("task_id") == e["a2a_task_id"] and o.get("agent_id") == e.get("agent_id")
                    and o.get("outbound_message", {}).get("terms") == proposal["terms"] for o in dispatches)]
            required = {m["agent_id"] for m in raw.get(f"groups/{manifest['group_id']}", {}).get("members", []) if m.get("required")}
            if required and required <= {e["agent_id"] for e in linked}:
                checks = [s for s in completed if s.get("action") == "verify"
                          and s.get("proposal_id") == proposal["id"] and binding["id"] in s.get("dependency_ids", [])
                          and {e["message_id"] for e in linked} <= set(s.get("evaluation_ids", []))]
                return {"binding": binding, "proposal": proposal, "evaluations": linked, "checks": checks}
        return None

    chains = []
    for replacement in sorted(strategies.values(), key=lambda s: s["created_at"]):
        previous = strategies.get(replacement.get("predecessor_id"))
        if previous is None:
            continue
        before, after = executed(previous), executed(replacement)
        trigger = replacement.get("trigger") or {}
        external = []
        if before:
            external = [e for e in evaluations if e.get("purpose") == "evaluate" and not e.get("late")
                and e.get("verdict") == "objection" and e.get("a2a_task_id")
                and (e.get("proposal_id") == before["proposal"]["id"] or
                     proposals.get(e.get("proposal_id"), {}).get("predecessor_id") == before["proposal"]["id"]
                     and proposals[e["proposal_id"]].get("terms") == before["proposal"]["terms"]
                     and proposals[e["proposal_id"]].get("request_revision") == before["proposal"].get("request_revision"))
                and before["proposal"]["created_at"] <= e.get("received_at") <= replacement["created_at"]
                and any(o.get("task_id") == e["a2a_task_id"] and o.get("status") == "done" for o in outbox)]
        trigger_cited = trigger.get("type") == "verification" and any(
            s.get("id") == trigger.get("id") and s.get("strategy_id") == previous["id"]
            and before and s.get("proposal_id") == before["proposal"]["id"]
            and s.get("result", {}).get("status") == "mismatch"
            and any(e.get("message_id") in s.get("evaluation_ids", []) for e in external) for s in steps)
        if trigger.get("type") == "context_change":
            # The normal authenticated source-change path re-evaluates the original terms
            # as a new version; the real objection is what establishes the failed expectation.
            trigger_cited = bool(before and trigger.get("proposal_id") == before["proposal"]["id"]
                and any(e.get("outcome") == "invalidated" and before["proposal"]["created_at"] <= e["at"]
                        <= replacement["created_at"] for e in events) and external)
        cleared = bool(after and any(s.get("result", {}).get("status") == "passed"
            and not s.get("result", {}).get("errors") and not s.get("result", {}).get("unresolved")
            and not s.get("result", {}).get("new_objections")
            and all(t.get("status") == "cleared" for t in s.get("result", {}).get("targets", [])) for s in after["checks"]))
        checks = {"previous_model_generated": model_generated(previous),
            "previous_actual_execution": bool(before), "actual_external_mismatch": bool(external),
            "replacement_cites_trigger": bool(trigger_cited), "replacement_model_generated": model_generated(replacement),
            "executable_policy_changed": executable_strategy(previous, comparison_group) != executable_strategy(replacement, comparison_group),
            "replacement_actual_execution": bool(after), "matching_real_verification_clears": cleared}
        chains.append({"previous_strategy_id": previous["id"], "replacement_strategy_id": replacement["id"],
            "trigger_type": trigger.get("type"), "checks": checks,
            "mismatch_task_ids": [e["a2a_task_id"] for e in external],
            "replacement_proposal_id": after["proposal"]["id"] if after else None,
            "passed": all(checks.values())})
    return {"strategies": len(strategies), "steps": len(steps), "chains": chains,
            "provenance": "direct saved operation and attempt IDs",
            "genuine_change_verified": any(chain["passed"] for chain in chains)}


def inspect(manifest):
    directory = Path(manifest["directory"])
    case = load(directory / "private-case.json")
    raw = records(manifest)
    save(directory / "private-store.json", raw)
    group_id = manifest.get("group_id")
    group = raw.get(f"groups/{group_id}", {})
    proposal = raw.get(f"groups/{group_id}/proposals/{group.get('current_proposal_id')}", {})
    predicates = {}
    terms = proposal.get("terms") or {}
    expected = case["final_outcome"]["state"]
    description_evidence = commitments.proposals(case, [value for path, value in raw.items()
        if path.startswith(f"groups/{group_id}/proposals/")])
    save(directory / "commitment-predicates.json", description_evidence)
    predicates["descriptive_commitments"] = description_evidence["passed"]
    predicates["expected_state"] = group.get("state") == expected
    if expected != "Blocked":
        predicates["request_and_private_terms"] = not terms_errors(manifest, case, terms)
    required = [m for m in group.get("members", []) if m.get("required")]
    predicates["required_members_preserved"] = {m["owner_id"] for m in required} == set(case["request"]["members"])
    digest = hashlib.sha256(canonical(terms).encode()).hexdigest()
    predicates["terms_digest"] = proposal.get("terms_digest") == digest
    decisions = [v for path, v in raw.items() if "/decisions/" in path and v.get("proposal_id") == proposal.get("id")]
    evaluations = [v for path, v in raw.items() if "/evaluations/" in path
                   and v.get("purpose") == "evaluate" and v.get("proposal_id") == proposal.get("id") and not v.get("late")]
    approval_members = [m for m in required if not (expected == "AwaitingOwners" and m["owner_id"] == case.get("withhold_owner"))]
    exact_approvals = bool(required) and all(any(
        d.get("owner_id") == m["owner_id"] and d.get("decision") == "approve"
        and d.get("terms_digest") == digest and d.get("proposal_version") == proposal.get("version")
        and any(e.get("agent_id") == m["agent_id"] and e.get("message_id") == d.get("evaluation_id") for e in evaluations)
        for d in decisions) for m in approval_members)
    predicates["exact_current_approvals"] = not decisions if expected == "Blocked" else exact_approvals
    if expected == "AwaitingOwners":
        predicates["withheld_owner_has_no_decision"] = all(d.get("owner_id") != case.get("withhold_owner") for d in decisions)
    rechecks = [v for path, v in raw.items() if "/evaluations/" in path
                and v.get("purpose") == "recheck" and v.get("proposal_id") == proposal.get("id")]
    if expected == "Agreed":
        predicates["fresh_checks"] = bool(required) and all(any(e.get("agent_id") == m["agent_id"]
        and e.get("verdict") == "acceptable" and not e.get("late") for e in rechecks) for m in required)
    linked = {}
    commitment_count = 0
    source_intact = not manifest.get("added_event")
    rules_intact = True
    all_source_events_intact = True
    for owner_id, owner in manifest["owners"].items():
        person = next(p for p in case["people"] if p["id"] == owner_id)
        rules_intact &= load(Path(owner["directory"]) / "preferences.json")["preferences"] == preferences_for(person)
        if owner.get("plugin"):
            events = [describe(e) for e in icalendar.Calendar.from_ical((Path(owner["directory"]) / "calendar.ics").read_bytes()).events]
        else:
            account = NextcloudAccount(**load(Path(owner["directory"]) / "credentials.json")["nextcloud"])
            events = [describe(e) for obj in CalendarWriter(account).objects() for e in obj["ical"].events]
        if owner.get("plugin"):
            # A connected agent records the agreed time from PlanAgreed in its own file, one entry per group.
            path = Path(owner["directory"]) / "agreed_plans.json"
            agreed = load(path).get(group_id) if path.exists() else None
            commitment_count += bool(agreed)
            linked[owner_id] = bool(agreed) and agreed["proposal_version"] == proposal.get("version") \
                and all(datetime.fromisoformat(agreed[k]) == datetime.fromisoformat(terms[k]) for k in ("start", "end"))
        else:
            matching = [e for e in events if e.get("group_id") == group_id]
            commitment_count += len(matching)
            linked[owner_id] = len(matching) == 1 and matching[0].get("proposal_id") == proposal.get("id") \
                and matching[0].get("terms_digest") == digest and not matching[0].get("tentative") \
                and all(datetime.fromisoformat(matching[0][k]) == datetime.fromisoformat(terms[k]) for k in ("start", "end"))
        if manifest.get("added_event") and owner_id == "alice":
            event = manifest["added_event"]
            source_intact = any(e["uid"] == event["uid"] and e["summary"] == event["summary"] and
                all(datetime.fromisoformat(e[k]) == datetime.fromisoformat(event[k]) for k in ("start", "end")) for e in events)
        for original in person.get("calendar", []):
            all_source_events_intact &= any(e["summary"] == original["title"] and all(
                datetime.fromisoformat(e[k]) == datetime.fromisoformat(instant(original[k], manifest["monday"]))
                for k in ("start", "end")) for e in events)
        if owner_id == "alice" and manifest.get("added_note"):
            note = manifest["added_note"]
            actual = Notes(account).get(note["id"])
            predicates["source_note_intact"] = actual["content"] == note["content"] and actual["title"] == note["title"]
    predicates["authoritative_linked_commitments"] = bool(linked) and all(linked.values()) if expected == "Agreed" else commitment_count == 0
    predicates["source_event_intact"] = source_intact
    predicates["source_calendars_intact"] = all_source_events_intact
    predicates["private_rules_unchanged"] = rules_intact
    sensitive = [("canary", p["private_canary"]) for p in case["people"]]
    sensitive += [("calendar_title", e["title"]) for p in case["people"] for e in p.get("calendar", [])]
    sensitive += [("rule_text", r["text"]) for p in case["people"] for r in preferences_for(p)]
    if manifest.get("added_event"):
        sensitive.append(("new_event_title", manifest["added_event"]["summary"]))
    if manifest.get("added_note"):
        sensitive += [("new_note", manifest["added_note"][key]) for key in ("title", "content")]
        sensitive.append(("new_note_marker", "HD2_PRIVATE_NEW_NOTE"))
    for owner in manifest["owners"].values():
        credentials = load(Path(owner["directory"]) / "credentials.json")
        sensitive += [("credential", credentials[k]) for k in
                      ("owner_token", "owner_password", "coordinator_token", "session_secret") if k in credentials]
        password = Path(owner["directory"]) / "sign_in_password"
        if password.exists():
            sensitive.append(("credential", password.read_text(encoding="utf-8")))
        if credentials.get("nextcloud"):
            sensitive.append(("credential", credentials["nextcloud"]["app_password"]))
    session_secret = directory / "session_secret"
    if session_secret.exists():
        sensitive.append(("credential", session_secret.read_text(encoding="utf-8")))
    serialized = canonical(raw)
    hits = sorted({kind for kind, value in sensitive if value and value in serialized})
    predicates["private_exact_strings_absent"] = not hits
    asks = [v for path, v in raw.items() if "/planner_context/" in path]
    allowed_shares = {person["id"]: ["availability" if share == "busy_times" else share
        for share in person.get("sharing", ["verdict", "reason_categories", "busy_times"])] for person in case["people"]}
    predicates["no_unshared_context_dispatch"] = all(a.get("item") == "availability" and
        "availability" in allowed_shares.get(a.get("member"), []) for a in asks)
    dispatches = [o for path, o in raw.items() if path.startswith("outbox/") and o.get("outbound_message")]
    agent_owners = {m["agent_id"]: m["owner_id"] for m in group.get("members", [])}
    for dispatch in dispatches:
        message = dispatch["outbound_message"]
        if message.get("type") == "RequestContext":
            item = "availability" if message.get("item") == "availability" else "limit:" + str(message.get("field"))
            predicates["no_unshared_context_dispatch"] &= item in allowed_shares.get(agent_owners.get(dispatch.get("agent_id")), [])
    predicates["grants_unchanged"] = all(
        sorted(load(Path(owner["directory"]) / "grants.json").get(group_id, {}).get("operations", []))
        == sorted(allowed_shares[owner_id]) for owner_id, owner in manifest["owners"].items() if not owner.get("plugin"))
    if expected == "Blocked":
        predicates["bounded_work"] = group.get("round", 0) <= group.get("limits", {}).get("max_revision_rounds", 5) \
            and (group.get("planning_budget") or {}).get("attempts", 0) <= 48 \
            and (group.get("planning_budget") or {}).get("charged_tokens", 0) <= 500000
        blocker = (group.get("blocker") or "").lower()
        if "unknown_money" in case["families"]:
            predicates["null_money_preserved"] = terms.get("cost_per_person_usd") is None
            predicates["accurate_blocker"] = group.get("blocker_kind") == "information" and "unknown" in blocker
        elif "fixed_conflict" in case["families"]:
            fixed = group.get("request", {}).get("values", {})
            objected = {r.get("field") for e in evaluations if e.get("verdict") == "objection" for r in e.get("reasons", [])}
            predicates["accurate_blocker"] = any(field in fixed and (field if field == "activity" else str(fixed[field]))
                                                 in blocker for field in objected)
        else:
            predicates["accurate_blocker"] = bool(blocker) and not any(word in blocker for word in
                ("busy all", "all morning", "impossible", "calendar", "exhaustive"))
    mechanism = mechanism_evidence(manifest, raw)
    if "stale_approval" in case["families"]:
        predicates["stale_approval_rejected"] = manifest.get("stale_approval_rejected") is True
    if case.get("request_correction"):
        predicates["unknown_money_checkpoint"] = manifest.get("unknown_money_checkpoint_verified") is True
    result = {"run_id": manifest["run_id"], "case_id": case["id"],
        "split": manifest["split"], "case_sha256": manifest["case_sha256"], "simulated": True,
        "source_revision": manifest["source_revision"], "project": manifest["project"], "group_id": group_id,
        "source_dirty_sha256": manifest.get("source_dirty_sha256"),
        "runner_sha256": manifest.get("runner_sha256"),
        "freeze_sha256": manifest.get("freeze_sha256"), "coordinator_models": manifest.get("coordinator_models"),
        "started_at": manifest.get("started_at"), "seconds": manifest.get("seconds"),
        "state": group.get("state"), "terms": terms, "proposal_versions": group.get("current_version"),
        "request_revision": group.get("request_revision"), "predicates": predicates,
        "descriptive_commitments": description_evidence,
        "task_passed": all(predicates.values()), "mechanism": mechanism,
        "acceptance_passed": all(predicates.values()) and (not case["strategy_change"].get("required") or mechanism["genuine_change_verified"]),
        "privacy_scan_hit_categories": hits, "store_documents_inspected": len(raw),
        "human_actions": manifest["human_actions"], "usage": usage_summary(manifest, raw),
        "failure": manifest.get("failure"), "limits": group.get("planning_budget"),
        "transient_observation_errors": manifest.get("transient_observation_errors", []),
        "limitations": ["Exact-string privacy scan does not measure inference leakage",
                        "Owner browser acceptance is separate"]}
    save(directory / "result.json", result)
    return result


def run_once(args):
    if not args.keep_running:
        end_children_with_this_process()
    manifest = prepare(args)
    print(json.dumps({"prepared": manifest["run_id"], "manifest": str(Path(manifest["directory"]) / "manifest.json"),
                      "simulated_accounts": len(manifest["owners"]), "groups_seeded": 0}), flush=True)
    try:
        start(manifest)
        drive(manifest, args.timeout)
    except Exception as exc:
        manifest["failure"] = {"type": type(exc).__name__, "message": str(exc)[:300]}
        manifest["seconds"] = (datetime.now(ZONE) - datetime.fromisoformat(manifest.get("started_at", manifest["created_at"]))).total_seconds()
        save(Path(manifest["directory"]) / "manifest.json", manifest)
    finally:
        try:
            result = inspect(manifest)
            print(json.dumps(result), flush=True)
        finally:
            if not args.keep_running:
                stop(manifest)
    if not args.keep_running:
        discard(manifest)
    return result


def suite(args):
    document, digest = case_document(args.cases)
    freeze = args.freeze_sha256 or source_fingerprint()
    stamp = datetime.now(ZONE).strftime("%Y%m%d%H%M%S")
    monday = args.monday or (datetime.now(ZONE).date() + timedelta(days=7 - datetime.now(ZONE).weekday())).isoformat()
    output = ROOT / "scratch" / "m5a" / (args.run_id or f"suite-{stamp}")
    output.mkdir(parents=True, exist_ok=False)
    results = []
    selected = [case for case in document["cases"] if not args.case or case["id"] == args.case]
    if not selected or args.runs < 1:
        raise SetupIncompatibility("Select at least one case and repetition")
    for repetition in range(1, args.runs + 1):
        for case in selected:
            run_id = f"{stamp}-{case['id']}-r{repetition}"
            run_args = argparse.Namespace(**{**vars(args), "command": "run", "case": case["id"],
                "run_id": run_id, "monday": monday, "freeze_sha256": freeze, "case_sha256": digest,
                "keep_running": False})
            try:
                result = run_once(run_args)
            except Exception as exc:
                manifest_path = ROOT / "scratch" / "m5a" / run_id / "manifest.json"
                recovered = load(manifest_path) if manifest_path.exists() else {}
                started_at = recovered.get("started_at")
                seconds = recovered.get("seconds")
                if started_at and seconds is None:
                    seconds = (datetime.now(ZONE) - datetime.fromisoformat(started_at)).total_seconds()
                result = {"run_id": run_id, "case_id": case["id"], "started": bool(started_at),
                    "started_at": started_at, "group_id": recovered.get("group_id"), "seconds": seconds,
                    "inspection_failed": bool(started_at), "source_dirty_sha256": recovered.get("source_dirty_sha256"),
                    "transient_observation_errors": recovered.get("transient_observation_errors", []),
                    "task_passed": False, "acceptance_passed": False,
                    "failure": {"type": type(exc).__name__, "message": str(exc)[:300]}}
                evidence_path = manifest_path.parent / "commitment-predicates.json"
                result["descriptive_commitments"] = (load(evidence_path) if evidence_path.exists() else
                    {"predicate_sha256": commitments.fingerprint(), "passed": False,
                     "proposals": [{"checks": [{"name": "persisted_terms", "status": "unresolved",
                                                  "detail": "authoritative inspection does not complete"}]}]})
            result["repetition"] = repetition
            results.append(result)
            save(output / "results.json", {"split": document["split"], "simulated": True, "case_sha256": digest,
                "freeze_sha256": freeze, "monday": monday, "results": results})
            if source_fingerprint() != freeze:
                raise SetupIncompatibility("Production source changed during the suite; no further run started")
    summary = {}
    for case in selected:
        rows = [r for r in results if r["case_id"] == case["id"]]
        summary[case["id"]] = {"planned": args.runs, "started": sum(bool(r.get("started_at")) for r in rows),
            "task_passed": sum(bool(r.get("task_passed")) for r in rows),
            "acceptance_passed": sum(bool(r.get("acceptance_passed")) for r in rows),
            "failures": [r.get("failure") for r in rows if not r.get("acceptance_passed")]}
    completed = [r["seconds"] for r in results if r.get("seconds") is not None and r.get("state") in ("Agreed", "Blocked")]
    report = {"split": document["split"], "simulated": True, "case_sha256": digest, "freeze_sha256": freeze,
        "planned_runs": len(selected) * args.runs, "recorded_runs": len(results),
        "started_runs": sum(bool(r.get("started_at")) for r in results), "summary": summary,
        "completed_wall_seconds_median": statistics.median(completed) if completed else None,
        "results": results, "limitations": ["Exposed fixture performance is not blind acceptance",
            "ADK underlying provider attempts are unmeasured", "Exact cost is unavailable when provider usage is missing",
            "Simulated owners are not owner browser acceptance"]}
    save(output / "summary.json", report)
    (ROOT / "evals" / "results").mkdir(exist_ok=True)
    save(ROOT / "evals" / "results" / "m5a-planning.json", report)
    print(json.dumps({"suite": str(output), "planned_runs": report["planned_runs"],
                      "accepted": sum(bool(r.get("acceptance_passed")) for r in results)}))
    return 0 if all(r.get("acceptance_passed") for r in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "suite", "inspect", "stop", "_serve"])
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--case")
    parser.add_argument("--run-id")
    parser.add_argument("--coordinator-port", type=int, default=8065)
    parser.add_argument("--owner-base-port", type=int, default=9460)
    parser.add_argument("--a2a-base-port", type=int, default=9560)
    parser.add_argument("--monday")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--role")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--keep-running", action="store_true")
    parser.add_argument("--freeze-sha256")
    parser.add_argument("--case-sha256")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.command == "_serve":
        serve(args.manifest, args.role)
        return
    if args.command in ("inspect", "stop"):
        manifest = load(args.manifest)
        if args.command == "stop":
            stop(manifest)
            print(json.dumps({"stopped_verified_runner_children": True, "run_id": manifest["run_id"]}))
        else:
            print(json.dumps(inspect(manifest)))
        return
    if args.command == "suite":
        return suite(args)
    if not args.cases or not args.case:
        parser.error("run needs --cases and --case")
    result = run_once(args)
    return 0 if result["acceptance_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
