"""Cloud acceptance of the deployment (docs/Deployment_Topology.md section 10) with new simulated accounts.

Signs up three simulated hosted accounts through the public website (never the seeded demo accounts), then runs
the phases in order, each through the public website or the public tunnels as a person or attacker would:

  plan       a three-person group reaches AwaitingOwners over A2A; all approve; Agreed with one calendar
             record each; a repeated and a forged approval are refused
  redeploy   a new coordinator revision replaces the old one while a two-person group's work is pending;
             the same group then completes its round
  restart    with one approval recorded and one pending, plus a private note, the laptop services restart;
             the note, the pending approval and the recorded decision remain, and the group reaches Agreed
  lost_task  a private note re-checks an open plan and the laptop services restart while those checks are in
             flight; the coordinator resends the lost checks and the group waits for its owners, not blocked
  isolation  one account cannot read another's group or notes; one account's A2A key is refused on another's
  tunnels    the owner and hosted tunnels are replaced; up.ps1 -Mode Cloud repairs them; the public checks pass
             and a new group runs over the new hosted address

All owners are simulated. Evidence and the test accounts' passwords go to scratch/cloud-deployment/acceptance/
(git-ignored); the accounts and their groups are kept there as evidence. Model calls cost tokens.

    .venv\\Scripts\\python infra/cloud/acceptance.py [--from PHASE | --only PHASE]
"""
import argparse
import json
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from datetime import date, datetime, time as clock, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evals.harness import outcome_errors  # noqa: E402

EVIDENCE = ROOT / "scratch/cloud-deployment/acceptance"
STATE = EVIDENCE / "state.json"
LA = ZoneInfo("America/Los_Angeles")
WAITING = ("Gathering", "Revising", "Evaluating")
PHASES = ("plan", "redeploy", "restart", "lost_task", "isolation", "tunnels")
DEPLOYMENT = json.loads((ROOT / "scratch/cloud-deployment/deployment.json").read_text())
WEB, PROJECT, REGION = DEPLOYMENT["web_url"], DEPLOYMENT["project"], DEPLOYMENT["region"]


def log(message: str) -> None:
    line = f"{datetime.now(LA):%H:%M:%S} {message}"
    print(line, flush=True)
    with (EVIDENCE / "acceptance.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def save(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=2, default=str))


def check(state: dict, phase: str, name: str, ok, detail="") -> bool:
    state.setdefault("checks", []).append({"phase": phase, "check": name, "pass": bool(ok), "detail": detail})
    save(state)
    log(f"{'PASS' if ok else 'FAIL'}  {phase}: {name}" + (f"  ({detail})" if detail != "" else ""))
    return bool(ok)


def tunnels() -> dict:
    manifest = json.loads((ROOT / "scratch/cloud-deployment/tunnels.json").read_text())
    return {t["Name"]: t for t in (manifest if isinstance(manifest, list) else [manifest])}


class Person:
    """One simulated owner signed in through the public website."""

    def __init__(self, account: dict):
        self.id = account["username"]
        self.http = httpx.Client(base_url=WEB, timeout=180)
        for attempt in range(30):
            response = self.http.post("/api/session", json={"username": self.id, "password": account["password"]})
            if response.status_code == 200:
                break
            time.sleep(10)  # "not running yet" while the service restarts
        response.raise_for_status()
        self.http.headers["X-CSRF-Token"] = self.http.get("/api/me").json()["csrf"]

    def get(self, path: str, **params) -> dict:
        response = self.http.get(path, params=params)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: dict) -> httpx.Response:
        return self.http.post(path, json=body)

    def group(self, group_id: str) -> dict:
        return self.get(f"/api/groups/{group_id}")

    def approve(self, group_id: str, proposal_id: str | None = None) -> httpx.Response:
        self.get("/api/home")  # creates the durable approval thread
        proposal_id = proposal_id or self.group(group_id)["group"]["current_proposal_id"]
        return self.post(f"/api/groups/{group_id}/decide", {"proposal_id": proposal_id, "decision": "approve"})

    def events(self, week: dict) -> list:
        reply = self.get("/api/calendar", **week)
        return reply.get("events", reply) if isinstance(reply, dict) else reply


def next_week() -> tuple[date, dict]:
    today = datetime.now(LA).date()
    monday = today + timedelta(days=7 - today.weekday())
    return monday, {"start": datetime.combine(monday, clock(), LA).isoformat(),
                    "end": datetime.combine(monday + timedelta(days=7), clock(), LA).isoformat()}


