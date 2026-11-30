"""One model response cannot choose between contradictory terminal results by call order."""

import asyncio
import json

import pytest

from representative.agent.loop import Tool, build_tool_loop
from representative.models.client import Completion, ToolCall


TERMINAL_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["status"],
                   "properties": {"status": {"type": "string", "enum": ["missing_information", "owner_input", "out_of_scope"]}}}


class Model:
    def __init__(self, *turns):
        self.turns = list(turns)
        self.messages = []

    async def complete(self, messages, tools):
        self.messages.append(messages)
        return Completion(content="", tool_calls=self.turns.pop(0), finish_reason="tool_calls",
                          provider="simulated", model="simulated", usage={}, seconds=0)


def tools(finished, reads=None):
    def finish(arguments):
        finished.append(arguments)
        return arguments

    def read(arguments):
        reads.append(arguments)
        return {"record": arguments["id"]}

    return [Tool("read", "Read one record", {"type": "object", "required": ["id"],
                 "properties": {"id": {"type": "string"}}}, read),
            Tool("finish", "Return one final judgment", TERMINAL_SCHEMA, finish)]


def test_conflicting_terminal_calls_execute_no_finish_callback_and_receive_one_bounded_correction():
    finished, reads = [], []
    model = Model([ToolCall("read", "read", {"id": "note-1"}),
                   ToolCall("first", "finish", {"status": "missing_information"}),
                   ToolCall("last", "finish", {"status": "owner_input"})],
                  [ToolCall("corrected", "finish", {"status": "out_of_scope"})])
    result = asyncio.run(build_tool_loop(model, tools(finished, reads), "finish", max_turns=2).ainvoke({"messages": []}))
    assert finished == [{"status": "out_of_scope"}] and reads == [{"id": "note-1"}]
    assert result["result"] == {"status": "out_of_scope"}
    feedback = [json.loads(message["content"]) for message in model.messages[1] if message["role"] == "tool"]
    assert feedback[0] == {"record": "note-1"}
    assert feedback[1] == feedback[2] and "exactly once" in feedback[1]["error"]
    assert {"rejected_finish_calls": 2} in result["trace"]


def test_identical_valid_terminal_calls_execute_the_callback_once_and_reply_to_both_ids():
    finished = []
    model = Model([ToolCall("first", "finish", {"status": "out_of_scope"}),
                   ToolCall("duplicate", "finish", {"status": "out_of_scope"})])
    result = asyncio.run(build_tool_loop(model, tools(finished), "finish").ainvoke({"messages": []}))
    assert finished == [{"status": "out_of_scope"}] and len(model.messages) == 1
    replies = [message for message in result["messages"] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in replies] == ["first", "duplicate"]
    assert replies[0]["content"] == replies[1]["content"]
    assert result["result"] == {"status": "out_of_scope"}


@pytest.mark.parametrize("extra", [ToolCall("invalid", "finish", {"status": "invented"}),
                                  ToolCall("malformed", "finish", {}, parse_error="Invalid JSON")])
def test_valid_terminal_plus_invalid_extra_cannot_silently_finish(extra):
    finished = []
    model = Model([ToolCall("valid", "finish", {"status": "out_of_scope"}), extra],
                  [ToolCall("corrected", "finish", {"status": "missing_information"})])
    result = asyncio.run(build_tool_loop(model, tools(finished), "finish", max_turns=2).ainvoke({"messages": []}))
    assert finished == [{"status": "missing_information"}]
    assert result["result"] == {"status": "missing_information"} and len(model.messages) == 2


def test_repeated_terminal_conflicts_stop_at_the_existing_turn_limit_without_a_result():
    finished = []
    conflict = [ToolCall("first", "finish", {"status": "missing_information"}),
                ToolCall("last", "finish", {"status": "owner_input"})]
    model = Model(conflict, conflict)
    result = asyncio.run(build_tool_loop(model, tools(finished), "finish", max_turns=2).ainvoke({"messages": []}))
    assert finished == [] and result.get("result") is None
    assert result["stop"] == "turn_limit" and len(model.messages) == 2


def test_a_plain_text_reply_is_corrected_into_the_finish_call():
    finished = []
    model = Model([], [ToolCall("a", "finish", {"status": "out_of_scope"})])
    result = asyncio.run(build_tool_loop(model, tools(finished), "finish", max_turns=2).ainvoke({"messages": []}))
    assert result["result"] == {"status": "out_of_scope"}
    assert model.messages[1][-1] == {"role": "user", "content": "Call finish to give your answer."}


def test_placeholder_text_is_empty_only_where_a_tool_accepts_nothing():
    schema = {"type": "object", "additionalProperties": False, "required": ["status", "summary"], "properties": {
        "status": {"type": "string", "enum": ["done"]}, "summary": {"type": "string"},
        "field": {"type": "string", "enum": ["option"]}, "reason": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}
    tool = Tool("finish", "Return one final judgment", schema, lambda arguments: arguments)
    model = Model([ToolCall("a", "finish", {"status": "None", "summary": "None"})],
                  [ToolCall("b", "finish", {"status": "done", "summary": "None", "field": "None", "reason": "null"})])
    result = asyncio.run(build_tool_loop(model, [tool], "finish", max_turns=2).ainvoke({"messages": []}))
    assert "status" in json.loads(model.messages[1][-1]["content"])["error"]
    assert result["result"] == {"status": "done", "summary": "None", "reason": None}


def test_nonterminal_owner_write_batches_keep_each_requested_operation():
    saved = []

    def write(arguments):
        saved.append(arguments["id"])
        return {"saved": arguments["id"]}

    tool = Tool("write", "Write one owner record", {"type": "object", "required": ["id"],
                "properties": {"id": {"type": "string"}}}, write)
    model = Model([ToolCall("a", "write", {"id": "a"}), ToolCall("b", "write", {"id": "b"})], [])
    result = asyncio.run(build_tool_loop(model, [tool], finish_tool=None).ainvoke({"messages": []}))
    assert saved == ["a", "b"] and len(model.messages) == 2
    assert result.get("result") is None
