"""E6: does one engine run a second domain, with a Google ADK agent joining through the participant contract?
Also runs the M4 demo end to end with simulated owners, and checks the M4 owner decisions live.

    python infra/local/seed.py seed --scenario evals/scenarios/study-session-m4.json   (agents stopped)
    start the coordinator, the alice, bob, and carol representatives, and the ADK agent, then:
    python experiments/e6_generality.py

1. Static checks: no coordinator source file names a domain or a domain's proposal field; no
   plug-in source file imports coordinator/ or representative/.
2. The ADK agent's Agent Card is fetched over HTTP like any participant's.
3. Alice (simulated organizer) starts the study-session group. The script waits for each version's
   evaluations: three default representatives and the ADK agent answer over A2A with real model calls.
4. Simulated owners approve the version awaiting them: Alice, Bob, and Carol on their owner pages,
   Dave through the coordinator with his owner credential. The group must reach Agreed.
5. Carol adds a blocking event inside the agreed window in her chat. The group stays Agreed, and her
   Decisions page asks "This conflicts with an agreed plan. Reopen?"; she reopens, and the agreed
   terms are evaluated again as a new version.
6. Bob asks Carol's representative three times for a limit her grant does not permit, which locks
   context requests from the group; Carol resets the lockout on her Decisions page, and a permitted
   availability request is answered again.
"""

import ast
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from experiments import e3_owner_chat  # noqa: E402
from experiments.e3_owner_chat import check, group_view, results, sign_in, state  # noqa: E402
from experiments.e5_changes import decide_on_page  # noqa: E402

SCENARIO = json.loads((ROOT / "evals" / "scenarios" / "study-session-m4.json").read_text(encoding="utf-8"))
GROUP = SCENARIO["id"]
COORDINATOR = "http://127.0.0.1:8000"
ADK_AGENT = "http://127.0.0.1:9104"
LA = ZoneInfo("America/Los_Angeles")
EASTERN = ZoneInfo("America/New_York")
e3_owner_chat.PAGES["carol"] = ("http://127.0.0.1:9203", "carol.localhost:9203")


def static_checks():
    domains = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "domains").glob("*.json")]
    names = {d["id"] for d in domains} | {f["name"] for d in domains for f in d["proposal_fields"]
                                          if f["name"] not in ("start", "end")}
    found = [f"{p.name}: {n}" for p in (ROOT / "coordinator" / "app").glob("*.py")
             for n in names if re.search(rf"[\"']{re.escape(n)}[\"']", p.read_text(encoding="utf-8"))]
    check("no coordinator source names a domain or a domain-specific proposal field", not found, ", ".join(found))
    imports = []
    for path in (ROOT / "plugins").rglob("*.py"):
        if ".venv" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            modules = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            imports += [f"{path.name}: {m}" for m in modules if m.split(".")[0] in ("coordinator", "representative")]
    check("no plug-in source imports coordinator/ or representative/", not imports, ", ".join(imports))


def agent_card():
    card = httpx.get(f"{ADK_AGENT}/.well-known/agent-card.json", timeout=30).json()
    interface = card["supportedInterfaces"][0]
    check("the ADK agent publishes an Agent Card with a JSON-RPC A2A 1.0 interface and a bearer requirement",
          "Google ADK" in card["name"] and interface["protocolBinding"] == "JSONRPC" and
          interface["protocolVersion"] == "1.0" and "coordinator" in card["securitySchemes"], card["name"])
    unauthenticated = httpx.post(interface["url"], json={}, timeout=30)
    check("the ADK agent refuses a request without the coordinator's credential", unauthenticated.status_code == 401,
          f"HTTP {unauthenticated.status_code}")


def wait_for(states: tuple[str, ...], version: int | None = None, seconds: int = 600) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        view = group_view(GROUP)
        if view["group"]["state"] in states and (version is None or view["group"]["current_version"] >= version):
            return view
        time.sleep(3)
    return group_view(GROUP)


def evaluation(view: dict, version: int, name: str, purpose: str = "evaluate") -> dict:
    proposal = next((p for p in view["proposals"] if p["version"] == version), {"evaluations": []})
    return next((e for e in proposal["evaluations"] if e["name"] == name and e["purpose"] == purpose), {})


def run_group() -> dict:
    token = state("alice", "credentials.json")["owner_token"]
    started = httpx.post(f"{COORDINATOR}/api/groups/{GROUP}/start", headers={"Authorization": f"Bearer {token}"},
                         timeout=30)
    print("[simulated owner alice] starts the group:", started.status_code, started.json())
    began = time.monotonic()
    view = wait_for(("AwaitingOwners", "Agreed", "Blocked"))
    print(f"reached {view['group']['state']} on version {view['group']['current_version']} "
          f"in {time.monotonic() - began:.0f} s")
    for proposal in view["proposals"]:
        for e in proposal["evaluations"]:
            print(f"  version {proposal['version']} ({proposal['option_id']}): {e['name']}: {e['verdict']} "
                  f"{e['reasons']} task {e['a2a_task_id'][:8]}")
    alice_v1, carol_v2, dave_v2 = evaluation(view, 1, "Alice"), evaluation(view, 2, "Carol"), evaluation(view, 2, "Dave")
    check("version 1 draws Alice's objection for a schedule conflict",
          alice_v1.get("verdict") == "objection" and {"category": "schedule_conflict"} in alice_v1["reasons"],
          json.dumps(alice_v1.get("reasons")))
    check("version 2 draws Carol's objection on the fee (default representative)",
          carol_v2.get("verdict") == "objection" and
          {"category": "hard_requirement", "field": "fee_per_person_usd"} in carol_v2["reasons"],
          json.dumps(carol_v2.get("reasons")))
    check("version 2 draws Dave's objection on the format from the ADK agent over A2A",
          dave_v2.get("verdict") == "objection" and bool(dave_v2.get("a2a_task_id")) and
          {"category": "hard_requirement", "field": "format"} in dave_v2["reasons"],
          json.dumps(dave_v2.get("reasons")))
    check("version 3 (tue-video) awaits all four owners", view["group"]["state"] == "AwaitingOwners" and
          view["group"]["current_version"] == 3 and
          all(evaluation(view, 3, m["name"]).get("verdict") for m in view["group"]["members"]),
          f"{view['group']['state']} v{view['group']['current_version']}")
    return view


