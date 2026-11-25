"""Owner path: the New group chat. A conversation that ends in one group request, the same object the New
group form produces (schemas/group-request.schema.json).

Its only tool is `submit_request`, which checks the request against the schema, the group type's request
fields, and the platform's users, and returns the errors to the model. It has no owner-write tools and
creates nothing: the owner reviews the filled form and presses Create. Transcripts stay in this copy's
data directory.
"""

import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from representative.agent.loop import Tool, ToolInputError, build_tool_loop
from representative.agent.owner_chat import next_days, plain
from representative.schemas import validation_errors

MAX_MESSAGE_CHARS = 2000

SYSTEM_PROMPT = """You help {name}, a simulated user, set up a group plan. Ask short questions until you know the group type, the people, and the type's required fields, then call submit_request.
Now: {now:%A %Y-%m-%d %H:%M} in {zone}. The next days: {days}. Write date-times as ISO 8601 with the offset of {zone}.
Group types and their request fields (name, type, whether required):
{types}
People on the platform (use their ids in invitees; {name} is the organizer and is not listed in invitees): {users}
- Use only places, prices, and caps {name} gives; never invent them, and leave out optional fields {name} did not mention. A list of places is a list of {{"value": name, "price": number}}.
- details: anything else {name} said that members should see, in {name}'s words.
Reply briefly in plain text."""


def describe_types(domains: dict[str, dict]) -> str:
    lines = []
    for d in domains.values():
        fields = ", ".join(f"{f['name']} ({f['type']}{', ' + f['unit'] if f.get('unit') else ''}"
                           f"{', required' if f.get('required') else ''})" for f in d["request_fields"])
        lines.append(f"- {d['id']} ({d['title']}): {fields}")
    return "\n".join(lines)


def request_problems(request: dict, domains: dict[str, dict], user_ids: set[str]) -> list[str]:
    """What is missing or malformed. The coordinator checks the request again in full when it is created."""
    errors = validation_errors("group-request.schema.json", request)
    domain = domains.get(request.get("domain"))
    if errors or domain is None:
        return errors or [f"domain must be one of {sorted(domains)}"]
    known = {f["name"]: f for f in domain["request_fields"]}
    errors += [f"{k}: not a request field of {domain['id']}" for k in request["values"] if k not in known]
    errors += [f"{f['name']}: required" for f in known.values() if f.get("required") and request["values"].get(f["name"]) in (None, "", [])]
    errors += [f"invitees: no user {i!r}" for i in request["invitees"] if i not in user_ids]
    return errors


class Intake:
    def __init__(self, profile: dict, domains: dict[str, dict], model, transcripts_dir: Path):
        self.profile = profile
        self.domains = domains
        self.model = model
        self.dir = transcripts_dir
        self.dir.mkdir(exist_ok=True)

    def transcript(self, draft_id: str) -> list[dict]:
        path = self.dir / f"{draft_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def _append(self, draft_id: str, entry: dict):
        with (self.dir / f"{draft_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    async def reply(self, draft_id: str | None, text: str, users: list[dict]) -> dict:
        """One turn; returns the draft id, the reply, and the request once submit_request accepted one."""
        draft_id = draft_id if draft_id and draft_id.isalnum() else uuid.uuid4().hex[:12]
        zone = ZoneInfo(self.profile["timezone"])
        history = self.transcript(draft_id)
        self._append(draft_id, {"role": "owner", "text": text[:MAX_MESSAGE_CHARS], "at": time.time()})
        others = [u for u in users if u["id"] != self.profile["id"]]
        submitted: dict = {}

        def submit_request(args: dict) -> dict:
            request = {"domain": args.get("domain"), "title": str(args.get("title", "")).strip(),
                       "timezone": zone.key, "values": args.get("values") or {},
                       "details": str(args.get("details") or ""),
                       "invitees": [i for i in args.get("invitees") or [] if i != self.profile["id"]]}
            problems = request_problems(request, self.domains, {u["id"] for u in others})
            if problems:
                raise ToolInputError("; ".join(problems[:8]))
            submitted["request"] = request
            return {"accepted": True}

        tool = Tool("submit_request", "Submit the group request for the owner to review.",
                    {"type": "object", "required": ["domain", "title", "values", "invitees"],
                     "properties": {"domain": {"type": "string", "enum": sorted(self.domains)},
                                    "title": {"type": "string", "description": "short name, at most 80 characters"},
                                    "values": {"type": "object", "description": "the type's request fields by name"},
                                    "details": {"type": "string"},
                                    "invitees": {"type": "array", "items": {"type": "string"}}}}, submit_request)
        now = datetime.now(zone)
        system = SYSTEM_PROMPT.format(name=self.profile["name"], now=now, days=next_days(now), zone=zone.key,
                                      types=describe_types(self.domains),
                                      users=", ".join(f"{u['id']} ({u['name']})" for u in others))
        messages = [{"role": "system", "content": system},
                    *({"role": "user" if e["role"] == "owner" else "assistant", "content": e["text"] or "Done."}
                      for e in history),
                    {"role": "user", "content": text[:MAX_MESSAGE_CHARS]}]
        try:
            state = await build_tool_loop(self.model, [tool], finish_tool=None).ainvoke({"messages": messages})
            last = state["messages"][-1]
            answer = plain(last.get("content") or "") if last["role"] == "assistant" else ""
        except Exception as exc:
            answer = f"Could not finish that ({type(exc).__name__}). Try again."
        if submitted:
            answer = "Ready to review."
        request = submitted.get("request") or self.latest(draft_id)
        self._append(draft_id, {"role": "intake", "text": answer, "request": submitted.get("request"), "at": time.time()})
        return {"draft_id": draft_id, "reply": answer, "request": request}

    def latest(self, draft_id: str) -> dict | None:
        return next((e["request"] for e in reversed(self.transcript(draft_id)) if e.get("request")), None)
