"""LangGraph tool-calling loop shared by the representative's execution paths.

Each path builds its own loop with its own tool list. The loop runs only tools it was
given; a call to any other name returns an error to the model and runs nothing. With a
finish tool, the loop ends when that tool succeeds; without one, it ends at a plain-text answer.
"""

import json
import operator
import asyncio
import inspect
from dataclasses import dataclass
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from jsonschema import Draft202012Validator

from representative.models.client import ModelClient
from schemas.model_output import without_placeholders

MAX_NUDGES = 2


class ToolInputError(Exception):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict], dict]

    def spec(self) -> dict:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


class LoopState(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]
    trace: Annotated[list[dict], operator.add]
    pending: list[dict]
    result: dict | None
    turns: int
    nudges: int
    stop: str | None


def argument_error(error) -> str:
    """One schema problem, phrased so the model can correct it."""
    path = "/".join(map(str, error.path))
    if error.validator == "type" and error.validator_value in ("object", "array") and isinstance(error.instance, str):
        return (f"{path} must be a nested JSON {error.validator_value} inside the arguments, not a quoted string. "
                "Send its properties directly.")
    return f"{path}: {error.message}"


def build_tool_loop(model: ModelClient, tools: list[Tool], finish_tool: str | None, max_turns: int = 8, checkpointer=None,
                    *, tool_filter=None, on_tool=None):
    """`on_tool(name, arguments)` runs before each valid tool call, so the caller can report the step."""
    by_name = {tool.name: tool for tool in tools}

    async def call_model(state: LoopState) -> dict:
        if state.get("turns", 0) >= max_turns:
            return {"stop": "turn_limit", "pending": []}
        specs = [tool.spec() for tool in tools if tool_filter is None or tool_filter(tool.name)]
        completion = await model.complete(state["messages"], specs)
        pending = [{"id": c.id, "name": c.name, "parse_error": c.parse_error,
                    "arguments": without_placeholders(c.arguments, by_name[c.name].parameters)
                    if c.name in by_name else c.arguments} for c in completion.tool_calls]
        entry = {"provider": completion.provider, "model": completion.model, "finish_reason": completion.finish_reason,
                 "seconds": round(completion.seconds, 3), "usage": completion.usage, "causes": completion.causes,
                 "tool_calls": [c["name"] for c in pending],
                 "malformed_tool_calls": sum(1 for c in pending if c["parse_error"])}
        return {"messages": [completion.history_message()], "trace": [entry], "pending": pending,
                "turns": state.get("turns", 0) + 1}

    async def run_tools(state: LoopState) -> dict:
        replies, result, refused = [], None, []
        finishing = [call for call in state["pending"] if call["name"] == finish_tool]
        terminal_error = None
        terminal_ran, terminal_content = False, None
        if len(finishing) > 1:
            terminal = by_name.get(finish_tool)
            identical = all(call["arguments"] == finishing[0]["arguments"] for call in finishing)
            valid = terminal is not None and all(not call["parse_error"] and
                Draft202012Validator(terminal.parameters).is_valid(call["arguments"]) for call in finishing)
            if not identical or not valid:
                terminal_error = (f"Call {finish_tool} exactly once with one corrected result. "
                                  "The conflicting or invalid finish calls were rejected; no result was accepted.")
        for call in state["pending"]:
            tool = by_name.get(call["name"])
            if call["name"] == finish_tool and terminal_error:
                content = {"error": terminal_error}
            elif call["name"] == finish_tool and terminal_ran:
                content = terminal_content
            elif call["parse_error"]:
                content = {"error": call["parse_error"]}
            elif tool is None:
                content = {"error": f"tool {call['name']!r} is not available on this path"}
                refused.append(call["name"])
            else:
                try:
                    errors = list(Draft202012Validator(tool.parameters).iter_errors(call["arguments"]))
                    if errors:
                        raise ToolInputError("; ".join(map(argument_error, errors[:3])))
                    if on_tool:
                        on_tool(tool.name, call["arguments"])
                    if inspect.iscoroutinefunction(tool.run):
                        content = await tool.run(call["arguments"])
                    else:
                        content = await asyncio.to_thread(tool.run, call["arguments"])
                except ToolInputError as exc:
                    content = {"error": str(exc)}
                else:
                    if tool.name == finish_tool:
                        result = content
                if tool.name == finish_tool:
                    terminal_ran, terminal_content = True, content
            replies.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(content)})
        update = {"messages": replies, "pending": [], "result": result}
        if terminal_error:
            update["trace"] = [{"rejected_finish_calls": len(finishing)}]
        if refused:
            update.setdefault("trace", []).append({"refused_tools": refused})
        return update

    def nudge(state: LoopState) -> dict:
        return {"messages": [{"role": "user", "content": f"Call {finish_tool} to give your answer."}],
                "nudges": state.get("nudges", 0) + 1}

    def after_model(state: LoopState) -> str:
        if state.get("stop"):
            return END
        if state["pending"]:
            return "tools"
        if finish_tool is None:
            return END
        return "nudge" if state.get("nudges", 0) < MAX_NUDGES else END

    def after_tools(state: LoopState) -> str:
        return END if state.get("result") is not None else "model"

    graph = StateGraph(LoopState)
    graph.add_node("model", call_model)
    graph.add_node("tools", run_tools)
    graph.add_node("nudge", nudge)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", after_model, ["tools", "nudge", END])
    graph.add_conditional_edges("tools", after_tools, ["model", END])
    graph.add_edge("nudge", "model")
    return graph.compile(checkpointer=checkpointer)
