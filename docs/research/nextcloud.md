# Nextcloud Calendar and Notes for Per-User Programmatic Access

Scope: running Nextcloud locally in Docker, per-user credentials, CalDAV (python `caldav`), the Notes REST API, change detection, and known pitfalls for tech spec §4, §6, §7, §12, §16 (E2, E5). Facts come from the sources below; versions are as listed when fetched on 2026-11-19. Facts marked "Verified locally" were run against `nextcloud:35.0.3-apache` in Docker Desktop on Windows; everything else is from documentation only.

## Versions seen

| Item | Version | Source |
| --- | --- | --- |
| Docker Hub `nextcloud` image tags | `35.0.3-apache`, `35-apache`, `apache`, `latest` (also `-fpm`, `-fpm-alpine`) | Docker Hub |
| Admin and developer manual "latest" | Nextcloud 36 | Nextcloud docs |
| Calendar app (App Store) | 6.7.0 for Nextcloud 34 and 35 | App Store |
| Notes app (App Store) | 6.1.1 for Nextcloud 33, 34, 35 | App Store |
| Notes REST API | major version 1 (introduced in Notes 3.3); v0.2 deprecated | Notes API README |
| Python `caldav` | 3.7.0, released 2026-10-29, Python 3.10+ | PyPI |

## Docker setup

- Official image `nextcloud` ships an `apache` variant (web server on port 80) and `fpm` variants (port 9000, need a separate web server).
- The Docker Hub example uses `mariadb:10.6` with `--transaction-isolation=READ-COMMITTED --log-bin=binlog --binlog-format=ROW`, and serves on `8080:80`.
- With no database variables set, the image falls back to SQLite and shows the setup wizard. The Docker Hub page does not call SQLite test-only.
- PostgreSQL is supported through `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`; the Docker Hub page gives no PostgreSQL compose example.
- Persistence mounts: `/var/www/html` (Nextcloud), `/var/lib/mysql` (MariaDB), `/var/lib/postgresql/data` (PostgreSQL). Optional separate mounts: `/var/www/html/config`, `/var/www/html/data`, `/var/www/html/custom_apps`.
- Complete database variables plus both `NEXTCLOUD_ADMIN_USER` and `NEXTCLOUD_ADMIN_PASSWORD` give a fully automated install with no wizard. Setting only some database variables defaults to SQLite.
- `NEXTCLOUD_TRUSTED_DOMAINS` is a space-separated list. Forum reports say it applies only when the volume is first initialized and may set only the first domain in some image versions (community reports, not official).
- Hook folders in the image (pre-installation, post-installation, pre-upgrade, post-upgrade, before-starting) run executable `.sh` files mounted under `/docker-entrypoint-hooks.d`.
- Run occ: `docker compose exec --user www-data app php occ <command>`. Global flag `-n` / `--no-interaction` disables prompts; `--output=json` works on `status`, `app:list`, `config:list`, and similar.
- `maintenance:install` is only available before install and takes `--database`, `--database-name/host/user/pass`, `--admin-user`, `--admin-pass`.
- Background jobs default to AJAX (one job per page visit); the docs recommend system cron every 5 minutes. The Docker image README has no cron section.

## Users and apps via occ

```
docker compose exec -e OC_PASS=... --user www-data app php occ user:add --password-from-env --display-name="Name" -g users uid
docker compose exec --user www-data app php occ app:install calendar
docker compose exec --user www-data app php occ app:install notes
docker compose exec --user www-data app php occ app:enable calendar notes
```

- `user:add` options: `--password-from-env` (reads `OC_PASS`), `--generate-password`, `--display-name`, `-g/--group`, `--email`.
- `app:install <id>` takes `--keep-disabled` and `--force`; `app:enable <id>...` takes `--force` and `--groups`. The occ app reference does not say whether Calendar or Notes are bundled; the App Store IDs are `calendar` and `notes` (from the listing URLs). Unverified: whether the 35 image already contains them.
- `user:delete <uid>` deletes a user.

## Per-user credentials