def create_group(organizer: Person, title: str, invitees: list[str], day: int) -> str:
    monday, _ = next_week()
    first = monday + timedelta(days=day)
    request = {"domain": "plan", "title": title, "details": "", "invitees": invitees, "web_search": False,
               "values": {"activity": title, "duration_minutes": 60, "spending_scope": "no_required_spending",
                          "earliest": datetime.combine(first, clock(10), LA).isoformat(),
                          "latest": datetime.combine(first + timedelta(days=1), clock(17), LA).isoformat()}}
    response = organizer.post("/api/groups", request)
    response.raise_for_status()
    return response.json()["id"]


def wait(person: Person, group_id: str, done, timeout: float = 900) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        view = person.group(group_id)
        if done(view["group"]):
            return view
        if time.monotonic() > deadline:
            raise TimeoutError(f"{group_id} is still {view['group']['state']}")
        time.sleep(5)


def settled(group: dict) -> bool:
    return group["state"] not in WAITING


def agreed_checks(state: dict, phase: str, people: dict[str, Person], group_id: str, week: dict) -> None:
    view = wait(people[next(iter(people))], group_id, lambda g: g["state"] not in WAITING + ("AwaitingOwners",))
    errors = outcome_errors(view)
    check(state, phase, "group is Agreed with every current approval and acceptable A2A check",
          view["group"]["state"] == "Agreed" and not errors, errors or view["group"]["state"])
    for name, person in people.items():
        for _ in range(12):  # each representative writes its linked calendar record after Agreed
            titles = [e.get("title") or e.get("summary") for e in person.events(week)]
            if view["group"]["title"] in titles:
                break
            time.sleep(5)
        check(state, phase, f"{name} has the agreed plan in their calendar", view["group"]["title"] in titles, titles)


def gcloud(*args: str) -> str:
    return subprocess.run([shutil.which("gcloud"), *args, f"--project={PROJECT}", f"--region={REGION}", "--quiet"],
                          capture_output=True, text=True, check=True).stdout.strip()


def powershell(*args: str) -> int:
    return subprocess.run(["powershell", "-NoProfile", "-File", *args], cwd=ROOT).returncode


def setup(state: dict) -> None:
    if state.get("accounts"):
        return
    tag = secrets.token_hex(2)
    state["accounts"] = {}
    for name in ("ana", "ben", "cam"):
        account = {"username": f"{name}-{tag}", "password": secrets.token_urlsafe(18), "display_name": name.title()}
        response = httpx.post(WEB + "/api/signup", timeout=300, json={
            "username": account["username"], "display_name": account["display_name"], "password": account["password"],
            "timezone": "America/Los_Angeles", "representative": "hosted"})
        response.raise_for_status()
        state["accounts"][name] = account
        save(state)
        log(f"signed up simulated account {account['username']}")
    ana, ben, cam = (Person(state["accounts"][n]) for n in ("ana", "ben", "cam"))
    for friend in (ben, cam):
        ana.post("/api/friends/requests", {"username": friend.id}).raise_for_status()
        friend.post(f"/api/friends/{ana.id}/accept", {}).raise_for_status()
    friends = {f["id"] for f in ana.get("/api/friends")["friends"]}
    check(state, "setup", "three accounts signed up through the website and befriended", {ben.id, cam.id} <= friends,
          sorted(friends))


def phase_plan(state: dict, people: dict[str, Person]) -> None:
    ana, ben, cam = people["ana"], people["ben"], people["cam"]
    _, week = next_week()
    started = time.monotonic()
    group_id = create_group(ana, "Coffee walk", [ben.id, cam.id], day=1)
    state["plan_group"] = group_id
    save(state)
    view = wait(ana, group_id, settled)
    check(state, "plan", "planner and three representatives reach AwaitingOwners",
          view["group"]["state"] == "AwaitingOwners",
          f"{view['group']['state']} after {time.monotonic() - started:.0f} s")
    proposal = view["group"]["current_proposal_id"]
    evaluations = {e["owner_id"]: e["verdict"] for p in view["proposals"] if p["id"] == proposal
                   for e in p["evaluations"]}
    check(state, "plan", "each representative answered over A2A", set(evaluations) >= {ana.id, ben.id, cam.id},
          evaluations)
    for person in (ana, ben, cam):
        response = person.approve(group_id, proposal)
        check(state, "plan", f"{person.id} approves in the browser app", response.status_code == 200,
              response.status_code)
    agreed_checks(state, "plan", people, group_id, week)
    response = ben.approve(group_id, proposal)
    check(state, "plan", "a repeated approval of the agreed version is refused", response.status_code == 409,
          response.status_code)
    response = ben.approve(group_id, "plan-forged-v1")
    check(state, "plan", "an approval of a forged version is refused", response.status_code == 409,
          response.status_code)
    state["plan_seconds"] = round(time.monotonic() - started)


def coordinator_runtime() -> dict:
    health = httpx.get(DEPLOYMENT["coordinator_url"] + "/health", timeout=90).json()
    return {"started_at": health["runtime"]["started_at"],
            "revision": gcloud("run", "services", "describe", "coordinator", "--format=value(status.latestReadyRevisionName)")}


