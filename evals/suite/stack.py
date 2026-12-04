"""Isolated real services for the suite, and the accounting of every model call they make.

Each stack is a new emulator project (on the test emulator), new Nextcloud users, a coordinator, a representative
service and, when a case needs one, a connected agent, all on their own ports; the project and users are removed
when the stack closes. Nothing of the running app is read or changed. NVIDIA NIM is the first route unless a run asks
for Nebius first; Nebius is dropped when the spend cap is near.
"""

import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app.friends import friendship, friendship_id  # noqa: E402
from experiments import m5a_planning as m5a  # noqa: E402
from representative.accounts import Accounts  # noqa: E402
from representative.provisioning import Provisioner  # noqa: E402
from representative.tools.nextcloud import CalendarWriter, NextcloudAccount, Notes, describe, single_event  # noqa: E402
from shared.models.catalog import MODELS  # noqa: E402

ZONE = ZoneInfo("America/Los_Angeles")
# A named run (EVAL_RUN=v2) reads its own case set and writes its own results, keeping every earlier run's files.
RUN = os.environ.get("EVAL_RUN", "")
RUNS = ROOT / "scratch" / ("suite-" + RUN if RUN else "suite")
RESULTS = ROOT / "evals" / "results" / RUN
CASES = ROOT / "evals" / "scenarios" / "suite" / RUN
EMULATOR = "127.0.0.1:8086"
SPEND = RUNS / "spend.jsonl"
# Nebius is dropped as a fallback at the first figure; no new work starts past the second. The owner's ceiling is $10.
DROP_NEBIUS_AT, STOP_AT = 8.0, 9.0
# Charged when a dispatched Nebius call reports no usage: more than a large planning call costs.
UNKNOWN_CALL_USD = 0.02

SUPER = ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/Nemotron-3.5-Super-VL")
INTAKE = ("minimaxai/minimax-m3.1-flash", "MiniMaxAI/MiniMax-M3.1-Flash")
PLUGIN = {"name": "openai/nvidia/nemotron-3.5-lightning-30b-a3b", "base_url_env": "NVIDIA_BASE_URL",
          "key_env": "NVIDIA_API_KEY", "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}

PROVISIONING = threading.Lock()
_SPEND_LOCK = threading.Lock()


class BudgetExhausted(Exception):
    pass


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8")


def now():
    return datetime.now(ZONE)


def load_revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def next_monday():
    today = now().date()
    return (today + timedelta(days=7 - today.weekday())).isoformat()


def call_cost(call):
    """Nebius dollars for one recorded call; NIM is free at its configured rate."""
    if call.get("provider") != "nebius":
        return 0.0
    spec = MODELS.get(call.get("model"))
    if spec is None or call.get("prompt_tokens") is None or call.get("completion_tokens") is None:
        return 0.0 if call.get("not_dispatched") else UNKNOWN_CALL_USD
    return (call["prompt_tokens"] * spec["usd_per_million_input"]
            + call["completion_tokens"] * spec["usd_per_million_output"]) / 1_000_000


def spent():
    if not SPEND.exists():
        return 0.0
    return sum(json.loads(line)["nebius_usd"] for line in SPEND.read_text(encoding="utf-8").splitlines() if line)


def record_spend(label, calls):
    with _SPEND_LOCK:
        SPEND.parent.mkdir(parents=True, exist_ok=True)
        with SPEND.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now().isoformat(), "label": label, "calls": len(calls),
                                "nebius_calls": sum(c.get("provider") == "nebius" for c in calls),
                                "nebius_usd": sum(map(call_cost, calls))}) + "\n")


def routes():
    """The model routes for new work: NIM first, or Nebius first for a run that shares the NIM rate limit with
    another. Stops the run when the Nebius spend is at the ceiling."""
    total = spent()
    if total >= STOP_AT:
        raise BudgetExhausted(f"Nebius spend ${total:.2f} reached the ${STOP_AT:.2f} stop")
    def keep(pair):
        if total >= DROP_NEBIUS_AT:
            return [pair[0]]
        return list(reversed(pair)) if os.environ.get("EVAL_NEBIUS_FIRST") else list(pair)
    return {"coordinator": keep(SUPER), "service": {"models": keep(SUPER), "intake_models": keep(INTAKE)},
            "plugin": {"model": PLUGIN}}


