import pytest

from representative.disclosure.gate import Refused, release

REQUEST = {
    "message_id": "req-1", "group_id": "g1", "proposal_id": "g1-v1", "proposal_version": 1,
    "fields": [{"name": "travel_mode", "type": "enum", "values": ["drive", "flight"], "description": "mode"}],
}
GRANT = {"revision": 2, "operations": ["verdict", "reason_categories"], "revoked": False}
DRAFT = {
    "verdict": "objection",
    "reasons": [{"category": "hard_requirement", "field": "travel_mode", "reason": "owner will not fly"},
                {"category": "schedule_conflict", "field": "Grandma's brunch"},
                {"category": "made_up_category"}],
    "private_note": "Family brunch for Grandma's birthday at 11",
    "trace": [{"tool_calls": ["get_calendar"]}],
}


def test_answer_carries_only_allow_listed_fields():
    answer = release(REQUEST, DRAFT, GRANT, "0123456789abcdef")
    assert set(answer) == {"schema_version", "message_id", "group_id", "type", "correlation_id", "proposal_id",
                           "proposal_version", "verdict", "reasons", "grant_revision", "context_revision"}
    assert answer["reasons"] == [{"category": "hard_requirement", "field": "travel_mode"},
                                 {"category": "schedule_conflict"}]
    assert "Grandma" not in repr(answer)
    assert answer["correlation_id"] == "req-1" and answer["grant_revision"] == 2


def test_verdict_only_grant_shares_no_reasons():
    answer = release(REQUEST, DRAFT, {**GRANT, "operations": ["verdict"]}, "0123456789abcdef")
    assert answer["verdict"] == "objection" and answer["reasons"] == []


@pytest.mark.parametrize("grant", [None, {**GRANT, "revoked": True}, {**GRANT, "operations": ["reason_categories"]}])
def test_no_answer_without_an_active_verdict_grant(grant):
    with pytest.raises(Refused):
        release(REQUEST, DRAFT, grant, "0123456789abcdef")