def phase_redeploy(state: dict, people: dict[str, Person]) -> None:
    ana, ben = people["ana"], people["ben"]
    before = coordinator_runtime()
    group_id = create_group(ana, "Lunch", [ben.id], day=2)
    state["redeploy_group"] = group_id
    save(state)
    at_start = ana.group(group_id)["group"]["state"]
    log(f"replacing the coordinator revision while {group_id} is {at_start}")
    gcloud("run", "services", "update", "coordinator", f"--update-env-vars=ACCEPTANCE_REPLACEMENT={uuid.uuid4().hex[:8]}")
    after = coordinator_runtime()
    at_end = ana.group(group_id)["group"]["state"]
    check(state, "redeploy", "a new coordinator revision serves with the group's work still pending",
          after["revision"] != before["revision"] and after["started_at"] != before["started_at"] and at_start in WAITING,
          f"{before['revision']} -> {after['revision']}; group {at_start} before, {at_end} after")
    view = wait(ana, group_id, settled)
    proposal = view["group"]["current_proposal_id"]
    evaluations = {e["owner_id"] for p in view["proposals"] if p["id"] == proposal for e in p["evaluations"]}
    check(state, "redeploy", "the same group completes its round after the replacement",
          view["group"]["state"] == "AwaitingOwners" and evaluations >= {ana.id, ben.id},
          f"{view['group']['state']}, version {view['group']['current_version']}")


def phase_restart(state: dict, people: dict[str, Person]) -> None:
    ana, ben = people["ana"], people["ben"]
    _, week = next_week()
    # The note comes first: a private change during an open round re-checks the plan, which is not under test here.
    title = f"Acceptance note {uuid.uuid4().hex[:6]}"
    response = ben.post("/api/notes", {"title": title, "content": "Simulated private note for the restart check.",
                                       "operation_id": uuid.uuid4().hex})
    check(state, "restart", "a private note is saved", response.status_code == 200, response.status_code)
    state["note_title"] = title
    group_id = create_group(ana, "Dinner", [ben.id], day=0)
    state["restart_group"] = group_id
    view = wait(ana, group_id, settled)
    check(state, "restart", "a new group waits for both owners", view["group"]["state"] == "AwaitingOwners",
          view["group"]["state"])
    check(state, "restart", "the organizer approves before the restart", ana.approve(group_id).status_code == 200)
    ben.get("/api/home")  # Ben's app records the pending decision before the restart
    log("restarting the laptop services (run.ps1 -Mode Cloud -Action Restart)")
    code = powershell("infra/local/run.ps1", "-Mode", "Cloud", "-Action", "Restart")
    check(state, "restart", "laptop services restart", code == 0, code)
    ana, ben = people["ana"], people["ben"] = Person(state["accounts"]["ana"]), Person(state["accounts"]["ben"])
    people["cam"] = Person(state["accounts"]["cam"])
    titles = [n.get("title") for n in ben.get("/api/notes").get("notes", [])]
    check(state, "restart", "the private note is still there", title in titles)
    approvals = [a["group_id"] for a in ben.get("/api/home")["approvals"]]
    check(state, "restart", "the pending approval is still waiting for Ben", group_id in approvals)
    view = ana.group(group_id)
    decisions = {d["owner_id"]: d["decision"] for p in view["proposals"]
                 if p["id"] == view["group"]["current_proposal_id"] for d in p["decisions"]}
    check(state, "restart", "the organizer's recorded approval is unchanged", decisions.get(ana.id) == "approve",
          decisions)
    check(state, "restart", "Ben approves after the restart", ben.approve(group_id).status_code == 200)
    agreed_checks(state, "restart", {"ana": ana, "ben": ben}, group_id, week)


def phase_lost_task(state: dict, people: dict[str, Person]) -> None:
    ana, ben = people["ana"], people["ben"]
    group_id = create_group(ana, "Breakfast", [ben.id], day=5)
    state["lost_task_group"] = group_id
    save(state)
    view = wait(ana, group_id, settled)
    first = view["group"]["current_version"]
    check(state, "lost_task", "a new group waits for both owners", view["group"]["state"] == "AwaitingOwners",
          view["group"]["state"])
    response = ben.post("/api/notes", {"title": f"Lost-task note {uuid.uuid4().hex[:6]}",
                                       "content": "Simulated private note: mornings before 9 are hard this week.",
                                       "operation_id": uuid.uuid4().hex})
    check(state, "lost_task", "a private note during the open round is saved", response.status_code == 200,
          response.status_code)
    log("restarting the laptop services while the re-check is in flight")
    code = powershell("infra/local/run.ps1", "-Mode", "Cloud", "-Action", "Restart")
    check(state, "lost_task", "laptop services restart", code == 0, code)
    ana = people["ana"] = Person(state["accounts"]["ana"])
    people["ben"], people["cam"] = Person(state["accounts"]["ben"]), Person(state["accounts"]["cam"])
    view = wait(ana, group_id, lambda g: settled(g) and g["current_version"] > first)
    texts = [e.get("text", "") for e in view.get("events") or []]
    check(state, "lost_task", "the coordinator resent a check lost to the restart",
          any("lost the task" in t for t in texts), [t for t in texts if "delivery" in t or "lost" in t][-6:])
    check(state, "lost_task", "the re-checked plan waits for its owners instead of stopping",
          view["group"]["state"] == "AwaitingOwners", f"{view['group']['state']}, version {view['group']['current_version']}")


