"""Readable, committable traces built from a stack's own records, with every credential removed."""

from pathlib import Path

from experiments import m5a_planning as m5a

MAX_OUTPUT = 1200


def credentials(manifest):
    """Every secret created for a stack, so that none can reach a committed trace."""
    found = set()
    for entry in manifest["owners"].values():
        for key in ("directory", "state_directory"):
            if not entry.get(key):
                continue
            directory = Path(entry[key])
            if (directory / "sign_in_password").exists():
                found.add((directory / "sign_in_password").read_text(encoding="utf-8"))
            if (directory / "credentials.json").exists():
                stored = m5a.load(directory / "credentials.json")
                found.update(v for v in stored.values() if isinstance(v, str))
                found.add(stored.get("nextcloud", {}).get("app_password"))
    secret = Path(manifest["directory"]) / "session_secret"
    if secret.exists():
        found.add(secret.read_text(encoding="utf-8"))
    return {value for value in found if value and len(value) >= 12}


def redact(value, secrets):
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, dict):
        return {k: redact(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    return value


def group_trace(raw, group_id):
    """What happened in one group, in order, from the coordinator's saved documents."""
    prefix = f"groups/{group_id}/"

    def under(name):
        return [d for path, d in raw.items() if path.startswith(prefix + name + "/")]

    group = raw.get(f"groups/{group_id}", {})
    proposals = sorted(under("proposals"), key=lambda p: p.get("version", 0))
    version = {p["id"]: p.get("version") for p in proposals}
    return {
        "state": group.get("state"), "blocker": group.get("blocker"), "request": group.get("request"),
        "proposals": [{k: p.get(k) for k in ("version", "terms", "status", "note")} for p in proposals],
        "evaluations": [{"version": version.get(e.get("proposal_id")), "agent": e.get("agent_id"),
                         "purpose": e.get("purpose"), "verdict": e.get("verdict"), "reasons": e.get("reasons"),
                         "late": e.get("late")} for e in under("evaluations")],
        "decisions": [{k: d.get(k) for k in ("owner_id", "decision", "proposal_version", "reason")}
                      for d in under("decisions")],
        "context_answers": [{k: c.get(k) for k in ("member", "item", "field", "status", "busy", "limits")}
                            for c in under("planner_context")],
        "conversation": [{k: m.get(k) for k in ("speaker", "kind", "owner_id", "text", "message")}
                         for m in under("conversation")],
        "messages_to_agents": [{"agent": o.get("agent_id"), "purpose": o.get("purpose"), "status": o.get("status"),
                                "message": o.get("outbound_message"), "error": o.get("last_error")}
                               for path, o in raw.items() if path.startswith("outbox/")
                               and o.get("group_id") == group_id and o.get("outbound_message")],
        "planner_calls": [{**{k: c.get(k) for k in ("purpose", "model", "status", "seconds", "prompt_tokens",
                                                    "completion_tokens", "cause")},
                           "output": (c.get("output") or "")[:MAX_OUTPUT]}
                          for path, c in sorted(raw.items()) if path.startswith("model_calls/")
                          and c.get("group_id") == group_id]}
