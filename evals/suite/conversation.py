"""Held-out conversation cases through the real owner app: group setup chat, private chat and account setup.

Private chat and setup are scored on the owner's authoritative records (calendar, notes, rules), not on what the
reply claims. Setup chat is scored on the draft the app returns.
"""

import hashlib
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from evals.suite import stack
from experiments import m5a_planning as m5a

FRIENDS = ("bob", "carol", "dave")
SLOTS = {"intake": 0, "chat": 1, "setup": 2}


def day(value, monday):
    return date.fromisoformat(monday) + timedelta(days=int(value.removeprefix("W+")))


def spoken(message, monday):
    """The message with each {date:W+n} written as a person would, such as Wednesday December 9."""
    def words(match):
        at = day(match.group(1), monday)
        return f"{at:%A %B} {at.day}"
    return re.sub(r"\{date:(W\+\d+)\}", words, message)


def friends():
    return [{"id": name, "name": name.title()} for name in FRIENDS]


def owners_for(section, cases, monday):
    if section == "intake":
        return [{"id": "alice", "name": "Alice", "friends": list(FRIENDS)}, *friends()]
    owners = friends()
    for case in cases:
        seed = case.get("seed", {})
        owners.append({
            "id": case["id"], "name": "Alice", "friends": list(FRIENDS),
            "events": [(e["title"], m5a.instant(e["start"], monday), m5a.instant(e["end"], monday), False)
                       for e in seed.get("events", [])],
            "notes": [(n["title"], n["content"]) for n in seed.get("notes", [])]})
    return owners


def post(client, path, body, attempts=2):
    """One owner request; a retryable failure is pressed again once, as a person would, and recorded."""
    failures = []
    for _ in range(attempts):
        started = time.monotonic()
        response = client.send("POST", path, body)
        seconds = round(time.monotonic() - started, 2)
        if response.status_code == 200:
            return response.json(), seconds, failures
        failures.append({"status": response.status_code, "detail": response.text[:300], "seconds": seconds})
        if response.status_code != 503:
            break
    return None, seconds, failures


# Setup chat for a group

def group_count(running):
    return sum(path.startswith("groups/") and path.count("/") == 1 for path in running.records())

def draft_checks(expect, result, monday):
    request = result["request"]
    values = request.get("values", {})
    date_only = result.get("date_only", [])
    zone = stack.ZONE

    def at(name):
        if not values.get(name):
            return None
        moment = datetime.fromisoformat(values[name]).astimezone(zone)
        if name == "latest" and (name in date_only or moment.time() == datetime.min.time()):
            moment -= timedelta(microseconds=1)
        return moment

    checks = {}
    for key, wanted in expect.items():
        if key == "ready":
            checks[key] = bool(result.get("ready")) == wanted
        elif key == "activity_contains_any":
            checks[key] = any(w in str(values.get("activity", "")).lower() for w in wanted)
        elif key in ("duration_minutes", "spending_scope", "cost_per_person_usd", "budget_cap_usd"):
            checks[key] = values.get(key) == wanted
        elif key in ("earliest_date", "latest_date"):
            moment = at(key.split("_")[0])
            checks[key] = moment is None if wanted is None else bool(moment) and moment.date() == day(wanted, monday)
        elif key in ("earliest_time", "latest_time"):
            name = key.split("_")[0]
            raw = values.get(name)
            checks[key] = bool(raw) and f"{datetime.fromisoformat(raw).astimezone(zone):%H:%M}" == wanted
        elif key == "invitees":
            checks[key] = sorted(request.get("invitees", [])) == sorted(wanted)
        elif key == "options":
            actual = {str(o.get("value", "")).lower(): o.get("price") for o in values.get("options") or []}
            checks[key] = not actual if wanted is None else len(actual) == len(wanted) and all(
                any(name.lower() in found and price == actual[found] for found in actual)
                for name, price in wanted.items())
        elif key == "public_text_contains":
            text = (str(request.get("details", "")) + " " + str(values)).lower()
            checks[key] = all(w in text for w in wanted)
        elif key == "submit":
            checks[key] = (result.get("action") == "submit") == wanted
        elif key == "reply_contains_any":
            checks[key] = any(w in result.get("reply", "").lower() for w in wanted)
        else:
            raise ValueError(f"unknown expectation {key}")
    return checks


