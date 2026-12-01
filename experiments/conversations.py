"""Real conversations with simulated owners in isolated accounts and a separate coordinator store."""

import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import secrets
import sys
import time
import uuid
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values
from google.cloud import firestore
from coordinator.app.friends import friendship, friendship_id
from experiments.m5a_planning import create_account, start, stop, SimulatedOwner, save
from representative.tools.nextcloud import Notes

BASE = ROOT / "scratch" / "reliability" / "system"
MANIFEST = BASE / "manifest.json"


def exercise(manifest):
    """Exposed conversation regression cases; every actual response is retained locally."""
    report = {"simulated": True, "started_at": datetime.now(ZoneInfo("America/Los_Angeles")).isoformat(),
              "cases": [], "trace": []}
    owners = {name: SimulatedOwner(manifest, name) for name in manifest["owners"]}
    report["runtime"] = {name: owner.get("/api/hello")["runtime"] for name, owner in owners.items()}

    def send(owner, path, body):
        body = {"operation_id": uuid.uuid4().hex, **body}
        began = time.monotonic()
        response = owners[owner].send("POST", path, body)
        report["trace"].append({"owner": owner, "path": path, "input": body,
            "status": response.status_code, "seconds": round(time.monotonic() - began, 2),
            "output": response.json()})
        save(BASE / "conversations.json", report)
        response.raise_for_status()
        return response.json()

    def case(name, run):
        try:
            run()
            result = {"name": name, "passed": True}
        except Exception as exc:
            result = {"name": name, "passed": False, "error": str(exc)}
        report["cases"].append(result)
        save(BASE / "conversations.json", report)
        print(json.dumps(result), flush=True)

    def original_study():
        draft = send("alice", "/api/intake", {"message": "Study session with Bob, 60 minutes, free, either online or in person."})
        draft = send("alice", "/api/intake", {"draft_id": draft["draft_id"], "message": "agentic ai class. dec 1"})
        values = draft["request"]["values"]
        assert "agentic ai" in values.get("activity", "").lower(), draft
        assert values["earliest"][:10] == "2026-12-01" and values["latest"][:10] == "2026-12-02", draft
        assert values["duration_minutes"] == 60 and values.get("cost_per_person_usd") in (None, 0), draft
        assert draft["ready"], draft
        assert draft["request"]["invitees"] == ["bob"], draft
        draft = send("alice", "/api/intake", {"draft_id": draft["draft_id"], "message": "Actually December 2. Keep everything else."})
        values = draft["request"]["values"]
        assert values["earliest"][:10] == "2026-12-02" and values["latest"][:10] == "2026-12-03", draft
        assert "agentic ai" in values["activity"].lower() and draft["ready"], draft

    def study():
        draft = send("bob", "/api/intake", {"message": "Set up a study session with Alice and Carol next Wednesday evening."})
        draft = send("bob", "/api/intake", {"draft_id": draft["draft_id"], "message": "Two hours, online, on distributed systems. Between 6 and 10."})
        before = draft["request"]["values"].copy()
        assert before.get("duration_minutes") == 120, draft
        assert datetime.fromisoformat(before["earliest"]).hour == 18 and datetime.fromisoformat(before["latest"]).hour == 22, draft
        draft = send("bob", "/api/intake", {"draft_id": draft["draft_id"], "message": "Change the topic to databases."})
        assert "databases" in draft["request"]["values"]["activity"].lower(), draft
        for key in ("earliest", "latest", "duration_minutes"):
            assert draft["request"]["values"][key] == before[key], draft
        draft = send("bob", "/api/intake", {"draft_id": draft["draft_id"], "message": "Which details are still missing?"})
        assert draft["request"]["values"].get("cost_per_person_usd") is None, draft
        assert set(draft["request"]["invitees"]) == {"alice", "carol"}, draft
        report.setdefault("drafts", {})["study"] = draft

    def trip():
        draft = send("alice", "/api/intake", {"message": "Plan a weekend trip with Bob and Carol next weekend. Mill Creek is $260 each and Cedar Lake is $390 each. Keep it under $400 per person."})
        draft = send("alice", "/api/intake", {"draft_id": draft["draft_id"], "message": "Two nights, Friday at 6 through Sunday at 5."})
        before = draft["request"]["values"]
        assert before["budget_cap_usd"] == 400, draft
        assert {c["value"]: c["price"] for c in before["options"]} == {"Mill Creek": 260, "Cedar Lake": 390}, draft
        draft = send("alice", "/api/intake", {"draft_id": draft["draft_id"], "message": "Actually, make it the following weekend. Keep everything else."})
        after = draft["request"]["values"]
        assert datetime.fromisoformat(after["earliest"]) - datetime.fromisoformat(before["earliest"]) == timedelta(days=7), draft
        assert after["options"] == before["options"] and draft["ready"], draft

    def dinner():
        draft = send("carol", "/api/intake", {"message": "Dinner with Alice and Bob next Friday between 6 and 9. Luna Trattoria is $35 each. Ember Grill's price is unknown. My cap for this request is $40 each."})
        draft = send("carol", "/api/intake", {"draft_id": draft["draft_id"], "message": "90 minutes."})
        values = draft["request"]["values"]
        assert {c["value"]: c["price"] for c in values["options"]} == {"Luna Trattoria": 35, "Ember Grill": None}, draft
        assert values["budget_cap_usd"] == 40 and values["duration_minutes"] == 90, draft
        draft = send("carol", "/api/intake", {"draft_id": draft["draft_id"], "message": "Ember is $38 per person."})
        assert {c["value"]: c["price"] for c in draft["request"]["values"]["options"]} == {"Luna Trattoria": 35, "Ember Grill": 38}, draft
        assert draft["request"]["values"]["budget_cap_usd"] == 40, draft

    def notes():
        first = send("bob", "/api/chat", {"message": "Create a note titled Dinner preferences: I dislike Ember Grill because it is too noisy."})
        saved = [c for c in first["changes"] if c["kind"] == "note" and c["saved"]]
        assert len(saved) == 1, first
        identity = saved[0]["record"]["id"]
        reply = send("bob", "/api/chat", {"message": "Add that I prefer a quiet table."})
        assert any(c["saved"] and c.get("record", {}).get("id") == identity for c in reply["changes"]), reply
        note = owners["bob"].get(f"/api/notes/{identity}")
        assert "too noisy" in note["content"] and "quiet table" in note["content"], note
        reply = send("bob", "/api/chat", {"message": "Show me what you saved."})
        assert "quiet" in reply["text"].lower(), reply

    def calendar():
        first = send("alice", "/api/chat", {"message": "Add dentist next Tuesday from 10 to 11."})
        saved = [c for c in first["changes"] if c["kind"] == "event" and c["saved"]]
        assert len(saved) == 1 and not saved[0]["record"].get("tentative"), first
        uid = saved[0]["record"]["uid"]
        reply = send("alice", "/api/chat", {"message": "Move that to 11 to noon."})
        assert any(c["saved"] and c.get("record", {}).get("uid") == uid and
                   datetime.fromisoformat(c["record"]["start"]).hour == 11 for c in reply["changes"]), reply
        reply = send("alice", "/api/chat", {"message": "What do I have that morning?"})
        assert "dentist" in reply["text"].lower() and not reply["changes"], reply
        reply = send("alice", "/api/chat", {"message": "Pencil in coffee with Carol from 1 to 2 that day."})
        assert any(c["saved"] and c.get("record", {}).get("tentative") for c in reply["changes"]), reply

    def rules():
        reply = send("carol", "/api/chat", {"message": "Never spend over $40 per person."})
        assert not any(c["saved"] for c in reply["changes"]), reply
        reply = send("carol", "/api/chat", {"message": "Apply that only to dinners."})
        assert any(c.get("pending") for c in reply["changes"]), reply
        reply = send("carol", "/api/chat", {"message": "No, make it $45."})
        assert any(c.get("pending") for c in reply["changes"]), reply
        home = owners["carol"].get("/api/home")
        assert len(home["confirmations"]) == 1, home["confirmations"]
        pending = home["confirmations"][0]
        assert pending["preference"]["value"] == 45 and pending["preference"]["domain"] == "plan" and bool(pending["preference"].get("scope")), pending
        response = owners["carol"].send("POST", f"/api/confirm/{pending['thread_id']}", {"choice": "confirm"})
        response.raise_for_status()
        reply = send("carol", "/api/chat", {"message": "What's my dinner limit now?"})
        assert "45" in reply["text"], reply

    for name, run in (("study topic and flexible date", original_study), ("study follow-ups", study),
                      ("trip corrections", trip), ("dinner price correction", dinner),
                      ("note follow-ups", notes), ("calendar follow-ups", calendar), ("rule correction", rules)):
        case(name, run)
    return report


