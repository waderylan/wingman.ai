"""Planning latency with real models and simulated owners on an isolated local stack.

    python experiments/latency.py measure LABEL [--runs 5]   # fresh stack, bench, stop, print the table row
    python experiments/latency.py up | bench LABEL | down     # the same steps one at a time

Each run creates one game-night group for Alice and Bob; Alice is busy for part of the evening, so the first plan
conflicts and the group goes through a revision, both owners approve, and the plan is agreed. The summary is the
median over runs of wall-clock milestones, coordinator model calls by purpose, and evaluation round trips. Results
are recorded in docs/research/performance.md. Everything here is simulated.
"""

import argparse
import itertools
import json
import os
import statistics
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MAIN = ROOT.parents[2] if ROOT.parent.name == "worktrees" else ROOT

from dotenv import dotenv_values  # noqa: E402

os.environ.update({k: v for k, v in dotenv_values(MAIN / ".env").items() if v is not None and k not in os.environ})

from coordinator.app.friends import friendship, friendship_id  # noqa: E402
from experiments import m5a_planning as m5a  # noqa: E402
from representative.accounts import Accounts  # noqa: E402
from representative.provisioning import Provisioner  # noqa: E402
from representative.tools.nextcloud import Notes  # noqa: E402

# Each owner keeps ordinary private notes, as the personas do; every plan check reads them.
NOTES = (("Gift ideas", "Mom's birthday is in March. She likes gardening books, tea and photo frames."),
         ("Shopping list", "Oat milk, eggs, coffee beans and the unscented laundry detergent."))

ZONE = ZoneInfo("America/Los_Angeles")
EMULATOR = "127.0.0.1:8086"
PORTS = {"coordinator": 8195, "app": 9580, "a2a": 9680}
STATE = ROOT / "scratch" / "latency"
INDEX = STATE / "current.json"


def environment(manifest):
    return {**m5a.environment(manifest), "FIRESTORE_EMULATOR_HOST": EMULATOR}


def database(manifest):
    from google.cloud import firestore
    os.environ["FIRESTORE_EMULATOR_HOST"] = EMULATOR
    return firestore.Client(project=manifest["project"])


def up():
    stamp = datetime.now(ZONE).strftime("%Y%m%d%H%M%S")
    directory = STATE / stamp
    directory.mkdir(parents=True)
    assert not any(m5a.port_open(p) for p in PORTS.values()), "isolated ports are occupied"
    manifest = {"simulated": True, "directory": str(directory), "project": "latency-" + stamp,
                "coordinator_port": PORTS["coordinator"], "coordinator_url": f"http://127.0.0.1:{PORTS['coordinator']}",
                "owners": {}, "processes": {}}
    env = environment(manifest)
    db = database(manifest)
    manifest["service"] = m5a.write_service(directory, "latency.localhost", PORTS["app"], PORTS["a2a"],
                                            manifest["coordinator_url"])
    admin = (env["NEXTCLOUD_ADMIN_USER"], env["NEXTCLOUD_ADMIN_PASSWORD"])
    provisioner = Provisioner(directory, f"http://127.0.0.1:{PORTS['a2a']}",
                              m5a.RunNextcloud(env.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080", admin, "latency_" + stamp),
                              m5a.DirectEnrollment(db), Accounts(directory / "accounts.sqlite"))
    for owner in ("alice", "bob"):
        profile = {"id": owner, "name": owner.title(), "timezone": str(ZONE), "simulated": True,
                   "purpose": "Planning latency measurement with simulated owners"}

        def populate(state, account):
            for title, content in NOTES:
                Notes(account).create(title, content)
            m5a.save(state / "preferences.json", {"revision": 1, "preferences": []})
            m5a.save(state / "sharing.json", {"reasons": True, "availability": True, "limits": []})
        manifest["owners"][owner] = m5a.create_hosted_owner(provisioner, manifest["service"], profile, populate=populate)
    for pair in itertools.combinations(manifest["owners"], 2):
        db.collection("friendships").document(friendship_id(*pair)).create(friendship(*pair, pair[0], "accepted"))
    m5a.save(directory / "manifest.json", manifest)
    for role in ("coordinator", "representatives"):
        with (directory / f"{role}.log").open("ab") as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve", "--manifest",
                                        str(directory / "manifest.json"), "--role", role], cwd=ROOT,
                                       env=environment(manifest), stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        manifest["processes"][role] = process.pid
    m5a.save(directory / "manifest.json", manifest)
    deadline = time.monotonic() + 90
    while not all(m5a.port_open(p) for p in PORTS.values()):
        if time.monotonic() > deadline:
            raise TimeoutError("services did not start")
        time.sleep(1)
    m5a.save(INDEX, {"manifest": str(directory / "manifest.json")})
    print(json.dumps({"up": str(directory)}))