def phase_isolation(state: dict, people: dict[str, Person]) -> None:
    ana, ben, cam = people["ana"], people["ben"], people["cam"]
    response = cam.http.get(f"/api/groups/{state['redeploy_group']}")
    check(state, "isolation", "a non-member cannot read the group", response.status_code in (403, 404),
          response.status_code)
    titles = [n.get("title") for n in cam.get("/api/notes").get("notes", [])]
    check(state, "isolation", "another account's notes are not listed", state["note_title"] not in titles)
    keys = json.loads((ROOT / "infra/local/cloud-state" / ana.id / "credentials.json").read_text())
    hosted = tunnels()["hosted"]["Url"]
    body = {"jsonrpc": "2.0", "id": "1", "method": "message/send",
            "params": {"message": {"role": "user", "messageId": uuid.uuid4().hex, "parts": [{"text": "hello"}]}}}
    for label, headers in (("no key", {}), ("Ana's key", {"Authorization": f"Bearer {keys['coordinator_token']}"})):
        response = httpx.post(f"{hosted}/a2a/{ben.id}/", json=body, headers=headers, timeout=60)
        check(state, "isolation", f"Ben's A2A endpoint refuses {label}", response.status_code in (401, 403),
              response.status_code)


def phase_tunnels(state: dict, people: dict[str, Person]) -> None:
    before = {name: t["Url"] for name, t in tunnels().items()}
    for name in ("owner", "hosted"):
        tunnel = tunnels()[name]
        process = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  f"(Get-Process -Id {tunnel['ProcessId']} -ErrorAction SilentlyContinue).Path"],
                                 capture_output=True, text=True).stdout.strip()
        if process.lower() == tunnel["Executable"].lower():
            subprocess.run(["taskkill", "/PID", str(tunnel["ProcessId"]), "/F"], capture_output=True)
            log(f"stopped the {name} tunnel {tunnel['Url']}")
    code = powershell("infra/local/up.ps1", "-Mode", "Cloud")
    after = {name: t["Url"] for name, t in tunnels().items()}
    check(state, "tunnels", "up.ps1 -Mode Cloud replaces the two tunnels", code == 0 and after["owner"] != before["owner"]
          and after["hosted"] != before["hosted"] and after["dave"] == before["dave"], f"exit {code}")
    code = subprocess.run([sys.executable, str(ROOT / "infra/cloud/check.py")], cwd=ROOT,
                          capture_output=True, text=True)
    check(state, "tunnels", "public checks pass through the new tunnels", code.returncode == 0,
          code.stdout.strip().splitlines()[-1] if code.stdout else code.returncode)
    ana, ben = Person(state["accounts"]["ana"]), Person(state["accounts"]["ben"])
    group_id = create_group(ana, "Bike ride", [ben.id], day=3)
    state["tunnel_group"] = group_id
    save(state)
    try:
        view = wait(ana, group_id, settled, timeout=600)
        detail = view["group"]["state"]
        ok = detail == "AwaitingOwners"
    except TimeoutError as exc:
        ok, detail = False, str(exc)
    check(state, "tunnels", "a new group reaches both signed-up accounts over the new hosted address", ok, detail)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="start", choices=PHASES, default=PHASES[0])
    parser.add_argument("--only", choices=PHASES)
    args = parser.parse_args()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    state.setdefault("started", datetime.now(LA).isoformat())
    setup(state)
    people = {name: Person(account) for name, account in state["accounts"].items()}
    for phase in [args.only] if args.only else PHASES[PHASES.index(args.start):]:
        log(f"phase {phase}")
        try:
            globals()[f"phase_{phase}"](state, people)
        except Exception as exc:  # record and continue; the evidence keeps the failure
            check(state, phase, "phase completes", False, f"{type(exc).__name__}: {exc}")
    state["finished"] = datetime.now(LA).isoformat()
    save(state)
    checks = state["checks"]
    log(f"{sum(c['pass'] for c in checks)} of {len(checks)} checks passed")
    return 0 if all(c["pass"] for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