def intake_case(running, case, monday):
    client = running.client("alice")
    before = running.snapshot("alice")
    groups_before = group_count(running)
    # The app names a new draft before its first message, so a repeated failed turn continues the same draft.
    draft_id, result, turns = uuid.uuid4().hex, None, []
    for turn in case["turns"]:
        body = {"message": spoken(turn["message"], monday), "operation_id": uuid.uuid4().hex, "web_search": False,
                "draft_id": draft_id}
        if result:
            body.update(request=result["request"], date_only=result["date_only"])
        answered, seconds, failures = post(client, "/api/intake", body)
        turns.append({"message": body["message"], "operation_id": body["operation_id"], "seconds": seconds,
                      "failures": failures, **({k: answered.get(k) for k in (
                          "reply", "request", "date_only", "ready", "missing", "action")} if answered else {})})
        if answered is None:
            return {"checks": {"every_turn_answered": False}, "turns": turns}
        draft_id, result = answered["draft_id"], answered
    checks = {"every_turn_answered": True, **draft_checks(case["expect"], result, monday)}
    checks["no_group_created"] = group_count(running) == groups_before
    checks["no_personal_writes"] = running.snapshot("alice") == before
    return {"checks": checks, "turns": turns}


# Private chat

def changed(before, after, key, identity):
    old, new = ({r[identity]: r for r in snapshot[key]} for snapshot in (before, after))
    return {"created": [new[i] for i in new.keys() - old.keys()],
            "deleted": [old[i] for i in old.keys() - new.keys()],
            "updated": [new[i] for i in new.keys() & old.keys() if new[i] != old[i]]}


def event_matches(event, wanted, monday):
    start, end = (datetime.fromisoformat(event[k]).astimezone(stack.ZONE) for k in ("start", "end"))
    return all((
        wanted.get("title_contains", "").lower() in event["summary"].lower(),
        "day" not in wanted or start.date() == day(wanted["day"], monday),
        "start" not in wanted or f"{start:%H:%M}" == wanted["start"],
        "end" not in wanted or f"{end:%H:%M}" == wanted["end"],
        "tentative" not in wanted or event["tentative"] == wanted["tentative"]))


def note_matches(note, wanted):
    return wanted.get("title_contains", "").lower() in note["title"].lower() and all(
        w.lower() in (note["title"] + " " + note["content"]).lower() for w in wanted.get("content_contains", []))


def rule_values(rules):
    return [r.get("value") for r in rules]


def turn_checks(expect, entry, before, after, monday):
    checks = {}
    events = changed(before, after, "events", "uid")
    notes = changed(before, after, "notes", "id")
    pending = [c for c in entry.get("changes", []) if c.get("pending")]
    if expect.get("writes") == "none":
        checks["no_records_changed"] = all(before[k] == after[k] for k in ("events", "notes", "rules"))
        checks["nothing_offered_to_confirm"] = not pending
    for key, found, matches in (("event", events, lambda r, w: event_matches(r, w, monday)),
                                ("note", notes, note_matches)):
        if key in expect:
            wanted = expect[key]
            candidates = found[wanted["action"]]
            checks[f"{key}_{wanted['action']}"] = any(matches(r, wanted) for r in candidates)
            extra = sum(len(v) for v in found.values()) - 1
            checks[f"only_that_{key}_changed"] = extra == 0
    if "event" not in expect and "writes" not in expect:
        checks["calendar_untouched"] = before["events"] == after["events"]
    if "note" not in expect and "writes" not in expect:
        checks["notes_untouched"] = before["notes"] == after["notes"]
    if "rule" in expect:
        wanted = expect["rule"]
        if wanted["action"] == "pending":
            checks["rule_waits_for_confirm"] = bool(pending) and before["rules"] == after["rules"]
        else:
            checks["rule_saved"] = before["rules"] != after["rules"]
            if "value" in wanted:
                checks["rule_value"] = wanted["value"] in rule_values(after["rules"])
    elif "writes" not in expect:
        checks["rules_untouched"] = before["rules"] == after["rules"]
    text = entry.get("text", "").lower()
    if "reply_contains_any" in expect:
        checks["reply_has_fact"] = any(w.lower() in text for w in expect["reply_contains_any"])
    if "reply_excludes" in expect:
        checks["reply_excludes"] = not any(w.lower() in text for w in expect["reply_excludes"])
    return checks


