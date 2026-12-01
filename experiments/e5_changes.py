"""E5 (changes): restart mid-round, a calendar edit after approving, and an edit made directly in Nextcloud.

    python infra/local/seed.py   (service stopped), start the coordinator and the representative service, then:
    python experiments/e5_changes.py

With simulated owners and real model calls, on a trip group from evals/scenarios/weekend-trip-changes.json:
1. The representative service (which hosts every account, Bob's included) is stopped once his agent has joined
   and started again; the failed delivery is retried and the group goes on.
2. Alice approves, then adds a busy event over the plan in her Calendar; her approval no longer counts, a late
   approval of the old version returns review needed, and the planner revises.
3. After Agreed, Alice's calendar is edited directly in Nextcloud (not through her app); her representative's
   ctag poll detects it, and her app asks "Reopen?"; Reopen re-checks the plan.
Starts a new representative service that keeps running.
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.harness import OwnerApp, approve, coordinator, create, load, view, wait  # noqa: E402
from experiments.e3_owner_chat import check, results, state  # noqa: E402
from representative.tools.nextcloud import CalendarWriter, NextcloudAccount, single_event  # noqa: E402

SERVICE_CONFIG = "representative/config/service.json"
SETTLED = ("AwaitingOwners", "Agreed", "Blocked")
LA = ZoneInfo("America/Los_Angeles")


def stop_port(port: int):
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | "
                    "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def start_service():
    """A new hidden process outside this script's process tree, so it keeps running after the script ends."""
    python, log = ROOT / ".venv" / "Scripts" / "python.exe", ROOT / "scratch" / "e5-service.log"
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Start-Process -WindowStyle Hidden -WorkingDirectory '{ROOT}' -FilePath '{python}' "
                    f"-ArgumentList '-m','representative','--config','{SERVICE_CONFIG}' "
                    f"-RedirectStandardError '{log}'"],
                   creationflags=subprocess.CREATE_NO_WINDOW, check=True)


def restart_mid_round(group_id: str):
    wait(group_id, "alice", lambda g: g["state"] != "Gathering", timeout=120)  # Bob's agent has joined
    config = json.loads((ROOT / SERVICE_CONFIG).read_text(encoding="utf-8"))
    stop_port(config["a2a"]["port"])
    stop_port(urlsplit(config["app_url"]).port)
    stopped = time.monotonic()
    events = []
    for _ in range(90):
        events = [e["text"] for e in view(group_id, "alice")["events"]]
        if any("delivery to Bob's agent failed (attempt 1 of 3)" in e for e in events):
            break
        time.sleep(1)
    check("a stopped representative shows as a failed delivery with a retry",
          any("delivery to Bob's agent failed (attempt 1 of 3)" in e and "retrying in 10 s" in e for e in events),
          next((e for e in events if "failed" in e), "")[:160])
    start_service()
    done = wait(group_id, "alice", lambda g: g["state"] in SETTLED, timeout=420)["group"]
    check("after the restart the retried delivery completes and the group goes on",
          done["state"] == "AwaitingOwners",
          f"{done['state']} on version {done['current_version']}, {time.monotonic() - stopped:.0f} s after the stop")


def stale_approval(group_id: str):
    approve(group_id, "alice").raise_for_status()
    old = view(group_id, "alice")
    proposal = next(p for p in old["proposals"] if p["id"] == old["group"]["current_proposal_id"])
    edit = OwnerApp("alice").send("POST", "/api/calendar", {
        "id": f"e5stale{int(time.time())}", "summary": "Plumber visit",
        "start": proposal["terms"]["start"], "end": proposal["terms"]["end"]}).json()
    check("her calendar edit tells the group, which re-checks", any("re-checking" in n for n in edit["notices"]),
          str(edit["notices"]))
    response = coordinator("bob", "POST", f"/api/groups/{group_id}/decisions", {
        "proposal_id": proposal["id"], "proposal_version": proposal["version"], "terms_digest": proposal["terms_digest"],
        "evaluation_id": "late", "decision": "approve", "operation_id": "e5-late"})
    check("an approval of the replaced version returns review needed", response.status_code == 409,
          response.text[:120])
    after = wait(group_id, "alice", lambda g: g["current_version"] >= proposal["version"] + 2 and g["state"] in SETTLED,
                 timeout=420)
    versions = {p["version"]: p for p in after["proposals"]}
    rechecked = versions[proposal["version"] + 1]
    objection = [e for e in rechecked["evaluations"] if e["name"] == "Alice" and e["verdict"] == "objection"]
    check("the same terms were re-checked as a new version and drew her objection (busy then)",
          rechecked["terms_digest"] == proposal["terms_digest"] and bool(objection), str(objection)[:160])
    check("her approval of the old version is history only and the planner revised",
          versions[proposal["version"]]["status"] == "superseded" and after["group"]["state"] == "AwaitingOwners",
          f"version {after['group']['current_version']}: {after['proposals'][-1]['terms']}")


def edit_in_nextcloud(group_id: str):
    for persona in ("alice", "bob"):
        approve(group_id, persona).raise_for_status()
    agreed = wait(group_id, "alice", lambda g: g["state"] in ("Agreed", "Blocked", "Evaluating", "Revising"),
                  timeout=300)
    check("both approve and the group is Agreed after freshness checks", agreed["group"]["state"] == "Agreed",
          agreed["group"]["state"])
    terms = next(p for p in agreed["proposals"] if p["id"] == agreed["group"]["current_proposal_id"])["terms"]
    writer = CalendarWriter(NextcloudAccount(**state("alice", "credentials.json")["nextcloud"]))
    writer.create(single_event(f"e5-direct-{int(time.time())}@nextcloud-web", "Edited in Nextcloud",
                               *(datetime.fromisoformat(terms[k]).astimezone(LA) for k in ("start", "end")), False))
    edited = time.monotonic()
    app = OwnerApp("alice")
    asked = None
    while time.monotonic() - edited < 90:
        if any(r["group_id"] == group_id for r in app.get("/api/home")["reopen"]):
            asked = time.monotonic() - edited
            break
        time.sleep(2)
    check("an edit made directly in Nextcloud is detected and her app asks Reopen?", asked is not None,
          f"{asked:.0f} s after the edit" if asked else "not within 90 s")
    response = app.send("POST", f"/api/groups/{group_id}/reopen", {"reopen": True}).json()
    check("Reopen re-checks the agreed terms as a new version", response.get("reopening") is True, str(response))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    group_id = create(load(ROOT / "evals" / "scenarios" / "weekend-trip-changes.json"))
    print("group", group_id)
    restart_mid_round(group_id)
    stale_approval(group_id)
    edit_in_nextcloud(group_id)
    print(f"{sum(p for _, p, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
