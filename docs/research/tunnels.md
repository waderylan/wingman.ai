# Tunnel Options for Exposing Local HTTPS Agents to Cloud Run

Scope: facts from official docs and pricing pages (fetched 2026-11-19) on Tailscale Funnel, Cloudflare Tunnel (quick and named), ngrok, Pinggy and Localtonet, for a public-internet caller (Google Cloud Run) reaching several local HTTPS services on one Windows laptop. ngrok.com pages returned connection resets to the fetch tool, so ngrok values come from search-result summaries of official ngrok docs and are marked "Unverified (not read directly)".

## Comparison

| | Tailscale Funnel | Cloudflare quick tunnel | Cloudflare named tunnel | ngrok Free | Pinggy Free | Localtonet Free |
|---|---|---|---|---|---|---|
| Cost | $0 (Personal plan; Funnel "available for all plans") | $0, no account, no domain | Tunnel needs a Cloudflare account and a domain on Cloudflare to publish apps; domain cost is not stated on the docs read | $0 | $0 | $0 |
| Stable URL | Name under `<tailnet>.ts.net` based on device name; stability over time not stated | New random hostname on each start | Hostname on own domain | One persistent dev domain (not reservable); custom domains not on free | Random; new URL per restart | Random subdomain; stability not stated |
| Multiple services | Path mounts on one hostname; ports 443/8443/10000 only | One service per quick tunnel | Hostname and path ingress rules, many per tunnel | Multiple endpoints from one agent config; free cap 3 online endpoints on the dev domain (Unverified) | 1 device | 1 tunnel |
| Windows | Tailscale CLI/service | `cloudflared.exe` CLI | `cloudflared` Windows service | Agent CLI, `ngrok service install` | SSH command, CLI, desktop app | Not stated |
| Built-in auth | None per request; only `funnel` node attribute controls who may enable Funnel | Optional email auth (interactive only) | Cloudflare Access: service tokens, IP ranges, IdP | Traffic Policy: basic auth, JWT, OAuth, IP restrict (free availability Unverified) | Basic auth, bearer token, IP whitelist (plan tier not stated) | Not stated |
| Limits | Non-configurable bandwidth limit, no figure | 200 in-flight requests; no SSE; no uptime guarantee | 125 s proxy read timeout; 100 MB upload (Free/Pro zone) | 1 GB/month out; 20,000 HTTP req/month; interstitial for browsers | 60-minute tunnel timeout | 1 GB/30 days; 1 tunnel |

## Tailscale Funnel

