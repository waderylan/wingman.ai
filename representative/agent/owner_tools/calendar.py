"""Owner-authorized calendar tools and their model-facing definitions."""

import hashlib
from datetime import timedelta
from representative.agent.owner_inputs import owner_time, owner_says_tentative
from representative.agent.loop import Tool, ToolInputError
from representative.tools.calendar import WEEKDAYS, repeat_rule
from representative.agent.owner_tools.context import OwnerToolTurn

MAX_CALENDAR_WINDOW = timedelta(days=31)


def calendar_tools(turn: OwnerToolTurn) -> list[Tool]:
    zone, writes = turn.zone, turn.writes
    said, turn_id = turn.said, turn.turn_id
    record, operation = turn.record, turn.operation

    def tentative_flag(args: dict) -> bool | None:
        if owner_says_tentative(said):
            return True
        if "tentative" not in args:
            return None
        if args["tentative"] and not owner_says_tentative(said):
            raise ToolInputError("events are busy; mark one tentative only when the owner says it is tentative")
        return bool(args["tentative"])

    def get_calendar(args: dict) -> dict:
        start, end = owner_time(args.get("start"), zone), owner_time(args.get("end"), zone)
        if not start < end <= start + MAX_CALENDAR_WINDOW:
            raise ToolInputError("start must be before end, at most 31 days apart")
        events = (writes.calendar.events(start, end, zone) if hasattr(writes.calendar, "events")
                  else turn.context.events_between(start, end))
        for event in events:
            if event.get("uid"):
                turn.records[f"event:{event['uid']}"] = event
        turn.state.put("records", {"records": turn.records})
        return {"events": events}

    def repeat_arg(args: dict) -> dict | None:
        raw = args.get("repeat")
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ToolInputError("repeat must be an object with days and an optional until date")
        try:
            return repeat_rule(raw.get("days", []), raw.get("until"))
        except ValueError as exc:
            raise ToolInputError(str(exc))

    def create_event(args: dict) -> dict:
        start, end = owner_time(args.get("start"), zone), owner_time(args.get("end"), zone)
        summary = str(args.get("summary", "")).strip()
        if not summary or not start < end:
            raise ToolInputError("summary is required and the event must end after it starts")
        # The same request repeated within one chat turn maps to the same event.
        repeat = repeat_arg(args)
        key = hashlib.sha256(f"{summary}|{start.isoformat()}|{end.isoformat()}|{repeat}".encode()).hexdigest()[:12]
        return record(writes.create_event(f"{turn_id}-{key}@representative", summary, start, end,
                                          bool(tentative_flag(args)), repeat))

    def update_event(args: dict) -> dict:
        changed = {}
        if args.get("summary"):
            changed["summary"] = str(args["summary"])
        for key in ("start", "end"):
            if args.get(key):
                changed[key] = owner_time(args[key], zone)
        if args.get("repeat"):
            changed["repeat"] = repeat_arg(args)
        flag = tentative_flag(args)
        if flag is not None:
            changed["tentative"] = flag
        if not args.get("uid") or not changed:
            raise ToolInputError("uid and at least one change are required")
        uid = str(args["uid"])
        etag = args.get("etag") or turn.records.get(f"event:{uid}", {}).get("etag")
        if not etag:
            raise ToolInputError("Read this event before changing it; its current revision is required")
        return record(writes.update_event(uid, changed, etag, operation("update_event", args)))

    def delete_event(args: dict) -> dict:
        if not args.get("uid"):
            raise ToolInputError("uid is required")
        uid = str(args["uid"])
        etag = args.get("etag") or turn.records.get(f"event:{uid}", {}).get("etag")
        if not etag:
            raise ToolInputError("Read this event before deleting it; its current revision is required")
        return record(writes.delete_event(uid, etag, operation("delete_event", args)))

    times = {"type": "string", "description": "ISO 8601 wall-clock date-time in the owner's timezone; omit the offset"}
    tentative = {"type": "boolean", "description": "true only when the owner says the event is tentative"}
    repeat = {"type": "object", "required": ["days"],
              "description": "Repeats every week on these days, such as every weekday or every day. Omit for a single event.",
              "properties": {"days": {"type": "array", "items": {"type": "string", "enum": WEEKDAYS}},
                             "until": {"type": "string", "description": "last date, YYYY-MM-DD; omit to repeat without end"}}}
    return [
        Tool("get_calendar", "List the owner's calendar events overlapping a time range (at most 31 days). "
                             "Each event has a uid used to change it; occurrences of one repeating event share its uid.",
             {"type": "object", "required": ["start", "end"], "properties": {"start": times, "end": times}},
             get_calendar),
        Tool("create_event", "Add an event to the owner's calendar. Every event is busy.",
             {"type": "object", "required": ["summary", "start", "end"],
              "properties": {"summary": {"type": "string"}, "start": times, "end": times, "tentative": tentative,
                             "repeat": repeat}},
             create_event),
        Tool("update_event", "Change the title, times, repeat, or tentative flag of one event by uid. "
                             "On a repeating event every occurrence changes: start and end (both) set the time of day "
                             "and length, repeat sets the days.",
             {"type": "object", "required": ["uid"],
              "properties": {"uid": {"type": "string"}, "summary": {"type": "string"}, "start": times,
                             "end": times, "tentative": tentative, "repeat": repeat, "etag": {"type": "string"}}},
             update_event),
        Tool("delete_event", "Delete one event by uid; a repeating event is deleted with all its occurrences.",
             {"type": "object", "required": ["uid"], "properties": {"uid": {"type": "string"}, "etag": {"type": "string"}}}, delete_event)
    ]