def local_ledger(path):
    """One entry per physical attempt in a representative or plug-in ledger: the outcome replaces its intent."""
    if not path.exists():
        return []
    attempts = {}
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("measurement") == "adk_events":
            if entry.get("event") == "adk_usage":
                attempts[("adk", entry.get("evaluation_id"), entry.get("event_id"))] = {
                    **entry, "provider": "nvidia", "model": PLUGIN["name"]}
            continue
        attempts[entry.get("attempt_id", index)] = entry
    return list(attempts.values())


def model_calls(manifest):
    """Every model call this stack recorded, as metadata only."""
    calls = []
    for snapshot in m5a.database(manifest).collection("model_calls").stream():
        record = snapshot.to_dict()
        calls.append({"side": "coordinator", **{k: record.get(k) for k in (
            "provider", "model", "purpose", "status", "seconds", "prompt_tokens", "completion_tokens", "cause",
            "group_id")}})
    for owner, entry in manifest["owners"].items():
        for record in local_ledger(Path(entry["directory"]) / "model_calls.jsonl"):
            calls.append({"side": "plug-in" if entry.get("plugin") else "representative", "owner": owner,
                          "status": record.get("outcome") or record.get("event"),
                          "not_dispatched": record.get("dispatched") is False,
                          **{k: record.get(k) for k in ("provider", "model", "purpose", "seconds", "prompt_tokens",
                                                        "completion_tokens", "cause", "group_id", "operation")}})
    return calls


