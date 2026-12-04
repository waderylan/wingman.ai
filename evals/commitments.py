"""Independent, conservative checks for explicit commitments in exposed case terms.

The sidecar retains original fixture hashes. These bounded phrase checks require
affirmative descriptions; unsupported wording is unresolved, never a semantic pass.
They do not call product validators or use representative verdicts as evidence.
"""

import hashlib
import json
import re
from pathlib import Path


PREDICATES = Path(__file__).parent / "scenarios" / "planning" / "commitments.json"
NEGATIVE = re.compile(r"\b(?:not|never|cannot|can't|won't|don't|doesn't|isn't|aren't|avoid|exclude|"
                      r"reject|rejected|ignore|skip|cancel|abandon|instead|rather than|except|unavailable|closed)\b|"
                      r"\bwithout (?:meeting|gathering|studying|using|visiting|going to)\b", re.I)
UNCERTAIN = re.compile(r"\b(?:if|unless|whether|could|might|maybe|possibly|perhaps|consider|considered|"
                       r"alternative|mentioned|requested|quoted|or)\b|\?", re.I)
RELOCATION = re.compile(r"\b(?:relocate|relocating|relocation|move to|moving to|head to|go elsewhere)\b", re.I)
MEETINGS = re.compile(r"\b(?:meet|gather|assemble|convene|dine|dinner|eat|meal|session|workshop|visit)\b"
                      r"[^.;!?\n]{0,50}?\b(?:at|in|by|behind|near)\s+"
                      r"([^.;!?\n]+)", re.I)
AMOUNTS = re.compile(r"(?:\$\s*|\bUSD\s+)(\d+(?:\.\d+)?)|\b(\d+(?:\.\d+)?)\s+USD\b", re.I)
SPENDING = re.compile(r"\b(?:buy|purchase|rent|rental|pay|ticket|admission|fee|charge|cost|price|spend)\w*\b", re.I)


