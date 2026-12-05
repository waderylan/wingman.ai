"""Validate complete proposal terms against trusted domain configuration."""

import json
import math
from datetime import datetime
from functools import cache
from pathlib import Path

# The one definition of what counts as spending, used by every model that proposes or checks a plan.
SPENDING_RULE = ("Required spending is a purchase or payment someone must make for the plan. Bringing or using "
                 "things people already have is not spending, and the chance that someone lacks one does not make "
                 "buying it required.")

SPENDING_ASSESSMENT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["scope", "complete_total", "reason"],
    "properties": {
        "scope": {"type": "string", "enum": ["no_required_spending", "spending_required", "unresolved"],
                  "description": "Independently classify all described participant commitments, regardless of who pays. Individual purchases and paid services count; no shared payment or reservation does not exclude them. " + SPENDING_RULE},
        "complete_total": {"type": "boolean", "description": "True only when the declared per-person total accounts for every mandatory monetary component. A cap, missing component or unknown individual purchase is not a complete total."},
        "reason": {"type": "string", "minLength": 1, "maxLength": 400,
                   "description": "Name the actual required commitments supporting this assessment, separately from the declared scope."},
    },
}


def supplied_amounts(definition: dict, values: dict, terms: dict) -> list[str]:
    """Monetary terms equal to a total the organizer supplied in the reviewed request.

    That total is authoritative for its amount, over older request prose calling the amount unknown."""
    return sorted(rf["sets"] for rf in definition["request_fields"]
                  if rf.get("unit") == "usd" and rf.get("sets") and values.get(rf["name"]) is not None
                  and terms.get(rf["sets"]) == values[rf["name"]])


def spending_assessment_errors(terms: dict, assessment: dict | None, supplied=()) -> list[str]:
    """Compare an independent assessment with the declared scope and amount; `supplied` names organizer totals."""
    if "spending_scope" not in terms:
        return []
    if not isinstance(assessment, dict) or assessment.get("scope") not in SPENDING_ASSESSMENT_SCHEMA["properties"]["scope"]["enum"] or type(assessment.get("complete_total")) is not bool:
        return ["spending_scope: An independent spending assessment is required."]
    # An assessment that cannot tell whether spending is required does not contradict required spending at an unknown price.
    unsure = (assessment["scope"] == "unresolved" and terms["spending_scope"] == "spending_required"
              and terms.get("cost_per_person_usd") is None)
    if assessment["scope"] != terms["spending_scope"] and not unsure:
        return ["spending_scope: The declared scope must include all required participant purchases and paid services, regardless of who pays."]
    if assessment["scope"] != "no_required_spending" and terms.get("cost_per_person_usd") is not None \
            and not assessment["complete_total"] and "cost_per_person_usd" not in supplied:
        return ["cost_per_person_usd: The complete required spending per person is unknown; keep the amount unknown."]
    return []


@cache
def domains() -> dict[str, dict]:
    path = Path(__file__).resolve().parents[1] / "domains" / "plan.json"
    definition = json.loads(path.read_text(encoding="utf-8"))
    return {definition["id"]: definition}


def is_number(value, field: dict) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and field.get("minimum", float("-inf")) <= value <= field.get("maximum", float("inf")))


def aware_time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return parsed if parsed and parsed.tzinfo else None


def same_value(field: dict, left, right) -> bool:
    """Compare actual instants for datetime fields and exact values otherwise."""
    if field.get("type") == "datetime":
        parsed = aware_time(left)
        return parsed is not None and parsed == aware_time(right)
    return left == right


def field_applies(field: dict, terms: dict) -> bool:
    condition = field.get("applicable_when")
    return not condition or terms.get(condition["field"]) in condition["values"]


def free_fields(fields: list[dict], terms: dict) -> set[str]:
    """Amounts the plan's declared scope excludes: nobody must pay them for this plan."""
    return {f["name"] for f in fields if f.get("unit") == "usd" and f.get("applicable_when")
            and f["applicable_when"]["field"] in terms and not field_applies(f, terms)}


def with_free_costs(fields: list[dict], terms: dict) -> dict:
    return {**terms, **{name: 0 for name in free_fields(fields, terms)}}


def estimates_field(fields: list[dict]) -> str | None:
    return next((f["name"] for f in fields if f["type"] == "estimates"), None)


def estimate(fields: list[dict], terms: dict, name: str) -> dict | None:
    """The {low, high} estimate stated for an estimable field, if any."""
    key = estimates_field(fields)
    stated = terms.get(key) if key else None
    found = stated.get(name) if isinstance(stated, dict) else None
    return found if isinstance(found, dict) else None


def without_empty_estimates(fields: list[dict], terms: dict) -> dict:
    """Drop null estimate entries, and the estimates term when nothing is estimated."""
    key = estimates_field(fields)
    if not key or key not in terms or not (terms[key] is None or isinstance(terms[key], dict)):
        return terms
    kept = {name: value for name, value in (terms[key] or {}).items() if value is not None}
    return {**{k: v for k, v in terms.items() if k != key}, **({key: kept} if kept else {})}


def amount_key(fields: list[dict], terms: dict, name: str) -> tuple:
    """A number field's exact value together with its estimate, so a changed estimate counts as a changed value."""
    found = estimate(fields, terms, name)
    return terms.get(name), found and (found.get("low"), found.get("high"))


