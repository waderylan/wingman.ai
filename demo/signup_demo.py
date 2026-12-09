"""Sign-up demo helpers for the live site: Rob's own agent (a copy of plugins/text-agent on 127.0.0.1:9126,
behind the 'rob' cloud tunnel) and cleanup between takes. Rob and his records are simulated.

    .venv\\Scripts\\python demo\\signup_demo.py prepare            # Rob's agent files (once)
    .venv\\Scripts\\python demo\\signup_demo.py url                # print + copy Rob's address
    .venv\\Scripts\\python demo\\signup_demo.py keys               # paste Groups key, then Chat key
    .venv\\Scripts\\python demo\\signup_demo.py cleanup frank      # remove rob and frank accounts

`keys` asks for the two keys the Connect screen shows (pasted in the terminal), writes them into Rob's agent and
restarts only Rob's agent, which then accepts the Groups key and Chat key and refuses any other.
`cleanup` removes the rob account and any other usernames given (laptop account, state, Nextcloud user and
coordinator enrollment) with the laptop services stopped, puts Rob's agent back to placeholder keys and
starts the services again.
Run reset_demo.py reset --apply first so no removed account is still in a group.
"""
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from representative.accounts import Accounts  # noqa: E402
from representative.provisioning import Provisioner  # noqa: E402

AGENT = ROOT / "infra/local/cloud-agents/rob"
CONFIG = "scratch/cloud-deployment/rob.json"
EVIDENCE = ROOT / "scratch/cloud-deployment"
PORT = 9126
KEY = re.compile(r"^[A-Za-z0-9_-]{40,64}$")

CALENDAR = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Capstone simulated live demo//EN
BEGIN:VEVENT
SUMMARY:Walk the dogs
DTSTART:20261209T000000Z
DTEND:20261209T010000Z
DTSTAMP:20261208T000000Z
UID:rob-dog-walk@simulated-demo
RRULE:FREQ=DAILY;UNTIL=20270201T075959Z
STATUS:CONFIRMED
TRANSP:OPAQUE
END:VEVENT
END:VCALENDAR
"""
PROFILE = {"id": "rob", "name": "Rob", "timezone": "America/Los_Angeles", "simulated": True,
           "purpose": "Simulated user whose own agent (a copy of plugins/text-agent) is connected live through the "
                      "sign-up screen. Golfs on weekend mornings and walks his dogs every day from 4 to 5 PM."}
PREFERENCES = {"revision": 1, "preferences": [
    {"id": "weekend-morning-golf", "kind": "soft", "source": "explicit", "domain": "plan",
     "text": "Likes to golf on Saturday and Sunday mornings, 8 AM to noon.", "scope": "Golf"},
    {"id": "dog-walk", "kind": "hard", "source": "explicit", "domain": "plan",
     "text": "Walks his dogs every day from 4 to 5 PM and does not make plans then.", "scope": "All plans"}]}


def placeholder_keys():
    return {"coordinator_token": "pending-" + secrets.token_urlsafe(16), "chat_token": "pending-" + secrets.token_urlsafe(16)}


def write(path: Path, content):
    path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2), encoding="utf-8")


def prepare():
    AGENT.mkdir(parents=True, exist_ok=True)
    write(AGENT / "profile.json", PROFILE)
    write(AGENT / "preferences.json", PREFERENCES)
    write(AGENT / "calendar.ics", CALENDAR)
    write(AGENT / "grants.json", {})
    if not (AGENT / "credentials.json").exists():
        write(AGENT / "credentials.json", placeholder_keys())
    print(f"Rob's agent files are in {AGENT.relative_to(ROOT)}")


def rob_url() -> str:
    tunnels = json.loads((EVIDENCE / "tunnels.json").read_text(encoding="utf-8"))
    return next(t["Url"] for t in tunnels if t["Name"] == "rob")


def url():
    address = rob_url()
    subprocess.run(["clip"], input=address.encode("utf-16-le"), check=True)
    print(address)
    print("Copied. Paste it on the Connect my own screen.")


def restart_rob():
    """Stops the process on Rob's port (only if it is Rob's agent) and starts it the way run.ps1 does."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue).OwningProcess "
                          "| Select-Object -Unique | ForEach-Object { (Get-CimInstance Win32_Process -Filter \"ProcessId = $_\").CommandLine + '|' + $_ }"],
                         capture_output=True, text=True).stdout
    for line in filter(None, out.splitlines()):
        command, pid = line.rsplit("|", 1)
        if f"--config {CONFIG}" not in command.replace("\\", "/"):
            raise SystemExit(f"Port {PORT} belongs to another process; nothing changed.")
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)
    for _ in range(40):
        if not subprocess.run(["powershell", "-NoProfile", "-Command",
                               f"Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue"],
                              capture_output=True, text=True).stdout.strip():
            break
        time.sleep(0.25)
    logs = EVIDENCE / "runtime"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    python = ROOT / "plugins/text-agent/.venv/Scripts/python.exe"
    subprocess.Popen([str(python), "plugins/text-agent/main.py", "--config", CONFIG], cwd=ROOT,
                     stdout=open(logs / f"rob-{stamp}.out.log", "w"), stderr=open(logs / f"rob-{stamp}.err.log", "w"),
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(60):
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/.well-known/agent-card.json", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise SystemExit("Rob's agent did not start; see scratch/cloud-deployment/runtime/rob-*.err.log")


def ask_key(label: str) -> str:
    while True:
        value = input(f"Paste the {label} and press Enter: ").strip()
        if KEY.match(value):
            return value
        print(f"That doesn't look like a key. Click Copy next to the {label} and paste again.")


def keys():
    groups = ask_key("Groups key")
    chat = ask_key("Chat key")
    if groups == chat:
        raise SystemExit("Both keys are the same. Run this again and paste the Groups key, then the Chat key.")
    write(AGENT / "credentials.json", {"coordinator_token": groups, "chat_token": chat})
    print("Installing the keys in Rob's agent and restarting it...")
    restart_rob()
    print("Rob's agent is ready with its keys. Press Check.")


def cleanup(usernames: list[str]):
    load_dotenv(ROOT / ".env")
    load_dotenv(ROOT / ".env.cloud", override=True)
    os.environ.pop("FIRESTORE_EMULATOR_HOST", None)
    hosted = json.loads((EVIDENCE / "hosted.json").read_text(encoding="utf-8"))
    state_root = ROOT / hosted["state_dir"]
    accounts = Accounts(state_root / "accounts.sqlite")
    provisioner = Provisioner.from_environment(state_root, hosted["a2a"]["public_url"], hosted["coordinator_url"], accounts)
    services = lambda action: subprocess.run(["powershell", "-NoProfile", "-File", str(ROOT / "infra/local/run.ps1"),  # noqa: E731
                                              "-Mode", "Cloud", "-Action", action], check=True)
    services("Stop")  # the running service keeps each account's files open
    for name in ["rob", *usernames]:
        if accounts.get(name) or (state_root / name).exists():
            provisioner.remove(name)
            print(f"removed {name}")
        else:
            print(f"{name}: no account")
    write(AGENT / "credentials.json", placeholder_keys())
    services("Start")
    print("Cleanup done.")


if __name__ == "__main__":
    action, rest = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    actions = {"prepare": prepare, "url": url, "keys": keys, "cleanup": lambda: cleanup(rest)}
    if action not in actions:
        raise SystemExit(__doc__)
    actions[action]()
