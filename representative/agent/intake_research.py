"""Bounded public search and source-backed updates during private group setup."""

import time
from representative.agent.loop import Tool, build_tool_loop
from schemas.research import merge_options, prepare_research, validate_research, public_sources
from shared.web_search import SearchUnavailable, discover_options
from representative.agent.intake_review import request_problems, _missing, _question, _summary


class IntakeResearch:
    """Run optional source discovery for a validated draft, with no personal-record tools."""

    def __init__(self, domains, model, search, append, progress):
        self.domains, self.model, self.search = domains, model, search
        self.append, self.progress = append, progress

    async def apply(self, submitted, request, others, now, web_search, research_turn, draft_id, operation_id):
        candidate = submitted["request"]
        submitted["sources"] = []
        domain = self.domains.get(candidate.get("domain"), {})
        config = domain.get("research")
        if config and web_search and not research_turn.get("clarification") and not submitted.get("retryable"):
            unsearched = "criteria" not in candidate.get("research", {})
            candidate = prepare_research(domain, candidate)
            submitted["request"] = candidate
            research = candidate["research"]
            context = candidate["values"].get(config["context_field"])
            needs_discovery = not config["choices_field"] or not candidate["values"].get(config["choices_field"])
            if not context and needs_discovery:
                field = next(f for f in domain["request_fields"] if f["name"] == config["context_field"])
                submitted.update(ready=False, reply=_question([field["label"]], domain), missing=[field["label"]])
            elif context and (candidate["values"] != request["values"] or research_turn["requested"] or unsearched):
                async def complete_json(messages, schema):
                    tool = Tool("research_options", "Extract source-grounded options", schema, lambda x: x)
                    result = await build_tool_loop(self.model, [tool], tool.name, max_turns=3).ainvoke({"messages": messages})
                    self.append(draft_id, {"role": "research_trace", "messages": result["messages"], "at": time.time()})
                    if result.get("result") is None:
                        raise SearchUnavailable("The source results could not be read")
                    return result["result"]
                try:
                    self.progress.step(operation_id, "Preparing the search")
                    found = await discover_options(self.search, domain, candidate, complete_json,
                                                   lambda label: self.progress.step(operation_id, label))
                    if config["choices_field"]:
                        current = candidate["values"].get(config["choices_field"], [])
                        candidate["values"][config["choices_field"]] = merge_options(current, found["choices"], research)
                    research["sources"] = (research.get("sources", []) + found["sources"])[-30:]
                    research["status"] = found["status"]
                    validate_research(research)
                    submitted["sources"] = public_sources(found["sources"])
                    problems = request_problems(candidate, self.domains, {u["id"] for u in others}, now)
                    ready = not problems and bool(found["sources"])
                    submitted.update(ready=ready, missing=_missing(candidate, domain, problems),
                        reply=(_summary(candidate, domain, set(submitted["date_only"]), others) if ready else
                               found["question"] or _question(_missing(candidate, domain, problems), domain) or
                               "I couldn't find matching options. Which area or preference should change?"))
                    research_turn["answer_provided"] = bool(found["choices"])
                    if ready and found["status"] == "partial":
                        submitted.setdefault("notices", []).append("Some source pages couldn't be checked.")
                except (SearchUnavailable, ValueError):
                    research_turn["answer_provided"] = False
                    submitted.update(ready=False, retryable=True, sources=[], reply="Couldn't finish the search. Your details are saved. Try again, or name a place.")
        return submitted