def serve(manifest_path, role):
    manifest = m5a.load(manifest_path)
    os.environ.update(environment(manifest))
    if role == "coordinator":
        import uvicorn
        uvicorn.run("coordinator.app.main:app", host="127.0.0.1", port=manifest["coordinator_port"], log_level="warning")
    else:
        import asyncio
        import logging
        from representative.__main__ import run
        logging.basicConfig(level=logging.WARNING)
        asyncio.run(run(m5a.load(manifest["service"]["config"])))


def down():
    manifest = m5a.load(m5a.load(INDEX)["manifest"])
    for pid in manifest["processes"].values():
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command",
            f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId = {int(pid)}'; if ($p) {{ $p.CommandLine }}"], text=True)
        if "latency.py" in out and manifest["directory"] in out:
            subprocess.run(["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {int(pid)} -Force"], check=True)
    print(json.dumps({"down": manifest["directory"]}))


def local(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE)


def wait(owner, gid, predicate, timeout=600):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = owner.get(f"/api/groups/{gid}")
        if predicate(view["group"]):
            return view
        time.sleep(0.5)
    raise TimeoutError(f"group {gid} is {view['group']['state']}")


def one_run(manifest, index):
    owners = {name: m5a.SimulatedOwner(manifest, name) for name in manifest["owners"]}
    day = (datetime.now(ZONE) + timedelta(days=10 + index)).date()
    event = {"id": "lat-" + uuid.uuid4().hex[:20], "summary": "Busy", "tentative": False,
             "start": local(day, 12).isoformat(), "end": local(day, 20, 30).isoformat()}
    for attempt in range(4):
        saved = owners["alice"].send("POST", "/api/calendar", event)
        if saved.status_code != 409:
            break
        print("calendar write not saved, retrying:", saved.text[:160], flush=True)
        time.sleep(3)
    saved.raise_for_status()
    request = {"domain": "plan", "title": "Game night with Alice", "timezone": str(ZONE), "details": "", "invitees": ["alice"],
               "values": {"activity": "Game night with Alice", "earliest": local(day, 12).isoformat(),
                          "latest": local(day, 23).isoformat(), "duration_minutes": 120,
                          "spending_scope": "no_required_spending", "cost_per_person_usd": 0}}
    started = time.monotonic()
    created = owners["bob"].send("POST", "/api/groups", request)
    created.raise_for_status()
    gid = created.json()["id"]
    first = wait(owners["bob"], gid, lambda g: g["current_version"] >= 1)
    t_first = time.monotonic() - started
    view = wait(owners["bob"], gid, lambda g: g["state"] in ("AwaitingOwners", "Blocked"))
    t_checked = time.monotonic() - started
    outcome = view["group"]["state"]
    t_agreed = None
    if outcome == "AwaitingOwners":
        approved = time.monotonic()
        refused = [(name, r.text[:120]) for name in ("alice", "bob")
                   for r in [owners[name].decide(gid, view["group"]["current_proposal_id"])] if r.status_code != 200]
        if refused:
            outcome = "Approval refused: " + "; ".join(f"{n}: {t}" for n, t in refused)
        else:
            wait(owners["bob"], gid, lambda g: g["state"] in ("Agreed", "Blocked"))
            t_agreed = time.monotonic() - approved
            outcome = wait(owners["bob"], gid, lambda g: True)["group"]["state"]
    return {"group_id": gid, "outcome": outcome, "versions": view["group"]["current_version"],
            "seconds_to_first_plan": t_first, "seconds_to_checked_plan": t_checked, "seconds_approval_to_agreed": t_agreed}


