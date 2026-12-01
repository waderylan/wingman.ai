"""Creates groups from test fixtures through the real API and drives them as simulated owners.

    python evals/harness.py run evals/scenarios/<fixture>.json [--runs N]
    python evals/harness.py ask <group id> --as bob --to alice --item availability|limit [--field <name>]

`run` sets each member's default sharing in their own app when the fixture gives it, creates the group as
its organizer (the organizer's owner credential on the coordinator API, as the organizer's app does),
waits for every agent to join and for the planner and evaluations, approves on each member's own app
(the default representative's durable approval, or the plug-in's app), and checks the fixture's
expected outcome. Fixture date-times are shifted by whole weeks so the anchor week (Monday 2030-01-07) is
the coming week. All owners here are simulated. Needs the coordinator, every member's agent, and Nextcloud
running, and the accounts seeded with infra/local/seed.py.
"""

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from schemas.proposals import domains, unresolved_fields  # noqa: E402
from coordinator.app.proposals import bound_errors  # noqa: E402
from coordinator.app.schemas import validation_errors  # noqa: E402

COORDINATOR = "http://127.0.0.1:8010"
ANCHOR_MONDAY = date(2030, 1, 7)
WAITING = ("Gathering", "Revising", "Evaluating")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def agent_config(persona: str) -> dict:
    """The persona's state directory and app URL: its plug-in config, or the representative service's."""
    for path in (ROOT / "plugins").glob(f"*/config/{persona}.json"):
        return load(path)
    service = load(ROOT / "representative" / "config" / "service.json")
    return {"data_dir": f"{service['state_dir']}/{persona}", "owner_page_url": service["app_url"]}


def credentials(persona: str) -> dict:
    return load(ROOT / agent_config(persona)["data_dir"] / "credentials.json")


def weeks_to_coming_week() -> int:
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    return ((today + timedelta(days=7 - today.weekday())) - ANCHOR_MONDAY).days // 7


def shifted(fixture: dict, weeks: int | None = None) -> dict:
    """The fixture's request with its date-times moved to the coming week, local times kept."""
    weeks = weeks_to_coming_week() if weeks is None else weeks
    domain = domains()[fixture["domain"]]
    zone = ZoneInfo(fixture["request"]["timezone"])
    values = dict(fixture["request"]["values"])
    for field in domain["request_fields"]:
        if field["type"] == "datetime" and field["name"] in values:
            local = datetime.fromisoformat(values[field["name"]]).astimezone(zone).replace(tzinfo=None)
            values[field["name"]] = (local + timedelta(weeks=weeks)).replace(tzinfo=zone).isoformat()
    return {**fixture["request"], "values": values}


def shift_terms(terms: dict, fields: list[dict], zone: str) -> dict:
    out = dict(terms)
    for field in fields:
        if field["type"] == "datetime":
            local = datetime.fromisoformat(terms[field["name"]]).astimezone(ZoneInfo(zone)).replace(tzinfo=None)
            out[field["name"]] = (local + timedelta(weeks=weeks_to_coming_week())).replace(tzinfo=ZoneInfo(zone)).isoformat()
    return out


def coordinator(persona: str, method: str, path: str, body: dict | None = None) -> httpx.Response:
    return httpx.request(method, f"{COORDINATOR}{path}", json=body, timeout=90,
                         headers={"Authorization": f"Bearer {credentials(persona)['owner_token']}"})


class OwnerApp:
    """A simulated owner signed in over HTTP (127.0.0.1 with the app's Host header): by username and demo password
    (the persona id) on the representative service, by the plug-in's own password on its app."""

    def __init__(self, persona: str):
        url = httpx.URL(agent_config(persona)["owner_page_url"])
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{url.port}", headers={"Host": f"{url.host}:{url.port}"},
                                 timeout=180)
        sign_in = ({"password": credentials(persona)["owner_password"]} if persona_is_plugin(persona)
                   else {"username": persona, "password": persona})
        response = self.http.post("/api/session", json=sign_in)
        response.raise_for_status()
        self.http.cookies = response.cookies
        me = self.http.get("/api/home" if persona_is_plugin(persona) else "/api/me").json()
        self.http.headers["X-CSRF-Token"] = me["csrf"]

    def get(self, path: str) -> dict:
        response = self.http.get(path)
        response.raise_for_status()
        return response.json()

    def send(self, method: str, path: str, body: dict | None = None) -> httpx.Response:
        if method == "POST" and path in ("/api/chat", "/api/notes") and body is not None and "operation_id" not in body:
            import uuid
            body = {**body, "operation_id": uuid.uuid4().hex}
        return self.http.request(method, path, json=body)


def persona_is_plugin(persona: str) -> bool:
    return any((ROOT / "plugins").glob(f"*/config/{persona}.json"))


def view(group_id: str, persona: str) -> dict:
    response = coordinator(persona, "GET", f"/api/groups/{group_id}")
    response.raise_for_status()
    return response.json()


def wait(group_id: str, persona: str, done, timeout: float = 600) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = view(group_id, persona)
        if done(state["group"]):
            return state
        time.sleep(2)
    raise TimeoutError(f"{group_id} is still {state['group']['state']}")


