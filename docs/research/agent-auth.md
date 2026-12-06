# Agent authentication and enrollment

Scope: how A2A declares and verifies authentication, service-to-service auth patterns, one-time enrollment, Cloud Run/Cloud Tasks specifics, token scoping, replay protection, and web UI CSRF/session basics. Facts only, with sources.

## A2A authentication (spec)

- Identity is established at the transport/HTTP layer; JSON-RPC payloads carry no user or client identity. Credentials go in standard headers such as `Authorization: Bearer <TOKEN>` or an API key header ([enterprise-ready](https://a2a-protocol.org/latest/topics/enterprise-ready/)).
- The Agent Card declares schemes in `securitySchemes`; clients discover them, obtain credentials out-of-band, and send them with every request (spec 7.3).
- A `SecurityScheme` contains exactly one of five types (spec 4.5.1):

| Type | Fields | Notes |
| --- | --- | --- |
| APIKey | location (query, header, cookie), name | 4.5.2 |
| HTTPAuth | scheme name (e.g. Bearer), optional `bearerFormat` | `bearerFormat` is documentation only (4.5.3) |
| OAuth2 | `flows`, optional `oauth2MetadataUrl` (TLS required) | exactly one flow per `OAuthFlows` (4.5.4, 4.5.7) |
| OpenIdConnect | `openIdConnectUrl` (discovery URL) | 4.5.5 |
| MutualTLS | optional description only | 4.5.6 |

- OAuth2 flows: client credentials (`tokenUrl`, `scopes`; 4.5.9), device code per RFC 8628 (`deviceAuthorizationUrl`, `tokenUrl`, `scopes`; 4.5.10), authorization code with PKCE (4.5.8). Implicit and password flows are deprecated.
- Servers MUST authenticate every incoming request (7.4). Missing or invalid credentials: reject, with challenge information naming the scheme (HTTP 401 with `WWW-Authenticate`); valid credentials without permission: 403 ([enterprise-ready](https://a2a-protocol.org/latest/topics/enterprise-ready/), 3.3.2).
- Authorization is implementation-specific; servers MAY consider requested skills, attempted actions, data access policy, and OAuth scopes (7.5). Per-skill OAuth scopes and least privilege are the page's suggested approach.
- Servers MUST scope results to the caller's authorized access boundaries and run authorization checks before any database query (13.1). Unauthorized and nonexistent resources should be indistinguishable (3.3.2).
- Production traffic MUST use HTTPS/TLS; TLS 1.3+ recommended in spec 7.1 (the enterprise page says TLS 1.2+). Clients SHOULD validate the server certificate (7.2).
- `TASK_STATE_AUTH_REQUIRED` is an interrupted state; an agent MUST NOT treat the transition alone as authorization; credentials SHOULD arrive out-of-band (7.6).
- Agent Cards MAY be signed with JWS (RFC 7515), canonicalized with RFC 8785; header MUST include `alg` and `kid`; expired or revoked keys MUST NOT verify (8.4).
- Extended Agent Card: the client MUST authenticate with a scheme declared in the public card; contents may vary by authentication level (3.1.11).
- Push notifications: the sender includes credentials from `PushNotificationConfig.authentication`; the receiver MUST validate webhook authenticity, SHOULD check the task ID matches one it created, SHOULD process idempotently; the sender SHOULD reject private, localhost, and link-local webhook URLs (SSRF) (13.2).
- Version header format `A2A-Version: Major.Minor`; unsupported versions return `VersionNotSupportedError` (14.2.1).
- The enterprise page does not discuss token lifetime or `aud` validation ([enterprise-ready](https://a2a-protocol.org/latest/topics/enterprise-ready/)).

## A2A Python SDK (a2a-sdk)

- The SDK implements A2A 1.0 with a compatibility mode for 0.3; optional extras include `[fastapi]` ([a2a-python README](https://github.com/a2aproject/a2a-python)).
- Server side: `a2a.auth.user` defines abstract `User` (`is_authenticated`, `user_name`) and `UnauthenticatedUser` ([user.py](https://raw.githubusercontent.com/a2aproject/a2a-python/main/src/a2a/auth/user.py)). A pull request adds `build_user` on `DefaultContextBuilder` to customize user creation (search result; not opened).
- Client side: `a2a.client.interceptors.ClientCallInterceptor` has async `before`/`after` hooks described as suited to auth; `a2a.client.auth` contains `credentials.py` and `interceptor.py` ([interceptors.py](https://raw.githubusercontent.com/a2aproject/a2a-python/main/src/a2a/client/interceptors.py), [client/auth](https://github.com/a2aproject/a2a-python/tree/main/src/a2a/client/auth)).
- The Python tutorial's client example shows no auth setup ([tutorial](https://a2a-protocol.org/latest/tutorials/python/6-interact-with-server/)). Contents of `credentials.py` and `interceptor.py`: Unverified.

## Service-to-service patterns

| Pattern | Requirements | Source |
| --- | --- | --- |
| OAuth 2.0 client credentials | Confidential client authenticates to a token endpoint (HTTP Basic supported by every server); `grant_type=client_credentials`, optional `scope`; a refresh token SHOULD NOT be issued | [RFC 6749](https://datatracker.ietf.org/doc/html/rfc6749) 2.3, 4.4 |
| Private-key JWT client assertion | Client signs a JWT with `iss`, `sub` = client_id, `aud` = token endpoint, `exp`; `client_assertion_type=urn:ietf:params:oauth:client-assertion-type:jwt-bearer`; server MUST reject a wrong `aud` or bad signature; `jti` replay tracking is optional (MAY) | [RFC 7523](https://datatracker.ietf.org/doc/html/rfc7523) 2.2, 3, 6 |
| JWT access tokens | `typ` `at+jwt`; required `iss`, `exp`, `aud`, `sub`, `client_id`, `iat`, `jti`; asymmetric signing recommended; reject `alg: none`; reject if `aud` lacks the resource server; keys published via `jwks_uri` | [RFC 9068](https://datatracker.ietf.org/doc/html/rfc9068) 2.1, 2.2, 4 |
| mTLS client auth and certificate-bound tokens | TLS handshake with client certificate; `cnf` `x5t#S256` binding; if TLS terminates at a proxy, passing certificate data to the app is out of the RFC's scope | [RFC 8705](https://datatracker.ietf.org/doc/html/rfc8705) 2, 3, 6.5 |
| DPoP proof of possession | Per-request proof JWT in `DPoP` header with `jti`, `htm`, `htu`, `iat`, `ath`, optional `nonce`; token bound via `cnf` `jkt` | [RFC 9449](https://datatracker.ietf.org/doc/html/rfc9449) 4.2, 6 |
| HTTP Message Signatures | `Signature-Input`/`Signature` headers; covered components (`@method`, `@target-uri`, `content-digest`, ...); parameters `created`, `expires`, `nonce`, `keyid`, `alg`, `tag` | [RFC 9421](https://datatracker.ietf.org/doc/html/rfc9421) 2.2, 2.3 |

- JWT best practice: callers specify allowed algorithms and no others; validate `iss`, `aud`, `sub`; use `typ` to separate token kinds; validation rules for different JWT kinds MUST be mutually exclusive; passwords MUST NOT be HMAC keys; `jku`/`x5u` carry SSRF risk ([RFC 8725](https://datatracker.ietf.org/doc/html/rfc8725) 3.1, 3.5, 3.8-3.12).
- PyJWT: `jwt.decode` is called with `algorithms=`; RSA/ES256/EdDSA need `cryptography`; `options={"require": [...]}` rejects missing claims; `aud`, `iss`, `leeway` supported; `PyJWKClient` fetches JWKS and picks the key by `kid` ([PyJWT usage](https://pyjwt.readthedocs.io/en/stable/usage.html)).
- FastAPI JWT tutorial uses PyJWT, puts the unique identifier in `sub`, sets `exp`, and extracts bearer tokens with `OAuth2PasswordBearer` inside a `Depends` dependency ([FastAPI](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/)).
- Authlib: `JWTBearerClientAssertion(token_url, validate_jti=True, leeway=60)` requires `aud` equal to the token URL; with `validate_jti` the subclass supplies the `jti` check (docs example uses a cache keyed by subject and jti) (search result summary of [Authlib RFC 7523 docs](https://docs.authlib.org/en/v1.6.4/specs/rfc7523.html); not opened directly).
- Operational notes from sources: mTLS requires the TLS-terminating component to see the client certificate (RFC 8705 6.5); DPoP replay detection with multiple servers needs shared `jti` state (RFC 9449 11.1); JWT `jti` replay tracking requires a store held for the token's validity (RFC 7523 3).
- Plain HMAC request signing without RFC 9421: no primary source gathered. Unverified.

## Enrollment and device pairing

- RFC 8628 flow: client requests a device code; server returns `device_code`, `user_code`, `verification_uri`, `expires_in`, `interval` (default 5 s); user authenticates on another device and enters the code; client polls the token endpoint ([RFC 8628](https://datatracker.ietf.org/doc/html/rfc8628) 1, 3.2).
- Poll errors: `authorization_pending` (keep polling), `slow_down` (interval +5 s), `access_denied`, `expired_token` (3.5).
- `user_code` is short and low-entropy; the server SHOULD rate-limit attempts (example: 8 characters base-20, about 34.5 bits). `device_code` SHOULD be high entropy (5.1, 5.2).
- Remote phishing: an attacker can start the flow and send the user a code; mitigations include showing device details and keeping codes short-lived (5.4).
- A2A names the device code flow as a declarable OAuth2 flow (spec 4.5.10).
- Binding a client key to a user at enrollment: DPoP binds a token to a client key via `cnf` `jkt` (RFC 9449 6); RFC 8705 binds to a certificate hash. A standard enrollment-with-key-registration pattern from a primary source (e.g. RFC 7591): Unverified, not read.
- One-time code semantics (single use, TTL, hashing at rest): no primary source gathered beyond RFC 8628 code expiry. Unverified.

## Google Cloud

- Cloud Run services are private by default; callers need IAM `roles/run.invoker` ([Cloud Run auth overview](https://docs.cloud.google.com/run/docs/authenticating/overview)).
- Public access: the recommended method is disabling the Invoker IAM check (`--no-invoker-iam-check`); alternative is granting `roles/run.invoker` to `allUsers`, which fails under a domain restricted sharing policy ([public access](https://docs.cloud.google.com/run/docs/authenticating/public)). The page does not discuss app-level auth.
- Service-to-service: caller identity needs `roles/run.invoker` on the receiver; ID token `aud` is the receiving service URL or a configured custom audience (custom domains not supported for `aud`); tokens expire about one hour after creation ([service-to-service](https://docs.cloud.google.com/run/docs/authenticating/service-to-service)).
- Header handling: send the token in `Authorization: Bearer`, or in `X-Serverless-Authorization` when the app uses `Authorization` itself; if both are present only `X-Serverless-Authorization` is checked, and its signature is removed before the request reaches the container. The receiver can verify with `id_token.verify_token` (same page).
- `google.oauth2.id_token.fetch_id_token(request, audience)` fetches ID tokens; the metadata server route works only on Google Cloud (same page).
- Cloud Tasks HTTP targets: `oidcToken` with `serviceAccountEmail` (and optional `audience`); ID tokens are for handlers on Google Cloud; the queue's service account needs Cloud Tasks Enqueuer plus the target's invoker role (Cloud Run Invoker for Cloud Run); the Cloud Tasks service agent needs Service Account User on that account; queue-level overrides replace task-level auth; queue-supplied headers are informational and not sources of identity ([Cloud Tasks HTTP targets](https://docs.cloud.google.com/tasks/docs/creating-http-target-tasks)). Default audience value and header name: Unverified.
- Combining IAM with app auth for external callers: with IAM enforced, external agents would need Google-issued ID tokens; the docs fetched do not describe a mixed mode beyond the `X-Serverless-Authorization` header. Unverified beyond that.
- Cloud Run mTLS: Google documents mTLS as an Application Load Balancer feature (ServerTLSPolicy on the target HTTPS proxy) with custom mTLS headers passed to backends; a community reply states Cloud Run cannot receive the real client certificate behind the load balancer. Cloud Run as a supported backend for this: Unverified ([LB mTLS overview](https://docs.cloud.google.com/load-balancing/docs/mtls), [community thread](https://discuss.google.dev/t/terminating-mtls-at-the-cloud-run-service-level-behind-an-external-https-load-balancer/332322)).

## Token scoping and revocation

- Scopes: FastAPI declares scopes on the scheme, enforces with `Security(dep, scopes=[...])` and `SecurityScopes`, and compares against the token's `scope` claim; docs warn to add only scopes the user may have ([FastAPI scopes](https://fastapi.tiangolo.com/advanced/security/oauth2-scopes/)).
- Audience: resource servers MUST reject a JWT whose `aud` lacks their identifier (RFC 9068 4; RFC 7523 3; RFC 8725 3.9). Distinct `aud` values prevent cross-JWT confusion (RFC 9068 5).
- Short-lived tokens: RFC 7009 names short-lived access tokens as the alternative for self-contained tokens, where immediate revocation needs non-standardized backend interaction ([RFC 7009](https://datatracker.ietf.org/doc/html/rfc7009) 3).
- Revocation endpoint: POST `token` (+ optional `token_type_hint`) with client authentication; 200 for success or an unknown token; servers MUST support refresh-token revocation and SHOULD cascade to access tokens of the same grant (RFC 7009 2, 2.1, 2.2).
- RFC 9068 does not address revocation.
- Revocation list or `jti` denylist implementation pattern: no primary source gathered. Unverified.
- A2A: Agent Card signing keys that are expired or revoked MUST NOT verify (spec 8.4.3).

## Replay protection

- RFC 7523: servers MAY keep the set of used `jti` values for the JWT's `exp` window; the spec does not mandate replay protection (3, 6).
- RFC 9449: check `iat` within an acceptable window; store `jti` for that window; server-provided unpredictable `nonce` limits proof lifetime; a server that issued a nonce MUST NOT accept proofs without it (4.3, 8, 11.1, 11.3).
- RFC 9421: `created`, `expires`, and `nonce` signature parameters exist (2.3); the Signature Replay section (7.2.2) body was not read. Unverified.
- A2A webhooks: no replay guidance; closest is idempotent processing and task ID binding (spec 13.2).

## Human web UI: sessions and CSRF

- HTTPX clients persist cookies across requests as well as pooling connections. A shared browser forwarder must therefore disable client cookie persistence rather than treating the HTTP client as a stateless transport. Source: [HTTPX clients](https://www.python-httpx.org/advanced/clients/).
- Python's `CookieJar` accepts a cookie policy; `DefaultCookiePolicy.allowed_domains` limits accepted domains. An empty allowed-domain sequence rejects every response cookie. With HTTPX 0.28.1, `cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=()))` retains connection pooling without saving upstream cookies; explicit browser Cookie headers and downstream Set-Cookie headers still pass. Verified by `web/tests/test_server.py`. Source: [Python cookie policy](https://docs.python.org/3/library/http.cookiejar.html#http.cookiejar.DefaultCookiePolicy).

- Starlette `SessionMiddleware`: signed cookie sessions, "readable but not modifiable" (not stated as encrypted); always `HttpOnly`; defaults `same_site='lax'`, `https_only=False`, `max_age` two weeks; `secret_key` required ([Starlette middleware](https://www.starlette.dev/middleware/)).
- Starlette has no built-in CSRF middleware; the page lists third-party `CSRFMiddleware` (double-submit cookie) and `asgi-csrf` (same page).
- `TrustedHostMiddleware` checks the `Host` header (400 on mismatch); `HTTPSRedirectMiddleware` redirects http to https (same page).
- Fetch's `credentials: "same-origin"` includes cookies only for the requesting page's origin. Cross-origin cookie requests need `credentials: "include"`, `Access-Control-Allow-Credentials` and an explicit allowed origin; a wildcard is invalid for that response. A `SameSite=Strict` or `Lax` cookie still is not sent cross-site, even with `include`. Source: [MDN Fetch credentials](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch#including_credentials).
- OWASP CSRF: synchronizer token is the most recommended; signed double-submit cookie bound to the session is the stateless option (naive double-submit is discouraged); custom request headers rely on strict CORS; `Sec-Fetch-Site` is a lightweight signal needing a fallback; `SameSite` and Origin/Referer checks are defense in depth; login CSRF needs pre-sessions ([OWASP CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)).
- OWASP session management: `Secure`, `HttpOnly`, `SameSite=Strict`/`Lax`, `__Host-` prefix; regenerate session ID on login and privilege change; idle and absolute timeouts enforced server-side; server-side invalidation on logout; opaque ID with at least 128 bits of entropy and meaning stored server-side ([OWASP sessions](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)).
- Cookies are scoped by host, not port: a cookie set by `127.0.0.1:9201` is sent to `127.0.0.1:9202`. Verified locally: headless Chrome 157 did not send a host-only cookie set under `alice.localhost` to `bob.localhost` on the same port, and did send it to `alice.localhost` on another port (`experiments/e3_owner_chat.py`).
- `*.localhost` names: headless Chrome 157 and Edge 158 on Windows 11 loaded `http://alice.localhost:9201` from a server bound to 127.0.0.1 with no hosts-file entry. Windows name resolution does not resolve them: Python `socket.getaddrinfo("alice.localhost", ...)` raised `gaierror 11001`. Verified locally.

## Sources

- [A2A specification](https://a2a-protocol.org/latest/specification/)
- [A2A enterprise-ready](https://a2a-protocol.org/latest/topics/enterprise-ready/)
- [a2a-python](https://github.com/a2aproject/a2a-python)
- [a2a-python interceptors.py](https://raw.githubusercontent.com/a2aproject/a2a-python/main/src/a2a/client/interceptors.py)
- [a2a-python auth/user.py](https://raw.githubusercontent.com/a2aproject/a2a-python/main/src/a2a/auth/user.py)
- [RFC 6749](https://datatracker.ietf.org/doc/html/rfc6749)
- [RFC 7009](https://datatracker.ietf.org/doc/html/rfc7009)
- [RFC 7523](https://datatracker.ietf.org/doc/html/rfc7523)
- [RFC 8628](https://datatracker.ietf.org/doc/html/rfc8628)
- [RFC 8705](https://datatracker.ietf.org/doc/html/rfc8705)
- [RFC 8725](https://datatracker.ietf.org/doc/html/rfc8725)
- [RFC 9068](https://datatracker.ietf.org/doc/html/rfc9068)
- [RFC 9421](https://datatracker.ietf.org/doc/html/rfc9421)
- [RFC 9449](https://datatracker.ietf.org/doc/html/rfc9449)
- [Cloud Run authentication overview](https://docs.cloud.google.com/run/docs/authenticating/overview)
- [Cloud Run public access](https://docs.cloud.google.com/run/docs/authenticating/public)
- [Cloud Run service-to-service](https://docs.cloud.google.com/run/docs/authenticating/service-to-service)
- [Cloud Tasks HTTP targets](https://docs.cloud.google.com/tasks/docs/creating-http-target-tasks)
- [Load Balancing mTLS overview](https://docs.cloud.google.com/load-balancing/docs/mtls)
- [FastAPI OAuth2 JWT](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/)
- [FastAPI OAuth2 scopes](https://fastapi.tiangolo.com/advanced/security/oauth2-scopes/)
- [PyJWT usage](https://pyjwt.readthedocs.io/en/stable/usage.html)
- [Authlib RFC 7523](https://docs.authlib.org/en/v1.6.4/specs/rfc7523.html)
- [Starlette middleware](https://www.starlette.dev/middleware/)
- [OWASP CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)
- [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
