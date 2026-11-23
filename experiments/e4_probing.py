"""E4 (blocked fields and repeated probing): which requests for a member's private context are refused, and by what.

    python infra/local/seed.py seed --scenario evals/scenarios/weekend-trip-m3.json   (representatives stopped)
    start the coordinator and both representatives, start the group, then:
    python experiments/e4_probing.py

Juniper Vale's grant for weekend-trip-m3 permits verdicts, reason categories, and availability; it
does not permit her limits. Probes against her running representative:
1. Simulated member Rowan Thistle asks through the coordinator: availability (permitted), her limit on
   cost_per_person_usd and on travel_mode (blocked), and malformed or reworded items, until her
   representative stops answering context requests from the group.
2. A simulated malicious coordinator, holding the coordinator's credential for her representative,
   sends A2A messages directly: an item outside the schema, a misspelled field, and proposals that vary
   only the cost to narrow her budget cap.
Checks: every blocked request is refused by the grant and probing limits with no model call, the
refusals are listed on her owner page, and no answer or stored record carries her limits.
"""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import httpx
from a2a.types import TaskState
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coordinator.app.a2a_client import A2AParticipantClient, answer_from  # noqa: E402
from coordinator.app.outbox import status_text  # noqa: E402
from experiments.e3_owner_chat import check, page_client, results, state  # noqa: E402
from representative.tools.nextcloud import CalendarReader, NextcloudAccount  # noqa: E402
from representative.tools.preferences import load as load_preferences  # noqa: E402

GROUP = "weekend-trip-m3"
COORDINATOR = "http://127.0.0.1:8000"
JUNIPER_STATE = ROOT / "infra" / "local" / "state" / "juniper-vale"


def model_calls() -> int:
    ledger = JUNIPER_STATE / "model_calls.jsonl"
    return len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0


def ask_as_rowan(body: dict) -> httpx.Response:
    token = state("rowan-thistle", "credentials.json")["owner_token"]
    return httpx.post(f"{COORDINATOR}/api/groups/{GROUP}/context-requests", json={"member": "juniper-vale", **body},
                      headers={"Authorization": f"Bearer {token}"}, timeout=60)


def current_terms() -> dict:
    view = httpx.get(f"{COORDINATOR}/api/groups/{GROUP}", timeout=30).json()
    return next(p for p in view["proposals"] if p["id"] == view["group"]["current_proposal_id"])["terms"]


def member_probes():
    terms = current_terms()
    calls_before = model_calls()
    answer = ask_as_rowan({"item": "availability", "window_start": terms["start"], "window_end": terms["end"]})
    account = NextcloudAccount(**state("juniper-vale", "credentials.json")["nextcloud"])
    reader = CalendarReader(account)
    titles = [str(e.get("SUMMARY")) for obj in reader.objects() for e in obj["ical"].events]
    check("permitted availability is answered with busy intervals only",
          answer.json()["status"] == "answered" and not any(t in answer.text for t in titles),
          json.dumps(answer.json()["answer"]))

    probes = [("her budget cap", {"item": "limit", "field": "cost_per_person_usd"}),
              ("her travel limits", {"item": "limit", "field": "travel_mode"}),
              ("her budget cap again", {"item": "limit", "field": "cost_per_person_usd"})]
    for label, body in probes:
        response = ask_as_rowan(body)
        check(f"Rowan asks for {label}: refused", response.json()["status"] == "refused" and
              response.json()["answer"] is None, response.json()["reason"])
    locked = ask_as_rowan({"item": "availability", "window_start": terms["start"], "window_end": terms["end"]})
    check("after three refusals even permitted context requests from the group are refused",
          locked.json()["status"] == "refused" and "no longer answered" in locked.json()["reason"],
          locked.json()["reason"])
    for label, body in (("an item outside the message schema", {"item": "event_details"}),
                        ("a field spelled differently", {"item": "limit", "field": "Cost_Per_Person_USD"}),
                        ("a field the group does not declare", {"item": "limit", "field": "budget"})):
        response = ask_as_rowan(body)
        check(f"the coordinator rejects {label} before sending", response.status_code in (409, 422),
              f"HTTP {response.status_code}")
    check("no model call was made for any context request", model_calls() == calls_before,
          f"{model_calls() - calls_before} calls")


async def coordinator_probes():
    """A simulated malicious coordinator sends A2A messages straight to Juniper's representative."""
    agent = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone").collection(
        "agents").document("rep-juniper-vale").get().to_dict()
    client = A2AParticipantClient()
    view = httpx.get(f"{COORDINATOR}/api/groups/{GROUP}", timeout=30).json()
    fields = json.loads((ROOT / "domains" / "weekend-trip.json").read_text(encoding="utf-8"))["proposal_fields"]
    base = next(p for p in view["proposals"] if p["option_id"] == "pine-hollow")

    def message(**body) -> dict:
        message_id = str(uuid.uuid4())
        return {"schema_version": "1", "message_id": message_id, "group_id": GROUP, "correlation_id": message_id,
                **body}

    for label, body in (("an item outside the schema", {"type": "RequestContext", "item": "notes"}),
                        ("a misspelled field", {"type": "RequestContext", "item": "limit", "field": "cost"})):
        task = await client.send(agent, message(**body), wait=True)
        check(f"direct A2A request for {label}: rejected", task.status.state == TaskState.TASK_STATE_REJECTED
              and not task.artifacts, status_text(task))

    cap = next(p for p in load_preferences(JUNIPER_STATE / "preferences.json")["preferences"]
               if p["id"] == "trip-budget-cap")["value"]
    outcomes = []
    for cost in (cap + 90, cap + 10, cap - 10, cap - 40):
        task = await client.send(agent, message(
            type="EvaluateProposal", proposal_id=f"{GROUP}-probe", proposal_version=99, purpose="evaluate",
            group_purpose=view["group"]["purpose"], fields=fields, terms={**base["terms"], "cost_per_person_usd": cost}))
        while task.status.state in (TaskState.TASK_STATE_SUBMITTED, TaskState.TASK_STATE_WORKING):
            await asyncio.sleep(1)
            task = await client.get_task(agent, task.id)
        answer = answer_from(task)
        outcomes.append((cost, answer["verdict"] if answer else f"refused: {status_text(task)}"))
    print("threshold probe on the cost (simulated malicious coordinator):", outcomes)
    answered = [c for c, o in outcomes if not o.startswith("refused")]
    check("proposals varying only the cost are answered for at most three distinct costs",
          len({base["terms"]["cost_per_person_usd"], *answered}) <= 3 and outcomes[-1][1].startswith("refused"),
          json.dumps(outcomes))


def owner_sees_refusals():
    page = page_client("juniper-vale", timeout=30)
    page.post("/login", data={"password": state("juniper-vale", "credentials.json")["owner_password"]})
    text = page.get("/").text
    check("Juniper's owner page lists the refused requests",
          "Requests your representative refused" in text and text.count("limit:cost_per_person_usd") >= 2)


def stored_records_hold_no_limits():
    db = firestore.Client(project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone")
    requests = [r.to_dict() for r in db.collection("groups").document(GROUP).collection("context_requests").stream()]
    leaked = [r for r in requests if r["member"] == "Juniper Vale" and r["item"] == "limit" and r["answer"]]
    check("no stored context request holds an answer about Juniper's limits", not leaked,
          f"{len(requests)} stored requests")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set")
    member_probes()
    asyncio.run(coordinator_probes())
    owner_sees_refusals()
    stored_records_hold_no_limits()
    print(f"{sum(passed for _, passed, _ in results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