def without_amount(fields: list[dict], terms: dict, name: str, ignored=frozenset()) -> dict:
    """The terms apart from one number field, its estimate and the `ignored` fields."""
    key = estimates_field(fields)
    rest = {k: v for k, v in terms.items() if k != name and k not in ignored and k != key}
    stated = terms.get(key) if key else None
    if isinstance(stated, dict) and {k: v for k, v in stated.items() if k != name}:
        rest[key] = {k: v for k, v in stated.items() if k != name}
    return rest


def bound_value(fields: list[dict], terms: dict, name: str, op: str):
    """The value a limit compares: the exact value, else the estimate's high end for an upper limit and its low end
    for a lower limit. Other comparisons use an estimate only when its ends are equal."""
    if terms.get(name) is not None:
        return terms[name]
    found = estimate(fields, terms, name)
    if not found:
        return None
    if op in ("<=", "<"):
        return found["high"]
    if op in (">=", ">"):
        return found["low"]
    return found["low"] if found["low"] == found["high"] else None


def estimate_errors(fields: list[dict], terms: dict, name: str) -> list[str]:
    stated = terms.get(name)
    if stated is None:
        return []
    if not isinstance(stated, dict):
        return [f"{name}: must map estimable fields to {{low, high}}"]
    by_name = {f["name"]: f for f in fields}
    errors = []
    for target, value in stated.items():
        spec = by_name.get(target)
        if value is None:
            continue
        if not spec or not spec.get("estimable") or spec["type"] != "number":
            errors.append(f"{name}: {target} is not an estimable field")
        elif not field_applies(spec, terms):
            errors.append(f"{name}: {target} is outside the declared scope")
        elif terms.get(target) is not None:
            errors.append(f"{name}: {target} already has an exact value")
        elif not (isinstance(value, dict) and set(value) == {"low", "high"} and is_number(value["low"], spec)
                  and is_number(value["high"], spec) and value["low"] <= value["high"]):
            errors.append(f"{name}: {target} needs low and high within its bounds, low not above high")
    return errors


def only_free_costs(reasons: list[dict], free: set[str]) -> bool:
    """Whether a model's only complaint is a missing amount on a free plan."""
    return bool(reasons) and all(r["category"] == "missing_information" and r.get("field") in free for r in reasons)


def shown_value(field: dict, value) -> str:
    """A plan value as people read it, for any field of the contract."""
    if field.get("unit") == "usd" and isinstance(value, (int, float)):
        return f"${value:g}"
    return str(value).replace("_", " ") if field.get("values") else str(value)


def unresolved_fields(fields: list[dict], terms: dict) -> list[str]:
    """Unknown required spending and unresolved applicability cannot establish agreement. An estimable amount, such
    as a price, may stay unknown: people decide with the plan's description, and an estimate shows when there is one."""
    return [f["name"] for f in fields if (
        f["type"] == "number" and f.get("unit") == "usd" and not f.get("estimable") and field_applies(f, terms)
        and f["name"] in terms and terms[f["name"]] is None)
        or terms.get(f["name"]) in f.get("unresolved_values", [])]


def unknown_prices(fields: list[dict], terms: dict) -> list[str]:
    """Applicable estimable amounts the terms leave unknown without an estimate: valid, approvable, never missing."""
    return [f["name"] for f in fields if f.get("estimable") and field_applies(f, terms)
            and f["name"] in terms and terms[f["name"]] is None and not estimate(fields, terms, f["name"])]


def term_errors(fields: list[dict], terms: dict) -> list[str]:
    errors = []
    names = {f["name"] for f in fields}
    unknown = set(unresolved_fields(fields, terms)) | set(unknown_prices(fields, terms))
    errors += [f"{key}: not a declared field" for key in terms if key not in names]
    for field in fields:
        name, kind = field["name"], field["type"]
        value = terms.get(name)
        if name not in terms and field.get("required") is False:
            continue
        if kind == "estimates":
            errors += estimate_errors(fields, terms, name)
            continue
        if not field_applies(field, terms):
            if value is not None and not (field.get("unit") == "usd" and is_number(value, field) and value == 0):
                errors.append(f"{name}: outside the declared scope")
            continue
        if name in unknown or value is None and estimate(fields, terms, name):
            continue
        condition = field.get("applicable_when")
        if kind == "number" and field.get("unit") == "usd" and is_number(value, field) and value > 0 and condition and condition["field"] in unknown:
            errors.append(f"{condition['field']}: a known required amount needs a resolved spending scope")
        if value is None:
            errors.append(f"{name}: missing")
        elif kind == "number" and not is_number(value, field):
            errors.append(f"{name}: must be a number within the declared bounds")
        elif kind == "enum" and value not in field["values"]:
            errors.append(f"{name}: must be one of {field['values']}")
        elif kind == "string" and not (isinstance(value, str) and 0 < len(value) <= field.get("maxLength", 200)):
            errors.append(f"{name}: must be text of 1-{field.get('maxLength', 200)} characters")
        elif kind == "datetime" and aware_time(value) is None:
            errors.append(f"{name}: must be an ISO 8601 date-time with an offset")
    roles = {f.get("role"): f["name"] for f in fields if f.get("role")}
    if not errors and {"window_start", "window_end"} <= roles.keys():
        if aware_time(terms[roles["window_end"]]) <= aware_time(terms[roles["window_start"]]):
            errors.append(f"{roles['window_end']}: must be after {roles['window_start']}")
    return errors


def proposal_errors(domain: str, fields: list[dict], terms: dict) -> list[str]:
    trusted = domains().get(domain)
    if trusted is None or fields != trusted["proposal_fields"]:
        return ["proposal fields do not match the group's type"]
    return term_errors(trusted["proposal_fields"], terms)
