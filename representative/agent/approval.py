"""Owner path: a durable LangGraph approval that pauses with interrupt() until the owner decides.

One thread per proposal version awaiting this owner. The pause and the owner's answer are
checkpointed in SQLite, so a pending approval survives a representative restart.
"""

from typing import Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

DECISIONS = ("approve", "reject")


class ApprovalState(TypedDict, total=False):
    request: dict
    decision: str
    reason: str | None
    outcome: dict


def thread_id(request: dict) -> str:
    return f"{request['group_id']}:{request['proposal_id']}"


def build_approval_graph(submit: Callable[[dict, str, str, str | None], Awaitable[dict]], checkpointer):
    """`submit(request, decision, operation_id, reason)` records the decision with the coordinator.

    The graph resumes with {"decision": ..., "reason": ...}; a reason accompanies only a decline.
    """

    def ask(state: ApprovalState) -> dict:
        answer = interrupt({"question": "approve_proposal", **state["request"]})
        return {"decision": answer["decision"], "reason": answer.get("reason")}

    async def submit_decision(state: ApprovalState) -> dict:
        outcome = await submit(state["request"], state["decision"], thread_id(state["request"]), state.get("reason"))
        return {"outcome": outcome}

    graph = StateGraph(ApprovalState)
    graph.add_node("ask", ask)
    graph.add_node("submit", submit_decision)
    graph.add_edge(START, "ask")
    graph.add_edge("ask", "submit")
    graph.add_edge("submit", END)
    return graph.compile(checkpointer=checkpointer)