def coordinate(manifest):
    """Use a conversational draft through real A2A checks, reviewed corrections and exact decisions."""
    owners = {name: SimulatedOwner(manifest, name) for name in manifest["owners"]}
    evidence = {"simulated": True, "checks": [], "trace": []}
    evidence["runtime"] = {name: owner.get("/api/hello")["runtime"] for name, owner in owners.items()}
    def save_evidence():
        save(BASE / "coordination.json", evidence)
    def send(owner, path, body=None):
        payload = body or {}
        if path.endswith("/messages") or path == "/api/chat":
            payload = {"operation_id": uuid.uuid4().hex, **payload}
        response = owners[owner].send("POST", path, payload)
        evidence["trace"].append({"owner": owner, "path": path, "input": body,
                                  "status": response.status_code, "output": response.json()})
        save_evidence()
        response.raise_for_status()
        return response.json()
    def wait(predicate, timeout=600):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            view = owners["bob"].get(f"/api/groups/{group_id}")
            if predicate(view):
                evidence["view"] = view
                save_evidence()
                return view
            if view["group"]["state"] == "Blocked":
                raise AssertionError(view["group"].get("blocker"))
            time.sleep(1)
        raise TimeoutError(f"Group remains {view['group']['state']}: {view['group'].get('blocker')}")
    def checked(name):
        evidence["checks"].append(name)
        save_evidence()
        print(name, flush=True)
    draft = send("bob", "/api/intake", {"message": "Plan a paid online tutor workshop on databases with Alice and Carol next Wednesday between 6 and 10 pm, two hours. The total fee is unknown. Do not search the web."})
    group_id = send("bob", "/api/groups", draft["request"])["id"]
    evidence["group_id"] = group_id
    view = wait(lambda v: v["group"]["state"] == "Blocked")
    assert view["group"]["blocker_kind"] == "information", view["group"]
    assert not any(p["decisions"] for p in view["proposals"]), view
    checked("Unknown fee blocks approval without an invented amount")
    title = view["group"]["title"]
    reply = send("bob", "/api/chat", {"message": f"Why isn't {title} ready for approval?"})
    assert not reply["changes"] and any(w in reply["text"].lower() for w in ("fee", "cost", "amount")), reply
    checked("Private group explanation answers the missing-information question")
    suggestion = send("carol", f"/api/groups/{group_id}/messages", {
        "message": "The tutor confirms a total of $8 per person. Keep the activity, time window and duration."})
    preview = next(e for e in suggestion["entries"] if e.get("request_draft"))
    assert preview["request_draft"]["request"]["values"]["cost_per_person_usd"] == 8, preview
    assert owners["bob"].get(f"/api/groups/{group_id}")["group"]["request"]["values"].get("cost_per_person_usd") is None
    denied = owners["carol"].send("POST", f"/api/groups/{group_id}/request-drafts/{preview['id']}/apply", {})
    assert denied.status_code in (403, 409), denied.text
    send("bob", f"/api/groups/{group_id}/request-drafts/{preview['id']}/apply")
    view = wait(lambda v: v["group"]["state"] == "AwaitingOwners")
    checked("A member suggests typed changes; only the organizer applies them after review")
    pid = view["group"]["current_proposal_id"]
    send("carol", f"/api/groups/{group_id}/messages", {"message": "Looks fine. I approve."})
    view = owners["bob"].get(f"/api/groups/{group_id}")
    current = next(p for p in view["proposals"] if p["id"] == pid)
    assert not current["decisions"], current
    checked("Shared approval wording records no human decision")
    for owner in owners.values():
        owner.get("/api/home")
    send("alice", f"/api/groups/{group_id}/decide", {"proposal_id": pid, "decision": "approve"})
    current = next(p for p in view["proposals"] if p["id"] == pid)
    start = datetime.fromisoformat(current["terms"]["start"])
    send("alice", "/api/chat", {"message": f"Add a work meeting on {start:%B %d} from {start:%I:%M %p} to {(start + timedelta(minutes=30)):%I:%M %p}."})
    view = wait(lambda v: v["group"]["current_proposal_id"] != pid and v["group"]["state"] == "AwaitingOwners")
    stale = owners["bob"].send("POST", f"/api/groups/{group_id}/decide", {"proposal_id": pid, "decision": "approve"})
    assert stale.status_code == 409 or stale.json().get("outcome", {}).get("status") == "review_needed", stale.text
    checked("Changed calendar invalidates the old approval and rejects stale decisions")
    for owner in owners.values():
        owner.get("/api/home")
        owner.decide(group_id).raise_for_status()
    view = wait(lambda v: v["group"]["state"] == "Agreed")
    checked("Fresh exact approvals and acceptable final checks establish agreement")
    send("carol", f"/api/groups/{group_id}/withdraw")
    assert owners["bob"].get(f"/api/groups/{group_id}")["group"]["state"] == "Agreed"
    checked("Leaving an agreed group preserves its recorded agreement")
    evidence["passed"] = True
    save_evidence()
    return evidence