class Stack:
    """One running set of isolated services with the accounts given.

    Each owner is {"id", "name", "friends": [ids], "events": [(title, start, end, tentative)],
    "notes": [(title, content)], "preferences": [...], "connect": rpc address of a connected agent or None}.
    """

    def __init__(self, label, owners, slot, serve_script=None, environment=None):
        self.label = label
        self.owners = owners
        stamp = f"{now():%m%d%H%M%S}-{secrets.token_hex(2)}"
        self.directory = RUNS / "stacks" / f"{stamp}-{label}"
        base = 10000 + slot * 20
        self.ports = (base, base + 1, base + 2)
        self.serve_script = serve_script
        self.environment = environment or {}
        self.manifest = None

    def __enter__(self):
        coordinator, app, a2a = self.ports
        if any(m5a.port_open(port) for port in self.ports):
            raise m5a.SetupIncompatibility(f"A suite port is occupied: {self.ports}")
        chosen = routes()
        m5a.require_disk()
        self.directory.mkdir(parents=True)
        manifest = {"run_id": self.directory.name, "directory": str(self.directory), "emulator": EMULATOR,
                    "project": f"suite-{now():%m%d%H%M%S}-{secrets.token_hex(3)}",
                    "coordinator_url": f"http://127.0.0.1:{coordinator}", "coordinator_port": coordinator,
                    "owners": {}, "processes": {}, "simulated": True, "group_id": None,
                    "serve_script": str(self.serve_script or Path(m5a.__file__).resolve()),
                    "environment": {"COORDINATOR_MODELS": ",".join(chosen["coordinator"]), **self.environment}}
        manifest["service"] = m5a.write_service(self.directory, "suite.localhost", app, a2a,
                                                manifest["coordinator_url"], chosen["service"])
        self.manifest = manifest
        m5a.save(self.directory / "manifest.json", manifest)
        env = m5a.environment(manifest)
        db = m5a.database(manifest)
        try:
            self._populate(manifest, env, db, a2a)
            m5a.start(manifest)
        except BaseException:
            m5a.stop(manifest)
            m5a.discard(manifest)
            raise
        return self

    def _populate(self, manifest, env, db, a2a):
        with PROVISIONING:
            nextcloud = m5a.RunNextcloud(env.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080",
                                         (env["NEXTCLOUD_ADMIN_USER"], env["NEXTCLOUD_ADMIN_PASSWORD"]),
                                         f"suite_{now():%m%d%H%M%S}_{secrets.token_hex(3)}")
            provisioner = Provisioner(self.directory, f"http://127.0.0.1:{a2a}", nextcloud, m5a.DirectEnrollment(db),
                                      Accounts(self.directory / "accounts.sqlite"))
            for owner in self.owners:
                self._create(provisioner, owner)
                m5a.save(self.directory / "manifest.json", manifest)
        for owner in self.owners:
            for friend in owner.get("friends", []):
                pair = sorted((owner["id"], friend))
                db.collection("friendships").document(friendship_id(*pair)).set(
                    friendship(*pair, pair[0], "accepted"))

    def _create(self, provisioner, owner):
        profile = {"id": owner["id"], "name": owner["name"], "timezone": str(ZONE), "simulated": True,
                   "purpose": "Controlled evaluation with simulated owners"}
        connect = owner.get("connect")
        if connect:
            password = secrets.token_urlsafe(24)
            credentials = {key: connect[key] for key in ("coordinator_token", "chat_token")}
            provisioner.create_connected(profile, password, {
                "url": connect["url"], "rpc_url": connect["url"] + "/a2a/jsonrpc",
                "name": f"{owner['name']}'s representative", "chat": True,
                "owner_token": secrets.token_urlsafe(32), **credentials})
            directory = provisioner.state_root / owner["id"]
            (directory / "sign_in_password").write_text(password, encoding="utf-8")
            self.manifest["owners"][owner["id"]] = {"directory": str(directory), "connected": True,
                                                    "owner_page_url": self.manifest["service"]["app_url"]}
            return

        def populate(state, account):
            writer = CalendarWriter(account)
            for index, (title, start, end, tentative) in enumerate(owner.get("events", [])):
                m5a.seed_event(writer, single_event(f"suite-seed-{index}@{account.user}", title,
                                                    datetime.fromisoformat(start), datetime.fromisoformat(end),
                                                    tentative))
            for title, content in owner.get("notes", []):
                Notes(account).create(title, content)
            save(state / "preferences.json", {"revision": 1, "preferences": owner.get("preferences", [])})
            save(state / "sharing.json", {"reasons": True, "availability": True, "limits": []})

        self.manifest["owners"][owner["id"]] = m5a.create_hosted_owner(
            provisioner, self.manifest["service"], profile, populate=populate)

    def __exit__(self, *exc):
        try:
            calls = model_calls(self.manifest)
            save(self.directory / "model_calls.json", calls)
            record_spend(self.label, calls)
        finally:
            m5a.stop(self.manifest)
        m5a.discard(self.manifest)

    def restart(self):
        m5a.stop(self.manifest)
        m5a.wait_ports(m5a.isolated_ports(self.manifest), open_expected=False)
        m5a.start(self.manifest)

    def client(self, owner):
        """A signed-in simulated owner talking to the owner app."""
        return m5a.SimulatedOwner(self.manifest, owner)

    def directory_of(self, owner):
        return Path(self.manifest["owners"][owner]["directory"])

    def account(self, owner):
        return NextcloudAccount(**load(self.directory_of(owner) / "credentials.json")["nextcloud"])

    def records(self):
        """The coordinator's store for this stack."""
        return m5a.records(self.manifest)

    def snapshot(self, owner):
        """The owner's authoritative records: calendar events, notes, rules and grants."""
        account = self.account(owner)
        events = sorted((describe(e) for obj in CalendarWriter(account).objects() for e in obj["ical"].events),
                        key=lambda e: e["uid"])
        notes = Notes(account)
        stored = sorted(({k: v for k, v in notes.get(n["id"]).items() if k in ("id", "title", "content")}
                         for n in notes.list()), key=lambda n: n["id"])
        directory = self.directory_of(owner)
        return {"events": events, "notes": stored,
                "rules": load(directory / "preferences.json")["preferences"],
                "grants": load(directory / "grants.json")}


def run_args(**values):
    """Arguments for the isolated planning runner."""
    return argparse.Namespace(**values)