def firestore_metrics(manifest, gid):
    db = database(manifest)
    calls = defaultdict(lambda: {"calls": 0, "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0})
    for snap in db.collection("model_calls").where("group_id", "==", gid).stream():
        d = snap.to_dict()
        if d.get("status") != "completed":
            continue
        row = calls[d["purpose"]]
        usage = d.get("usage") or {}
        row["calls"] += 1
        row["seconds"] += d.get("seconds") or 0
        row["prompt_tokens"] += d.get("prompt_tokens") or usage.get("prompt_tokens") or 0
        row["completion_tokens"] += d.get("completion_tokens") or usage.get("completion_tokens") or 0
        row["reasoning_tokens"] += ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")) or 0
    ops = {o.id: o.to_dict() for o in db.collection("outbox").where("group_id", "==", gid).stream()}
    trips, slowest = [], defaultdict(float)
    for ev in db.collection("groups").document(gid).collection("evaluations").stream():
        e = ev.to_dict()
        op = ops.get(f"{e['proposal_id']}.{e['purpose']}.{e['agent_id']}")
        if op and e.get("received_at") and op.get("created_at") and e["purpose"] == "evaluate":
            trip = (e["received_at"] - op["created_at"]).total_seconds()
            trips.append(trip)
            slowest[(e["proposal_id"], e["purpose"])] = max(slowest[(e["proposal_id"], e["purpose"])], trip)
    # Members are checked in parallel, so each round costs its slowest member.
    return {"model_calls": calls, "evaluation_round_trips": trips, "evaluation_seconds_on_critical_path": sum(slowest.values())}


def table_row(summary):
    """The performance.md row for a measured label; the commit is the checkout's HEAD. A median no run
    reached is shown as a dash."""
    commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    calls = summary["model_calls_per_run"]
    detail = "; ".join(f"{name} {v['calls']:g} calls {v['seconds']:g} s {v['reasoning_tokens']:g} reasoning tokens"
                       for name, v in sorted(calls.items()))
    agreed = sum(o == "Agreed" for o in summary["outcomes"])
    seconds = [summary[key] for key in ("median_seconds_to_first_plan", "median_seconds_to_checked_plan",
                                        "median_seconds_approval_to_agreed", "model_seconds_per_run",
                                        "median_evaluation_seconds_on_critical_path", "median_other_seconds_to_checked_plan")]
    return " | ".join(["", commit, f"{agreed} of {summary['runs']}",
                       *("-" if value is None else f"{value:.1f}" for value in seconds), detail, ""]).strip()


def measure(label, runs):
    for command in ("down", "up"):
        subprocess.run([sys.executable, str(Path(__file__).resolve()), command], cwd=ROOT, check=command == "up",
                       stdout=subprocess.DEVNULL)
    try:
        bench(label, runs)
    finally:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "down"], cwd=ROOT, stdout=subprocess.DEVNULL)
    summary = json.loads((STATE / f"{label}.json").read_text())["summary"]
    print(table_row(summary))


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def bench(label, runs, again=False):
    """Runs the scenario, or with again=True recomputes the saved label's metrics from the stack's records."""
    manifest = m5a.load(m5a.load(INDEX)["manifest"])
    results = []
    if again:
        for saved in json.loads((STATE / f"{label}.json").read_text())["runs"]:
            results.append({**{k: v for k, v in saved.items() if k not in ("model_calls", "evaluation_round_trips",
                            "evaluation_seconds_on_critical_path")}, **firestore_metrics(manifest, saved["group_id"])})
        runs = len(results)
    for index in range(0 if again else runs):
        result = one_run(manifest, index)
        result.update(firestore_metrics(manifest, result["group_id"]))
        results.append(result)
        print(json.dumps({k: v for k, v in result.items() if k not in ("model_calls", "evaluation_round_trips")}), flush=True)
    purposes = sorted({p for r in results for p in r["model_calls"]})
    summary = {
        "label": label, "runs": runs, "recorded_at": datetime.now(ZONE).isoformat(),
        "outcomes": [r["outcome"] for r in results], "versions": [r["versions"] for r in results],
        "median_seconds_to_first_plan": median(r["seconds_to_first_plan"] for r in results),
        "median_seconds_to_checked_plan": median(r["seconds_to_checked_plan"] for r in results),
        "median_seconds_approval_to_agreed": median(r["seconds_approval_to_agreed"] for r in results),
        "median_evaluation_round_trip": median(t for r in results for t in r["evaluation_round_trips"]),
        "median_evaluation_seconds_on_critical_path": median(r["evaluation_seconds_on_critical_path"] for r in results),
        "model_calls_per_run": {p: {key: round(median(r["model_calls"].get(p, {}).get(key, 0) for r in results), 1)
                                    for key in ("calls", "seconds", "prompt_tokens", "completion_tokens", "reasoning_tokens")}
                                for p in purposes},
    }
    summary["model_seconds_per_run"] = round(sum(v["seconds"] for v in summary["model_calls_per_run"].values()), 1)
    other = median(r["seconds_to_checked_plan"] - sum(v["seconds"] for v in r["model_calls"].values())
                   - r["evaluation_seconds_on_critical_path"] for r in results if r["seconds_to_checked_plan"] is not None)
    summary["median_other_seconds_to_checked_plan"] = None if other is None else round(other, 1)
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / f"{label}.json").write_text(json.dumps({"summary": summary, "runs": results}, indent=1, default=str))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["up", "down", "bench", "measure", "row", "serve"])
    parser.add_argument("label", nargs="?")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--again", action="store_true")
    parser.add_argument("--manifest")
    parser.add_argument("--role")
    args = parser.parse_args()
    {"up": up, "down": down, "serve": lambda: serve(args.manifest, args.role),
     "bench": lambda: bench(args.label, args.runs, args.again),
     "measure": lambda: measure(args.label, args.runs),
     "row": lambda: print(table_row(json.loads((STATE / f"{args.label}.json").read_text())["summary"]))}[args.command]()