def recover(manifest):
    """Interrupt a real source write before its HTTP result, then recover the same owner turn."""
    directory = Path(manifest["owners"]["bob"]["directory"])
    credentials_path = directory / "credentials.json"
    credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
    original_url = credentials["nextcloud"]["url"]
    accepted, release = threading.Event(), threading.Event()
    title = "Recovery " + uuid.uuid4().hex[:10]
    evidence = {"simulated": True, "title": title, "source_accepted": None}

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def forward(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length", "connection")}
            response = httpx.request(self.command, original_url.rstrip("/") + self.path,
                                     headers=headers, content=body, timeout=30)
            if self.command == "POST" and self.path.split("?")[0].endswith("/notes") and response.status_code == 200:
                evidence["source_accepted"] = response.json()["id"]
                accepted.set()
                release.wait(60)
            try:
                self.send_response(response.status_code)
                self.send_header("Content-Type", response.headers.get("content-type", "application/json"))
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
        do_GET = do_POST = do_PUT = do_DELETE = do_REPORT = do_PROPFIND = forward

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    operation_id = uuid.uuid4().hex
    message = f"Create a note titled {title}: Verify an interrupted source write."
    try:
        stop(manifest)
        credentials["nextcloud"]["url"] = f"http://127.0.0.1:{server.server_port}"
        save(credentials_path, credentials)
        start(manifest)
        before = dict(manifest["processes"])
        owner = SimulatedOwner(manifest, "bob")
        def request():
            try:
                owner.send("POST", "/api/chat", {"message": message, "operation_id": operation_id})
            except httpx.HTTPError as exc:
                evidence["interrupted_response"] = type(exc).__name__
        pending = threading.Thread(target=request, daemon=True)
        pending.start()
        assert accepted.wait(40), "The real Nextcloud source did not accept a note"
        stop(manifest)
        release.set()
        pending.join(10)
        credentials["nextcloud"]["url"] = original_url
        save(credentials_path, credentials)
        start(manifest)
        owner = SimulatedOwner(manifest, "bob")
        response = owner.send("POST", "/api/chat", {"message": message, "operation_id": operation_id})
        response.raise_for_status()
        entry = response.json()
        notes = [n for n in owner.get("/api/notes")["notes"] if n["title"] == title]
        assert len(notes) == 1 and notes[0]["id"] == evidence["source_accepted"], notes
        assert any(c["saved"] and c["record"]["id"] == notes[0]["id"] for c in entry["changes"]), entry
        evidence.update(processes_changed=all(before[k] != manifest["processes"][k] for k in before),
                        recovered=entry, matching_notes=len(notes))
        assert evidence["processes_changed"]
        print("Interrupted real note write recovers one verified record without a second create", flush=True)
        rule = owner.send("POST", "/api/chat", {"message": "For study sessions, never pay more than $12 per person."})
        rule.raise_for_status()
        waiting = owner.get("/api/home")["confirmations"]
        item = next(c for c in waiting if c["preference"].get("value") == 12)
        assert item["preference"]["domain"] == "plan" and bool(item["preference"].get("scope")), item
        stop(manifest)
        start(manifest)
        owner = SimulatedOwner(manifest, "bob")
        assert any(c["thread_id"] == item["thread_id"] for c in owner.get("/api/home")["confirmations"])
        result = owner.send("POST", f"/api/confirm/{item['thread_id']}", {"choice": "confirm"})
        result.raise_for_status()
        assert result.json()["changes"][0]["saved"], result.json()
        assert owner.send("POST", f"/api/confirm/{item['thread_id']}", {"choice": "confirm"}).status_code == 409
        evidence.update(confirmation_survives=True, confirmation_applies_once=True, passed=True)
        print("Exact-condition confirmation survives restart and applies once", flush=True)
    finally:
        release.set()
        credentials["nextcloud"]["url"] = original_url
        save(credentials_path, credentials)
        server.shutdown()
        server.server_close()
        save(BASE / "recovery.json", evidence)
    return evidence


def prepare():
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    BASE.mkdir(parents=True, exist_ok=True)
    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    project = "conversation-" + secrets.token_hex(6)
    os.environ["FIRESTORE_EMULATOR_HOST"] = "127.0.0.1:8085"
    db = firestore.Client(project=project)
    manifest = {"run_id": project, "project": project, "directory": str(BASE), "simulated": True,
                "coordinator_url": "http://127.0.0.1:8056", "coordinator_port": 8056,
                "owners": {}, "processes": {}, "created_at": datetime.now(ZoneInfo("America/Los_Angeles")).isoformat()}
    save(MANIFEST, manifest)
    for index, owner in enumerate(("alice", "bob", "carol"), 1):
        directory = BASE / owner
        directory.mkdir(exist_ok=True)
        config = json.loads((ROOT / f"representative/config/{owner}.json").read_text(encoding="utf-8"))
        app_port, a2a_port = 9360 + index, 9260 + index
        config.update(data_dir=directory.relative_to(ROOT).as_posix(), owner_page_url=f"http://{owner}-check.localhost:{app_port}",
                      coordinator_url=manifest["coordinator_url"],
                      a2a={"host": "127.0.0.1", "port": a2a_port, "public_url": f"http://127.0.0.1:{a2a_port}"})
        credentials = {key: secrets.token_urlsafe(32) for key in ("owner_token", "coordinator_token", "session_secret")}
        credentials["owner_password"] = owner
        account = create_account(env.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080",
            (env["NEXTCLOUD_ADMIN_USER"], env["NEXTCLOUD_ADMIN_PASSWORD"]),
            {"OCS-APIRequest": "true", "Accept": "application/json"},
            f"conversation_{secrets.token_hex(6)}_{owner}", secrets.token_urlsafe(24), owner.title() + " (simulated)")
        credentials["nextcloud"] = {"url": account.url, "user": account.user, "app_password": account.app_password}
        marker = f"PRIVATE-CONVERSATION-{secrets.token_hex(12)}"
        note = Notes(account).create("Private reference", marker)
        profile = {"id": owner, "name": owner.title(), "timezone": "America/Los_Angeles", "simulated": True,
                   "purpose": "Controlled conversation evaluation with simulated people and data"}
        for filename, value in (("config.json", config), ("credentials.json", credentials), ("profile.json", profile),
                ("preferences.json", {"revision": 1, "preferences": []}), ("grants.json", {}),
                ("sharing.json", {"reasons": True, "availability": True, "limits": []}),
                ("private-marker.json", {"marker": marker, "note_id": note["id"]})):
            save(directory / filename, value)
        db.collection("owners").document(owner).create({"name": profile["name"], "simulated": True,
            "token_hash": hashlib.sha256(credentials["owner_token"].encode()).hexdigest()})
        db.collection("agents").document(f"rep-{owner}").create({"owner_id": owner,
            "a2a_url": config["a2a"]["public_url"], "coordinator_token": credentials["coordinator_token"]})
        manifest["owners"][owner] = {"directory": str(directory), "config": str(directory / "config.json"),
            "owner_page_url": config["owner_page_url"], "app_port": app_port, "a2a_port": a2a_port,
            "plugin": False, "models": config["models"]}
        save(MANIFEST, manifest)
    for pair in itertools.combinations(manifest["owners"], 2):
        db.collection("friendships").document(friendship_id(*pair)).create(friendship(*pair, pair[0], "accepted"))
    return manifest


def main():
    global BASE, MANIFEST
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "start", "stop", "status", "exercise", "coordinate", "recover"))
    parser.add_argument("--directory", type=Path, default=BASE)
    args = parser.parse_args()
    BASE = args.directory.resolve()
    MANIFEST = BASE / "manifest.json"
    if args.command == "prepare":
        manifest = prepare()
    else:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if args.command == "start":
        start(manifest)
    elif args.command == "stop":
        stop(manifest)
    elif args.command == "exercise":
        report = exercise(manifest)
        if not all(c["passed"] for c in report["cases"]):
            raise SystemExit(1)
    elif args.command == "coordinate":
        coordinate(manifest)
    elif args.command == "recover":
        recover(manifest)
    print(json.dumps({"simulated": True, "manifest": str(MANIFEST), "project": manifest["project"],
                      "coordinator": manifest["coordinator_url"],
                      "apps": {key: value["owner_page_url"] for key, value in manifest["owners"].items()}}))


if __name__ == "__main__":
    main()
