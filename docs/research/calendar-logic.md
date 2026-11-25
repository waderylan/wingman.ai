# Calendar Parsing, Recurrence Expansion, and Free/Busy Computation (Python)

Scope: facts on `icalendar`, `recurring-ical-events`, `dateutil.rrule`, VFREEBUSY/CalDAV free-busy, interval math, timezone handling, and .ics validation, for deterministic availability projections. Researched 2026-11-19; "Verified locally" = run in a Python 3.10 venv with the versions below.

## Versions (PyPI)

| Package | Latest | Python | Notes |
| --- | --- | --- | --- |
| icalendar | 7.3.0 | >=3.10 | Deps: python-dateutil, tzdata>=2025.3, typing-extensions (<3.13) |
| recurring-ical-events | 3.8.2 (2026-04-30) | >=3.8 | Needs icalendar>=6.1.0,<8; python-dateutil<3; tzdata; x-wr-timezone>=1,<3 |
| python-dateutil | 4.0.0 (2026-11-01) | >=3.11 | recurring-ical-events pins <3.0.0; pip on py3.10 resolved 2.9.0.post0 |
| portion | 2.6.3 (2026-09-29) | >=3.10 | Interval data structure |
| caldav | 3.7.0 | >=3.10 | Depends on icalendar and recurring-ical-events |
| pytz | 2026.6 | n/a | "Deprecated"/maintenance mode per its PyPI page |

- icalendar 7.3.0 and recurring-ical-events 3.8.2 install together on Python 3.10 (verified locally).

## icalendar: parsing and writing

- Parse: `icalendar.Calendar.from_ical(st, multiple=False)` takes bytes, str, or `Path`; `multiple=True` returns a list of calendars.
- Garbage input raises `ValueError` ("Content line could not be parsed into parts"). Verified locally.
- Access: `cal.events` lists VEVENTs; `ev["DTSTART"].dt` gives `datetime`/`date`; `ev.start` and `ev.end` are shortcuts.
- A property with a `TZID` parameter parses to an aware `datetime` with `zoneinfo.ZoneInfo(key=TZID)`, and `ev["DTSTART"].params` keeps `{'TZID': ...}`. Verified locally.
- `DATE` values parse to `datetime.date`; floating `DATE-TIME` values parse to naive `datetime`. Verified locally.
- Unknown TZID (`Foo/Bar`) does not raise; `.start` returns a naive datetime. Verified locally with 7.3.0.
- Write: `Calendar().add("prodid", ...)`, `Event().add("dtstart", aware_dt)`, `cal.add_component(ev)`, `cal.to_ical()` returns bytes.
- Writing an aware `ZoneInfo` datetime emits `DTSTART;TZID=America/New_York:...`. `cal.add_missing_timezones()` appends VTIMEZONE components (placed before referencing components since 7.0.0a1).
- Generated VTIMEZONE carries the comment "This timezone only works from 1970-01-01 to 2038-01-01" and enumerates transitions as RDATE lists through 2037 (verified locally; an anchor in 2030 is inside that range).
- Related Calendar helpers present in 7.3.0: `get_used_tzids`, `get_missing_tzids`, `timezones`, `availabilities`, `freebusy`, `validate`, `to_jcal`, `from_jcal`.
- `icalendar.FreeBusy` builds a VFREEBUSY: `fb.add("freebusy", (start_utc, timedelta), parameters={"FBTYPE": "BUSY"})` emits `FREEBUSY;FBTYPE=BUSY;VALUE=PERIOD:20300107T140000Z/PT1H`. Verified locally.

### icalendar timezone/changelog facts

- 6.0.0a0 (2024-07-03): `zoneinfo` is used for objects icalendar creates (e.g. parsed from strings); pytz dependency removed; `icalendar.use_pytz()` restores pre-6 behavior; `is_broken` replaced by `errors`.
- 7.0.0 (2026-02-11): drops Python 3.8/3.9; event components use error-tolerant parsing, failing properties become `vBroken`, errors collect in `component.errors`, and `.dt` on a broken property raises `BrokenCalendarProperty`.
- 7.0.0a1 (2025-10-28): adds `Calendar.validate()`.
- 7.2.0 (2026-06-23): strict parsing for `vDatetime`, `vDate`, `vTime`; `rdates`/`exdates` writable.
- 7.2.1 (2026-07-20): `VALARM` REPEAT expansion capped by `config.MAX_ALARM_REPEAT` (default 10000) (GHSA-qjcq-q7h7-r74v).
- 7.3.0 (2026-08-19): public `ICalParsingError`; globally unique TZIDs such as `/freeassociation.sourceforge.net/Europe/Berlin` resolve to Olson zones.

## Recurrence expansion: recurring-ical-events

