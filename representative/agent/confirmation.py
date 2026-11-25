"""Owner path: a hard requirement is created, changed, or removed only after the owner confirms it.

Neither the chat model nor a direct edit can save such a change. Each proposed change is a thread
that pauses with interrupt() until the owner presses Confirm or Cancel; the pause is
checkpointed in SQLite, so a pending confirmation survives a representative restart.
"""

from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

CHOICES = ("confirm", "cancel")


class ConfirmationState(TypedDict, total=False):
    change: dict  # {"preference": the new preference or None to remove, "before": the stored one, or None}
    choice: str
    outcome: dict


def needs_confirmation(preference: dict, before: dict | None) -> bool:
    """True when the change creates a hard requirement or modifies one."""
    return preference["kind"] == "hard" or (before is not None and before["kind"] == "hard")


def build_confirmation_graph(apply: Callable[[dict], dict], checkpointer):
    """`apply(change)` saves a confirmed change and returns its outcome."""

    def ask(state: ConfirmationState) -> dict:
        return {"choice": interrupt({"question": "confirm_hard_requirement", **state["change"]})}

    def decide(state: ConfirmationState) -> dict:
        if state["choice"] != "confirm":
            return {"outcome": {"saved": False, "cancelled": True}}
        return {"outcome": apply(state["change"])}

    graph = StateGraph(ConfirmationState)
    graph.add_node("ask", ask)
    graph.add_node("decide", decide)
    graph.add_edge(START, "ask")
    graph.add_edge("ask", "decide")
    graph.add_edge("decide", END)
    return graph.compile(checkpointer=checkpointer)
