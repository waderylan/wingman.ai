"""Pure group-state decisions and shared lifecycle limits; no database writes or external calls."""

import hashlib
import json
import re
from dataclasses import dataclass, field

TERMINAL_STATES = ("Agreed", "Blocked", "Closed")


REEVALUATED_STATES = ("Evaluating", "AwaitingOwners", "Agreed")


REPLY_TEXT_KEPT = 2000


REQUEST_KEYS = ("title", "timezone", "values", "details", "web_search", "research")


MAX_CONTEXT_REQUESTS_PER_HOUR = 10


LIMITS = {"max_revision_rounds": 5, "max_delivery_attempts": 3, "max_request_retries": 3,
          "join_timeout_seconds": 300}
# A participant that answers "task not found" is reachable again and lost the task (a restart); its saved
# message is resent this many times per dispatch without using a delivery attempt.
MISSING_TASK_RESENDS = 1
MISSING_TASK_RESEND_SECONDS = 2.0


PLANNING_LIMITS = {"attempts": 48, "tokens": 500000, "active_seconds": 1800, "replacements": 5}


SHARE = re.compile(r"^(verdict|reason_categories|availability|limit:[a-z][a-z0-9_]{0,63})$")


class Conflict(Exception):
    """The request does not match current state (stale version, wrong state, or not permitted)."""


class RateLimited(Exception):
    pass


class MembershipBusy(Exception):
    """A membership transaction could not finish; the same operation can be retried."""


def terms_digest(terms: dict) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass
class Plan:
    transitions: list[tuple[str, str, str]] = field(default_factory=list)
    new_terms: dict | None = None  # {"terms", "note"}
    draft: bool = False
    recheck: bool = False
    blocker: tuple[str, str] | None = None  # (kind, text)
    agreed: bool = False
    counts_round: bool = True


def open_suggestion(group: dict) -> dict | None:
    """The suggested request change that still waits for the organizer."""
    pending = group.get("pending_request_draft")
    current = (pending and group["state"] not in ("Agreed", "Closed")
               and pending["request_revision"] == group["request_revision"]
               and pending.get("research_revision", 0) == group.get("research_revision", 0))
    return {"id": pending["id"], "suggested_by": pending.get("suggested_by")} if current else None


def _names(members: list[dict]) -> str:
    return " and ".join(m["name"] for m in members)


def _categories(evaluations: dict, members: list[dict]) -> str:
    words = {"schedule_conflict": "busy then", "tentative_conflict": "tentative then",
             "hard_requirement": "must-have", "soft_preference": "wish", "missing_information": "needs information"}
    found = sorted({words[r["category"]]
                    for m in members for r in evaluations[m["agent_id"]]["reasons"]})
    return ", ".join(found) or "no reason shared"


def plan_next(group: dict, evaluations: dict, rechecks: dict, decisions: dict) -> Plan | None:
    """Decides the next step from the inputs recorded for the current proposal; None means keep waiting."""
    required = [m for m in group["members"] if m["required"]]
    state, version = group["state"], group["current_version"]
    withdrawn = [m for m in required if m.get("withdrawn")]
    if withdrawn and state not in ("Agreed", "Closed"):
        text = f"{_names(withdrawn)} left the group. Planning stops."
        return Plan(transitions=[(state, "Blocked", text)], blocker=("withdrawal", text))
    if state == "Evaluating":
        if any(m["agent_id"] not in evaluations for m in required):
            return None
        objecting = [m for m in required if evaluations[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: objection from {_names(objecting)} "
                                        f"({_categories(evaluations, objecting)})")
        asking = _asking(evaluations, required)
        if asking:
            return Plan(transitions=[(state, "AwaitingOwners",
                                      f"version {version}: waiting for {_names(asking)} to answer a question")])
        if group.get("unknown_fields"):
            return missing_information(group, state)
        unresolved = [m for m in required if evaluations[m["agent_id"]]["verdict"] == "unknown"]
        if unresolved:
            text = f"Still need information from {_names(unresolved)}. Try again when it's available."
            return Plan(transitions=[(state, "Blocked", text)], blocker=("check", text))
        return Plan(transitions=[(state, "AwaitingOwners",
                                  f"version {version}: checks complete; "
                                  f"waiting for decisions from {_names(required)}")])
    if state == "AwaitingOwners":
        if group.get("unknown_fields") and not _asking(evaluations, required):
            return missing_information(group, state)
        rejecting = [m for m in required if decisions.get(m["owner_id"], {}).get("decision") == "reject"]
        if rejecting:
            return revise(group, state, f"version {version}: declined by {_names(rejecting)}")
        if any(decisions.get(m["owner_id"], {}).get("decision") != "approve" for m in required):
            return None
        if not group.get("rechecking"):
            return Plan(recheck=True)
        if any(m["agent_id"] not in rechecks for m in required):
            return None
        objecting = [m for m in required if rechecks[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: freshness check found an objection from "
                                        f"{_names(objecting)} ({_categories(rechecks, objecting)})")
        unresolved = [m for m in required if rechecks[m["agent_id"]]["verdict"] != "acceptable"]
        if unresolved:
            text = f"Still need information from {_names(unresolved)} before this can be agreed."
            return Plan(transitions=[(state, "Blocked", text)], blocker=("check", text))
        return Plan(transitions=[(state, "Agreed", f"version {version}: approved by {_names(required)}; "
                                                   "freshness checks found no objection")], agreed=True)
    return None


def _asking(evaluations: dict, members: list[dict]) -> list[dict]:
    """Members whose representative waits for their answer before it can judge the plan."""
    return [m for m in members if evaluations.get(m["agent_id"], {}).get("verdict") == "owner_input_required"]


def missing_information(group: dict, state: str) -> Plan:
    labels = {f["name"]: f.get("label", f["name"]) for f in group["proposal_fields"]}
    missing = " and ".join(labels[name].lower() for name in group["unknown_fields"])
    organizer = next(m["name"] for m in group["members"] if m["role"] == "organizer")
    text = f"The plan has no {missing} yet. {organizer} can add it in Edit request."
    return Plan(transitions=[(state, "Blocked", text)], blocker=("information", text))


def _out_of_rounds(group: dict, from_state: str, cause: str) -> Plan | None:
    if group["round"] < group["limits"]["max_revision_rounds"]:
        return None
    text = f"No plan worked after {group['limits']['max_revision_rounds']} tries. Change the request to try again."
    return Plan(transitions=[(from_state, "Blocked", f"{cause}. {text}")], blocker=("no_plan", text))


def revise(group: dict, from_state: str, cause: str) -> Plan:
    """Hands the objection to the planner for a new draft, unless the round limit is reached."""
    return _out_of_rounds(group, from_state, cause) or Plan(
        transitions=[(from_state, "Revising", f"{cause}; planning a revision")], draft=True)


def reevaluate(group: dict, proposal: dict, cause: str) -> Plan:
    """A new version with the current terms, so earlier evaluations and approvals no longer count."""
    state, version = group["state"], group["current_version"]
    return _out_of_rounds(group, state, cause) or Plan(
        transitions=[(state, "Revising", cause),
                     ("Revising", "Evaluating", f"version {version + 1} re-evaluates the terms of version "
                                                f"{version}; decisions on version {version} no longer count")],
        new_terms={"terms": proposal["terms"], "note": proposal.get("note", "")})