- Entry: `recurring_ical_events.of(a_calendar, keep_recurrence_attributes=False, components=("VEVENT",), skip_bad_series=False, calendar_query=CalendarQuery)` returns a `CalendarQuery`.
- `a_calendar` may be a `Calendar`, str/bytes (parsed with `Calendar.from_ical`), or `Path`; `X-WR-TIMEZONE` is corrected via the x-wr-timezone library.
- Query methods: `at(date)` (list; 24 h from that day), `between(start, stop)` (list; both ends inclusive; `stop` may be a `timedelta`), `after(earliest_end)` and `all()` (generators ordered by start), `count()` (generates everything; docs advise against production use), `paginate(page_size, ...)`.
- `occurrences_*` variants return `Occurrence` objects with an `id` and `as_component()`.
- Each result is a copy of the source component with `DTSTART`/`DTEND` set for that occurrence; `RRULE`/`RDATE`/`EXDATE` are removed unless `keep_recurrence_attributes=True`.
- Supported (RFC 5545 compatibility page): RRULE (including multiple RRULEs), RDATE, EXDATE, RECURRENCE-ID overrides, RECURRENCE-ID with `RANGE=THISANDFUTURE`, X-WR-TIMEZONE.
- Not supported: EXRULE (deprecated); RFC 7529 non-Gregorian rules; RFC 7953 availability (VAVAILABILITY); RFC 9074 VALARM extensions only partially.
- `skip_bad_series=True` skips series with errors; without it, `FREQ=BOGUS` raised `BadRuleStringFormat` and with it returned `[]`. Verified locally.
- Verified locally (3.8.2): weekly RRULE + EXDATE + RDATE + RECURRENCE-ID override returned the base occurrences, the RDATE instance, and the moved instance (carrying `RECURRENCE-ID` of the original slot); the EXDATE slot was absent.
- Verified locally: `THISANDFUTURE` override at 09:00 to 10:00 moved the overridden instance and all later instances to 10:00.
- Timezone rule (docs): with a tz-aware query, events compare at their actual instants; floating events appear regardless of the query's timezone; `tzinfo` of `start` and `stop` should match.
- All-day events return `datetime.date` values for `DTSTART`/`DTEND` (verified locally); the docs do not describe all-day handling in detail.
- A naive window against tz-aware events did not raise (3 results returned) in a local test.
- Source repo lists 27 open issues; there is no documented hard recurrence-count limit beyond what the caller's window bounds.

## Recurrence expansion: dateutil.rrule

- `rrule(freq, dtstart=None, interval=1, wkst=None, count=None, until=None, bysetpos=None, bymonth=None, bymonthday=None, byyearday=None, byeaster=None, byweekno=None, byweekday=None, byhour=None, byminute=None, bysecond=None, cache=False)`.
- `rruleset(cache=False)` combines `rrule()`, `rdate()`, `exrule()`, `exdate()`; excluded dates are never generated even when an rrule/rdate matches.
- `rrulestr(s, **kwargs)` options: `dtstart`, `cache`, `unfold`, `forceset`, `compatible`, `ignoretz`, `tzids`, `tzinfos`.
- `count` and `until` must not be used together (since 2.5.0).
- `after`/`before`/`between` default `inc=False`; `count()` walks the whole recurrence unless cached.
- With tz-aware `dtstart`, a naive `until` raises `ValueError: RRULE UNTIL values must be specified in UTC when DTSTART is timezone-aware` (verified locally).
- dateutil `rrule` has no RECURRENCE-ID override model; overrides must be merged by the caller (the docs describe only rrule/rruleset).
- dateutil docs (quoting RFC 5545): invalid dates and nonexistent local times "MUST be ignored and MUST NOT be counted".

## Free/busy: standards