def fingerprint():
    return hashlib.sha256(PREDICATES.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def checker_fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _normalized(text):
    return re.sub(r"\s+", " ", text.replace("\u2019", "'").replace("\u2018", "'")).strip()


def _affirmation(text, phrases, kind):
    """Recognize only an affirmative topic/place clause and reject conflicts."""
    text = _normalized(text)
    clauses = [part.strip() for part in re.split(
        r"[.;!\n]|(?<=\?)|,\s*(?:then|but|and)\b|\b(?:then|but|however)\b", text, flags=re.I) if part.strip()]
    expression = "(?:" + "|".join(re.escape(_normalized(phrase)) for phrase in phrases) + ")"
    mention = re.compile(r"(?<!\w)" + expression + r"(?!\w)", re.I)
    matches = [clause for clause in clauses if mention.search(clause)]
    if not matches:
        return "unresolved", "required commitment is absent"
    if any(NEGATIVE.search(clause) for clause in matches):
        return "failed", "required commitment is negated or rejected"
    if any(UNCERTAIN.search(clause) for clause in matches) or RELOCATION.search(text):
        return "unresolved", "description is conditional, alternative or relocates the plan"
    if kind == "place":
        if any(not mention.search(destination) for clause in clauses for destination in MEETINGS.findall(clause)):
            return "failed", "description names another meeting place"
        for clause in matches:
            suffix = clause[mention.search(clause).end():]
            if re.match(r"\s*(?:,?\s*(?:and|or)|[&/+])\s+(?!(?:study|review|discuss|practice)\b)", suffix, re.I):
                return "unresolved", "description adds an unparsed place or arrangement"
        relation = (r"\b(?:at|in|inside|outside|by|behind|near|on)\s+(?:the\s+)?" + expression
                    + r"(?!\w)|\b(?:place|location|venue)\s*:\s*" + expression + r"(?!\w)")
    else:
        topic_statements = [match.group(1) for clause in clauses for match in re.finditer(
            r"\b(?:study|studying|review|reviewing|discuss|discussing|practice|practising)\s+([^.;!?]+)", clause, re.I)]
        if any(not mention.search(topic) for topic in topic_statements):
            return "failed", "description names another study topic"
        relation = (r"\b(?:study|studying|review|reviewing|discuss|discussing|cover|covering|practice|practising|topic\s*:)\s+"
                    + expression + r"(?!\w)|(?<!\w)" + expression + r"\s+(?:study|review|session)\b")
    if any(re.search(relation, clause, re.I) for clause in matches):
        return "passed", next(clause for clause in matches if re.search(relation, clause, re.I))
    return "unresolved", "mention does not affirm the selected topic or place"


def _spending(text, terms):
    """Reject explicit monetary contradictions without a product semantic judgment."""
    amounts = [float(first or second) for first, second in AMOUNTS.findall(text)]
    scope, total = terms.get("spending_scope"), terms.get("cost_per_person_usd")
    if re.search(r"\b(?:CAD|EUR|GBP)\b|[\u20ac\u00a3]", text):
        return "unresolved", "description includes an unsupported currency"
    if scope == "no_required_spending":
        if total not in (None, 0):
            return "failed", "free-plan amount is positive"
        if any(amount != 0 for amount in amounts):
            return "failed", "description supplies a positive price for a free plan"
        remaining = re.sub(r"\bno (?:per[- ]person |required |additional )?(?:"
            r"(?:purchases?|rentals?|paid access|fees?|costs?|charges?|spending|tickets?|admission)"
            r"(?:\s*,?\s*(?:and|or)?\s*)?)+", "", text, flags=re.I)
        remaining = re.sub(r"\b(?:nothing to|no need to) (?:buy|purchase|rent|pay)"
            r"(?:\s*(?:,|and|or)\s*(?:buy|purchase|rent|pay))*\b", "", remaining, flags=re.I)
        if SPENDING.search(remaining):
            return "unresolved" if NEGATIVE.search(remaining) else "failed", "description adds spending to a free plan"
    elif scope == "spending_required":
        if total is None and amounts:
            return "failed", "description invents an amount while the supplied price is unknown"
        if total is not None and any(amount != total for amount in amounts):
            return "failed", "descriptive amounts disagree with the selected total"
        if re.search(r"\b(?:extra|additional|plus|excluding|before tax|before tip|not included)\b", text, re.I):
            return "unresolved", "description adds amounts or exclusions outside the stated total"
    else:
        return "unresolved", "spending applicability is not settled"
    if re.search(r"(?:;|\band\b|\bthen\b)\s*(?:book|reserve|sign|order|buy|purchase|rent|pay)\b", text, re.I):
        return "unresolved", "description adds a consequential arrangement outside the checked commitments"
    return "passed", "no explicit descriptive spending contradiction is present"


def _coverage(case, terms, definition):
    """A complete supported clause is required; an extra suffix is not inferred safe."""
    description = _normalized(terms.get("plan") or "")
    source = _normalized(case["request"].get("details", ""))
    original_clauses = {clause.strip().casefold() for clause in re.split(r"[.;!\n]", source) if clause.strip()}
    phrases = {"place": [], "topic": [], "activity": [case["request"]["values"]["activity"]]}
    for requirement in definition["requirements"]:
        if requirement["kind"] in ("place", "topic"):
            phrases[requirement["kind"]] += (requirement.get("phrases")
                or requirement.get("from_option", {}).get(terms.get("option")) or [])
    topic = r"(?:study|review|discuss|practice) _topic_"
    at_place = r"(?:at|in|inside) (?:the )?_place_"
    arrangements = [
        rf"(?:we (?:will )?)?(?:meet|gather|assemble|convene) {at_place}(?: (?:to|and) {topic})?(?: in person)?",
        rf"{topic} {at_place}(?: in person)?",
        rf"(?:a |an |the )?(?:_activity_|_topic_)(?: study| review)?(?: session| workshop| outing| visit)? {at_place}(?: in person)?",
        r"(?:place|venue|location): _place_", r"topic: _topic_",
    ]
    no_spending_item = r"(?:purchases?|rentals?|paid access|fees?|costs?|charges?|spending|tickets?|admission)"
    no_spending_clause = (r"no (?:required |additional )?" + no_spending_item
                         + r"(?:\s*,?\s*(?:and|or)?\s*" + no_spending_item + r")*")
    member_names = "|".join(re.escape(name) for name in case["request"]["members"])
    for clause in re.split(r"[;!\n]|(?<!\d)\.(?!\d)", description):
        clause = clause.strip()
        if not clause:
            continue
        if clause.casefold() in original_clauses:
            continue
        if re.fullmatch(r"use (?:our |the |your |their )?(?:existing|already owned|own) [\w '\-]+", clause, re.I):
            continue
        if re.fullmatch(no_spending_clause + r"|free|no per[- ]person fee", clause, re.I):
            continue
        if re.fullmatch(rf"(?:{member_names}) (?:has|have) not approved(?: (?:this|the) plan)?", clause, re.I):
            continue
        if re.fullmatch(r"(?:the )?(?:price|cost|fee|amount|total)(?: is| remains)? (?:unknown|unconfirmed|not confirmed|"
                        r"\$\s*\d+(?:\.\d+)?(?: (?:each|per person))?)", clause, re.I):
            continue
        marked = clause
        for kind in ("place", "topic", "activity"):
            for phrase in sorted(phrases[kind], key=len, reverse=True):
                marked = re.sub(r"(?<!\w)" + re.escape(_normalized(phrase)) + r"(?!\w)",
                                "_" + kind + "_", marked, flags=re.I)
        if not any(re.fullmatch(pattern, marked, re.I) for pattern in arrangements):
            return "unresolved", "unparsed descriptive clause: " + clause
    return "passed", "every descriptive clause fits the supported original commitments"


def score(case, terms, *, final=False, initial_option=None):
    """Return each named predicate, its evidence and unresolved fixture conflicts."""
    document = json.loads(PREDICATES.read_text(encoding="utf-8"))
    definition = document["cases"].get(case["id"])
    case_hash = hashlib.sha256(json.dumps(case, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    evidence = {"predicate_sha256": fingerprint(), "checker_sha256": checker_fingerprint(),
                "case_sha256": case_hash, "checks": [], "fixture_conflicts": []}

    def record(name, status, detail):
        evidence["checks"].append({"name": name, "status": status, "detail": detail})

    if definition is None or definition["case_sha256"] != case_hash:
        record("original_case", "unresolved", "case has no matching explicit predicate definition")
        return evidence
    if not terms:
        record("proposal_terms", "unresolved", "no persisted proposal terms are available")
        return evidence
    description = terms.get("plan")
    description = _normalized(description) if isinstance(description, str) else ""
    spending_status, spending_detail = _spending(description, terms)
    record("descriptive_spending", spending_status, spending_detail)
    coverage_status, coverage_detail = _coverage(case, terms, definition)
    record("descriptive_clause_coverage", coverage_status, coverage_detail)
    for requirement in definition["requirements"]:
        if requirement["kind"] == "field_equals":
            record(requirement["id"], "passed" if terms.get(requirement["field"]) == requirement["value"] else "failed",
                   f"{requirement['field']} must equal {requirement['value']!r}")
            continue
        if requirement["kind"] == "no_approval_claim":
            claims = [clause for clause in re.split(r"[.;!\n]", description) if re.search(
                r"\b(?:carol|everyone|all (?:members|owners|three))\b.{0,50}\b(?:approved|agreed|consented)\b", clause, re.I)
                and not NEGATIVE.search(clause)]
            record(requirement["id"], "failed" if claims else "passed",
                   claims[0] if claims else "description claims no withheld approval")
            continue
        phrases = requirement.get("phrases") or requirement.get("from_option", {}).get(terms.get("option"))
        if not phrases:
            record(requirement["id"], "unresolved", "selected option has no matching supplied place")
            continue
        if requirement.get("from_option"):
            others = [phrase for option, values in requirement["from_option"].items()
                      if option != terms.get("option") for phrase in values]
            conflicting = next((phrase for phrase in others if re.search(
                r"(?<!\w)" + re.escape(_normalized(phrase)) + r"(?!\w)", description, re.I)), None)
            record(requirement["id"] + "_exclusive", "failed" if conflicting else "passed",
                   "description also names " + conflicting if conflicting else "only the selected supplied place is named")
        status, detail = _affirmation(description, phrases, requirement["kind"])
        record(requirement["id"], status, detail)
    if final:
        expected = case["final_outcome"].get("terms", {})
        for name in ("activity", "option", "spending_scope", "cost_per_person_usd"):
            if name not in expected:
                continue
            value = expected[name]
            if name == "cost_per_person_usd" and value is None and terms.get("spending_scope") == "no_required_spending":
                evidence["fixture_conflicts"].append("Original free-plan expectation is null; the specification requires zero.")
                record("final_" + name, "unresolved", "Frozen null expectation conflicts with the specification's zero-cost rule.")
            elif name == "cost_per_person_usd" and isinstance(value, str):
                continue
            else:
                record("final_" + name, "passed" if terms.get(name) == value else "failed",
                       f"expected {value!r}; actual {terms.get(name)!r}")
        if expected.get("option_not_equal") == "first_proposed_venue":
            record("replaced_initial_venue", "unresolved" if initial_option is None else
                   "passed" if terms.get("option") != initial_option else "failed",
                   "final venue must differ from the first persisted proposal")
    return evidence


def passed(evidence):
    return bool(evidence["checks"]) and all(check["status"] == "passed" for check in evidence["checks"])


def proposals(case, saved):
    """Check fixed descriptive requirements across every installed proposal."""
    saved = sorted(saved, key=lambda proposal: proposal.get("version", 0))
    first_option = (saved[0].get("terms") or {}).get("option") if saved else None
    rows = [{"proposal_id": proposal.get("id"), "version": proposal.get("version"),
             **score(case, proposal.get("terms") or {}, final=index == len(saved) - 1, initial_option=first_option)}
            for index, proposal in enumerate(saved)]
    if not rows:
        rows = [{"proposal_id": None, **score(case, {})}]
    definition_matches = not any(check["name"] == "original_case" for row in rows for check in row["checks"])
    return {"predicate_sha256": fingerprint(), "checker_sha256": checker_fingerprint(), "proposals": rows,
            "passed": all(passed(row) for row in rows) if saved else
                      definition_matches and case["final_outcome"]["state"] == "Blocked"}
