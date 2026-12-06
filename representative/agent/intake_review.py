"""Readiness checks and concise owner-visible reviews of a private planning draft."""

import json
import re
from datetime import datetime, timedelta
from schemas.validation import validation_errors
from schemas.requests import choice_price, fixed_values, request_errors
from schemas.proposals import field_applies


def describe_contract(domains: dict[str, dict]) -> str:
    return json.dumps(list(domains.values()), ensure_ascii=False)


def request_problems(request: dict, domains: dict[str, dict], user_ids: set[str], now=None) -> list[str]:
    domain = domains.get(request.get("domain"))
    if domain is None:
        return ["domain: required"]
    errors = validation_errors("group-request.schema.json", request)
    errors += request_errors(domain, request, now=now)
    errors += [f"invitees: no user {i!r}" for i in request["invitees"] if i not in user_ids]
    return errors


def open_fields(request: dict, domain: dict) -> list[str]:
    """Optional facts that apply to this request and are still empty, plus details: what a follow-up may ask about.
    Length and plan terms the coordinator proposes itself are left out."""
    values, terms = request["values"], {f["name"]: f for f in domain["proposal_fields"]}
    names = [f["name"] for f in domain["request_fields"]
             if not f.get("required") and f["type"] != "datetime" and f.get("role") != "duration" and not f.get("sets")
             and values.get(f["name"]) in (None, "", [])
             and (f.get("sets") not in terms or terms[f["sets"]].get("applicable_when", {}).get("field") not in values
                  or field_applies(terms[f["sets"]], values))]
    return names + ([] if request.get("details") else ["details"])


def _missing(request: dict, domain: dict | None, errors: list[str]) -> list[str]:
    if domain is None:
        return ["Group type"]
    labels = []
    if not request["invitees"]:
        labels.append("People")
    invalid = {e.split(":", 1)[0] for e in errors}
    for f in domain["request_fields"]:
        absent = f.get("required") and (f["name"] not in request["values"] or request["values"][f["name"]] in ("", []))
        if absent or f["name"] in invalid or (f.get("role") == "duration" and "duration" in invalid):
            label = "Dates" if f["type"] == "datetime" else f.get("label", f["description"])
            if label not in labels:
                labels.append(label)
    if errors and not labels:
        labels.append("Request details")
    return labels


def _question(missing: list[str], domain: dict | None) -> str:
    questions = []
    for label in missing[:2]:
        if label == "People":
            questions.append("Who's coming?")
        elif label == "Group type":
            questions.append("What would you like the group to plan?")
        elif label == "Dates":
            questions.append("What dates should I work within?")
        else:
            field = next((f for f in domain["request_fields"] if f.get("label") == label), None) if domain else None
            if field and field.get("role") == "duration":
                questions.append("How many nights away?" if field.get("unit") == "nights" else "How long should it last?")
            elif field and field["type"] == "list":
                questions.append(f"Which {label.lower()} are you considering?")
            else:
                questions.append(f"What {label.lower()} should I use?")
    return " ".join(questions)


def _join(items: list[str], conjunction: str = "and") -> str:
    return f" {conjunction} ".join(items) if len(items) < 3 else ", ".join(items[:-1]) + f" {conjunction} " + items[-1]


def _summary(request: dict, domain: dict, date_only: set[str], users: list[dict]) -> str:
    values = request["values"]
    names = [u["name"] for u in users if u["id"] in request["invitees"]]
    facts, unknown = [], False
    proposed = fixed_values(domain, request)
    money_fields = {f["name"]: f for f in domain["proposal_fields"] if f.get("unit") == "usd"}
    roles = {f.get("role"): f for f in domain["request_fields"] if f.get("role")}
    duration = roles.get("duration")
    if duration and values.get(duration["name"]) is not None:
        amount = values[duration["name"]]
        unit = "night" if duration.get("unit") == "nights" else "minute"
        facts.append(f"{amount:g} {unit}{'' if amount == 1 else 's'}")
    if "window_earliest" in roles and "window_latest" in roles:
        first, last = roles["window_earliest"], roles["window_latest"]
        start, end = datetime.fromisoformat(values[first["name"]]), datetime.fromisoformat(values[last["name"]])
        if last["name"] in date_only:
            end -= timedelta(days=1)
        dates = f"{start:%b} {start.day}"
        if start.date() != end.date():
            dates += f" to {end:%b} {end.day}"
        if first["name"] not in date_only or last["name"] not in date_only:
            dates += f", {start:%I:%M %p} to {end:%I:%M %p}"
        facts.append(dates)
    for f in domain["request_fields"]:
        value = values.get(f["name"])
        if f.get("prices") and value:
            facts.append(_join([c["value"] for c in value[:3]], "or") + (f" and {len(value) - 3} more" if len(value) > 3 else ""))
            unknown |= field_applies(money_fields[f["prices"]], proposed) and any(
                choice_price(domain, values, f, c) is None for c in value)
        elif f.get("constrains") and value is not None:
            suffix = " per person" if "per person" in (f.get("label", "") + f["description"]).lower() else ""
            facts.append(f"up to ${value:,.0f}{suffix}")
        elif f["type"] == "list" and value:
            facts.append(_join([v.replace("_", " ") for v in value]))
        elif f.get("sets") and f.get("unit") == "usd":
            unknown |= field_applies(money_fields[f["sets"]], proposed) and value is None
            if value is not None:
                facts.append(f"${value:,.2f} per person")
    title_names_people = names and all(re.search(r"\b" + re.escape(name) + r"\b", request["title"], re.I) for name in names)
    heading = request["title"] + ("" if title_names_people else f" with {_join(names)}")
    answer = f"{heading}: {'; '.join(facts)}."
    if unknown:
        answer += " Costs remain unknown."
    return answer if len(answer) <= 500 else f"{heading} is ready to review." + (" Costs remain unknown." if unknown else "")
