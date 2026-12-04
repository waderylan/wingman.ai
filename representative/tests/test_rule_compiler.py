"""Structured rule fields require owner evidence; unsupported conditions remain faithful text."""

import json
from pathlib import Path

import pytest

from representative.agent.rule_compiler import compile_rule

from schemas.proposals import domains
DOMAINS = domains()


@pytest.mark.parametrize("field,value", [("topic", "9 pm"), ("cost_per_person_usd", 2100), ("end", "21:00")])
def test_unsupported_clock_condition_never_becomes_topic_or_money(field, value):
    said = "For study sessions, finishing by 9 pm is a must-have."
    proposed = {"id": "study-end", "domain": "plan", "kind": "hard", "text": "model paraphrase",
                "field": field, "op": "==", "value": value}
    rule = compile_rule(proposed, said, DOMAINS)
    assert rule == {"id": "study-end", "domain": "plan", "kind": "hard", "text": said}


def test_real_numeric_money_rule_retains_its_checkable_fields():
    rule = {"id": "study-fee", "domain": "plan", "kind": "hard", "text": "At most $10",
            "field": "cost_per_person_usd", "op": "<=", "value": 10}
    assert compile_rule(rule, "For study sessions, I must keep the fee at or below $10 per person.", DOMAINS) == rule