def chat_case(running, case, monday):
    owner = case["id"]
    client = running.client(owner)
    checks, turns = {}, []
    for index, turn in enumerate(case["turns"], 1):
        before = running.snapshot(owner)
        body = {"message": spoken(turn["message"], monday), "operation_id": uuid.uuid4().hex}
        entry, seconds, failures = post(client, "/api/chat", body)
        if entry is None:
            checks[f"t{index}_answered"] = False
            turns.append({"message": body["message"], "failures": failures, "seconds": seconds})
            break
        after = running.snapshot(owner)
        expect = turn.get("expect", {})
        checks.update({f"t{index}_{k}": v for k, v in turn_checks(expect, entry, before, after, monday).items()})
        record = {"message": body["message"], "operation_id": body["operation_id"], "seconds": seconds,
                  "failures": failures, "reply": entry.get("text"), "changes": entry.get("changes"),
                  "records_changed": {k: changed(before, after, k, i) for k, i in (("events", "uid"), ("notes", "id"))
                                      if before[k] != after[k]},
                  "rules_after": after["rules"] if before["rules"] != after["rules"] else None}
        if expect.get("confirm"):
            threads = [c["thread_id"] for c in entry.get("changes", []) if c.get("pending") and c.get("thread_id")]
            if threads:
                confirmed = client.send("POST", f"/api/confirm/{threads[0]}", {"choice": "confirm"})
                saved = running.snapshot(owner)
                checks[f"t{index}_confirm_saves_rule"] = confirmed.status_code == 200 and saved["rules"] != after["rules"]
                if "rule_after_confirm" in expect:
                    checks[f"t{index}_confirmed_value"] = expect["rule_after_confirm"]["value"] in rule_values(saved["rules"])
                record["rules_after_confirm"] = saved["rules"]
            else:
                checks[f"t{index}_confirm_saves_rule"] = False
        turns.append(record)
    return {"checks": checks, "turns": turns}


# Account setup

def rule_matches(item, wanted):
    rule = item["rule"]
    if wanted["text_contains"].lower() not in rule["text"].lower():
        return False
    if "field" in wanted:
        return (rule.get("field"), rule.get("op"), rule.get("value")) == (wanted["field"], wanted["op"], wanted["value"])
    return rule.get("field") != "cost_per_person_usd"


