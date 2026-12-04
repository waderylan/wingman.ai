"""Compile supported owner rules; preserve unsupported conditions as the owner's exact text."""

import re

from representative.tools import preferences

NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(k|thousand))?(?!\w|\.\d)", re.I)
CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b|\b(?:noon|midnight)\b", re.I)
FIRM = re.compile(r"\b(?:never|must|required|requirement)\b", re.I)


def numeric_evidence(value, text: str, *, money: bool) -> bool:
    if value == 0 and re.search(r"\b(free|no (?:fee|cost)|zero)\b", text, re.I):
        return True
    for match in NUMBER.finditer(text):
        amount = float(match.group(1).replace(",", "")) * (1000 if match.group(2) else 1)
        if value != amount or re.match(r"\s*(?::\d|am\b|pm\b)", text[match.end():], re.I):
            continue
        if not money:
            return True
        before, after = text[max(0, match.start() - 32):match.start()], text[match.end():match.end() + 24]
        if (re.search(r"\$\s*$|\b(?:budget|cap|cost|fee|price|pay|spend|USD|dollars?)\b[^.;\n]*$", before, re.I)
                or re.match(r"\s*(?:(?:per|a)\s+person|each|USD|dollars?)\b", after, re.I)):
            return True
    return False


def compile_rule(rule: dict, owner_text: str, domains: dict) -> dict:
    """A structured field needs a supported type and owner evidence matching that field's unit."""
    rule = preferences.normalize_value(rule, domains)
    domain = domains.get(rule.get("domain", "plan"), {})
    field = next((f for f in domain.get("proposal_fields", []) if f["name"] == rule.get("field")), None)
    grounded = field is not None and field["type"] in preferences.OPS_BY_TYPE
    values = rule.get("value") if rule.get("op") in ("in", "not_in") else [rule.get("value")]
    if grounded:
        for value in values if isinstance(values, list) else [values]:
            if field["type"] == "number":
                grounded = numeric_evidence(value, owner_text, money=field.get("unit") == "usd")
            elif isinstance(value, str):
                grounded = value.replace("_", " ").casefold() in owner_text.casefold() and not CLOCK.search(value)
            else:
                grounded = False
            if not grounded:
                break
    if not grounded:
        rule = {k: v for k, v in rule.items() if k not in ("field", "op", "value", "unit")}
        rule["text"] = owner_text.strip()
    return rule


def firm_wording(owner_text: str) -> bool:
    """Firm words make the owner confirm a rule; the rule's kind still comes from its typed interpretation."""
    return FIRM.search(owner_text) is not None
