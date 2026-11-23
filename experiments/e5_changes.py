"""E5 (owner edits) and the M3 demo end to end, with simulated owners and real model calls.

    python infra/local/seed.py seed --scenario evals/scenarios/weekend-trip-m3.json   (representatives stopped)
    start the coordinator and both representatives, then:
    python experiments/e5_changes.py [--rowan-log <file for the restarted representative's log>]

1. Juniper Vale starts the group. As soon as Rowan Thistle's representative holds its A2A task for
   version 1, the script stops that process, waits, and starts it again; the delivery is retried and
   the group reaches AwaitingOwners on version 3. The restarted process keeps running afterward.
2. Simulated owner Juniper approves version 3 on her owner page, then in chat adds a soft
   preference (saved at once, no reevaluation) and lowers her hard trip budget cap to $300, which
   waits for her Confirm. After she confirms, her representative reports changed inputs; version 3
   is superseded, her approval no longer counts, and Rowan can no longer approve version 3.
3. Both simulated owners approve the next version on their owner pages and the group reaches Agreed.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from experiments.e3_owner_chat import check, page_client, results, sign_in, state, transcript  # noqa: E402
from representative.tools.preferences import current, load as load_preferences  # noqa: E402

GROUP = "weekend-trip-m3"
COORDINATOR = "http://127.0.0.1:8000"
ROWAN_OP = f"{GROUP}-v1.evaluate.rep-rowan-thistle"
PREFERENCES = ROOT / "infra" / "local" / "state" / "juniper-vale" / "preferences.json"


def view() -> dict:
    return httpx.get(f"{COORDINATOR}/api/groups/{GROUP}", timeout=30).json()


def wait_for(states: tuple[str, ...], version: int | None = None, seconds: int = 300) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        current_view = view()
        group = current_view["group"]
        if group["state"] in states and (version is None or group["current_version"] == version):
            return current_view
        time.sleep(2)
    return view()


def listening_pid(port: int) -> int:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(Get-NetTCPConnection -LocalPort {port} -State Listen).OwningProcess"],
                         capture_output=True, text=True).stdout.split()
    return int(out[0])


def restart_rowan_mid_round(log: Path | None):
    pid = listening_pid(9102)
    outbox = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone").collection(
        "outbox").document(ROWAN_OP)
    organizer = state("juniper-vale", "credentials.json")["owner_token"]
    started = httpx.post(f"{COORDINATOR}/api/groups/{GROUP}/start", headers={"Authorization": f"Bearer {organizer}"},
                         timeout=30)
    print("[simulated owner Juniper] start:", started.status_code, started.json())
    while not ((snap := outbox.get()).exists and snap.get("task_id") and snap.get("status") == "pending"):
        time.sleep(0.02)
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    print(f"stopped Rowan's representative (pid {pid}) while it held A2A task {snap.get('task_id')}")
    time.sleep(6)
    failed = [e["text"] for e in view()["events"] if e["kind"] == "delivery"]
    check("the coordinator records the failed delivery and schedules a retry",
          any("Rowan Thistle" in t and "retrying" in t for t in failed), failed[-1] if failed else "")
    output = log.open("a", encoding="utf-8") if log else subprocess.DEVNULL
    subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "representative", "--config",
                      str(ROOT / "representative" / "config" / "rowan-thistle.json")], cwd=ROOT, stdout=output,
                     stderr=output, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print("started Rowan's representative again")
    result = wait_for(("AwaitingOwners", "Blocked", "Agreed"))
    first = result["proposals"][0]
    rowan = [e for e in first["evaluations"] if e["name"] == "Rowan Thistle" and not e["late"]]
    delivery = next(d for d in first["deliveries"] if d["name"] == "Rowan Thistle" and d["purpose"] == "evaluate")
    check("the retried delivery completes and the group continues to AwaitingOwners on version 3",
          result["group"]["state"] == "AwaitingOwners" and result["group"]["current_version"] == 3 and len(rowan) == 1
          and delivery["status"] == "done" and delivery["attempts"] >= 1,
          f"{result['group']['state']} v{result['group']['current_version']}; Rowan on v1: "
          f"{[e['verdict'] for e in rowan]}; delivery {delivery}")


def decide_on_page(persona: str, decision: str = "approve") -> str:
    client, _, _ = sign_in(persona, state(persona, "credentials.json")["owner_password"])
    page = client.get("/").text
    found = re.search(r'name="thread_id" value="([^"]+)"><input type="hidden" name="csrf" value="([^"]+)">'
                      r'<button name="decision"', page)
    if not found:
        return "nothing to decide"
    client.post("/decide", data={"thread_id": found.group(1), "csrf": found.group(2), "decision": decision})
    return found.group(1)


def say(client: httpx.Client, csrf: str, text: str) -> dict:
    started = time.monotonic()
    client.post("/chat", data={"message": text, "csrf": csrf})
    reply = transcript("juniper-vale")[-1]
    print(f"[simulated owner Juniper] {text}\n[representative, {time.monotonic() - started:.1f} s] {reply['text']}\n"
          f"  changes: {reply['changes']}  notices: {reply.get('notices')}  tools: {reply['tools']}")
    return reply


def change_requirements():
    print("[simulated owner Juniper] approves version 3:", decide_on_page("juniper-vale"))
    time.sleep(2)
    client, csrf, _ = sign_in("juniper-vale", state("juniper-vale", "credentials.json")["owner_password"])

    revision = load_preferences(PREFERENCES)["revision"]
    say(client, csrf, "Please add a soft preference: I would like a place with a hot tub if possible. It is only a "
                      "wish, not a requirement.")
    store = load_preferences(PREFERENCES)
    added = [p for p in store["preferences"] if p["kind"] == "soft" and "tub" in p["text"].lower()]
    time.sleep(4)
    group = view()["group"]
    check("a soft preference saves at once and does not restart the group",
          store["revision"] == revision + 1 and len(added) == 1 and group["current_version"] == 3
          and group["state"] == "AwaitingOwners", json.dumps(added))

    reply = say(client, csrf, "Lower my weekend trip budget cap to $300 per person. It is still a hard limit.")
    page = client.get("/chat").text
    found = re.search(r'name="thread_id" value="([^"]+)"><button name="choice" value="confirm"', page)
    cap = current(load_preferences(PREFERENCES), "trip-budget-cap")
    check("the hard requirement change waits for the owner's confirmation",
          found is not None and cap["value"] == 400 and any(c.get("pending") for c in reply["changes"]),
          f"stored cap {cap['value']}; confirm card shown: {found is not None}")
    if not found:
        return
    client.post("/confirm", data={"thread_id": found.group(1), "choice": "confirm", "csrf": csrf})
    entry = transcript("juniper-vale")[-1]
    cap = current(load_preferences(PREFERENCES), "trip-budget-cap")
    print(f"[simulated owner Juniper] presses Confirm -> {entry['changes']} notices: {entry.get('notices')}")
    check("after Confirm the cap is saved and the group is told its inputs changed",
          (cap["kind"], cap["value"]) == ("hard", 300) and any("re-evaluating" in n for n in entry.get("notices", [])),
          json.dumps(entry.get("notices")))

    result = wait_for(("AwaitingOwners", "Blocked", "Agreed"), version=5)
    by_version = {p["version"]: p for p in result["proposals"]}
    v3, v4 = by_version[3], by_version.get(4, {})
    juniper_v4 = next((e for e in v4.get("evaluations", []) if e["name"] == "Juniper Vale"), {})
    check("version 4 re-evaluates the same terms and draws Juniper's objection on the cost",
          v4.get("terms_digest") == v3["terms_digest"] and juniper_v4.get("verdict") == "objection" and
          {"category": "hard_requirement", "field": "cost_per_person_usd"} in juniper_v4.get("reasons", []),
          json.dumps(juniper_v4.get("reasons")))
    check("version 3 is superseded with Juniper's approval kept as history",
          v3["status"] == "superseded" and [d["name"] for d in v3["decisions"]] == ["Juniper Vale"])
    check("the group moves on to version 5 (mill-creek) awaiting owners",
          result["group"]["state"] == "AwaitingOwners" and by_version.get(5, {}).get("option_id") == "mill-creek",
          f"{result['group']['state']} v{result['group']['current_version']}")

    rowan_token = state("rowan-thistle", "credentials.json")["owner_token"]
    pending_v3 = httpx.get(f"{COORDINATOR}/api/owner/pending", headers={"Authorization": f"Bearer {rowan_token}"})
    old = httpx.post(f"{COORDINATOR}/api/groups/{GROUP}/decisions", headers={"Authorization": f"Bearer {rowan_token}"},
                     json={"proposal_id": f"{GROUP}-v3", "proposal_version": 3, "terms_digest": v3["terms_digest"],
                           "evaluation_id": "not-current", "decision": "approve", "operation_id": "e5-stale"})
    check("an approval of version 3 submitted now returns review needed",
          old.status_code == 409 and "review needed" in old.json()["detail"] and
          all(p["proposal_version"] != 3 for p in pending_v3.json()["pending"]), f"HTTP {old.status_code}")
    juniper_page = page_client("juniper-vale", timeout=30)
    juniper_page.post("/login", data={"password": state("juniper-vale", "credentials.json")["owner_password"]})
    check("Juniper's decisions page marks her version 3 approval stale",
          "Stale: the group moved on to version 5" in juniper_page.get("/").text)


def agree():
    for persona in ("juniper-vale", "rowan-thistle"):
        print(f"[simulated owner {persona}] approves version 5:", decide_on_page(persona))
    result = wait_for(("Agreed", "Blocked"))
    check("both owners approve version 5 and the group reaches Agreed after freshness checks",
          result["group"]["state"] == "Agreed" and result["group"]["current_version"] == 5, result["group"]["state"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rowan-log", type=Path, help="log file for the restarted Rowan Thistle representative")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    restart_rowan_mid_round(args.rowan_log)
    change_requirements()
    agree()
    print(f"{sum(passed for _, passed, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
