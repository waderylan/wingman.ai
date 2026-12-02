"""Disclosure gate: every answer leaving the representative is built here.

The outgoing Evaluation is constructed from an allow-list of fields, limited by the
owner's grant for that group. A ContextAnswer is a deterministic projection: busy intervals
without titles, or the declared hard limits on one field. Private notes, calendar details,
and traces never pass.
"""

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from schemas.validation import schema, validation_errors
from representative.tools.preferences import applies

REASON_CATEGORIES = schema("evaluation.schema.json")["properties"]["reasons"]["items"]["properties"]["category"]["enum"]
MAX_REASONS = schema("evaluation.schema.json")["properties"]["reasons"]["maxItems"]


class Refused(Exception):
    pass


def load_grants(path: Path) -> dict:
    """Agent-local permission store: {group_id: {revision, operations, revoked, domain}}."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def release(request: dict, draft: dict, grant: dict | None, context_revision: str) -> dict:
    """Build and validate the only verdict fields allowed by the active group grant."""
    if not grant or grant.get("revoked"):
        raise Refused("no active grant for this group")
    if "verdict" not in grant["operations"]:
        raise Refused("the grant does not permit sharing a verdict")
    field_names = {f["name"] for f in request["fields"]}
    reasons: list[dict] = []
    if "reason_categories" in grant["operations"]:
        for reason in draft.get("reasons", []):
            if reason.get("category") not in REASON_CATEGORIES:
                continue
            item = {"category": reason["category"]}
            if reason.get("field") in field_names:
                item["field"] = reason["field"]
            if item not in reasons:
                reasons.append(item)
    answer = {
        "schema_version": "1",
        "message_id": str(uuid.uuid4()),
        "group_id": request["group_id"],
        "type": "Evaluation",
        "correlation_id": request["message_id"],
        "proposal_id": request["proposal_id"],
        "proposal_version": request["proposal_version"],
        "verdict": draft["verdict"],
        "reasons": reasons[:MAX_REASONS],
        "grant_revision": grant["revision"],
        "context_revision": context_revision,
    }
    errors = validation_errors("evaluation.schema.json", answer)
    if errors:
        raise Refused(f"answer failed the Evaluation schema: {errors}")
    return answer


MAX_AVAILABILITY_WINDOW = timedelta(days=14)


def _busy(events: list[dict]) -> list[dict]:
    """Merged start and end of the busy events; titles and tentative events are dropped."""
    merged: list[list[datetime]] = []
    for start, end in sorted((datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"]))
                             for e in events if not e["tentative"]):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{"start": s.isoformat(), "end": e.isoformat()} for s, e in merged]


def release_context(request: dict, grant: dict, source) -> dict:
    """Project permitted context into a schema-checked answer without exposing source records."""
    answer = {"schema_version": "1", "message_id": str(uuid.uuid4()), "group_id": request["group_id"],
              "type": "ContextAnswer", "correlation_id": request["message_id"], "item": request["item"]}
    if request["item"] == "availability":
        try:
            start = datetime.fromisoformat(request["window_start"])
            end = datetime.fromisoformat(request["window_end"])
        except ValueError:
            raise Refused("the window must be ISO 8601 date-times with an offset")
        if start.tzinfo is None or end.tzinfo is None or not start < end <= start + MAX_AVAILABILITY_WINDOW:
            raise Refused("the window needs offsets, start before end, and at most 14 days")
        answer["busy"] = [{"start": max(datetime.fromisoformat(b["start"]), start).isoformat(),
                           "end": min(datetime.fromisoformat(b["end"]), end).isoformat()}
                          for b in _busy(source.events_between(start, end))]
    else:
        answer["field"] = request["field"]
        answer["limits"] = [{"op": p["op"], "value": p["value"]} for p in source.preferences()
                            if p["kind"] == "hard" and p["source"] == "explicit" and p.get("field") == request["field"]
                            and not p.get("scope", "").strip()
                            and applies(p, grant.get("domain"))]
    answer.update(grant_revision=grant["revision"], context_revision=source.context_revision())
    errors = validation_errors("context-answer.schema.json", answer)
    if errors:
        raise Refused(f"answer failed the ContextAnswer schema: {errors}")
    return answer
