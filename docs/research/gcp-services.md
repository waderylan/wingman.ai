# GCP Services for the Coordinator: Cloud Run, Firestore, Cloud Tasks

Scope: pricing, free tiers, behavior, limits, client APIs, local emulation, IAM, web hosting, education credits and cost measurement for Cloud Run, Firestore (Native, Standard edition), Cloud Tasks, Cloud Logging and Artifact Registry. Sources below support each topic; version- and account-specific observations carry their own dates. Prices are USD list prices for us-central1 (Iowa) unless noted.

## Pricing and free tiers

- A gcloud dictionary flag can use an alternate delimiter (`^DELIM^`) when a value contains commas; the delimiter must not occur inside a value. This preserves a comma-separated model-route string inside `--set-env-vars`. [gcloud escaping](https://docs.cloud.google.com/sdk/gcloud/reference/topic/escaping).

| Service / SKU | Free allotment | Price beyond free tier | Scope of free tier |
|---|---|---|---|
| Cloud Run, request-based billing: CPU, active | 180,000 vCPU-s/month | $0.000024 per vCPU-s | Per billing account, monthly |
| Cloud Run, request-based: memory, active | 360,000 GiB-s/month | $0.0000025 per GiB-s | Per billing account, monthly |
| Cloud Run, request-based: requests | 2,000,000/month | $0.40 per 1M requests | Per billing account, monthly |
| Cloud Run, request-based: min-instance idle CPU | none listed | $0.0000025 per vCPU-s | n/a |
| Cloud Run, request-based: min-instance idle memory | none listed | $0.0000025 per GiB-s | n/a |
| Cloud Run, instance-based billing: CPU | 240,000 vCPU-s/month | $0.000018 per vCPU-s | Per billing account, monthly |
| Cloud Run, instance-based: memory | 450,000 GiB-s/month | $0.000002 per GiB-s | Per billing account, monthly |
| Cloud Run, instance-based: requests | no per-request charge listed | n/a | n/a |
| Firestore document reads | 50,000/day | $0.03 per 100,000 | Per project, `(default)` database only |
| Firestore document writes | 20,000/day | $0.09 per 100,000 | Per project, `(default)` database only |
| Firestore document deletes | 20,000/day | $0.01 per 100,000 | Per project, `(default)` database only |
| Firestore TTL deletes | none | $0.01 per 100,000 | n/a |
| Firestore stored data | 1 GiB | listed as $0.000205479 per GiB (hourly view); about $0.15 per GiB-month (derived, 730 h) | Per project, `(default)` database only |
| Firestore outbound transfer | 10 GiB/month | not captured | Per project |
| Cloud Tasks billable operations | first 1,000,000/month | $0.40 per 1M | Per billing account, monthly |
| Cloud Logging storage | first 50 GiB/project/month | $0.50 per GiB (includes 30 days retention) | Per project, monthly |
| Cloud Logging retention beyond 30 days | default retention free | $0.01 per GiB-month | n/a |
| Cloud Scheduler jobs | 3 jobs/month | $0.10 per job per month, per job definition, not per execution | Per billing account |
| Secret Manager active secret versions | 6/month | about $0.06 per version per location per month | Per billing account, monthly |
| Secret Manager access operations | 10,000/month | $0.03 per 10,000 on one reading of the price page, $0.06 on another: Unverified | Per billing account, monthly |
| Artifact Registry storage | first 0.5 GiB-month | $0.000136986 per GiB-hour (about $0.10 per GiB-month, derived) | Per billing account, all projects |

- Cloud Run bills rounded up to the nearest 100 ms. The free tier is applied as a spending-based discount at Tier 1 prices.
- Cloud Run request-based free tier is stated "based on us-central1 active pricing"; instance-based free tier "based on us-central1 pricing".
- Cloud Run requests are billed only when they reach the container after authentication. Requests denied by IAM are not billed.
- Cloud Run egress: Outbound internet uses Premium tier with 1 GiB/month free within North America. Same-region transfer to Google Cloud resources is free.
- Cloud Run pricing varies by region tier. Tier 1 includes us-central1, us-east1, us-east4, us-east5, us-south1, us-west1, us-west8, europe-west1, europe-west4, europe-north1. Tier 2 includes us-west2/3/4, europe-west2/3/6, asia-southeast1, australia-southeast1, northamerica-northeast1/2, southamerica-east1. Tier 2 per-unit prices: Unverified (page rendered prices for Iowa only).
- Firestore price differs per location (single regions and multi-regions nam5, nam7, eur3 are listed separately). Prices for non-us-central1 locations: Unverified.
- Firestore free quota resets around midnight Pacific time. Named (non-default) databases have no free quota and require billing.
- Firestore bills a minimum of one read per query, even if the query returns no results. Queries with at most one range field incur no index-entry reads; otherwise one read per 1,000 index entries. An offset bills one read per skipped document.
- Firestore: PITR data, backups, restores, clones and TTL deletes have no free usage.
- Cloud Tasks: a billable operation is an API call or a push delivery attempt, chunked at 32 KB. Every API call is at least one operation, so each retry delivery attempt is billable. HTTP-target tasks also incur regular network costs.
- Artifact Registry pricing is the same for regional and multi-regional repositories. Same-region transfer to Cloud Run is free; US/Canada cross-location transfer is $0.01 per GiB.
- Cloud Logging: logs in the `_Required` bucket have no storage or retention charge. Log Router and Log Analytics have no additional charge.

## Cloud Run behavior relevant to state

- Billing modes: request-based (default; formerly "CPU only allocated during request processing") and instance-based (formerly "CPU always allocated").
- Request-based: charged only when processing requests, starting, or shutting down. CPU is allocated only while the instance processes requests. Recommended for sporadic, bursty traffic.
- Instance-based: charged for the whole instance lifecycle (minimum 1 minute), CPU allocated outside requests. Recommended for steady traffic; allows background work after the response returns.
- Min instances: with min-instances set, "you must use instance-based billing so that CPU is allocated outside of requests" (container contract). The pricing page also lists a separate idle-time rate for min instances under request-based billing.
- Min instances are best-effort; instance counts can drop temporarily (infrastructure rebalancing). Google suggests at least 3 for high availability.
- Idle instances, including min-instance ones, can be shut down at any time. Non-min idle instances are not kept longer than 15 minutes.
- Shutdown: SIGTERM, then SIGKILL after 10 seconds; the instance is allocated CPU and billed during that period. Exceptionally, SIGTERM can reach an instance still processing requests.
- Filesystem: writable but in-memory; it consumes instance memory, has no size limit, and data does not persist when the instance stops.
- Startup: the instance must listen within 4 minutes. A request waiting for an instance pends up to max(10 s, 3.5x average startup time).
- Request timeout for services: default 300 s, configurable to 3,600 s. Cloud Tasks HTTP targets default to 10 minutes with a 30-minute maximum.
- Concurrency: default 80 per vCPU (CLI/Terraform, new services) or 80 (console); maximum 1,000.

## Web hosting

- Cloud Run's Static runtime serves a built React app and falls back to `index.html` for SPA routes. It does not support custom server code, custom Nginx configuration or reverse proxying. Its deployment source must contain `index.html` directly; it does not search a nested `dist/` directory. Source: [Static runtime](https://docs.cloud.google.com/docs/buildpacks/static).
- A custom Cloud Run ingress container listens on `0.0.0.0` at the injected `PORT`. Cloud Run terminates the public TLS connection; the container handles HTTP. Source: [container contract](https://docs.cloud.google.com/run/docs/container-contract).

## Education credits and cost measurement

- Education credits fund Google Cloud services through their Cloud Billing account. Redeemed course credits remain associated with that account; an existing project can use them by linking to it. Sources: [education grants](https://docs.cloud.google.com/billing/docs/how-to/edu-grants), [education coupon administration](https://support.google.com/google-cloud-higher-ed/answer/10322773).
- The Billing Credits page lists each promotion's status, remaining value, original value, scope and end date. An open billing account alone does not establish an unexpired positive credit balance. Source: [promotional credits](https://docs.cloud.google.com/billing/docs/how-to/resolve-issues#view_promotional_credits_applied_to_your_account).
- Billing Reports filter usage by date and project and group costs by service or SKU. Cost details usually arrive within a day but can take more than 24 hours; the delay also affects alerts and BigQuery exports. Recent reported charges can omit recent usage. Source: [Billing Reports](https://docs.cloud.google.com/billing/docs/how-to/reports).
- An alerts-only budget supports a non-recurring custom date range and project scope. Its Savings filters include promotions by default; clearing Promotions measures costs before the voucher pays them. Free-tier savings are a separate filter. An alerts-only budget does not cap spending; spend cap budgets are a separate option for supported services. Source: [budgets and savings filters](https://docs.cloud.google.com/billing/docs/how-to/budgets).
- At the request-based rates in the pricing table, active compute cost before free-tier discounts is `active instance-seconds * (allocated vCPU * CPU rate + allocated GiB * memory rate)`. Requests, networking, other services and startup/shutdown usage have their own accounting. Overlapping requests on one instance share its allocation, so summed request durations are not a measurement of billed instance time. Source: [Cloud Run pricing](https://cloud.google.com/run/pricing).

## Firestore (Native mode) and the Python client

- Package `google-cloud-firestore` latest on PyPI: 2.34.1. Sync `Client` and `AsyncClient` (`google.cloud.firestore_v1.async_client`) both exist.
- Transactions: reads first, then writes. The function may run more than once on contention and is retried a finite number of times. Python decorators: `@firestore.transactional` and `@firestore.async_transactional`.
- Client constant `MAX_ATTEMPTS = 5` for transaction retries (`Client.transaction(max_attempts=..., read_only=...)`).
- Transaction limits: 270 s total, 60 s idle expiration, 20 s lock deadline, 10 MiB request size, 500 field transformations per document.
- Batched writes (`client.batch()`, `AsyncClient.batch()`): atomic set/update/delete with no reads; each operation bills separately.
- Preconditions: `Client.write_option(last_update_time=Timestamp)` returns `LastUpdateOption` (document must exist and have been last updated at that time); `write_option(exists=bool)` returns `ExistsOption`. Pass as `option=` to `set`, `update`, `delete`. `update` defaults to `exists=True`; `create` uses `exists=False`.
- Exception type raised on a failed `LastUpdateOption` precondition: Unverified.
- Document limits: 1 MiB maximum document size (1,048,576 bytes); field value 1 MiB - 89 bytes; field name 1,500 bytes.
- Per-document write rate: no fixed number published; docs state the maximum "depends highly on the workload" and recommend load testing. A collection-level 500 writes/second limit applies to sequential-value indexed fields. A 1 write/second/document figure: Unverified in current docs.
- Sequential document IDs can cause hotspots.

## Cloud Tasks

- HTTP target tasks: `tasks_v2.Task(http_request=HttpRequest(http_method, url, oidc_token=OidcToken(service_account_email, audience), body))`, created with `CloudTasksClient.create_task`. `schedule_time` (protobuf Timestamp) delays dispatch.
- Auth: an ID (OIDC) token is the documented choice for handlers on Cloud Run. The service account must be in the same project as the queue. Queue-level `httpTarget` OIDC/OAuth overrides task-level settings.
- Audience: Cloud Run requires `aud` to be the service URL or a configured custom audience; Tasks code samples treat audience as optional.
- Retry config (queue-level `RetryConfig`): `maxAttempts` (includes first attempt, -1 for unlimited), `maxRetryDuration` (0s for unlimited), `minBackoff`, `maxBackoff`, `maxDoublings`. Defaults shown: 100 attempts, 0.1 s min backoff, 3,600 s max backoff, 16 doublings.
- Backoff pattern: interval starts at `minBackoff`, doubles `maxDoublings` times, then grows linearly, then holds at `maxBackoff`. Retries stop only after both max attempts and max duration conditions are met.
- Success is a 2xx response; other responses retry. HTTP 429, 503, and 5xx trigger system throttling.
- Delivery: at-least-once. "Aims for strict 'execute exactly once'" but favors guaranteed execution; duplicates occur (more than 99.999% execute once). No ordering guarantees.
- Deduplication: tasks with a user-set name are rejected if the name already exists in the queue, and for up to 24 hours after the named task is deleted. Unnamed tasks receive a system-generated ID. Name-based dedup can add latency.
- Limits: 500 dispatches/second/queue; 1 MiB task size; HTTP dispatch deadline 15 s to 30 min (default 10 min); task retention 31 days; schedule up to 30 days ahead; queue re-creation waits 3 days; queue inactive after 30 days of no activity.
- Cloud Run docs: the handler must return HTTP 200 on success within the dispatch deadline.

## Local Firestore emulator

- Start: `gcloud emulators firestore start [--host-port=HOST:PORT]`; default `127.0.0.1:8080`. Also available via the Firebase Local Emulator Suite. Requires Java (Java 21 from gcloud CLI 528.0.0).
- Python client targets it by environment variable `FIRESTORE_EMULATOR_HOST="HOST:PORT"`. With it set, the client uses `AnonymousCredentials` and takes the project from `GOOGLE_CLOUD_PROJECT`, then `GCLOUD_PROJECT`, then the default `google-cloud-firestore-emulator` (read from client source).
- The emulator keeps live state in memory. The gcloud CLI exposes `--import-data` and `--export-on-exit`; the import argument names an `.overall_export_metadata` file. Source: [gcloud Firestore start](https://docs.cloud.google.com/sdk/gcloud/reference/emulators/firestore/start).
- In the pinned 594.0.0 container, the tested native-mode SIGTERM and SIGINT stops produce no export files. Explicit emulator export requests produce readable snapshots. The endpoint and request shape are used by the official Firebase CLI: [HubExport.exportFirestore](https://github.com/firebase/firebase-tools/blob/main/src/emulator/hubExport.ts).
- Imported emulator snapshots seed the requested project namespace. `--project_id`, `--single_project_mode=true` and `--single_project_mode_error=true` restrict a container to one configured project; a request for another project returns HTTP 400 in the pinned container. Local restart evidence includes a unique value written immediately before shutdown and inspected after import.
- Docker Compose builds the local emulator wrapper into the pinned base image and mounts only the state volume. Dockerfile `COPY` includes the scripts; shell line endings are normalized during build, so Windows host file mounts are unnecessary. Sources: [Compose build](https://docs.docker.com/reference/compose-file/build/), [Dockerfile COPY](https://docs.docker.com/reference/dockerfile/#copy).
- Differences: simple locking instead of production transaction modes (releasing locks can take up to 30 s under concurrent writes to one document); does not mimic transaction timeouts and size limits; does not track composite indexes.

## IAM

| Need | Role | Principal / note |
|---|---|---|
| Read/write Firestore documents | `roles/datastore.user` ("intended for application developers and service accounts") | Cloud Run runtime service account |
| Create tasks | `roles/cloudtasks.enqueuer` (`cloudtasks.tasks.create`) | Identity that calls `create_task` |
| Push to Cloud Run with OIDC | `roles/run.invoker` on the target service | Service account named in `OidcToken` |
| Mint OIDC tokens | `roles/iam.serviceAccountUser` on the OIDC service account | Cloud Tasks service agent `service-PROJECT_NUMBER@gcp-sa-cloudtasks.iam.gserviceaccount.com` |
| Cloud Tasks service agent role | `roles/cloudtasks.serviceAgent` | Granted automatically when the API is enabled (after 2019-03-19) |

- Cloud Run default service identity is the Compute Engine default service account `PROJECT_NUMBER-compute@developer.gserviceaccount.com`; Google advises against using it and supports a user-managed service account.
- Whether the enqueuing identity also needs `iam.serviceAccounts.actAs` on the OIDC service account: Unverified in the pages read.
- Artifact Registry read access for Cloud Run image pulls: Unverified.

## Sources

- [Cloud Run pricing](https://cloud.google.com/run/pricing)
- [Firestore Standard edition pricing](https://cloud.google.com/firestore/pricing)
- [Cloud Tasks pricing](https://cloud.google.com/tasks/pricing)
- [Google Cloud Observability pricing](https://cloud.google.com/logging/pricing)
- [Artifact Registry pricing](https://cloud.google.com/artifact-registry/pricing)
- [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing) (read 2026-12-03)
- [Secret Manager pricing](https://cloud.google.com/secret-manager/pricing) (read 2026-12-03)
- [Cloud Run container contract](https://docs.cloud.google.com/run/docs/container-contract)
- [Cloud Run billing settings](https://docs.cloud.google.com/run/docs/configuring/billing-settings)
- [Cloud Run minimum instances](https://docs.cloud.google.com/run/docs/configuring/min-instances)
- [Cloud Run request timeout](https://docs.cloud.google.com/run/docs/configuring/request-timeout)
- [Cloud Run concurrency](https://docs.cloud.google.com/run/docs/about-concurrency)
- [Cloud Run: execute asynchronous tasks (Cloud Tasks)](https://docs.cloud.google.com/run/docs/triggering/using-tasks)
- [Cloud Run service identity](https://docs.cloud.google.com/run/docs/securing/service-identity)
- [Firestore quotas and limits](https://docs.cloud.google.com/firestore/quotas)
- [Firestore transactions and batched writes](https://docs.cloud.google.com/firestore/docs/manage-data/transactions)
- [Firestore best practices](https://docs.cloud.google.com/firestore/native/docs/best-practices)
- [Firestore emulator](https://docs.cloud.google.com/firestore/docs/emulator)
- [Firestore IAM roles](https://docs.cloud.google.com/firestore/native/docs/security/iam)
- [Cloud Tasks HTTP target tasks](https://docs.cloud.google.com/tasks/docs/creating-http-target-tasks)
- [Cloud Tasks queue configuration](https://docs.cloud.google.com/tasks/docs/configuring-queues)
- [Cloud Tasks overview](https://docs.cloud.google.com/tasks/docs/dual-overview)
- [Cloud Tasks issues and limitations](https://docs.cloud.google.com/tasks/docs/common-pitfalls)
- [Cloud Tasks quotas and limits](https://docs.cloud.google.com/tasks/docs/quotas)
- [Cloud Tasks access control](https://docs.cloud.google.com/tasks/docs/access-control)
- [python-firestore source (google-cloud-python monorepo)](https://github.com/googleapis/google-cloud-python/tree/main/packages/google-cloud-firestore/google/cloud/firestore_v1)
- [google-cloud-firestore on PyPI](https://pypi.org/project/google-cloud-firestore/)

- Background membership queries require the `groups` collection index on `member_owner_ids` (array contains) and `sync_updated_at` (ascending). `infra/cloud/firestore.indexes.json` declares it; deployment creates missing indexes with the [gcloud composite-index command](https://cloud.google.com/sdk/gcloud/reference/firestore/indexes/composite/create). The deployment helper resolves the installed CLI executable and refuses a non-READY existing index. Cloud index creation is not validated by the Firestore emulator.

- Firestore `REQUEST_TIME` server-value transforms have millisecond precision; every such field in one transaction receives the same value. Synchronization queries include the cursor's boundary millisecond; departure filtering uses the document commit timestamp at full precision. Source: [Firestore Write server values](https://docs.cloud.google.com/firestore/docs/reference/rest/v1/Write#ServerValue).