- RFC 5545 §3.6.4 VFREEBUSY: request/reply/publish forms; RRULE, RDATE, EXDATE are not permitted; recurring events are resolved into individual busy periods.
- RFC 5545 §3.8.2.6 FREEBUSY: date-times MUST be UTC; multiple properties sorted by start then end; one property's periods share one FBTYPE (values include FREE, BUSY, BUSY-UNAVAILABLE, BUSY-TENTATIVE).
- RFC 5545 §3.8.2.7 TRANSP: `OPAQUE` (default) or `TRANSPARENT`; transparent events do not block busy-time searches.
- RFC 4791 §7.10 `CALDAV:free-busy-query` REPORT: body has exactly one `time-range`; runs only on a collection; response has exactly one VFREEBUSY with busy time only (free is inferred); no FREEBUSY property if nothing matches.
- RFC 4791 §7.10 mapping: considers VEVENTs with no TRANSP or `OPAQUE`, and SHOULD consider VFREEBUSY; FBTYPE derived from TRANSP+STATUS (CONFIRMED -> BUSY, TENTATIVE -> BUSY-TENTATIVE, CANCELLED -> FREE, TRANSPARENT -> FREE); same-type consecutive/overlapping periods SHOULD be coalesced.
- RFC 4791 §7.3: for floating components, the server MUST use `CALDAV:calendar-timezone` if defined; otherwise a server-chosen zone.
- RFC 4791 §9.9: `start` inclusive, `end` non-inclusive, both UTC; every recurrence instance is tested; VEVENT overlap with DTEND is `start < DTEND AND end > DTSTART`; DATE-valued DTSTART without duration spans `P1D`.
- RFC 6638 §5: busy time is requested by POSTing a VFREEBUSY with `METHOD:REQUEST` to the requester's scheduling outbox; the reply is `CALDAV:schedule-response` with per-user VFREEBUSY.
- RFC 6638 §2.3: `free-busy-query` is not supported on scheduling inbox collections.
- `caldav` 3.7.0: `Calendar.freebusy_request(start, end)` returns a `FreeBusy` object; `Calendar.search(..., server_expand=False, ...)` and `date_search` exist (signatures verified locally).

## Free/busy: Python computation

- No library in this survey computes "free windows" from VEVENTs end to end; the pieces are expand (recurring-ical-events), filter (TRANSP/STATUS), normalize to UTC, merge busy, subtract from a working-hours range. (Survey not exhaustive; icalendar.org and PyPI searches only.)
- `portion` 2.6.3: `P.closed/open/closedopen/openclosed(a, b)` accept any comparable bounds (datetimes work); `|` union, `&` intersection, `~` complement, `-` difference; `list(i)` yields atomic intervals sorted; intervals auto-simplify.
- Verified locally: `closedopen(9,10) | closedopen(10,11)` merges to one interval, and `working_day - busy` returns the free atomic intervals, with aware UTC datetimes.
- README: discrete intervals are not merged; `P.iterate` needs a step (callable form documented).
- Plain-code alternative: sort `(start, end)` UTC tuples, sweep-merge overlapping/touching, then emit gaps within a window (no dependency; not from a source, stated as a technique).
- `icalendar` 7.3.0 `FreeBusy` can serialize results as VFREEBUSY; `recurring-ical-events` does not implement RFC 7953 availability.

## Timezone correctness

| Topic | Fact | Source |
| --- | --- | --- |
| zoneinfo arithmetic | `datetime + timedelta` keeps local wall-clock and changes offset (LA 2020-10-31 12:00 -07:00 + 1 day -> 2020-11-01 12:00 -08:00) | Python docs |
| Shift by whole weeks | `ZoneInfo` NY 2030-01-07 09:00 + 10 weeks -> 2030-03-18 09:00 -04:00; absolute delta 1679 h (not 1680) (verified locally) | local run |
| Absolute-time shift | Needs conversion to UTC, add `timedelta`, convert back; local time then moves by the DST offset | Derived from the above |
| pytz | `tzinfo=` constructor gives wrong offsets (NY showed -04:56 LMT); `localize()`/`normalize()` required; arithmetic across DST gives wrong offsets until `normalize()` | pytz PyPI; verified locally |
| pytz status | "Projects using Python 3.9 or later should use ... zoneinfo"; "Deprecated. This library fails for dates starting 2038." | pytz PyPI |
| tzdata | Windows has no system IANA database; zoneinfo falls back to the `tzdata` package; missing both raises `ZoneInfoNotFoundError` (KeyError subclass) | Python docs |
| fold | Ambiguous times use the pre-transition offset when `fold=0`, post when `fold=1` | Python docs |
| Floating | RFC 5545 §3.3.5: no `Z`, no TZID; same wall time everywhere; recommended only where that is intended | RFC 5545 |
| UTC form | `Z` suffix; TZID MUST NOT be applied to UTC values; offset form MUST NOT be used | RFC 5545 §3.3.5 |
| DST gap/ambiguity | RFC 5545 §3.3.5: ambiguous -> first occurrence; nonexistent -> offset before the gap | RFC 5545 |
| DATE vs DATE-TIME | `DATE` is `YYYYMMDD`; RECURRENCE-ID MUST have the same value type as DTSTART | RFC 5545 §3.3.4, §3.8.4.4 |