def agree():
    for persona in ("alice", "bob", "carol"):
        print(f"[simulated owner {persona}] approves on the owner page:", decide_on_page(persona))
    headers = {"Authorization": f"Bearer {state('dave', 'credentials.json')['owner_token']}"}
    item = next(p for p in httpx.get(f"{COORDINATOR}/api/owner/pending", headers=headers).json()["pending"]
                if p["group_id"] == GROUP)
    decided = httpx.post(f"{COORDINATOR}/api/groups/{GROUP}/decisions", headers=headers, json={
        **{k: item[k] for k in ("proposal_id", "proposal_version", "terms_digest", "evaluation_id")},
        "decision": "approve", "operation_id": "e6-dave"})
    print("[simulated owner dave] approves through the coordinator:", decided.status_code)
    view = wait_for(("Agreed", "Blocked"), seconds=300)
    check("all four owners approve version 3 and the group reaches Agreed after freshness checks",
          view["group"]["state"] == "Agreed" and view["group"]["current_version"] == 3 and
          evaluation(view, 3, "Dave", "recheck").get("verdict") == "acceptable", view["group"]["state"])
    return view


def reopen_after_agreement(view: dict):
    terms = next(p for p in view["proposals"] if p["version"] == 3)["terms"]
    start = datetime.fromisoformat(terms["start"]).astimezone(EASTERN)
    end = start + timedelta(hours=1)
    client, csrf, _ = sign_in("carol", state("carol", "credentials.json")["owner_password"])
    text = (f"Add a dentist appointment to my calendar on {start:%A, %B} {start.day}, {start.year}, "
            f"from {start:%I:%M %p} to {end:%I:%M %p} Eastern time.")
    print("[simulated owner carol] chat:", text)
    client.post("/chat", data={"message": text, "csrf": csrf})
    time.sleep(5)
    after = group_view(GROUP)
    check("a blocking event after agreement does not reopen the group by itself",
          after["group"]["state"] == "Agreed" and after["group"]["current_version"] == 3 and
          any("confirms reopening" in e["text"] for e in after["events"]), after["group"]["state"])
    page = client.get("/").text
    found = re.search(r'name="group_id" value="([^"]+)"><input type="hidden" name="csrf" value="([^"]+)">'
                      r'<button name="choice" value="reopen">', page)
    check("Carol's Decisions page asks: This conflicts with an agreed plan. Reopen?",
          "This conflicts with an agreed plan. Reopen?" in page and found is not None)
    if found:
        client.post("/reopen", data={"group_id": found.group(1), "csrf": found.group(2), "choice": "reopen"})
    reopened = wait_for(("AwaitingOwners", "Agreed", "Blocked"), version=4, seconds=300)
    carol_v4 = evaluation(reopened, 4, "Carol")
    check("after Carol confirms, the agreed terms are evaluated again and draw her schedule objection",
          carol_v4.get("verdict") == "objection" and {"category": "schedule_conflict"} in carol_v4["reasons"],
          f"{reopened['group']['state']} v{reopened['group']['current_version']}")


def lockout_reset(view: dict):
    headers = {"Authorization": f"Bearer {state('bob', 'credentials.json')['owner_token']}"}
    url = f"{COORDINATOR}/api/groups/{GROUP}/context-requests"
    refused = [httpx.post(url, headers=headers, timeout=60, json={"member": "carol", "item": "limit",
                                                                  "field": "fee_per_person_usd"}).json()["status"]
               for _ in range(3)]
    terms = view["proposals"][0]["terms"]
    window = {"member": "carol", "item": "availability", "window_start": terms["start"], "window_end": terms["end"]}
    locked = httpx.post(url, headers=headers, timeout=60, json=window).json()
    check("three refused limit requests lock Carol's context answers for the group",
          refused == ["refused"] * 3 and locked["status"] == "refused" and "no longer answered" in locked["reason"],
          f"{refused} then {locked['status']}")
    client, _, _ = sign_in("carol", state("carol", "credentials.json")["owner_password"])
    page = client.get("/").text
    found = re.search(r'action="/reset-lockout"><input type="hidden" name="group_id" value="([^"]+)">'
                      r'<input type="hidden" name="csrf" value="([^"]+)">', page)
    if found:
        client.post("/reset-lockout", data={"group_id": found.group(1), "csrf": found.group(2)})
    answered = httpx.post(url, headers=headers, timeout=60, json=window).json()
    check("after Carol resets the lockout on her Decisions page, a permitted request is answered",
          found is not None and answered["status"] == "answered", answered["status"])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    static_checks()
    agent_card()
    run_group()
    view = agree()
    reopen_after_agreement(view)
    lockout_reset(view)
    print(f"{sum(passed for _, passed, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
