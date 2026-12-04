"""Read-only checks of the running cloud deployment, from the public internet.

Reads the addresses from scratch/cloud-deployment/ (written by deploy.sh and up.ps1 -Mode Cloud) and the demo
passwords from .env.cloud. Creates, changes and deletes nothing, and prints statuses only, never secrets.
Exits nonzero if any check fails.

    .venv\\Scripts\\python infra/cloud/check.py
"""
import json
import shutil
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "scratch/cloud-deployment"
LA = ZoneInfo("America/Los_Angeles")
results: list[bool] = []


def check(name: str, ok, detail="") -> None:
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail != "" else ""))


def section(title: str) -> None:
    print(f"\n{title}")


def load(name: str):
    path = EVIDENCE / name
    if not path.exists():
        sys.exit(f"{path.relative_to(ROOT)} is missing: run infra/cloud/deploy.ps1 and infra/local/up.ps1 -Mode Cloud first.")
    return json.loads(path.read_text())


def other_address(service: str, project: str, region: str, primary: str) -> str | None:
    """The service's second run.app address, used to check that only the primary one serves the app."""
    if not shutil.which("gcloud"):
        return None
    out = subprocess.run(
        ["gcloud", "run", "services", "describe", service, f"--project={project}", f"--region={region}",
         '--format=value(metadata.annotations."run.googleapis.com/urls")'],
        capture_output=True, text=True, shell=sys.platform == "win32")
    try:
        return next((url for url in json.loads(out.stdout) if url != primary), None)
    except ValueError:
        return None


def main() -> int:
    deployment = load("deployment.json")
    manifest = load("tunnels.json")
    tunnels = {t["Name"]: t["Url"] for t in (manifest if isinstance(manifest, list) else [manifest])}
    env = dotenv_values(ROOT / ".env.cloud")
    web, coordinator = deployment["web_url"], deployment["coordinator_url"]
    print(f"Website {web}\nCoordinator {coordinator}")
    raw = httpx.Client(timeout=90)

    section("Coordinator")
    r = raw.get(coordinator + "/health")
    health = r.json() if r.status_code == 200 else {}
    check("health is ready", health.get("status") == "ready",
          f"revision {health.get('runtime', {}).get('revision', '?')[:12]}, project {health.get('project')}")
    enrollment = {"owner_id": "probe", "name": "Probe", "simulated": True, "owner_token_hash": "0" * 64,
                  "a2a_url": "https://example.com", "coordinator_token": "probe-probe-probe-probe"}
    # Well-formed bodies, so a refusal comes from the credential check rather than body validation.
    for method, path, body in (("POST", "/tasks/sweep", {}), ("POST", "/tasks/dispatch", {"op_id": "probe"}),
                               ("GET", "/api/friends", None), ("POST", "/api/enrollments", enrollment)):
        codes = {raw.request(method, coordinator + path, headers=headers, json=body).status_code
                 for headers in ({}, {"Authorization": "Bearer forged-credential"})}
        check(f"{method} {path} refuses missing and forged credentials", codes == {401}, sorted(codes))

    section("Website")
    r = raw.get(web + "/health")
    health = r.json() if r.status_code == 200 else {}
    check("health is ready and connected to the owner API",
          health.get("status") == "ready" and health.get("owner_api") == "configured",
          f"revision {health.get('revision', '?')[:12]}, owner API {health.get('owner_api')}")
    r = raw.get(web + "/groups/example")
    check("page routes serve the app", r.status_code == 200 and '<div id="root">' in r.text, r.status_code)
    check("pages are not cached", r.headers.get("cache-control") == "no-cache", r.headers.get("cache-control"))
    r = raw.get(web + "/api/hello", headers={"X-App-Proxy-Token": "forged", "Authorization": "Bearer forged"})
    check("API answers through the website", r.status_code == 200, r.status_code)
    check("API responses are not stored", r.headers.get("cache-control") == "no-store", r.headers.get("cache-control"))
    r = raw.get(web + "/api/a%2fb")
    check("encoded path separators are refused", r.status_code == 400, r.status_code)
    alternate = other_address("web", deployment.get("project", ""), deployment.get("region", ""), web)
    if alternate:
        r = raw.get(alternate + "/", follow_redirects=False)
        check("second address redirects pages to the website", r.status_code == 307
              and r.headers.get("location", "").startswith(web), r.status_code)
        r = raw.get(alternate + "/api/hello")
        check("second address refuses the API", r.status_code == 421, r.status_code)

    section("Tunnels")
    r = raw.get(tunnels["owner"] + "/api/hello")
    check("owner API refuses requests without the website's key", r.status_code == 403, r.status_code)
    for name in ("hosted", "dave", "erin"):
        path = "/a2a/alice/.well-known/agent-card.json" if name == "hosted" else "/.well-known/agent-card.json"
        r = raw.get(tunnels[name] + path)
        card = r.json() if r.status_code == 200 else {}
        check(f"{name} agent card answers over HTTPS", card.get("name"), card.get("name", r.status_code))

    section("Signed in through the website")
    r = raw.post(web + "/api/session", json={"username": "alice", "password": "not-the-password-1"})
    check("wrong password is refused", r.status_code == 401, r.status_code)
    monday = date.today() + timedelta(days=(7 - date.today().weekday()) % 7 or 7)
    week = {"start": datetime.combine(monday, time(), LA).isoformat(),
            "end": datetime.combine(monday + timedelta(days=7), time(), LA).isoformat()}
    for owner in ("alice", "bob", "carol", "dave", "erin"):
        password = env.get(f"DEMO_PASSWORD_{owner.upper()}")
        if not password:
            check(f"{owner} has a demo password in .env.cloud", False)
            continue
        with httpx.Client(base_url=web, timeout=90) as person:
            r = person.post("/api/session", json={"username": owner, "password": password})
            if not check_signed_in(owner, r):
                continue
            me = person.get("/api/me").json()
            home = person.get("/api/home")
            friends = person.get("/api/friends")
            check(f"{owner}: identity, Home and friends load",
                  me.get("id") == owner and home.status_code == 200 and friends.status_code == 200,
                  f"{len(home.json().get('groups', []))} groups, {len(friends.json().get('friends', []))} friends")
            r = person.get("/api/calendar", params=week)
            if me.get("representative") == "connected" or r.status_code == 404:
                check(f"{owner}: connected account has no hosted calendar", r.status_code == 404, r.status_code)
            else:
                events = r.json().get("events", r.json()) if r.status_code == 200 else []
                check(f"{owner}: private calendar reads from Nextcloud", r.status_code == 200, f"{len(events)} events next week")
            r = person.post("/api/notes", json={"title": "check", "body": "check"})
            check(f"{owner}: a change without the CSRF token is refused", r.status_code in (403, 404), r.status_code)

    raw.close()
    print(f"\n{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


def check_signed_in(owner: str, response: httpx.Response) -> bool:
    ok = response.status_code == 200 and len(response.headers.get_list("set-cookie")) >= 1
    check(f"{owner} signs in", ok, response.status_code)
    return ok


if __name__ == "__main__":
    sys.exit(main())
