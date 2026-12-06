"""Public website on Cloud Run: serves the built React app and forwards /api requests to the owner API.

The owner API runs on the laptop behind one operator-configured HTTPS origin (OWNER_API_URL); a browser
cannot choose another destination. The browser's session cookie and CSRF header pass through unchanged and
the proxy adds APP_PROXY_TOKEN, which the owner API requires before it handles anything. The proxy holds no
owner authority, never replays a request, and logs only request metadata. Until PUBLIC_APP_URL,
OWNER_API_URL and APP_PROXY_TOKEN are all set, it serves the app and /health and answers every API request
with 503.

    uvicorn server:from_environment --factory --host 0.0.0.0 --port $PORT --no-access-log
"""

import hashlib
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

DIST = Path(os.environ.get("WEB_DIST") or Path(__file__).with_name("dist")).resolve()
MAX_BODY = 1024 * 1024
TIMEOUT = httpx.Timeout(connect=5.0, read=120.0, write=30.0, pool=5.0)
PROXY_HEADER = "x-app-proxy-token"
REQUEST_HEADERS = ("cookie", "x-csrf-token", "content-type", "accept", "accept-language")
RESPONSE_HEADERS = ("content-type", "retry-after")
# Dot segments, encoded separators or dots, backslashes and empty segments could leave the /api prefix upstream.
UNSAFE_PATH = re.compile(r"%(2e|2f|5c|00)|\\|//|/\.\.?(/|$)", re.IGNORECASE)
IMMUTABLE = "public, max-age=31536000, immutable"
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]

log = logging.getLogger("web")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")


def origin(url: str, scheme: str) -> str:
    """The URL as a bare origin with the given scheme, or '' when it is not one."""
    parts = urlsplit(url.strip())
    if parts.scheme != scheme or not parts.hostname or parts.path not in ("", "/") or parts.query or parts.fragment \
            or parts.username or parts.password:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def assets_identity(dist: Path) -> str:
    """SHA-256 over the built files' relative paths and contents."""
    digest = hashlib.sha256()
    for file in sorted(p for p in dist.rglob("*") if p.is_file()):
        digest.update(file.relative_to(dist).as_posix().encode() + b"\0" + file.read_bytes() + b"\0")
    return digest.hexdigest()


def json_error(status: int, detail: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})})


def build_app(public_app_url: str, owner_api_url: str, proxy_token: str, dist: Path = DIST,
              transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    public = origin(public_app_url, "https")
    upstream = origin(owner_api_url, "https")
    public_host = urlsplit(public).netloc
    connected = bool(public and upstream and proxy_token)
    identity = {"revision": os.environ.get("SOURCE_REVISION", "unknown"), "assets_sha256": assets_identity(dist)}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Only the requesting browser supplies cookies; the shared connection pool retains none.
        cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=()))
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False, transport=transport,
                                     cookies=cookies) as client:
            app.state.client = client
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def canonical_host(request: Request, call_next):
        path = request.url.path
        if public_host and path != "/health" and request.headers.get("host") != public_host:
            if request.method in ("GET", "HEAD") and not (path == "/api" or path.startswith("/api/")):
                query = f"?{request.url.query}" if request.url.query else ""
                return RedirectResponse(f"{public}{path}{query}", status_code=307)
            return json_error(421, "Use the app's own address")
        return await call_next(request)

    @app.get("/health")
    async def health():
        return JSONResponse({"status": "ready", **identity, "owner_api": "configured" if connected else "not configured"},
                            headers={"Cache-Control": "no-store"})

    async def forward(request: Request) -> Response:
        if not connected:
            return json_error(503, "The app is not connected yet. Try again shortly.")
        raw_path = request.scope["raw_path"]
        path = raw_path.decode("latin-1")
        if not (path == "/api" or path.startswith("/api/")) or UNSAFE_PATH.search(path) \
                or any(ord(c) < 0x21 or ord(c) > 0x7e for c in path):
            return json_error(400, "Bad request path")
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > MAX_BODY):
            return json_error(413, "Request is too large")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return json_error(413, "Request is too large")
        query = request.scope["query_string"]
        url = httpx.URL(upstream).copy_with(raw_path=raw_path + (b"?" + query if query else b""))
        headers = {name: request.headers[name] for name in REQUEST_HEADERS if name in request.headers}
        headers[PROXY_HEADER] = proxy_token
        started = time.monotonic()
        try:
            reply = await request.app.state.client.request(request.method, url, headers=headers, content=bytes(body))
        except httpx.ConnectTimeout:
            status, response = 503, json_error(503, "Your planning service is offline. Try again shortly.")
        except httpx.TimeoutException:
            status, response = 504, json_error(504, "The reply is taking a while. Check for it before you retry.")
        except httpx.TransportError:
            status, response = 503, json_error(503, "Your planning service is offline. Try again shortly.")
        else:
            status = reply.status_code
            if 300 <= status < 400:
                status, response = 502, json_error(502, "The planning service answered unexpectedly.")
            elif status in (502, 503, 530) and "json" not in reply.headers.get("content-type", ""):
                status, response = 503, json_error(503, "Your planning service is offline. Try again shortly.")
            else:
                response = Response(reply.content, status_code=status,
                                    headers={k: reply.headers[k] for k in RESPONSE_HEADERS if k in reply.headers})
                for cookie in reply.headers.get_list("set-cookie"):
                    response.headers.append("set-cookie", cookie)
                response.headers["Cache-Control"] = "no-store"
        log.info("%s %s %d %.0fms", request.method, request.url.path, status, (time.monotonic() - started) * 1000)
        return response

    app.add_api_route("/api", forward, methods=METHODS, include_in_schema=False)
    app.add_api_route("/api/{rest:path}", forward, methods=METHODS, include_in_schema=False)

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str):
        file = (dist / path).resolve()
        if path and file.is_file() and dist in file.parents:
            return FileResponse(file, headers={"Cache-Control": IMMUTABLE if path.startswith("assets/") else "no-cache"})
        if path.startswith("assets/"):
            return json_error(404, "Not found")
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def from_environment() -> FastAPI:
    return build_app(os.environ.get("PUBLIC_APP_URL", ""), os.environ.get("OWNER_API_URL", ""),
                     os.environ.get("APP_PROXY_TOKEN", ""))
