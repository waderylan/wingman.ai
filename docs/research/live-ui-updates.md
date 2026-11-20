# Live UI Updates from FastAPI on Cloud Run to a Browser

Scope: Server-Sent Events, WebSockets, polling, Firestore browser listeners, multi-instance fan-out, and React/Vite serving facts relevant to the shared group page (Tech Spec §4, §13, §14). Facts gathered 2026-11-19 from official docs; items not confirmed in a page are marked "Unverified".

## Server-Sent Events: FastAPI and Starlette

- FastAPI has built-in SSE, added in FastAPI 0.135.0: `from fastapi.sse import EventSourceResponse, ServerSentEvent`; set `response_class=EventSourceResponse` and `yield` from the path operation. [fastapi-sse]
- `ServerSentEvent` carries `data`, `raw_data`, `event`, `id`, `retry`, `comment`; `data` is JSON-encoded; `data` and `raw_data` are mutually exclusive. [fastapi-sse]
- FastAPI sends a keep-alive `ping` comment every 15 seconds when idle, sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`. [fastapi-sse]
- FastAPI SSE works with any HTTP method, not only GET. [fastapi-sse]
- The reconnect header is read as `last_event_id: Annotated[int | None, Header()]` (header `Last-Event-ID`). [fastapi-sse]
- Starlette `StreamingResponse` accepts an async generator, generator, or iterator and sends chunks as produced. Its docs do not describe client-disconnect behavior. [starlette-responses]
- Starlette lists `EventSourceResponse` from the third-party sse-starlette project as an SSE response class. [starlette-responses]
- sse-starlette on PyPI: version 3.7.0 (uploaded 2026-11-07), BSD-3-Clause, requires Python >=3.11, `starlette>=0.49.1`, `anyio>=4.7.0`; FastAPI is only in an optional `examples` extra. [pypi-sse]
- Current PyPI versions on 2026-11-19: fastapi 0.165.0, starlette 1.10.0, google-cloud-firestore 2.34.1, firebase-admin 7.8.0. [pypi-sse] [pypi-others]

## Browser EventSource behavior

- `EventSource` reconnects automatically after a closed connection; `evtSource.close()` stops it. [mdn-sse]
- The `retry:` field sets the reconnect delay in ms (integer only); MDN does not state a default. [mdn-sse]
- The `id:` field sets the last event ID; on reconnect the browser sends it as `Last-Event-ID`. MDN's page does not name the header; FastAPI's page does. [mdn-sse] [fastapi-sse]
- The response must have `Content-Type: text/event-stream`. [mdn-sse]
- Over HTTP/1.1 the limit is 6 connections per browser per domain (shared across tabs); over HTTP/2 the negotiated simultaneous-stream default is 100. [mdn-sse]
- The `EventSource` constructor accepts only `withCredentials`; custom request headers (for example `Authorization`) cannot be set. Unverified on the MDN page; stated by the fetch tool from the HTML spec. [mdn-sse]
- A non-200 status or non-`text/event-stream` content type fails the connection without reconnect. Unverified on the MDN page; from the HTML spec. [mdn-sse]

## Cloud Run constraints for long-lived responses

| Topic | Fact | Source |
|---|---|---|
| Request timeout | Default 300 s; maximum 3600 s (60 min). On expiry Cloud Run closes the connection and returns 504; the instance keeps running. | [cr-timeout] |
| Long timeouts | For timeouts over 15 minutes, design clients to retry and tolerate reconnection. | [cr-timeout] |
| Streaming | HTTP response streaming is supported with no configuration; the server must send `Transfer-Encoding: chunked`. | [cr-https] |
| SSE | Cloud Run pages fetched do not mention SSE by name. | [cr-https] [cr-release] |
| HTTP version | Cloud Run terminates TLS and proxies HTTP/2 requests to the container as HTTP/1 by default; end-to-end HTTP/2 (h2c) is opt-in via `--use-http2`. | [cr-http2] [cr-contract] |
| Concurrency | Maximum 1,000 per instance. Default: 80 x vCPUs (gcloud/Terraform) or 80 (console), applied only when the service is created. | [cr-concurrency] |
| Open connections vs concurrency | Whether an open streaming connection counts toward concurrency is not stated on the concurrency page (Unverified for SSE). The WebSockets page states each container supports up to 1,000 concurrent connections. | [cr-concurrency] [cr-ws] |
| Billing, request-based | Instances are charged while processing requests, starting, and shutting down; CPU is allocated only during request processing. How an open SSE connection is billed is not stated (Unverified). | [cr-billing] |
| Billing, WebSockets | An instance with any open WebSocket connection counts as active; CPU stays allocated and it is billed under instance-based billing. | [cr-ws] |
| Instance shutdown | `SIGTERM`, then `SIGKILL` after 10 seconds. In-flight requests get time to finish; new requests go to other instances. | [cr-contract] |
| Scale-in | Docs do not state how in-flight requests are handled during routine scale-in (Unverified). | [cr-autoscale] |
| Scale to zero | Scale-to-zero is decided by whether an instance is processing a request. | [cr-autoscale] |
| Session affinity | Off by default; cookie with 30-day TTL; best effort only; breaks when the instance terminates or hits max concurrency/CPU. | [cr-affinity] |
| Release notes | Server-side streaming added 2020-09-29; WebSockets, HTTP/2, gRPC streaming GA 2021-06-22; 60-minute timeout GA 2021-06-03. | [cr-release] |

- The Cloud Run pricing page fetch returned only a title; billing of long-lived connections from the pricing page is Unverified. Cloud Run prices and free tiers are in `docs/research/gcp-services.md`.

## WebSockets on Cloud Run

- Supported with no additional configuration; they remain HTTP requests subject to the request timeout (max 60 minutes). [cr-ws]
- Do not enable end-to-end HTTP/2 for WebSocket services. [cr-ws]
- Session affinity keeps a client on one instance for the life of one connection; across later connections it is best effort. [cr-ws]
- Instances scale independently and share no state; clients on different instances may not see the same data. [cr-ws]
- Clients should reconnect on timeout or server disconnect. [cr-ws]
- The page names an external store for cross-instance state: Redis Pub/Sub through Memorystore, or Firestore real-time updates. [cr-ws]

## Polling

- No Cloud Run, Firestore, or FastAPI page fetched documents polling trade-offs in general (Unverified).
- The WebSockets page states that polling a database from instances works but is less suited to real-time updates, and that instances without open connections or requests get no CPU. [cr-ws]
- Firestore's real-time guide notes listeners can fall back to a polling state during rebalancing, hotspots, or server restarts. [fs-rt-scale]
- ETag: the server returns `ETag: "<value>"`; the client sends `If-None-Match: "<value>"`; on match the server returns `304 Not Modified` with no body. The ETag generation method is unspecified (hash of content, hash of modification time, or revision number); a changed resource must get a new ETag. [mdn-etag] [mdn-304]
- A 304 must carry the headers a 200 would have had (`Cache-Control`, `ETag`, `Vary`, and others). Browsers revalidate automatically via the HTTP cache; manual `fetch` with `If-None-Match` is shown for self-managed caches. [mdn-304]
- Cloud Run request-based billing and the per-request charge apply to each poll as a request (see `docs/research/gcp-services.md` for rates). [cr-billing]

## Firestore listeners from the browser

- `onSnapshot()` on a document or query fires once with current data, then on each change; `docChanges()` gives `added`/`modified`/`removed`; it returns an unsubscribe function. [fs-listen]
- A listener error callback ends the listener (no further events). Errors include security-rule denials and invalid queries. [fs-listen]
- Requirements: a Firebase project (new, or Firebase added to an existing Google Cloud project), a registered web app producing a config object, `npm install firebase`, and `initializeApp`. [fb-web-setup]
- Whether the config API key is secret is not stated on that page (Unverified). Latest `firebase` on npm: 13.4.0. [npm-versions]
- Every request from a mobile/web client library is evaluated against Security Rules; a denied path fails the whole request. [fs-rules-start]
- Rules are not filters: a query must be constrained so every possible result passes the rules (example: `where("author", "==", user.uid)`); otherwise the whole query fails. [fs-rules-query]
- Rule changes take up to 1 minute for new queries/listeners and up to 10 minutes for active listeners. [fs-rules-start]
- Server client libraries (Python, Admin SDK) bypass Security Rules and use IAM via Application Default Credentials. [fs-rules-start]
- `request.auth` is null when signed out; custom auth tokens minted by the Admin SDK (`auth.create_custom_token(uid, claims)`) expire after one hour, are exchanged by `signInWithCustomToken`, and expose `request.auth.uid` and claims as `request.auth.token.*`. [fb-custom-token]
- Direct browser listeners therefore read Firestore documents themselves, bypassing the FastAPI coordinator, and visibility is controlled only by Security Rules plus the auth token.
- Billing: one read for each document added to or updated in the result set (including a document leaving a result set because of a change; deleting does not bill). A new listener is billed like a new query. [fs-pricing]
- Reconnect: with offline persistence, a listener disconnected over 30 minutes is billed as a new query; without persistence, every reconnect is billed as a new query. [fs-pricing]
- Security Rules evaluation is also charged when a listener is issued, results update, the device reconnects, or rules/dependent documents change. [fs-pricing]
- Free tier: 50,000 document reads per day, reset around midnight Pacific. Per-100k price is on the Firestore pricing page, not fetched (Unverified). [fs-pricing]
- Snapshot listeners are billed on documents returned, not on open connections. [fs-rt-scale]
- Quotas page lists a 1 MiB document size limit; it lists no listener-count or per-document write-rate limit (Unverified). [fs-quotas]

## Firestore listeners server-side (coordinator)

- Python server client libraries support `on_snapshot(callback)` on document references and queries; the callback signature is `(doc_snapshot, changes, read_time)`, runs on a background thread, and `watch.unsubscribe()` stops it. [fs-listen]
- Python, Node.js, and Go do not support metadata-change listening or the local-only `source` option. [fs-listen]
- PHP does not support realtime listeners. [fs-listen]
- Behavior of Python listeners under Cloud Run CPU throttling is not documented on the pages fetched (Unverified). The scaling page states a service that uses CPU outside request processing needs minimum instances of at least 1. [cr-autoscale]

## Fan-out across Cloud Run instances

| Pattern | Documented facts | Source |
|---|---|---|
| Firestore as the shared source | The WebSockets page lists Firestore real-time updates as a cross-instance sync option; each instance listens to the same documents. Listener cost is per document returned. | [cr-ws] [fs-rt-scale] |
| Redis Pub/Sub (Memorystore) | Each instance subscribes to a channel; a message received by one instance is published to the channel and forwarded to clients on all instances. Cloud Run needs access to the Redis instance's VPC through Direct VPC egress (recommended; subnet /26 or larger) or a Serverless VPC Access connector, in the same region as Redis. | [cr-ws] [mem-run] |
| Cloud Pub/Sub | A topic can have multiple subscriptions; each subscription receives messages published after its creation; subscribers on one subscription share messages. Delivery is at-least-once with no ordering by default. Subscriptions expire after 31 days of inactivity by default. Pull and push types exist; push posts HTTP requests to a webhook. | [ps-sub] [ps-overview] |
| Message-queue caveat | A queue cannot push to a specific instance, so each instance must pull by holding its own connection open. | [cr-ws] |
| Duplicate delivery | The Tech Spec §14 already requires assuming duplicate delivery and never depending on one instance or one open connection. | Tech Spec |

## React and Vite setup

- React docs recommend starting a new app with a framework (Next.js, React Router v7, Expo) and list building from scratch with a tool such as Vite as an alternative. [react-start]
- Vite scaffolding: `npm create vite@latest`; templates include `react`, `react-ts`, `react-compiler`, `react-compiler-ts`. [vite-guide]
- Vite requires Node.js 20.19+ or 22.12+. Scripts: `dev`, `build`, `preview`. [vite-guide]
- `vite build` uses `index.html` as entry and outputs a bundle for static hosting in `dist`. [vite-build]
- A nested deploy path needs `base` (or `--base`); `Cache-Control: no-cache` is recommended on the HTML file after redeploys. [vite-build]
- Dev server defaults to port 5173; `server.proxy` forwards a path prefix (for example `/api`) to a backend. [vite-server]
- Latest on npm 2026-11-19: react 19.3.1, vite 8.3.8. [npm-versions]
- FastAPI serves a built frontend with `app.frontend("/", directory="dist")`; path operations take precedence, default `fallback="auto"` (uses `404.html`, else `index.html`), HTTP middleware and dependencies apply, no server-side rendering. [fastapi-frontend]
- `check_dir="auto"` raises at app creation if `dist` is missing outside development (`FASTAPI_ENV=development` only warns). [fastapi-frontend]
- The FastAPI static-files page says to use `app.frontend()` for hosting a frontend; `StaticFiles` via `app.mount("/static", StaticFiles(directory=...))` is the older mechanism, and mounted apps are excluded from the OpenAPI docs. [fastapi-static]
- The version that added `app.frontend()` is not stated on the FastAPI page (Unverified; a third-party post says 0.138.0). [fastapi-frontend]
- Serving the React build from a separate origin (static host) requires CORS handling and, for `EventSource`, `withCredentials` on cross-origin streams. [mdn-sse]

## Sources

- [fastapi-sse] [FastAPI: Server-Sent Events](https://fastapi.tiangolo.com/tutorial/server-sent-events/)
- [fastapi-frontend] [FastAPI: Frontend](https://fastapi.tiangolo.com/tutorial/frontend/)
- [fastapi-static] [FastAPI: Static Files](https://fastapi.tiangolo.com/tutorial/static-files/)
- [starlette-responses] [Starlette: Responses](https://starlette.dev/responses/)
- [pypi-sse] [sse-starlette on PyPI](https://pypi.org/project/sse-starlette/)
- [pypi-others] [fastapi](https://pypi.org/project/fastapi/), [starlette](https://pypi.org/project/starlette/), [google-cloud-firestore](https://pypi.org/project/google-cloud-firestore/), [firebase-admin](https://pypi.org/project/firebase-admin/)
- [mdn-sse] [MDN: Using server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events)
- [mdn-etag] [MDN: ETag](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/ETag)
- [mdn-304] [MDN: 304 Not Modified](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status/304)
- [cr-timeout] [Cloud Run: Request timeout](https://docs.cloud.google.com/run/docs/configuring/request-timeout)
- [cr-ws] [Cloud Run: Using WebSockets](https://docs.cloud.google.com/run/docs/triggering/websockets)
- [cr-http2] [Cloud Run: HTTP/2](https://docs.cloud.google.com/run/docs/configuring/http2)
- [cr-https] [Cloud Run: Invoke with HTTPS requests](https://docs.cloud.google.com/run/docs/triggering/https-request)
- [cr-concurrency] [Cloud Run: Concurrency](https://docs.cloud.google.com/run/docs/about-concurrency)
- [cr-billing] [Cloud Run: Billing settings](https://docs.cloud.google.com/run/docs/configuring/billing-settings)
- [cr-contract] [Cloud Run: Container runtime contract](https://docs.cloud.google.com/run/docs/container-contract)
- [cr-autoscale] [Cloud Run: Instance autoscaling](https://docs.cloud.google.com/run/docs/about-instance-autoscaling)
- [cr-affinity] [Cloud Run: Session affinity](https://docs.cloud.google.com/run/docs/configuring/session-affinity)
- [cr-release] [Cloud Run: Release notes](https://docs.cloud.google.com/run/docs/release-notes)
- [fs-listen] [Firestore: Get realtime updates](https://firebase.google.com/docs/firestore/query-data/listen)
- [fs-pricing] [Firestore: Understand billing](https://firebase.google.com/docs/firestore/pricing)
- [fs-rt-scale] [Firestore: Real-time queries at scale](https://firebase.google.com/docs/firestore/real-time_queries_at_scale)
- [fs-quotas] [Firestore: Quotas and limits](https://firebase.google.com/docs/firestore/quotas)
- [fs-rules-start] [Firestore: Get started with Security Rules](https://firebase.google.com/docs/firestore/security/get-started)
- [fs-rules-query] [Firestore: Securely query data](https://firebase.google.com/docs/firestore/security/rules-query)
- [fb-web-setup] [Firebase: Add Firebase to your JavaScript project](https://firebase.google.com/docs/web/setup)
- [fb-custom-token] [Firebase Auth: Create custom tokens](https://firebase.google.com/docs/auth/admin/create-custom-tokens)
- [ps-sub] [Pub/Sub: Subscription overview](https://docs.cloud.google.com/pubsub/docs/subscription-overview)
- [ps-overview] [Pub/Sub: Overview](https://docs.cloud.google.com/pubsub/docs/overview)
- [mem-run] [Memorystore for Redis: Connect from Cloud Run](https://docs.cloud.google.com/memorystore/docs/redis/connect-redis-instance-cloud-run)
- [react-start] [React: Start a new React project](https://react.dev/learn/start-a-new-react-project)
- [vite-guide] [Vite: Getting started](https://vite.dev/guide/)
- [vite-build] [Vite: Building for production](https://vite.dev/guide/build.html)
- [vite-server] [Vite: Server options](https://vite.dev/config/server-options.html)
- [npm-versions] [react](https://www.npmjs.com/package/react), [vite](https://www.npmjs.com/package/vite), [firebase](https://www.npmjs.com/package/firebase)
