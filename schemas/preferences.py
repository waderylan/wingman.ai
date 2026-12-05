"""Private rule judgments and deterministic comparisons shared by participant implementations."""

import hashlib
import json
import operator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from schemas.proposals import bound_value, free_fields

OPS = {"<=": operator.le, "<": operator.lt, ">=": operator.ge, ">": operator.gt,
       "==": operator.eq, "!=": operator.ne,
       "in": lambda a, b: a in b, "not_in": lambda a, b: a not in b}


class RuleAssessment(BaseModel):
    """A private interpretation of one rule against the exact supplied plan and purpose."""

    model_config = ConfigDict(extra="forbid", strict=True)
    preference_id: str
    applies: bool
    resolution: Literal["checked", "missing_information", "owner_input"]
    violates: bool
    comparison: str = Field(min_length=1)
    field: str = ""
    owner_question: str = Field(default="", max_length=400)


def needs_assessment(preference: dict) -> bool:
    return bool(preference.get("scope", "").strip()) or "field" not in preference


def judgment_key(preferences: list[dict], request: dict) -> str:
    value = {"preferences": preferences, **{k: request.get(k) for k in ("terms", "fields", "group_purpose")}}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate_assessments(preferences: list[dict], assessments: list[dict], fields: list[dict]) -> list[dict]:
    """Require every semantic rule exactly once; missing judgments cannot waive a hard rule. A judgment of a rule
    that code compares by itself is dropped, since it decides nothing."""
    parsed = [RuleAssessment.model_validate(a).model_dump() for a in assessments]
    expected = {p["id"] for p in preferences if needs_assessment(p)}
    compared_by_code = {p["id"] for p in preferences} - expected
    parsed = [a for a in parsed if a["preference_id"] not in compared_by_code]
    identifiers = [a["preference_id"] for a in parsed]
    repeated = sorted({i for i in identifiers if identifiers.count(i) > 1})
    unknown = sorted(set(identifiers) - expected)
    missing = sorted(expected - set(identifiers))
    if repeated or unknown or missing:
        problems = [f"{label}: {ids}" for label, ids in (("assessed more than once", repeated),
                    ("not a rule to assess", unknown), ("not assessed yet", missing)) if ids]
        raise ValueError(f"Assess each scoped or text rule exactly once ({'; '.join(problems)}). All of them: {sorted(expected)}")
    names = {f["name"] for f in fields}
    for assessment in parsed:
        if not assessment["comparison"].strip():
            raise ValueError("Each rule judgment needs a private comparison")
        if assessment["field"] and assessment["field"] not in names:
            raise ValueError(f"{assessment['field']!r} is not a proposal field. A rule judgment's field is empty or one of {sorted(names)}")
        if not assessment["applies"] and assessment["violates"]:
            raise ValueError("An out-of-scope rule cannot be violated by this plan")
        if assessment["resolution"] == "owner_input" and not assessment["owner_question"].strip():
            raise ValueError("An unresolved owner judgment needs one specific owner_question")
    return parsed


def check_preferences(preferences: list[dict], terms: dict, fields: list[dict] = (),
                      assessments: list[dict] = ()) -> list[dict]:
    """Models interpret scope/text; code compares structured terms once the rule applies."""
    by_id = {a["preference_id"]: a for a in assessments}
    default_field = next((f["name"] for f in fields if f.get("generated")), "plan")
    checks = []
    for preference in preferences:
        assessment = by_id.get(preference["id"]) if needs_assessment(preference) else None
        field = preference.get("field") or (assessment or {}).get("field") or default_field
        actual = terms.get(field)
        status, question, basis = "unknown", "", "proposal"
        if actual is None and "field" in preference:
            # An estimate is compared at the end that could break the limit.
            actual = bound_value(fields, terms, field, preference["op"])
            basis = "estimate" if actual is not None else basis
        # This is monetary exposure of the approved terms, not an invented market price.
        free = preference.get("field") in free_fields(fields, terms)
        if free:
            actual, basis = 0, "spending_obligation"
        if free and OPS[preference["op"]](0, preference["value"]):
            # Spending nothing satisfies the limit, so whether its scope covers this plan changes nothing.
            status = "met"
        elif needs_assessment(preference) and assessment is None:
            pass
        elif assessment and assessment["resolution"] != "checked":
            question = assessment["owner_question"] if assessment["resolution"] == "owner_input" else ""
        elif assessment and not assessment["applies"]:
            status = "out_of_scope"
        elif "field" not in preference:
            status = "not_met" if assessment["violates"] else "met"
        else:
            try:
                if actual is not None:
                    status = "met" if OPS[preference["op"]](actual, preference["value"]) else "not_met"
            except (TypeError, KeyError):
                pass
        checks.append({"preference_id": preference["id"], "kind": preference["kind"],
                       "source": preference["source"], "field": field,
                       "requirement": (f"{preference['op']} {preference['value']}" if "field" in preference
                                       else preference["text"]),
                       "proposal_value": actual, "value_basis": basis, "status": status,
                       "owner_question": question, "comparison": "" if free and status == "met"
                                     else (assessment or {}).get("comparison", "")})
    return checks