- Funnel exposes a local service at `<node>.<tailnet>.ts.net` over TLS only; ports limited to 443, 8443 and 10000 ([Funnel](https://tailscale.com/kb/1223/funnel)).
- Requires Tailscale 1.38.3 or later, MagicDNS, HTTPS certificates enabled, and a `funnel` node attribute in the tailnet policy ([Funnel](https://tailscale.com/kb/1223/funnel)).
- Funnel is "available for all plans"; the Personal plan is $0 for up to 6 users ([Funnel docs](https://tailscale.com/docs/features/tailscale-funnel.md), [Pricing](https://tailscale.com/pricing)).
- Bandwidth: "non-configurable bandwidth limits", no number published. One forum user reports about 1 Mbps for video; anecdotal ([forum](https://forum.tailscale.com/t/bandwidth-for-free-users/5242)).
- Multiple services: `tailscale serve --set-path=<path>` mounts services at paths; one hostname per node ([Serve](https://tailscale.com/kb/1242/tailscale-serve)). A port is either Serve (private) or Funnel (public), whichever command ran last.
- Proxy targets: the Funnel limits page states only `http://127.0.0.1` is supported for proxies, while Serve docs show `https://` and `https+insecure://` targets. Whether Funnel accepts an HTTPS local origin is Unverified ([Funnel limits](https://tailscale.com/kb/1311/tailscale-funnel-limits), [Serve](https://tailscale.com/kb/1242/tailscale-serve)).
- Windows: works on any platform that runs the Tailscale CLI; file serving needs an Administrator console, port forwarding does not.
- Funnel without `--bg` must be restarted manually after reboot or `tailscale down`/`up`.
- TLS: relay servers do not decrypt; the Tailscale client on the device terminates TLS and passes the decrypted request to the local service ([Funnel](https://tailscale.com/kb/1223/funnel)).
- Access control: no per-request authentication; anyone on the internet can reach the URL. The `funnel` attribute only controls which tailnet users may enable it.
- Cloud Run: no Funnel-side credential mechanism; authentication must be done by the origin service. Authorization header passthrough: Unverified (docs do not discuss headers). Idle timeout, request size, WebSocket and SSE behavior: Unverified.
- Hostname stability across restarts: Unverified (docs do not say).

## Cloudflare Tunnel

Quick tunnels (`trycloudflare.com`):
- No Cloudflare account or domain needed; random hostname changes on every new quick tunnel ([Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/)).
- Up to 200 in-flight requests per tunnel; excess gets 429. SSE not supported. No uptime guarantee. Email auth needs an interactive browser, so it does not work for non-interactive clients.
- Creating quick tunnels is also rate limited: on 2026-12-04 (morning, Los Angeles) `cloudflared tunnel --url` failed with HTTP 429 at creation; a single attempt at 10:07 the same day succeeded. Observed in `scratch/tunnels/*.err.log`; the limit and its window are not documented.
- `--http-host-header <host>` makes cloudflared send that Host to the local origin. Verified 2026-12-04 with cloudflared on Windows: the website on Cloud Run calls the tunnel address (Cloudflare routes on Host, so the caller cannot send the website's Host itself), and the owner API's Host check accepted the request as the website's own host (`/api/hello` and sign-in through `https://web-50928469041.us-central1.run.app`).

Named tunnels:
- Prerequisites: Cloudflare account, a domain on Cloudflare ("required to publish applications"), and egress to Cloudflare on port 7844 ([Setup](https://developers.cloudflare.com/tunnel/setup/), [Create tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/get-started/create-remote-tunnel/)).
- Cost: hostname routing is stated as free for all Cloudflare One customers ([blog](https://blog.cloudflare.com/tunnel-hostname-routing/)); the Zero Trust Free plan is $0 for up to 50 users ([plans](https://www.cloudflare.com/plans/sase-zero-trust.md)). Docs read do not state a tunnel price directly. Domain registration or DNS cost: Unverified.
- Outbound-only connection; inbound ports can be closed. Several `cloudflared` connectors may run for one tunnel ([Tunnel overview](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)).
- Multiple services: ingress rules match on hostname and/or path regex, top to bottom, ending in a catch-all (e.g. `http_status:404`); wildcard hostnames only at the start ([config file](https://developers.cloudflare.com/tunnel/advanced/local-management/configuration-file/)). Remotely managed tunnels add routes (subdomain, domain, optional path, service URL) in the dashboard; path routing does not strip the path ([Create tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/get-started/create-remote-tunnel/)).
- HTTPS origins: `originServerName` sets the expected certificate name and SNI; `noTLSVerify` disables verification and is described as a temporary last resort ([HTTPS origins](https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/)).
- Windows: `cloudflared.exe service install <TUNNEL_TOKEN>` from an elevated prompt for token-based tunnels; service named `cloudflared`; no built-in auto-update on Windows; restart with `sc stop`/`sc start cloudflared` ([Setup](https://developers.cloudflare.com/tunnel/setup/), [Windows service](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/windows/), [parameters](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/configure-tunnels/cloudflared-parameters/)).
- Protocol: `auto` uses QUIC, falling back to HTTP/2.
- Access control (Cloudflare Access): policy actions Allow, Block, Bypass, Service Auth; selectors include IP ranges, Service Token, Any Access Service Token ([policies](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/)).
- Service tokens: automated clients send `CF-Access-Client-Id` and `CF-Access-Client-Secret`; the policy must use Service Auth. A single-header mode reads a JSON value from `Authorization` when `read_service_tokens_from_header` is set through the API. Strict mode returns 401/403 instead of a login redirect ([service tokens](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/)). Any HTTP client, including one on Cloud Run, can send these headers; Cloud Run specifics are not documented by Cloudflare in the pages read.
- Whether service-token or tunnel availability is limited on the Free plan: Unverified (pricing page does not name them).
- Edge limits: proxy read timeout 125 s (524); proxy idle timeout 900 s; header limits 128 KB; read timeout configurable for Enterprise zones. Published applications through Tunnel have both CDN-layer and connector-to-origin timeouts; the shorter applicable timeout governs. Raising a Cloud Run request timeout does not raise Cloudflare's timeout. Source: [connection limits](https://developers.cloudflare.com/fundamentals/reference/connection-limits/). Max upload 100 MB on Free/Pro zones ([cache docs](https://developers.cloudflare.com/cache/concepts/default-cache-behavior/), via search summary).
- WebSockets supported on all plans; idle close duration not stated ([WebSockets](https://developers.cloudflare.com/network/websockets/)).
- Authorization header passthrough to the origin when no Access app is in front: Unverified (not stated on pages read). `ws://`/`wss://` as ingress service types: not listed in the config-file page.

## ngrok

All ngrok values below are Unverified (not read directly); they come from search summaries of ngrok.com docs.
- Free plan: 1 GB outbound data/month, 20,000 HTTP requests/month, 5,000 TCP connections, rate limits 4,000 HTTP requests/min ([free plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)).
- URL: one dev domain per free account, persistent across agent restarts; custom domains and reservable static domains not on free ([free static dev domains](https://ngrok.com/blog/free-static-domains-ngrok-users)). Suffix cited as both `ngrok-free.app` and `ngrok-free.dev`.
- Endpoints: up to 3 online endpoints on the dev domain; the licensing docs list "Active Endpoints" 1 for free; sources conflict.
- Interstitial warning page for browser traffic on free; clients bypass it by sending `ngrok-skip-browser-warning` (any value) or a non-standard User-Agent; Traffic Policy cannot add that header on free; paid plans remove it ([ERR_NGROK_6024](https://ngrok.com/docs/errors/err_ngrok_6024), [Add Headers](https://ngrok.com/docs/traffic-policy/actions/add-headers)).
- Multiple services: a v3 agent config `endpoints:` list (`name`, `url`, `upstream`) runs several endpoints from one agent via `ngrok start --all` ([config v3](https://ngrok.com/docs/agent/config/v3)).
- Windows: `ngrok service install --config C:\ngrok\ngrok.yml`, then `ngrok service start`; installing the service usually needs administrator rights ([Windows](https://ngrok.com/docs/gateway/device-gateway/windows)).
- Access control via Traffic Policy: basic auth (up to 10 pairs, 401 on failure), JWT validation from `Authorization: Bearer` against a JWKS, IP restriction on layer-4 source IP (headers ignored), OAuth (browser login redirect) ([basic auth](https://ngrok.com/docs/traffic-policy/actions/basic-auth), [restrict IPs](https://ngrok.com/docs/traffic-policy/actions/restrict-ips/)). Free-plan availability of each action: Unverified (a free-plan doc variant lists 15 rules per policy; an older version lists 5).
- Headers: ngrok appends to `X-Forwarded-For` and `X-Forwarded-Proto`; use the last value ([HTTP endpoints](https://ngrok.com/docs/universal-gateway/http)). Authorization passthrough, WebSocket and SSE support, idle timeouts: Unverified.
- Upstream TLS: certificate not verified by default; `--upstream-tls-verify` enables it; an `https://localhost:8443` upstream example exists ([config v3](https://ngrok.com/docs/agent/config/v3/)).

## Other options

Pinggy ([pricing](https://pinggy.io/)):
- Free: $0; 60-minute tunnel timeout; random subdomains; restart gives a new URL; HTTP(S)/TCP/UDP/TLS; unlimited data; 1 device.
- Pro: persistent subdomains, custom domains, wildcard domains, 25 devices; 7-day trial. Pro price: Unverified (third-party listings disagree: $2.37, $2.50, $3 per month).
- Access controls listed: basic auth, bearer token, IP whitelist; plan tier of each not stated.
- Windows: PowerShell/CMD commands and a desktop app; basic run is `ssh -p 443 -R0:localhost:<port> free.pinggy.io`.

Localtonet ([pricing](https://localtonet.com/pricing)):
- Free: $0, one tunnel, 1 GB per 30 days; HTTP, file server and MCP gateway tunnels have no time limit; TCP/UDP/TLS/proxy tunnels stop after 30 minutes per start.
- Random subdomain, no custom subdomain or custom domain on free; HTTP tunnels show visitors a notice once.
- Paid: $2 per tunnel per month, billed hourly while started; no bandwidth cap on paid.
- Windows service support, access control features: Unverified (not on the page).

## Local executable

- Cloudflare Quick Tunnels are free and need no account or domain. The `cloudflared` connector runs locally and forwards traffic through Cloudflare; URLs change when a new tunnel process is created. Sources: [Cloudflare announcement](https://blog.cloudflare.com/protected-quick-tunnels/), [Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).
- Windows x64 executable version 2026.11.2 is supplied by the official Cloudflare GitHub release. The release API includes a SHA256 asset digest, checked before this executable runs. Source: [official release](https://github.com/cloudflare/cloudflared/releases/tag/2026.11.2).

## Sources

- [Tailscale Funnel](https://tailscale.com/kb/1223/funnel)
- [Tailscale Funnel (docs mirror)](https://tailscale.com/docs/features/tailscale-funnel.md)
- [Tailscale Funnel limits](https://tailscale.com/kb/1311/tailscale-funnel-limits)
- [Tailscale Serve](https://tailscale.com/kb/1242/tailscale-serve)
- [Tailscale pricing](https://tailscale.com/pricing)
- [Tailscale forum: bandwidth for free users](https://forum.tailscale.com/t/bandwidth-for-free-users/5242)
- [Cloudflare Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/)
- [Cloudflare Tunnel setup](https://developers.cloudflare.com/tunnel/setup/)
- [Cloudflare Tunnel overview](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)
- [Cloudflare create remote tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/get-started/create-remote-tunnel/)
- [Cloudflare tunnel configuration file](https://developers.cloudflare.com/tunnel/advanced/local-management/configuration-file/)
- [Cloudflare HTTPS origins troubleshooting](https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/)
- [cloudflared parameters](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/configure-tunnels/cloudflared-parameters/)
- [cloudflared as Windows service](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/windows/)
- [Cloudflare Access policies](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/)
- [Cloudflare Access service tokens](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/)
- [Cloudflare connection limits](https://developers.cloudflare.com/fundamentals/reference/connection-limits/index.md)
- [Cloudflare WebSockets](https://developers.cloudflare.com/network/websockets/)
- [Cloudflare default cache behavior](https://developers.cloudflare.com/cache/concepts/default-cache-behavior/)
- [Cloudflare blog: tunnel hostname routing](https://blog.cloudflare.com/tunnel-hostname-routing/)
- [Cloudflare Zero Trust plans](https://www.cloudflare.com/plans/sase-zero-trust.md)
- [ngrok free plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)
- [ngrok free static dev domains](https://ngrok.com/blog/free-static-domains-ngrok-users)
- [ngrok ERR_NGROK_6024](https://ngrok.com/docs/errors/err_ngrok_6024)
- [ngrok Add Headers action](https://ngrok.com/docs/traffic-policy/actions/add-headers)
- [ngrok agent config v3](https://ngrok.com/docs/agent/config/v3)
- [ngrok Windows device install](https://ngrok.com/docs/gateway/device-gateway/windows)
- [ngrok basic auth action](https://ngrok.com/docs/traffic-policy/actions/basic-auth)
- [ngrok restrict IPs action](https://ngrok.com/docs/traffic-policy/actions/restrict-ips/)
- [ngrok HTTP/S endpoints](https://ngrok.com/docs/universal-gateway/http)
- [Pinggy](https://pinggy.io/)
- [Localtonet pricing](https://localtonet.com/pricing)