- `occ user:auth-tokens:add --name="agent" [--password-from-env] [--login-name=...] uid` creates an app password and prints `app password: <72 random letters and digits>`. The command alias is `user:add-app-password`.
- `--password-from-env` reads `NC_PASS` or `OC_PASS`. Without a login password the token has limited capabilities and operations that need the login password fail. The token name defaults to `cli`.
- `user:auth-tokens:list uid` shows `id`, `name`, `lastActivity`, `type`, `scope`; `user:auth-tokens:delete uid [id]` or `--last-used-before=YYYY-MM-DD` revokes.
- HTTP alternative: `GET /ocs/v2.php/core/getapppassword` with Basic auth (real password) and header `OCS-APIRequest: true` returns an app password in `<data><apppassword>`; the request returns 403 when it authenticates with an app password. `DELETE /ocs/v2.php/core/apppassword` revokes the calling token.
- Account lookup over HTTP: `GET /ocs/v2.php/cloud/users/<id>` with admin Basic auth and `OCS-APIRequest: true` returns 200 for an existing user and 404 for an unknown one (verified locally against Nextcloud on 127.0.0.1:8080). Sign-up creates users with `POST /ocs/v2.php/cloud/users` (`userid`, `password`, `displayName`), deletes them with `DELETE` on `/ocs/v2.php/cloud/users/<id>`, and takes the new user's app password from `getapppassword` with the user's login password; Unverified against this server until an account is created through `representative/provisioning.py`.
- Login Flow v2 (`POST /index.php/login/v2`, then poll) returns `server`, `loginName`, `appPassword` after browser consent; the token is valid 20 minutes.
- App passwords are used as HTTP Basic passwords for DAV and the Notes API. With two-factor authentication on, only app passwords work for clients.
- Scope: `user:auth-tokens:list` has a `scope` column, but the fetched docs do not define its values or whether a token can be limited to CalDAV or Notes only. Unverified.
- App passwords belong to one user, so one token per persona agent keeps each agent on its own account.

## CalDAV

- Base endpoint: `https://<host>/remote.php/dav` (Nextcloud forum). Principal URL: `/remote.php/dav/principals/users/<username>/` (Nextcloud user manual).
- Calendar URL pattern `/remote.php/dav/calendars/<username>/<calendar-id>/` appears in third-party guides (SuiteCRM) and as "Copy primary CalDAV address" in the Calendar app. The default calendar ID `personal` is an example in third-party sources. Unverified in official docs.
- Discovery per sabre.io: PROPFIND `current-user-principal`, then `calendar-home-set`, then Depth 1 on the home set, keeping collections whose `resourcetype` includes `calendar`.
- `caldav` 3.x client:

```python
from caldav import get_davclient            # or DAVClient(url=, username=, password=)
with get_davclient(url="http://localhost:8080/remote.php/dav/", username="u", password="app-password") as client:
    principal = client.get_principal()
    calendars = client.get_calendars()      # also principal.calendars()
```

- `DAVClient.__init__` accepts `url, username, password, auth, timeout, ssl_verify_cert, headers, features, enable_rfc6764, require_tls, rate_limit_handle, ...` (inspected from the installed 3.7.0 package). `require_tls` defaults to `True`; an `http://localhost` URL may need it set to `False`. Unverified against a live server.
- Authentication errors may surface lazily because communication is lazy (caldav tutorial).
- Time-range query with recurrence expansion:

```python
events = calendar.search(event=True, start=datetime(...), end=datetime(...), expand=True)
```

- `expand=True` requires a closed interval, expands on the client side by default (`server_expand=True` forces server-side), and with `split_expanded=True` returns each occurrence as a separate `Event`. Time-range searches ask the server for one extra day on each side and filter client-side. Floating and all-day events match in the process timezone unless `start`/`end` are timezone-aware; a plain `date` is read as midnight UTC.
- Create or upload: `calendar.add_event(ics_text)` or `calendar.add_event(dtstart=..., dtend=..., uid=..., summary=..., rrule={...})`; `Event(parent=cal).save(raw_data=bytes)` PUTs exact bytes; `cal.get_event_by_uid(uid).save(raw_data=raw)` overwrites.
- Update: `with ev.edit_icalendar_instance() as cal: ...` then `ev.save()`. Delete: `ev.delete()` (unconditional, a 404 counts as success).
- SEQUENCE: `save()` and `add_event()` increment an existing SEQUENCE by default; pass `increase_seqno=False` for copy, restore, and sync writes.
- ETag and If-Match: when an ETag is cached on the object, `save()` sends `If-Match` automatically and raises `ETagMismatchError` on 412 (a weak ETag is never sent). `save(precondition="etag")` prefers `If-Match` over a cached Schedule-Tag. `delete(if_match=True)` sends the same precondition and raises `NotFoundError` if the object is already gone, and `ValueError` if no strong ETag is cached. `save(no_overwrite=True)` sends `If-None-Match: *`; `no_create=True` sends `If-Match: *`; a violation raises `ConsistencyError`.
- `event.load()` refreshes data and ETag; `event.etag` exposes the cached ETag. Whether a freshly fetched search result carries an ETag against Nextcloud is Unverified.

