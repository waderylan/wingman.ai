"""Runs the section 0 Part B flow against the live site the way the browser does: Rob's address -> keys ->
the key helper (keys pasted in the terminal) (signup_demo.py keys) -> Check -> sign-up -> Chat "What are my hobbies?".
Writes scratch/live-demo-setup/rob-flow-check.json. Rob is simulated. Leaves the rob account in place; run
signup_demo.py cleanup afterwards."""
import json
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SITE = "https://web-50928469041.us-central1.run.app"
PY = str(ROOT / ".venv/Scripts/python.exe")
result = {"steps": []}


def step(name, ok, detail=None):
    result["steps"].append({"name": name, "passed": bool(ok), "detail": detail})
    (ROOT / "scratch/live-demo-setup/rob-flow-check.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail is not None else ""), flush=True)
    if not ok:
        sys.exit(1)


url = subprocess.run([PY, str(HERE / "signup_demo.py"), "url"], capture_output=True, text=True, cwd=ROOT).stdout.split()[0]
step("Rob's address from the url command", url.startswith("https://"), url)
web = httpx.Client(base_url=SITE, timeout=120)
keys = web.post("/api/connect/keys", json={"url": url})
step("Connect my own reads Rob's card", keys.status_code == 200, keys.json().get("name") if keys.status_code == 200 else keys.text)
keys = keys.json()
step("Card offers chat, so the Chat tab appears", keys["chat"] is True)

helper = subprocess.run([PY, "-u", str(HERE / "signup_demo.py"), "keys"], cwd=ROOT, capture_output=True, text=True,
                        input=f"{keys['groups_key']}\n{keys['chat_key']}\n", timeout=120)
output = helper.stdout + helper.stderr
step("Key helper installs both keys and restarts Rob's agent", "Press Check" in output, output.strip().splitlines()[-1])

started = time.monotonic()
check = web.post("/api/connect/check", json={"connect_id": keys["connect_id"]})
step("Check passes", check.status_code == 200, f"{check.status_code} {check.text[:120]} in {time.monotonic() - started:.1f}s")

signup = web.post("/api/signup", json={"username": "rob", "display_name": "Rob", "password": secrets.token_urlsafe(12),
                                       "timezone": "America/Los_Angeles", "representative": "connected",
                                       "connect_id": keys["connect_id"]})
step("Sign-up as rob", signup.status_code == 200, signup.text[:120])
me = web.get("/api/me").json()
step("Signed in as a connected account with chat", me.get("id") == "rob" and me["representative"]["kind"] == "connected"
     and me["representative"]["chat"], me["representative"])

started = time.monotonic()
reply = web.post("/api/chat", headers={"X-CSRF-Token": me["csrf"]},
                 json={"message": "What are my hobbies?", "operation_id": str(uuid.uuid4())})
text = json.dumps(reply.json()) if reply.headers.get("content-type", "").startswith("application/json") else reply.text
step("Chat reply arrives through wingman.ai", reply.status_code == 200, f"{time.monotonic() - started:.1f}s")
entries = web.get("/api/chat").json()["entries"]
result["transcript"] = entries
step("Reply mentions golf and the dogs", "golf" in text.lower() and "dog" in text.lower(), entries[-1] if entries else text)