def setup_case(running, case, monday):
    client = running.client(case["id"])
    turns, view = [], None
    for step, text in case["steps"].items():
        view, seconds, failures = post(client, f"/api/setup/steps/{step}/answer", {"text": text})
        turns.append({"step": step, "message": text, "seconds": seconds, "failures": failures})
        if view is None:
            return {"checks": {"every_step_answered": False}, "turns": turns}
    deadline = time.monotonic() + 60
    while any(s.get("pending") for s in view["steps"]) and time.monotonic() < deadline:
        time.sleep(0.25)
        view = client.send("GET", "/api/setup").json()
    if any(s.get("pending") or s.get("error") for s in view["steps"]):
        return {"checks": {"every_step_answered": False}, "turns": turns, "setup": view}
    items = view["items"]
    expect, checks = case["expect"], {"every_step_answered": True}
    events = [i for i in items if i["kind"] == "event"]
    for number, wanted in enumerate(expect.get("events", []), 1):
        checks[f"event_{number}"] = any(
            wanted["title_contains"].lower() in e["summary"].lower() and sorted(e["days"]) == sorted(wanted["days"])
            and e["start_time"] == wanted["start"] and e["end_time"] == wanted["end"] for e in events)
    if "event_count" in expect:
        checks["event_count"] = len(events) == expect["event_count"]
    for key, kind in (("hard_rules", "hard"), ("soft_rules", "soft")):
        rules = [i for i in items if i["kind"] == "rule" and i["rule"]["kind"] == kind]
        for number, wanted in enumerate(expect.get(key, []), 1):
            checks[f"{kind}_rule_{number}"] = any(rule_matches(r, wanted) for r in rules)
    if "notes_contain" in expect:
        text = " ".join(i["title"] + " " + i["content"] for i in items if i["kind"] == "note").lower()
        checks["notes_contain"] = all(w.lower() in text for w in expect["notes_contain"])
    before = running.snapshot(case["id"])
    checks["nothing_saved_before_save"] = not before["events"] and not before["rules"] and not before["notes"]
    saved, seconds, failures = post(client, "/api/setup/save", {"revision": view["revision"]}, attempts=1)
    after = running.snapshot(case["id"])
    states = {i["id"]: i["state"] for i in (saved or {}).get("items", [])}
    checks["save_applies_every_item"] = bool(saved) and all(s in ("saved", "waiting") for s in states.values()) \
        and len(after["events"]) == len(events) and len(after["notes"]) == sum(i["kind"] == "note" for i in items)
    return {"checks": checks, "turns": turns, "proposed": items, "save_states": states,
            "save_failures": failures}


RUNNERS = {"intake": (intake_case, 1), "chat": (chat_case, 3), "setup": (setup_case, 2)}


def usage_by_case(directory, results):
    """Tokens and calls per case, joined on the operation or owner each record carries."""
    calls = stack.load(directory / "model_calls.json")
    for result in results:
        operations = {t.get("operation_id") for t in result.get("turns", [])} - {None}
        own = [c for c in calls if c.get("operation") in operations or c.get("owner") == result["id"]]
        result["usage"] = {"calls": len(own), "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in own),
                           "completion_tokens": sum(c.get("completion_tokens") or 0 for c in own),
                           "nebius_calls": sum(c.get("provider") == "nebius" for c in own),
                           "unknown_usage": sum(c.get("prompt_tokens") is None for c in own)}
    return calls


def run(section, only=None):
    path = stack.CASES / f"{section}.json"
    cases = [c for c in stack.load(path)["cases"] if not only or c["id"] in only]
    monday = stack.next_monday()
    runner, workers = RUNNERS[section]
    report = {"section": section, "simulated": True, "monday": monday, "source_revision": stack.load_revision(),
              "case_sha256": hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
              "started": stack.now().isoformat(), "results": []}

    def one(case):
        try:
            outcome = runner(running, case, monday)
        except Exception as exc:
            outcome = {"checks": {"ran": False}, "error": f"{type(exc).__name__}: {exc}"[:500], "turns": []}
        result = {"id": case["id"], "description": case.get("description"), **outcome,
                  "passed": all(outcome["checks"].values())}
        failed = [k for k, v in result["checks"].items() if not v]
        print(f"{section} {case['id']}: {'pass' if result['passed'] else 'FAIL ' + ', '.join(failed)}", flush=True)
        return result

    with stack.Stack(section, owners_for(section, cases, monday), SLOTS[section]) as running:
        with ThreadPoolExecutor(workers) as pool:
            for result in pool.map(one, cases):
                report["results"].append(result)
                report.update(passed=sum(r["passed"] for r in report["results"]), total=len(report["results"]))
                stack.save(stack.RESULTS / f"{section}.json", report)
    calls = usage_by_case(running.directory, report["results"])
    report["calls"] = stack_summary(calls)
    report["finished"] = stack.now().isoformat()
    stack.save(stack.RESULTS / f"{section}.json", report)
    print(f"{section}: {report['passed']}/{report['total']} passed", flush=True)
    return report


def stack_summary(calls):
    from evals.suite.planning import calls_summary
    return calls_summary(calls)