- Verified locally (recurring-ical-events 3.8.2, daily `DTSTART;TZID=America/New_York:...T023000` + `DURATION:PT1H`): the 2030-03-10 nonexistent 02:30 is emitted at -05:00 (07:30Z) with DTEND 03:30 -04:00 (07:30Z), a zero-length instance; the library does not drop it.
- Verified locally: daily 01:30-02:30 NY event on 2030-11-03 spans 05:30Z to 07:30Z (2 h absolute, 1 h wall-clock).
- Verified locally: weekly NY event keeps 09:00 local across 2030-03-10 DST start (offset -05:00 -> -04:00, UTC 14:00 -> 13:00).
- 2030 US DST dates (from icalendar's generated VTIMEZONE): starts 2030-03-10, ends 2030-11-03.
- RFC 5545 §3.3.10 (via dateutil docs): recurrence instances at nonexistent local times must be ignored; recurring-ical-events behavior above differs from that statement for the gap case in this test.

## Validating .ics files

- Parse-level: `Calendar.from_ical` raises `ValueError` on malformed content lines; in 7.x, event properties with bad values are kept as `vBroken` with entries in `component.errors` (e.g. `DTSTART:2030-01-07 09:00` -> `('DTSTART', 'Wrong datetime format: 2030-01-07 09:00')`), and `.dt` access raises `BrokenCalendarProperty`. Verified locally.
- `Calendar.validate()` checks "required properties and components" and raises `IncompleteComponent`; a calendar with a VEVENT lacking UID/DTSTAMP/DTSTART passed `validate()` in a local test (VERSION and PRODID present). Treat it as shallow.
- No dedicated, maintained Python RFC 5545 compliance validator was found; `pyICSParser` advertises one (maintenance status Unverified). A search result lists the icalendar.org web validator (RFC 5545, 512 KB limit; web only).
- Project-level checks are custom code: required UID/DTSTAMP/DTSTART, TZID resolvable via `ZoneInfo`, DTEND > DTSTART, RECURRENCE-ID type equals DTSTART type (derived from RFC text, not a library feature).

## Known pitfalls (documented or verified)

- Unknown TZID silently becomes floating/naive in icalendar 7.3.0 (verified locally).
- Floating events match every query timezone in recurring-ical-events (docs).
- All-day results are `date`, not `datetime`; mixing with aware datetimes in comparisons raises `TypeError` in plain Python (standard behavior, not tested here).
- dateutil: aware `dtstart` plus naive `until` raises `ValueError`; `count` + `until` forbidden.
- pytz: constructor `tzinfo=` and post-arithmetic offsets are wrong without `localize`/`normalize`.
- icalendar generated VTIMEZONE covers 1970-2037 only (own comment).
- `count()` in recurring-ical-events enumerates all occurrences; infinite RRULEs are safe only with a bounded `between()`/`at()`.
- Unverified: behavior of RRULE `UNTIL` as DATE for DATE-TIME DTSTART in recurring-ical-events; X-WR-TIMEZONE end-to-end (docs only); Nextcloud-specific free-busy behavior (not researched).

## FullCalendar named time zones

- FullCalendar 6 without a time-zone plugin uses UTC-coercion for named zones: native `Date` values carry wall-clock components through UTC methods, and parsed ISO offsets are ignored. Input instants must be converted to owner-local wall-clock strings before display; interaction dates must be converted from their UTC components back to instants in the owner's named zone. [FullCalendar 6 timeZone](https://legacy.fullcalendar.io/v6/timeZone).

## Sources

- [icalendar on PyPI](https://pypi.org/project/icalendar/)
- [icalendar docs](https://icalendar.readthedocs.io/en/latest/)
- [icalendar changelog](https://icalendar.readthedocs.io/en/latest/reference/changelog.html)
- [recurring-ical-events on PyPI](https://pypi.org/project/recurring-ical-events/)
- [recurring-ical-events API reference](https://recurring-ical-events.readthedocs.io/en/latest/reference/api.html)
- [recurring-ical-events compatibility](https://recurring-ical-events.readthedocs.io/en/latest/reference/compatibility.html)
- [recurring-ical-events GitHub](https://github.com/niccokunzmann/python-recurring-ical-events)
- [dateutil rrule docs](https://dateutil.readthedocs.io/en/stable/rrule.html)
- [python-dateutil on PyPI](https://pypi.org/project/python-dateutil/)
- [portion on GitHub](https://github.com/AlexandreDecan/portion)
- [portion on PyPI](https://pypi.org/project/portion/)
- [caldav on PyPI](https://pypi.org/project/caldav/)
- [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545.txt)
- [RFC 4791](https://www.rfc-editor.org/rfc/rfc4791.txt)
- [RFC 6638](https://www.rfc-editor.org/rfc/rfc6638.txt)
- [Python zoneinfo docs](https://docs.python.org/3/library/zoneinfo.html)
- [pytz on PyPI](https://pypi.org/project/pytz/)
- [icalendar.org validator](https://icalendar.org/validator.html)
- [pyICSParser on PyPI](https://pypi.org/project/pyICSParser/0.6a14)