## Recurring events

- Saving a single expanded occurrence merges it into the master event as a `RECURRENCE-ID` override by default (`only_this_recurrence=True`; `all_recurrences=True` edits the series). `only_this_recurrence=False` PUTs the fragment directly, which the library docs say all tested servers treat as overwriting the full event and dropping the recurrence rule.
- `get_icalendar_component()` on a non-expanded recurring event returns the master only, not the edited or cancelled occurrences. `cancel()` on an expanded occurrence sets `STATUS:CANCELLED` on that occurrence.
- Non-expanded search results may include multi-component objects (master plus overrides) and need client-side handling.
- Nextcloud-specific recurrence-edit behavior beyond the library docs is Unverified.

## Notes REST API (v1)

Base: `/index.php/apps/notes/api/v1/` with Basic auth.

| Operation | Route | Notes |
| --- | --- | --- |
| List | `GET /notes` | `category`, `exclude`, `pruneBefore`, `chunkSize`, `chunkCursor`, `If-None-Match` |
| Get | `GET /notes/{id}` | `exclude`, `If-None-Match`; 404 if missing |
| Create | `POST /notes` | JSON `title`, `content`, `category`, `favorite`, `modified`; 507 on storage limit |
| Update | `PUT /notes/{id}` | `If-Match: <etag>`; 412 returns the current note in the body; 403 if read-only |
| Delete | `DELETE /notes/{id}` | 403, 404 possible |

- Note fields: read-only `id`, `etag`, `readonly`, `error`, `errorType`; read/write `title`, `content`, `category`, `favorite`, `modified`. Every endpoint can also return 423 (locked) and 500.
- The `ETag` response header equals the note's `etag`. The docs recommend sending `If-Match` on every update.
- File mapping: the note title is the file name (special characters removed, a sequence number appended on collisions); `category` is a folder (`/` makes subfolders, created automatically); root is the `notesPath` setting (default `Notes`) inside the user's files; `fileSuffix` default is `.md` (1.2 allowed only `.txt` or `.md`, 1.3 allows custom suffixes). Clients should adopt the sanitized title the server returns.
- Supported API versions are advertised in the OCS capabilities and the `X-Notes-API-Versions` header.

## Change detection

| Mechanism | Facts | Source |
| --- | --- | --- |
| CalDAV ctag | `getctag` via PROPFIND Depth 0; if unchanged, the local copy is current | sabre.io |
| CalDAV sync-collection | RFC 6578 REPORT with a stored opaque `sync-token`; returns changed items with `getetag`, deleted items as 404, and a new token; an unknown token returns an HTTP error (SabreDAV uses 403), so fall back to a full sync | sabre.io |
| Nextcloud sync-token retention | Changes are stored in the `calendarchanges` table; `totalNumberOfSyncTokensToKeep` defaults to 10,000; a too-low value causes premature deletion and sync problems | Nextcloud admin manual |
| `caldav` library | `calendar.get_objects_by_sync_token(sync_token=None, load_objects=False)` returns a collection of added, modified, and deleted objects; it fakes a token when the server has none; `deleted_urls` lists removed members; truncated replies repeat up to `Calendar.sync_max_pages` (100) | caldav source and changelog |
| Notes polling | `GET /notes?pruneBefore=<Last-Modified of previous response>` returns notes changed since then with full content and unchanged notes as `{id}` only; only the final chunk of a chunked listing can reveal deleted notes; `If-None-Match` on list reduces transfer | Notes API v1 |
| Webhooks | `webhook_listeners` app: `occ app:enable webhook_listeners`; registration through an OCS endpoint by an admin or delegated admin; calendar object events Created, Deleted, MovedToTrash, Restored, Updated, Moved; node (file) events Created, Written, Deleted, Renamed, and others; POST body has `event.class`, `user.uid`, `time`; `eventFilter` supports dot-notation, regex, and operators | Nextcloud admin manual |

- Webhooks are sent by background jobs; by default that is every 5 minutes. Running `occ background-job:worker` for `OCA\WebhookListeners\BackgroundJobs\WebhookCall` speeds delivery (the docs suggest four or more workers).
- The webhook docs state no retry behavior or delivery guarantee; a third-party guide (Hookdeck) says a failed call is logged as a warning without retry.
- `allow_local_remote_servers` (default `false`) blocks Nextcloud's outgoing requests to local or private hosts and IPs, including names resolving to private IPs. Whether `webhook_listeners` is subject to it is Unverified, so a webhook to a local agent may need `occ config:system:set allow_local_remote_servers --value true --type bool`.
- Whether webhook events fire for calendar edits made through CalDAV clients versus the web UI is Unverified.

