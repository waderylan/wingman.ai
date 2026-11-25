"""Structured rule fields require owner evidence; unsupported conditions remain faithful text."""

import json
from pathlib import Path

import pytest

from representative.agent.rule_compiler import compile_rule

DOMAINS = {p.stem: json.loads(p.read_text()) for p in (Path(__file__).resolve().parents[2] / "domains").glob("*.json")}


@pytest.mark.parametrize("field,value", [("topic", "9 pm"), ("fee_per_person_usd", 2100), ("end", "21:00")])
def test_unsupported_clock_condition_never_becomes_topic_or_money(field, value):
    said = "For study sessions, finishing by 9 pm is a must-have."
    proposed = {"id": "study-end", "domain": "study-session", "kind": "soft", "text": "model paraphrase",
                "field": field, "op": "==", "value": value}
    rule = compile_rule(proposed, said, DOMAINS)
    assert rule == {"id": "study-end", "domain": "study-session", "kind": "hard", "text": said}


def test_real_numeric_money_rule_retains_its_checkable_fields():
    rule = {"id": "study-fee", "domain": "study-session", "kind": "hard", "text": "At most $10",
            "field": "fee_per_person_usd", "op": "<=", "value": 10}
    assert compile_rule(rule, "For study sessions, I must keep the fee at or below $10 per person.", DOMAINS) == rule
