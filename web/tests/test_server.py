"""The public website's forwarding boundary (web/server.py)."""

import sys
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import build_app  # noqa: E402

PUBLIC = "https://web-1.us-central1.run.app"
UPSTREAM = "https://owner.trycloudflare.com"
TOKEN = "p" * 40


def site(tmp_path, handler=None, **settings):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text('<div id="root"></div>')
    (tmp_path / "assets" / "app-1a2b.js").write_text("app")
    seen = []

    def respond(request: httpx.Request):
        seen.append(request)
        return handler(request) if handler else httpx.Response(200, json={"ok": True})

    app = build_app(settings.get("public", PUBLIC), settings.get("upstream", UPSTREAM), settings.get("token", TOKEN),
                    dist=tmp_path, transport=httpx.MockTransport(respond))
    return TestClient(app, base_url=PUBLIC), seen


def test_response_keeps_status_and_every_cookie_and_drops_other_headers(tmp_path):
    def handler(request):
        headers = [("content-type", "application/json"), ("set-cookie", "owner_session=a; Secure; HttpOnly"),
                   ("set-cookie", "other=b; Secure"), ("x-internal", "hidden"), ("retry-after", "60")]
        return httpx.Response(201, headers=headers, content=b'{"saved":true}')

    client, _ = site(tmp_path, handler)
    with client:
        response = client.post("/api/groups/g1/messages", content=b'{"text":"hi"}')
    assert response.status_code == 201 and response.json() == {"saved": True}
    assert response.headers.get_list("set-cookie") == ["owner_session=a; Secure; HttpOnly", "other=b; Secure"]
    assert response.headers["cache-control"] == "no-store" and response.headers["retry-after"] == "60"
    assert "x-internal" not in response.headers


def test_an_upstream_redirect_never_reaches_the_browser(tmp_path):
    client, _ = site(tmp_path, lambda request: httpx.Response(307, headers={"location": "http://localhost:9220/api/me"}))
    with client:
        response = client.get("/api/me", follow_redirects=False)
    assert response.status_code == 502 and "location" not in response.headers


def test_upstream_request_is_fixed_and_carries_only_allowed_headers(tmp_path):
    client, seen = site(tmp_path)
    with client:
        client.post("/api/groups/g1/messages?after=3%2B1", content=b'{"text":"hi"}',
                    headers={"X-App-Proxy-Token": "forged", "Authorization": "Bearer stolen", "Cookie": "owner_session=s",
                             "X-CSRF-Token": "c", "Content-Type": "application/json", "X-Forwarded-Host": "evil.test"})
    [request] = seen
    assert str(request.url) == f"{UPSTREAM}/api/groups/g1/messages?after=3%2B1"
    assert request.content == b'{"text":"hi"}'
    assert request.headers["x-app-proxy-token"] == TOKEN
    assert request.headers["cookie"] == "owner_session=s" and request.headers["x-csrf-token"] == "c"
    assert "authorization" not in request.headers and "x-forwarded-host" not in request.headers


def test_paths_that_could_leave_the_api_prefix_are_refused(tmp_path):
    client, seen = site(tmp_path)
    with client:
        for path in ("/api/%2e%2e/admin", "/api/..%2fadmin", "/api/a%2Fb", "/api//x", "/api/a%5cb"):
            assert client.get(path).status_code == 400, path
    assert seen == []


def test_unconfigured_wrong_host_oversized_and_offline_requests(tmp_path):
    client, seen = site(tmp_path, upstream="")
    with client:
        assert client.get("/api/hello").status_code == 503
        assert client.get("/health").json()["owner_api"] == "not configured"
        assert client.get("/groups/g1").text == '<div id="root"></div>'

    def offline(request):
        raise httpx.ConnectError("refused")

    other = tmp_path / "other"
    other.mkdir()
    client, seen = site(other, offline)
    with client:
        assert client.get("/api/hello").status_code == 503
        assert client.post("/api/x", content=b"x" * (1024 * 1024 + 1)).status_code == 413
        assert client.post("/api/hello", headers={"Host": "web-abc-uc.a.run.app"}).status_code == 421
        moved = client.get("/groups/g1?x=1", headers={"Host": "web-abc-uc.a.run.app"}, follow_redirects=False)
        assert moved.status_code == 307 and moved.headers["location"] == f"{PUBLIC}/groups/g1?x=1"
        assert client.get("/health", headers={"Host": "web-abc-uc.a.run.app"}).status_code == 200


def test_assets_are_cached_and_page_routes_fall_back_to_the_app(tmp_path):
    client, _ = site(tmp_path)
    with client:
        asset = client.get("/assets/app-1a2b.js")
        assert asset.text == "app" and "immutable" in asset.headers["cache-control"]
        assert client.get("/assets/missing.js").status_code == 404
        page = client.get("/settings")
        assert page.text == '<div id="root"></div>' and page.headers["cache-control"] == "no-cache"
