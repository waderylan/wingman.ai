"""Provider tool-call parsing shared by the private and coordinator model adapters."""

from dataclasses import dataclass
import json


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    parse_error: str | None = None


def normalize_tool_calls(raw_calls: list | None) -> list[ToolCall]:
    """Normalize provider tool calls while retaining parse failures for bounded correction."""
    calls = []
    for i, raw in enumerate(raw_calls or []):
        raw = raw or {}
        function = raw.get("function") or {}
        name = function.get("name") or ""
        text = function.get("arguments")
        call = ToolCall(id=raw.get("id") or f"call_{i}", name=name, arguments={})
        if not name:
            call.parse_error = "tool call has no function name"
        elif isinstance(text, dict):
            call.arguments = text
        elif text in (None, "", "null"):
            call.arguments = {}
        else:
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError) as exc:
                call.parse_error = f"arguments are not valid JSON: {exc}"
            else:
                if isinstance(parsed, dict):
                    call.arguments = parsed
                else:
                    call.parse_error = "arguments must be a JSON object"
        calls.append(call)
    return calls


def structured_tool_output(calls: list[dict], name: str):
    """Read one terminal output; reject calls with another name or conflicting decoded results."""
    outputs = [json.loads(call["function"]["arguments"]) if isinstance(call["function"]["arguments"], str)
               else call["function"]["arguments"] for call in calls]
    if any(call["function"]["name"] != name for call in calls) or any(output != outputs[0] for output in outputs[1:]):
        raise ValueError("conflicting terminal results")
    return calls[0].get("function", {}).get("arguments")
