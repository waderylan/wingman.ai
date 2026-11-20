"""Seeds the local demo from a scenario, or starts a seeded group.

    python infra/local/seed.py seed [--scenario evals/scenarios/weekend-trip-m1.json]
    python infra/local/seed.py start [--scenario ...]

`seed` runs only against the Firestore emulator (FIRESTORE_EMULATOR_HOST). It clears the
emulator and each member's representative state directory, then writes owner and agent
records, the group in Draft, and each representative's credentials, grant, and anchor shift.
Dates are shifted by whole weeks so the anchor week (Monday 2030-01-07) is the coming week.
"""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.cloud import firestore

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app.proposals import term_errors  # noqa: E402
from coordinator.app.schemas import validation_errors  # noqa: E402

ANCHOR_MONDAY = date(2030, 1, 7)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
PROJECT = os.environ.get("GCP_PROJECT_ID") or "demo-capstone"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def require_valid(schema: str, document, label: str):
    errors = validation_errors(schema, document)
    if errors:
        raise SystemExit(f"{label} is invalid: {errors}")


def anchor_shift_weeks(today: date) -> int:
    coming_monday = today + timedelta(days=7 - today.weekday())
    return (coming_monday - ANCHOR_MONDAY).days // 7


def shift_terms(terms: dict, fields: list[dict], weeks: int, zone: ZoneInfo) -> dict:
    shifted = dict(terms)
    for f in fields:
        if f["type"] == "datetime":
            local = datetime.fromisoformat(terms[f["name"]]).astimezone(zone)
            shifted[f["name"]] = (local + timedelta(weeks=weeks)).isoformat()
    return shifted


def seed(scenario_path: Path):
    emulator = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not emulator:
        raise SystemExit("FIRESTORE_EMULATOR_HOST is not set; seed only runs against the emulator")
    scenario = load(scenario_path)
    require_valid("scenario.schema.json", scenario, scenario_path.name)
    domain = load(ROOT / "domains" / f"{scenario['domain']}.json")
    require_valid("domain.schema.json", domain, f"domain {scenario['domain']}")
    fields = domain["proposal_fields"]
    weeks = anchor_shift_weeks(datetime.now(LOS_ANGELES).date())
    options = [{"id": o["id"], "terms": shift_terms(o["terms"], fields, weeks, ZoneInfo(scenario["timezone"]))}
               for o in scenario["options"]]
    for option in options:
        if term_errors(fields, option["terms"]):
            raise SystemExit(f"option {option['id']}: {term_errors(fields, option['terms'])}")

    for member in scenario["members"]:
        state_dir = ROOT / load(ROOT / "representative" / "config" / f"{member['persona']}.json")["data_dir"]
        try:
            if state_dir.exists():
                shutil.rmtree(state_dir)
        except PermissionError:
            raise SystemExit(f"{state_dir} is in use; stop the representatives before seeding")
    httpx.delete(f"http://{emulator}/emulator/v1/projects/{PROJECT}/databases/(default)/documents").raise_for_status()
    db = firestore.Client(project=PROJECT)
    members, logins = [], []
    for member in scenario["members"]:
        persona_id = member["persona"]
        persona_dir = ROOT / "data" / "personas" / persona_id
        profile = load(persona_dir / "profile.json")
        require_valid("persona-profile.schema.json", profile, f"{persona_id} profile")
        require_valid("persona-preferences.schema.json", load(persona_dir / "preferences.json"), f"{persona_id} preferences")
        config = load(ROOT / "representative" / "config" / f"{persona_id}.json")
        credentials = {"owner_token": secrets.token_urlsafe(32), "owner_password": secrets.token_urlsafe(9),
                       "coordinator_token": secrets.token_urlsafe(32), "session_secret": secrets.token_urlsafe(32)}
        agent_id = f"rep-{persona_id}"
        db.collection("owners").document(persona_id).set({
            "name": profile["name"], "token_hash": hashlib.sha256(credentials["owner_token"].encode()).hexdigest(),
            "simulated": True})
        db.collection("agents").document(agent_id).set({
            "owner_id": persona_id, "a2a_url": config["a2a"]["public_url"],
            "coordinator_token": credentials["coordinator_token"]})

        state_dir = ROOT / config["data_dir"]
        state_dir.mkdir(parents=True)
        (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
        (state_dir / "seed.json").write_text(json.dumps({"anchor_shift_weeks": weeks}), encoding="utf-8")
        (state_dir / "grants.json").write_text(json.dumps(
            {scenario["id"]: {**member["grant"], "revoked": False}}, indent=2), encoding="utf-8")

        members.append({"owner_id": persona_id, "agent_id": agent_id, "name": profile["name"],
                        "role": member["role"], "required": member["required"],
                        "grant_revision": member["grant"]["revision"]})
        logins.append((profile["name"], config["owner_page_port"], credentials["owner_password"]))

    group_ref = db.collection("groups").document(scenario["id"])
    group_ref.set({
        "id": scenario["id"], "title": scenario["title"], "purpose": scenario["purpose"],
        "domain_title": domain["title"], "proposal_fields": fields, "options": options, "tried_options": [],
        "members": members, "member_owner_ids": [m["owner_id"] for m in members], "state": "Draft",
        "round": 0, "current_version": 0, "current_proposal_id": None, "rechecking": False, "blocker": None,
        "limits": scenario["limits"], "agreement_rule": scenario["agreement_rule"], "simulated": True,
        "event_seq": 1, "revision": 1, "updated_at": datetime.now(LOS_ANGELES)})
    group_ref.collection("events").document("000001").set({
        "seq": 1, "at": datetime.now(LOS_ANGELES), "kind": "setup",
        "text": f"group created from scenario {scenario['id']} with simulated personas"})

    print(f"Seeded group {scenario['id']} (Draft); anchor week shifted by {weeks} weeks.")
    print(f"Group page: http://127.0.0.1:8000/groups/{scenario['id']}")
    for name, port, password in logins:
        print(f"Approvals page for {name} (simulated): http://127.0.0.1:{port}  password: {password}")


def start(scenario_path: Path):
    scenario = load(scenario_path)
    organizer = next(m for m in scenario["members"] if m["role"] == "organizer")
    config = load(ROOT / "representative" / "config" / f"{organizer['persona']}.json")
    credentials = load(ROOT / config["data_dir"] / "credentials.json")
    response = httpx.post(f"{config['coordinator_url']}/api/groups/{scenario['id']}/start",
                          headers={"Authorization": f"Bearer {credentials['owner_token']}"}, timeout=30)
    print(response.status_code, response.json())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["seed", "start"])
    parser.add_argument("--scenario", type=Path, default=ROOT / "evals" / "scenarios" / "weekend-trip-m1.json")
    args = parser.parse_args()
    (seed if args.command == "seed" else start)(args.scenario)


if __name__ == "__main__":
    main()
