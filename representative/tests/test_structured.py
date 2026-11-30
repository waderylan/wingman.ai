"""Provider terminal batches are checked before structured validators can mutate a draft."""

import asyncio

import pytest

from representative.models.client import Completion, ToolCall
from representative.models.structured import structured_result


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["value"],
          "properties": {"value": {"type": "integer"}}}
MESSAGES = [{"role": "system", "content": "Return the owner's supplied value."},
            {"role": "user", "content": "Use 3."}]


class Client:
    def __init__(self, validated, *responses):
        self.responses = list(responses)
        self.validated = validated
        self.requests = []

    async def complete(self, messages, tools):
        assert self.validated == []
        self.requests.append(messages)
        return Completion(content="", tool_calls=self.responses.pop(0), finish_reason="tool_calls",
                          provider="simulated", model="simulated", usage={}, seconds=0)


@pytest.mark.parametrize("extra", [
    ToolCall("contradictory", "update_draft", {"value": 2}),
    ToolCall("invalid", "update_draft", {"value": "not an integer"}),
    ToolCall("malformed", "update_draft", {}, parse_error="Invalid JSON"),
    ToolCall("malformed-valid-shape", "update_draft", {"value": 1}, parse_error="Malformed call"),
])
def test_conflicting_or_invalid_extra_outputs_do_not_run_the_draft_validator(extra):
    validated = []
    client = Client(validated, [ToolCall("first", "update_draft", {"value": 1}), extra],
                    [ToolCall("corrected", "update_draft", {"value": 3})])

    def validate(output):
        validated.append(output)
        return output

    result = asyncio.run(structured_result(client, MESSAGES, name="update_draft", description="Update a draft",
                                          schema=SCHEMA, validate=validate))
    assert result == {"value": 3} and validated == [{"value": 3}]
    assert len(client.requests) == 2
    assert any("exactly once" in str(message.get("content", "")) for message in client.requests[1])


def test_identical_valid_outputs_run_the_validator_once():
    validated = []
    client = Client(validated, [ToolCall("first", "update_draft", {"value": 3}),
                               ToolCall("duplicate", "update_draft", {"value": 3})])

    def validate(output):
        validated.append(output)
        return output

    result = asyncio.run(structured_result(client, MESSAGES, name="update_draft", description="Update a draft",
                                          schema=SCHEMA, validate=validate))
    assert result == {"value": 3} and validated == [{"value": 3}]
    assert len(client.requests) == 1
