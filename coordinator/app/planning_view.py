"""Shared planning records and factual conversation text, without model prose."""

from schemas.planning import conflict_value
from schemas.research import public_sources


STEP_FIELDS = ("id", "strategy_id", "step_index", "action", "status", "proposal_id", "context_id",
               "created_at", "completed_at", "mandatory", "evaluation_ids")
EVENT_FIELDS = ("seq", "at", "kind", "text", "from_state", "to_state", "strategy_id", "outcome",
                "proposal_id", "step_id", "execution")


def public_planning(group, strategies, steps):
    visible = [{key: step[key] for key in STEP_FIELDS if key in step} for step in steps]
    visible.sort(key=lambda step: (str(step.get("created_at", "")), str(step.get("id", ""))))
    return {"mode": "strategy", "revision": group.get("strategy_revision", 0),
            "active_strategy_id": group.get("active_strategy_id"),
            "active_step": group.get("active_step"), "steps": visible}


def _names(group, fields, *, keep=False):
    result = []
    window = [field["name"] for field in group.get("proposal_fields", [])
              if field.get("role") in ("window_start", "window_end")]
    if keep and window and all(name in fields for name in window):
        return "time"
    for field in group.get("proposal_fields", []):
        if field["name"] not in fields:
            continue
        if keep and field["name"] in window:
            continue
        label = "time" if field["name"] in window else field.get("label")
        if label and label.lower() not in result:
            result.append(label.lower())
    return " and ".join(result) if len(result) < 3 else f"{', '.join(result[:-1])} and {result[-1]}"


def _revision_text(group, strategy):
    proposal = next((step.get("proposal") for step in strategy.get("steps") or []
                     if step.get("action") == "propose"), None)
    if not proposal or proposal.get("base_version") is None:
        return None
    preserved = _names(group, proposal.get("preserve", []), keep=True)
    changed = _names(group, proposal.get("change", []))
    choice_fields = {field["choices_for"] for field in group.get("request_fields", []) if field.get("choices_for")}
    choice_fields.update(field["name"] for field in group.get("proposal_fields", []) if field.get("values"))
    changed_choices = _names(group, [name for name in proposal.get("change", []) if name in choice_fields])
    parts = []
    if preserved:
        parts.append(f"Keeping the {preserved}")
    if changed:
        parts.append(f"trying another {changed_choices}" if changed_choices else f"changing the {changed}")
    elif proposal.get("choice_priority"):
        parts.append("going through the options in order")
    elif proposal.get("time_source", {}).get("kind") == "answered_busy":
        parts.append("using the busy times people shared")
    if not parts:
        return "Updating the plan from what people shared."
    return " ".join(f"{part[0].upper()}{part[1:]}." for part in parts)


def public_planning_events(group, events, strategies, steps):
    """Use the event's own immutable strategy and matching completed verification."""
    by_id = {strategy["id"]: strategy for strategy in strategies if strategy.get("id")}
    result = []
    for raw in events:
        event = {key: raw[key] for key in EVENT_FIELDS if key in raw}
        if raw.get("sources"):
            event["sources"] = public_sources(raw["sources"])
        if event.get("kind") != "planning":
            result.append(event)
            continue
        strategy = by_id.get(event.get("strategy_id"))
        related = [step for step in steps if strategy and step.get("strategy_id") == strategy["id"]]
        outcome = event.get("outcome")
        checks = [step for step in related if step.get("action") == "verify" and step.get("status") == "done"
                  and step.get("result", {}).get("status") == outcome
                  and (not event.get("step_id") or step.get("id") == event["step_id"])
                  and (not event.get("proposal_id") or step.get("proposal_id") == event["proposal_id"])]
        if len(checks) == 1 and checks[0].get("proposal_id"):
            event["proposal_id"] = checks[0]["proposal_id"]
        proposal_id = event.get("proposal_id") or next((step["proposal_id"] for step in related
                            if outcome == "generated" and step.get("action") == "propose" and step.get("status") == "done"
                            and step.get("proposal_id")), None)
        if proposal_id:
            event["proposal_id"] = proposal_id
        if outcome == "generated":
            text = _revision_text(group, strategy) if strategy and related else None
            event["text"] = text or "Planning the proposal."
            event["conversation_hidden"] = text is None
        elif outcome == "invalidated":
            event["text"] = "Updated information needs checking."
            event["conversation_hidden"] = True
        elif outcome == "binding_mismatch":
            failed = next((step for step in related if step.get("id") == event.get("step_id")
                           and step.get("action") == "propose" and step.get("status") == "done"
                           and step.get("result", {}).get("status") == "mismatch"
                           and step.get("result", {}).get("conflicts")), None)
            event["text"] = "None of the options fit that change." if failed else "Planning result unavailable."
            event["conversation_hidden"] = failed is None
            if failed:
                event["conflicts"] = conflict_value(failed["result"]["conflicts"])
        else:
            verified = outcome in ("passed", "unresolved", "mismatch") and len(checks) == 1
            event["text"] = ({"passed": "The checks found no objections.",
                              "unresolved": "The checks remain unresolved.",
                              "mismatch": "The checks require a revision."}.get(outcome)
                             if verified else None) or "Planning result unavailable."
            # The state change that follows already tells members what a check leads to.
            event["conversation_hidden"] = True
        result.append(event)
    return result
