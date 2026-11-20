"""Disclosure gate: every answer leaving the representative is built here.

The outgoing Evaluation is constructed from an allow-list of fields, limited by the
owner's grant for that group. Private notes, calendar details, and traces never pass.
"""

import json
import uuid
from pathlib import Path

from representative.schemas import schema, validation_errors

REASON_CATEGORIES = schema("evaluation.schema.json")["properties"]["reasons"]["items"]["properties"]["category"]["enum"]
MAX_REASONS = schema("evaluation.schema.json")["properties"]["reasons"]["maxItems"]


class Refused(Exception):
    pass


def load_grants(path: Path) -> dict:
    """Agent-local permission store: {group_id: {revision, operations, revoked}}."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def release(request: dict, draft: dict, grant: dict | None, context_revision: str) -> dict:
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
