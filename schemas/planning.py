"""The internal strategy format, specialized from trusted domain configuration."""

import json
from copy import deepcopy
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator


@cache
def _schema() -> dict:
    return json.loads(Path(__file__).with_name("planning-strategy.schema.json").read_text(encoding="utf-8"))


def strategy_schema(group: dict) -> dict:
    result = deepcopy(_schema())
    defs = result["$defs"]
    defs["field"]["enum"] = [f["name"] for f in group["proposal_fields"]]
    members = [m["owner_id"] for m in group["members"]]
    defs["ask"]["properties"]["member"]["enum"] = members
    defs["target"]["properties"]["member"]["enum"] = members
    choices = {f["choices_for"]: [c["value"] if isinstance(c, dict) else c
                                  for c in group["request"]["values"].get(f["name"]) or []]
               for f in group["request_fields"] if f["type"] == "list"}
    for field in group["proposal_fields"]:
        if field.get("values") and not choices.get(field["name"]):
            choices[field["name"]] = field["values"]
    priority = defs["proposal"]["properties"]["choice_priority"]["items"]["properties"]
    priority["field"] = {"type": "string", "enum": list(choices)}
    priority["values"]["items"]["enum"] = sorted({v for values in choices.values() for v in values})
    return result


def strategy_format_errors(group: dict, value) -> list[str]:
    validator = Draft202012Validator(strategy_schema(group))
    return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in validator.iter_errors(value)]


def strategy_value(value: dict) -> dict:
    """Copy only the generated contract, excluding persistence and execution metadata."""
    def reference(record):
        return {k: record[k] for k in ("source", "id")}

    steps = None
    if value.get("steps") is not None:
        steps = []
        for step in value["steps"]:
            ask = step.get("ask")
            proposal = step.get("proposal")
            clean_proposal = None
            if proposal is not None:
                clean_proposal = {k: deepcopy(proposal[k]) for k in ("base_version", "preserve", "change")}
                clean_proposal["choice_priority"] = [{k: deepcopy(c[k]) for k in ("field", "values")}
                                                       for c in proposal["choice_priority"]]
                clean_proposal["time_source"] = {"kind": proposal["time_source"]["kind"],
                    "references": [reference(r) for r in proposal["time_source"]["references"]]}
                clean_proposal["limit_sources"] = [{"field": source["field"], "reference": reference(source["reference"])}
                                                    for source in proposal["limit_sources"]]
            steps.append({"action": step["action"], "depends_on": list(step["depends_on"]), "success": step["success"],
                          "ask": {k: ask[k] for k in ("member", "item", "field")} if ask else None,
                          "proposal": clean_proposal})
    return {"action": value["action"], "steps": steps, "reason": value["reason"],
            "targets": [{k: target[k] for k in ("version", "member", "category", "field")}
                        for target in value["targets"]]}


def conflict_value(conflicts: list[dict]) -> list[dict]:
    """Project only supplied choice/price facts and their deterministic restrictions."""
    result = []
    for conflict in conflicts:
        priced = conflict.get("price_field") is not None
        projected = {"field": conflict["field"], "rejected": []}
        if priced:
            projected["price_field"] = conflict["price_field"]
        for row in conflict["rejected"]:
            rejected = {"value": row["value"], "reasons": list(row["reasons"])}
            if priced:
                rejected["price"] = row["price"]
            projected["rejected"].append(rejected)
        result.append(projected)
    return result
