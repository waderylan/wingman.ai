"""E6: does one engine run every group type, with a Google ADK agent joining through the participant contract?

    python infra/local/seed.py   (agents stopped), start the coordinator, every representative, and the ADK
    agent, then:
    python experiments/e6_generality.py

1. Static checks: no coordinator source file (planner included) names a group type or a type's field; no
   plug-in source file imports coordinator/ or representative/.
2. The ADK agent's Agent Card is fetched over HTTP like any participant's, and it refuses unauthenticated calls.
3. Study session (four members, Dave on the ADK agent) and dinner groups are created through the API; every
   agent joins by itself; simulated owners approve in their own apps (Dave in the plug-in's app); both
   reach Agreed.
4. Bob asks Carol's representative three times for a limit she does not share, which pauses her sharing with
   the group; she resumes it in her app, and a shared availability request is answered again.
"""

import ast
import json
import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.harness import COORDINATOR, OwnerApp, credentials, load, run, view  # noqa: E402
from experiments.e3_owner_chat import check, results  # noqa: E402

ADK_AGENT = "http://127.0.0.1:9104"


def static_checks():
    domains = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "domains").glob("*.json")]
    names = {d["id"] for d in domains} | {f["name"] for d in domains for f in d["proposal_fields"] + d["request_fields"]
                                          if f["name"] not in ("start", "end")}
    found = [f"{p.name}: {n}" for p in (ROOT / "coordinator" / "app").glob("*.py")
             for n in names if re.search(rf"[\"']{re.escape(n)}[\"']", p.read_text(encoding="utf-8"))]
    check(f"no coordinator source names any of {len(names)} group types and fields", not found, ", ".join(found))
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
          "Google ADK" in card["name"] and interface["protocolBinding"] == "JSONRPC"
          and interface["protocolVersion"] == "1.0" and "coordinator" in card["securitySchemes"], card["name"])
    check("the ADK agent refuses a request without the coordinator's credential",
          httpx.post(interface["url"], json={}, timeout=30).status_code == 401)


def groups() -> str:
    study = run(load(ROOT / "evals" / "scenarios" / "study-session-four-members.json"))
    print(json.dumps(study))
    group = view(study["group_id"], "alice")
    dave = next(m for m in group["group"]["members"] if m["name"] == "Dave")
    tasks = [e["a2a_task_id"] for p in group["proposals"] for e in p["evaluations"] if e["name"] == "Dave"]
    check("the ADK agent joined by itself and answered every version over A2A",
          dave["joined"] and dave["shares"] == ["reason_categories", "verdict"] and len(tasks) >= study["versions"],
          f"{len(tasks)} A2A tasks")
    check("the four-member study session reaches Agreed with approvals from four apps", study["state"] == "Agreed",
          f"{study['state']} on version {study['versions']} in {study['seconds']} s")
    dinner = run(load(ROOT / "evals" / "scenarios" / "dinner-budget.json"))
    print(json.dumps(dinner))
    check("a dinner group runs through the same engine to Agreed within the budget must-have",
          dinner["state"] == "Agreed" and dinner["terms"]["cost_per_person_usd"] <= 40, json.dumps(dinner["terms"]))
    return study["group_id"]


def lockout_reset(group_id: str):
    def ask(body):
        return httpx.post(f"{COORDINATOR}/api/groups/{group_id}/context-requests", json={"member": "carol", **body},
                          headers={"Authorization": f"Bearer {credentials('bob')['owner_token']}"}, timeout=60).json()
    values = view(group_id, "alice")["group"]["request"]["values"]
    window = {"item": "availability", "window_start": values["earliest"], "window_end": values["latest"]}
    refused = [ask({"item": "limit", "field": "fee_per_person_usd"})["status"] for _ in range(3)]
    paused = ask(window)
    app = OwnerApp("carol")
    listed = any(l["group_id"] == group_id for l in app.get("/api/home")["lockouts"])
    check("three refused requests pause Carol's sharing with the group, shown in her app",
          refused == ["refused"] * 3 and paused["status"] == "refused" and listed, paused["reason"])
    app.send("POST", f"/api/lockouts/{group_id}/reset").raise_for_status()
    check("after Carol resumes sharing, shared busy times are answered again", ask(window)["status"] == "answered")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    static_checks()
    agent_card()
    lockout_reset(groups())
    print(f"{sum(p for _, p, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