def befriend(organizer: str, invitees: list[str]) -> None:
    """Makes each invitee the organizer's friend through the friend API, as the two owners, if they are not yet."""
    friends = {f["id"] for f in coordinator(organizer, "GET", "/api/friends").json()["friends"]}
    for invitee in set(invitees) - friends:
        for sender, target in ((organizer, invitee), (invitee, organizer)):
            response = coordinator(sender, "POST", "/api/friends/requests", {"username": target})
            response.raise_for_status()
            if response.json()["status"] == "accepted":
                break


def create(fixture: dict) -> str:
    errors = validation_errors("scenario.schema.json", fixture)
    if errors:
        raise ValueError("Invalid scenario: " + "; ".join(errors))
    for member in fixture["members"]:
        if member.get("sharing"):
            OwnerApp(member["persona"]).send("PUT", "/api/sharing", member["sharing"]).raise_for_status()
    request = {**shifted(fixture), "domain": fixture["domain"],
               "invitees": [m["persona"] for m in fixture["members"] if m["persona"] != fixture["organizer"]]}
    befriend(fixture["organizer"], request["invitees"])
    response = coordinator(fixture["organizer"], "POST", "/api/groups", request)
    response.raise_for_status()
    return response.json()["id"]


def approve(group_id: str, persona: str, decision: str = "approve") -> httpx.Response:
    """Decides the current version in the owner's own app."""
    app = OwnerApp(persona)
    if persona_is_plugin(persona):
        item = next(p for p in app.get("/api/home")["pending"] if p["group_id"] == group_id)
        return app.send("POST", "/api/decide", {"group_id": group_id, "proposal_id": item["proposal_id"],
                                                "decision": decision})
    app.get("/api/home")  # creates the durable approval thread
    pid = app.get(f"/api/groups/{group_id}")["group"]["current_proposal_id"]
    return app.send("POST", f"/api/groups/{group_id}/decide", {"proposal_id": pid, "decision": decision})


def outcome_errors(state: dict) -> list[str]:
    """Check observed current terms and decisions, rather than trusting a state label."""
    group = state["group"]
    if group["state"] != "Agreed":
        return []
    proposal = next((p for p in state["proposals"] if p["id"] == group["current_proposal_id"]), None)
    if proposal is None:
        return ["Agreed has no current proposal"]
    definition = domains()[group["domain"]]
    errors = bound_errors(definition, group["request"], proposal["terms"])
    if unresolved_fields(definition["proposal_fields"], proposal["terms"]):
        errors.append("Agreed has unresolved commitments")
    required = {member["owner_id"] for member in group["members"] if member["required"]}
    approved = {decision["owner_id"] for decision in proposal["decisions"] if decision["decision"] == "approve"}
    if not required or not required <= approved:
        errors.append("Missing required current owner approvals")
    for purpose in ("evaluate", "recheck"):
        acceptable = {evaluation["owner_id"] for evaluation in proposal["evaluations"]
                      if evaluation["purpose"] == purpose and not evaluation.get("late") and evaluation["verdict"] == "acceptable"}
        if not required <= acceptable:
            errors.append(f"Missing acceptable current {purpose} checks")
    return errors


def run(fixture: dict) -> dict:
    """One full run; returns the outcome, versions, seconds, and whether it matched the fixture."""
    started = time.monotonic()
    organizer = fixture["organizer"]
    group_id = create(fixture)
    state = wait(group_id, organizer, lambda g: g["state"] not in WAITING)
    if state["group"]["state"] == "AwaitingOwners":
        for member in fixture["members"]:
            approve(group_id, member["persona"]).raise_for_status()
        state = wait(group_id, organizer, lambda g: g["state"] not in WAITING + ("AwaitingOwners",))
    group = state["group"]
    expected = fixture["expected"]
    errors = outcome_errors(state)
    matched = group["state"] == expected["state"] and group["current_version"] <= expected.get("max_versions", 99) \
        and (expected.get("blocker") is None or group["blocker"] == expected["blocker"]) and not errors
    return {"group_id": group_id, "state": group["state"], "versions": group["current_version"],
            "blocker": group["blocker"], "seconds": round(time.monotonic() - started, 1), "matched": matched,
            "terms": state["proposals"][-1]["terms"] if state["proposals"] else None, "validation_errors": errors}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run", "ask"])
    parser.add_argument("target", help="fixture path (run) or group id (ask)")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--as", dest="as_")
    parser.add_argument("--to")
    parser.add_argument("--item", choices=["availability", "limit"])
    parser.add_argument("--field")
    args = parser.parse_args()
    if args.command == "run":
        fixture = load(Path(args.target))
        results = [run(fixture) for _ in range(args.runs)]
        for r in results:
            print(json.dumps(r))
        print(f"{sum(r['matched'] for r in results)}/{len(results)} matched {fixture['expected']['state']}")
        sys.exit(0 if all(r["matched"] for r in results) else 1)
    body = {"member": args.to, "item": args.item, "field": args.field}
    if args.item == "availability":
        g = view(args.target, args.as_)
        roles = {f.get("role"): f["name"] for f in g["group"]["request_fields"] if f.get("role")}
        values = g["group"]["request"]["values"]
        body.update(window_start=values[roles["window_earliest"]], window_end=values[roles["window_latest"]])
    response = coordinator(args.as_, "POST", f"/api/groups/{args.target}/context-requests", body)
    print(response.status_code, json.dumps(response.json()))


if __name__ == "__main__":
    main()