## Verified locally

- `SQLITE_DATABASE` plus `NEXTCLOUD_ADMIN_USER` and `NEXTCLOUD_ADMIN_PASSWORD` installs 35.0.3 with no wizard; `status.php` reports `"installed":true` once done.
- Calendar and Notes are not in the 35.0.3 image (`app:list` shows neither); `occ app:install calendar` and `occ app:install notes` installed Calendar 6.7.0 and Notes 6.1.1 and enabled them.
- `POST /ocs/v2.php/cloud/users` with admin Basic auth and form fields `userid`, `password`, `displayName` creates a user; `DELETE /ocs/v2.php/cloud/users/<uid>` deletes one (404 if absent). `GET /ocs/v2.php/core/getapppassword` with the new user's login password returns `ocs.data.apppassword` with `Accept: application/json`.
- A new user's calendar home (`PROPFIND /remote.php/dav/calendars/<uid>/`, Depth 1) holds `personal/`, `contact_birthdays/`, `inbox/`, `outbox/`, and `trashbin/` without any prior login.
- `PROPFIND` Depth 0 for `cs:getctag` on `personal/` returns a value such as `http://sabre.io/ns/sync/2`, which changes on every write.
- A `calendar-query` REPORT (Depth 1, `comp-filter` VCALENDAR/VEVENT, props `getetag` and `calendar-data`) returns every event object; `PUT` with `If-None-Match: *` creates (201), and `PUT` with `If-Match: <getetag>` (a quoted strong ETag) updates (204). Events written with `TZID` and a VTIMEZONE read back with the same local times and zone.
- Notes API: `POST` returns the created note with `id`; `PUT /notes/<id>` with `If-Match: "<etag>"` (the note's `etag` in quotes) updates it.
- One user's app password against another user's calendar (REPORT, PUT) or note (GET, PUT) returns 404.
- On Windows, requests to `http://localhost:8080` took about 5.3 s each against about 0.27 s for `http://127.0.0.1:8080` with the port published on 127.0.0.1 only; `127.0.0.1` is used.

## Known pitfalls

- Notes API `update()` checks `If-Match`; `destroy()` does not. Conditional deletion uses the file's WebDAV ETag and `DELETE` with `If-Match`. The Notes API ETag is checked separately before dispatch. File content edits are protected; metadata-only changes after that check are not an atomic Notes API transaction. Sources: [Notes controller](https://github.com/nextcloud/notes/blob/main/lib/Controller/NotesApiController.php), [RFC 4918 conditional requests](https://www.rfc-editor.org/rfc/rfc4918#section-10.4).
- Notes settings expose `notesPath`, and categories map to subfolders. A depth-one WebDAV `PROPFIND` in that folder identifies a note by `oc:fileid` without guessing a filename. Verified locally: an intervening content edit causes conditional `DELETE` to return 412 and leaves the record intact. Source: [Notes API](https://github.com/nextcloud/notes/blob/main/docs/api/v1.md).
- Use separate authenticated HTTP clients for Notes REST and DAV: a Notes session cookie can make a DAV request fail authentication. WebDAV `SEARCH` is unavailable in the local server; depth-one `PROPFIND` works.

- Timezone: Nextcloud `default_timezone` is `UTC` by default. The Calendar app allows different timezones for event start and end. `caldav` matches floating and all-day events in the process timezone and treats a plain `date` as midnight UTC.
- Brute force protection is per IP: the login page allows 10 attempts per 30 minutes, then returns 429; delay per failure grows up to 25 seconds; attempt records expire after 48 hours; a successful login from the same IP clears earlier failures. `occ security:bruteforce:attempts <IP>` shows status and `occ security:bruteforce:reset <IP>` clears it. IP exemption is in the `bruteforcesettings` admin page; `auth.bruteforce.protection.enabled` (default `true`) turns it off. Behind a proxy or Docker NAT, misconfigured `trusted_proxies` can throttle all traffic.
- Rate limiting: `ratelimit.protection.enabled` defaults to `true`. Calendar creation is limited to 10 per hour by default (`dav rateLimitCalendarCreation`, `rateLimitPeriodCalendarCreation`); `maximumCalendarsSubscriptions` defaults to 30. Event write rate limits are not documented in the fetched pages.
- Deleted calendars move to a trash bin (retention `dav calendarRetentionObligation`, default 30 days); `caldav` test suites use unique UIDs for that reason.
- A new user gets an example event unless `dav create_example_event` is `no`.
- Windows Docker: Docker's WSL 2 guidance and forum answers say bind mounts from the Windows filesystem are much slower than named volumes stored in the WSL ext4 filesystem; a Nextcloud forum thread reports a known slowdown with data on an NTFS mount. No Nextcloud-specific benchmark was found.
- Notes files written outside the Notes API (for example seeded `.md` files) mapping into Notes IDs and ETags is Unverified; the API doc states files in the notes folder are the storage, but not how out-of-band files are indexed.
- Seeding `.ics` through the Calendar app's import (single-event files go to the selected calendar) or through CalDAV PUT are both documented routes; behavior for multi-event `.ics` files via `add_event` is Unverified.

## Sources

- [Docker Hub: nextcloud](https://hub.docker.com/_/nextcloud)
- [nextcloud/docker README](https://github.com/nextcloud/docker/blob/master/README.md)
- [Nextcloud admin manual: occ command](https://docs.nextcloud.com/server/latest/admin_manual/occ_command.html)
- [occ users](https://docs.nextcloud.com/server/latest/admin_manual/occ_users.html)
- [occ apps](https://docs.nextcloud.com/server/latest/admin_manual/occ_apps.html)
- [occ system](https://docs.nextcloud.com/server/latest/admin_manual/occ_system.html)
- [nextcloud/server: `user:auth-tokens:add` source](https://github.com/nextcloud/server/blob/master/core/Command/User/AuthTokens/Add.php)
- [Login Flow and app passwords (developer manual)](https://docs.nextcloud.com/server/latest/developer_manual/client_apis/LoginFlow/index.html)
- [Devices and sessions (user manual)](https://docs.nextcloud.com/server/latest/user_manual/en/session_management.html)
- [Brute force protection](https://docs.nextcloud.com/server/latest/admin_manual/configuration_server/bruteforce_configuration.html)
- [Config sample parameters](https://docs.nextcloud.com/server/latest/admin_manual/configuration_server/config_sample_php_parameters.html)
- [Background jobs configuration](https://docs.nextcloud.com/server/latest/admin_manual/configuration_server/background_jobs_configuration.html)
- [Calendar / CalDAV admin manual](https://docs.nextcloud.com/server/latest/admin_manual/groupware/calendar.html)
- [Calendar user manual](https://docs.nextcloud.com/server/latest/user_manual/en/groupware/calendar.html)
- [iOS sync (principal URL)](https://docs.nextcloud.com/server/latest/user_manual/en/groupware/sync_ios.html)
- [Webhook Listeners](https://docs.nextcloud.com/server/latest/admin_manual/webhook_listeners/index.html)
- [Forum: allow_local_remote_servers](https://help.nextcloud.com/t/what-does-allow-local-remote-servers-do/188618)
- [Forum: CalDAV/CardDAV endpoint](https://help.nextcloud.com/t/caldav-carddav-endpoint-api/74923)
- [SuiteCRM CalDAV guide (calendar URL pattern)](https://docs.suitecrm.com/user/integrations/caldav-guide/)
- [Nextcloud Notes API v1](https://github.com/nextcloud/notes/blob/main/docs/api/v1.md)
- [Nextcloud Notes API versions](https://github.com/nextcloud/notes/blob/main/docs/api/README.md)
- [App Store: Notes](https://apps.nextcloud.com/apps/notes)
- [App Store: Calendar](https://apps.nextcloud.com/apps/calendar)
- [caldav on PyPI](https://pypi.org/project/caldav/)
- [caldav tutorial](https://caldav.readthedocs.io/stable/tutorial.html)
- [caldav how-tos](https://caldav.readthedocs.io/stable/howtos.html)
- [caldav changelog](https://raw.githubusercontent.com/python-caldav/caldav/master/CHANGELOG.md)
- [sabre.io: building a CalDAV client](https://sabre.io/dav/building-a-caldav-client/)
- [Docker Desktop WSL 2 best practices](https://docs.docker.com/desktop/features/wsl/best-practices/)
- [Hookdeck: Nextcloud webhooks guide](https://hookdeck.com/webhooks/platforms/guide-to-nextcloud-webhooks-features-and-best-practices)
