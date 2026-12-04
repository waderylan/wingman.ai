import asyncio
import copy
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from schemas.research import grounded_options, merge_options, prepare_research, research_criteria, validate_result
from shared.web_search import public_url, discover_options, SearchUnavailable, Tavily

DOMAIN = json.loads((Path(__file__).resolve().parents[2] / "domains/plan.json").read_text())
NOW = datetime.now(timezone.utc).isoformat()


@pytest.mark.parametrize("url", ["http://localhost/x", "https://a.localhost/x", "http://127.0.0.1/", "http://10.0.0.1/", "http://[::1]/", "https://user:secret@example.org/", "file:///tmp/x", "https://example.org/?api_key=private"])
def test_extraction_rejects_private_or_credential_urls(url):
    assert not public_url(url)


@pytest.mark.parametrize("quote,amount", [
    ("Cafe Verde sells a burger at USD 12 each", 12),
    ("Cafe Verde dinner is EUR 40 per person", 40),
    ("Cafe Verde dinner is USD 40.99 per person", 40),
    ("Cafe Verde room is USD 40 per person per night", 40),
    ("Beta tasting dinner USD 70 per person", 70),
    ("Cafe Verde dinner USD 40 per person. Beta dinner USD 70 per person.", 70),
    ("Cafe Verde dinner USD 40 per person; Beta dinner USD 70 per person.", 70),
    ("Cafe Verde dinner USD 40 or USD 70 per person", 70),
])
def test_partial_foreign_or_truncated_prices_cannot_become_dollar_totals(quote, amount):
    evidence = [{"url": "https://example.org/menu", "title": "Cafe Verde and Beta dinner menus", "content": quote, "page_content": quote, "retrieved_at": NOW}]
    with pytest.raises(ValueError):
        grounded_options({"options": [{"name": "Cafe Verde", "url": evidence[0]["url"], "quote": quote, "price_quote": quote, "price": amount}]}, evidence)


def test_supported_page_amount_is_an_estimate_and_search_snippets_cannot_supply_it():
    quote = "Cafe Verde dinner costs USD 18 per person."
    source = {"url": "https://example.org/menu", "title": "Cafe Verde", "content": quote, "page_content": quote, "retrieved_at": NOW}
    output = {"options": [{"name": "Cafe Verde", "url": source["url"], "quote": quote, "price_quote": quote, "price": 18}]}
    choices, citations = grounded_options(output, [source])
    assert choices == [{"value": "Cafe Verde", "price": 18}]
    assert citations[0]["source_kind"] == "page"
    with pytest.raises(ValueError):
        grounded_options(output, [{**source, "page_content": ""}])


def test_nonmonetary_resource_label_can_summarize_an_exact_returned_source():
    passage = "Introductory notebooks explain alignment quality control and workflow setup."
    source = {"url": "https://example.org/alignment", "title": "Alignment_Workflows", "content": passage,
              "page_content": passage, "retrieved_at": NOW}
    label = "Introductory Sequencing Alignment Notebook"
    output = {"options": [{"name": label, "url": source["url"], "quote": passage, "price": None, "price_quote": ""}]}
    choices, citations = grounded_options(output, [source])
    assert choices == [{"value": label, "price": None}]
    assert citations[0]["candidate"] == label and citations[0]["title"] == source["title"]
    assert citations[0]["url"] == source["url"] and citations[0]["quote"] == passage

    with pytest.raises(ValueError, match="source URL"):
        grounded_options({"options": [{**output["options"][0], "url": "https://example.org/not-returned"}]}, [source])
    with pytest.raises(ValueError, match="exact passage"):
        grounded_options({"options": [{**output["options"][0], "quote": "An assertion absent from retrieved evidence."}]}, [source])


def test_a_descriptive_alias_does_not_relax_literal_price_provenance():
    passage = "Cafe Verde dinner costs USD 18 per person."
    source = {"url": "https://example.org/menu", "title": "Cafe Verde", "content": passage,
              "page_content": passage, "retrieved_at": NOW}
    option = {"name": "Cafe Verde introductory tasting package", "url": source["url"], "quote": passage,
              "price": None, "price_quote": ""}
    assert grounded_options({"options": [option]}, [source])[0][0]["price"] is None
    with pytest.raises(ValueError, match="exact USD source amount"):
        grounded_options({"options": [{**option, "price": 18, "price_quote": passage}]}, [source])
    priced = {**option, "name": "Cafe Verde", "price": 18, "price_quote": passage}
    assert grounded_options({"options": [priced]}, [source])[0] == [{"value": "Cafe Verde", "price": 18}]


def test_price_provenance_and_changed_dates_preserve_owner_values_and_refresh_research():
    request = {"values": {"activity": "Find places for dinner", "area": "Pasadena", "preferences": "Mexican", "earliest": "2026-12-01T18:00:00-08:00",
               "options": [{"value": "Owner Choice", "price": 18}]},
               "web_search": True, "research": {"sources": []}}
    prepared = prepare_research(DOMAIN, request)
    prepared["values"]["options"].append({"value": "Found Choice", "price": 16})
    prepared["research"]["sources"] = [{"candidate": "Found Choice", "price": 16}]
    prepared["values"]["earliest"] = "2026-12-02T18:00:00-08:00"
    current = prepare_research(DOMAIN, prepared)
    assert current["values"]["options"] == [{"value": "Owner Choice", "price": 18}]
    assert not current["research"]["sources"]
    assert merge_options([{"value": "Owner Choice", "price": 18}], [{"value": "Owner Choice", "price": 99}],
                         current["research"])[0]["price"] == 18
    found = [{"value": "Found Choice", "price": 16}]
    assert merge_options(found, [{"value": "Found Choice", "price": 17}], {})[0]["price"] == 17
    assert merge_options(found, [{"value": "Another", "price": None}], {"supplied_options": ["found choice"]}) == found


def test_query_projection_excludes_messages_members_and_disclosed_constraints():
    request = {"values": {"activity": "Find places for dinner", "area": "Pasadena", "preferences": "Mexican", "budget_cap_usd": 20},
               "details": "PRIVATE_CHAT_MARKER", "members": [{"name": "PRIVATE_PERSON"}],
               "disclosed_limit": "PRIVATE_LIMIT"}
    criteria = research_criteria(DOMAIN, request)
    assert criteria["area"] == "Pasadena" and criteria["budget_cap_usd"] == 20 and "PRIVATE" not in json.dumps(criteria)


def test_discovery_identity_keeps_supplied_names_and_ignores_found_options():
    current = {"values": {"activity": "Find places for dinner", "area": "Pasadena", "options": [
        {"value": "Owner Choice", "price": None}]},
        "web_search": True, "research": {"sources": []}}
    prepared = prepare_research(DOMAIN, current)
    original = research_criteria(DOMAIN, prepared)
    prepared["values"]["options"].append({"value": "Found Choice", "price": None})
    prepared["research"]["sources"] = [{"candidate": "Owner Choice", "price": None},
                                      {"candidate": "Found Choice", "price": None}]
    assert research_criteria(DOMAIN, prepared) == original
    assert original["named_options"] == ["Owner Choice"]

    prepared["values"]["options"].append({"value": "New Owner Choice", "price": None})
    assert research_criteria(DOMAIN, prepared)["named_options"] == ["Owner Choice", "New Owner Choice"]


def test_generated_research_records_use_shared_citation_bounds():
    quote = "Cafe Verde " + "x" * 1200
    result = {"status": "complete", "choices": [], "question": "", "errors": [], "sources": [{
        "candidate": "Cafe Verde", "url": "https://example.org/menu", "title": "Cafe Verde", "quote": quote,
        "price": None, "price_quote": "", "retrieved_at": NOW}]}
    with pytest.raises(ValidationError):
        validate_result(result)


def test_extraction_failure_retains_search_evidence_and_explicit_partial_state():
    class Search:
        async def search(self, query):
            return {"retrieved_at": NOW, "sources": [{"url": "https://example.org/menu", "title": "Cafe Verde", "content": "Cafe Verde serves Mexican food in Pasadena."}]}
        async def extract(self, urls, allowed, *, query=None):
            raise SearchUnavailable("unavailable")
    async def model(messages, schema):
        if "query" in schema["properties"]:
            return {"query": "Mexican dinner Pasadena"}
        source = json.loads(messages[1]["content"])["sources"][0]
        return {"options": [{"name": "Cafe Verde", "url": source["url"], "passage_id": source["passages"][0]["id"],
                              "price": None, "price_passage_id": None}], "question": ""}
    result = asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Find places for dinner", "area": "Pasadena", "preferences": "Mexican"}}, model))
    assert result["status"] == "partial" and result["sources"] and result["errors"][0]["tool"] == "tavily_extract"


def test_an_unsupported_price_stays_unknown_without_discarding_the_grounded_option():
    text = "Print and Play Games offers downloadable board games to print at home."
    class Search:
        async def search(self, query):
            return {"retrieved_at": NOW, "sources": [{"url": "https://example.org/pnp", "title": "Print and Play Games", "content": text}]}
        async def extract(self, urls, allowed, *, query=None):
            return {"retrieved_at": NOW, "sources": [{"url": "https://example.org/pnp", "title": "Print and Play Games",
                                                      "content": text, "source_kind": "page"}]}
    calls = []
    async def model(messages, schema):
        if "query" in schema["properties"]:
            return {"query": "print and play board games"}
        calls.append(messages)
        source = json.loads(messages[1]["content"])["sources"][0]
        passage = source["passages"][-1]["id"]
        return {"options": [{"name": "Print and Play Games", "url": source["url"], "passage_id": passage,
                             "price": 0, "price_passage_id": passage}], "question": ""}
    result = asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Board game night at home"}}, model))
    assert result["choices"] == [{"value": "Print and Play Games", "price": None}]
    assert result["sources"][0]["price"] is None and result["sources"][0]["price_quote"] == ""
    assert result["status"] == "complete" and len(calls) == 1


def test_online_resources_need_no_area_and_use_the_real_research_client_with_mocked_mcp(monkeypatch):
    dispatched = []
    text = "Stats Guide provides online introductory statistics lessons."

    async def initialize():
        pass

    async def call_tool(tool, arguments):
        dispatched.append(tool)
        return SimpleNamespace(isError=False, structuredContent={"results": [{
            "url": "https://example.org/stats", "title": "Stats Guide", "content": text, "raw_content": text}]})

    mock_mcp(monkeypatch, initialize, call_tool)

    async def model(messages, schema):
        if "query" in schema["properties"]:
            criteria = json.loads(messages[1]["content"])
            assert "area" not in criteria
            return {"query": "introductory statistics online resources"}
        source = json.loads(messages[1]["content"])["sources"][0]
        return {"options": [{"name": "Stats Guide", "url": source["url"],
                             "passage_id": source["passages"][-1]["id"], "price": None, "price_passage_id": None}], "question": ""}

    result = asyncio.run(discover_options(Tavily(), DOMAIN, {"values": {"activity": "Study introductory statistics online"}}, model))
    assert dispatched == ["tavily_search", "tavily_extract"]
    assert result["choices"] == [{"value": "Stats Guide", "price": None}] and result["sources"]


def test_missing_local_scope_returns_a_specific_clarification_before_any_mcp_connection(monkeypatch):
    calls = []

    async def forbidden(*args):
        raise AssertionError("A missing local scope cannot dispatch research")

    mock_mcp(monkeypatch, forbidden, forbidden)

    async def model(messages, schema):
        calls.append(messages)
        return {"question": "Which city or neighborhood should I search for picnic tables?"}

    result = asyncio.run(discover_options(Tavily(), DOMAIN, {"values": {"activity": "Find local public picnic tables"}}, model))
    assert result["question"] == "Which city or neighborhood should I search for picnic tables?"
    assert result["choices"] == [] and result["sources"] == [] and len(calls) == 1


@pytest.mark.parametrize("compiled", [{"query": "public search", "question": "Which area?"}, {}, {"question": "   "}])
def test_research_preparation_rejects_ambiguous_or_empty_results_before_dispatch(compiled):
    class Search:
        async def search(self, query):
            raise AssertionError("Invalid query preparation cannot dispatch research")

    async def model(*args):
        return compiled

    with pytest.raises(SearchUnavailable, match="could not be prepared"):
        asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Find useful resources"}}, model))


def test_cache_survives_client_restart_without_dispatching_again(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "simulated-test-key")
    path = tmp_path / "research.sqlite"
    tool, arguments = "tavily_search", {"query": "public options"}
    import hashlib
    identity = hashlib.sha256(json.dumps([tool, arguments], sort_keys=True).encode()).hexdigest()
    saved = {"id": identity, "tool": tool, "arguments": arguments, "status": "complete", "retrieved_at": NOW, "sources": []}
    asyncio.run(Tavily(path)._remember(saved))
    second = Tavily(path)
    assert asyncio.run(second._call(tool, arguments)) == saved
    assert second.calls == [{"tool": tool, "cache": True, "id": identity}]


def test_revocation_prevents_a_new_physical_mcp_dispatch(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "simulated-test-key")
    async def revoked():
        return False
    search = Tavily(authorize=revoked)
    with pytest.raises(SearchUnavailable, match="permission"):
        asyncio.run(search.search("public activity options"))
    assert search.calls == []


def mock_mcp(monkeypatch, initialize, call_tool):
    """Exercise real Tavily persistence and authorization with no external transport."""
    from shared import web_search

    @asynccontextmanager
    async def transport(*args, **kwargs):
        yield None, None, None

    class Session:
        def __init__(self, *args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def initialize(self):
            await initialize()
            return SimpleNamespace(protocolVersion="simulated", serverInfo=SimpleNamespace(model_dump=lambda: {}))

        async def call_tool(self, tool, arguments):
            return await call_tool(tool, arguments)

    monkeypatch.setenv("TAVILY_API_KEY", "simulated-review-key")
    monkeypatch.setattr(web_search, "streamable_http_client", transport)
    monkeypatch.setattr(web_search, "ClientSession", Session)


def test_revocation_during_mcp_initialization_prevents_tool_dispatch(monkeypatch, tmp_path):
    permitted, checks, dispatched = True, [], []

    async def authorize():
        checks.append(permitted)
        return permitted

    async def initialize():
        nonlocal permitted
        permitted = False

    async def call_tool(tool, arguments):
        dispatched.append(tool)
        raise AssertionError("Revoked public search reached the provider")

    mock_mcp(monkeypatch, initialize, call_tool)
    with pytest.raises(SearchUnavailable):
        asyncio.run(Tavily(tmp_path / "research.sqlite", authorize=authorize).search("public options"))
    assert checks == [True, False] and dispatched == []


def test_canceled_dispatch_retains_one_durable_unknown_attempt_before_restart(monkeypatch, tmp_path):
    path, observations = tmp_path / "research.sqlite", []

    async def initialize():
        pass

    async def save(record):
        observations.append(copy.deepcopy(record))

    async def call_tool(tool, arguments):
        with sqlite3.connect(path) as db:
            persisted = [json.loads(row[0]) for row in db.execute("SELECT saved FROM research_attempts")]
        assert len(persisted) == 1 and persisted[0]["status"] == "dispatching"
        assert observations[-1]["status"] == "dispatching"
        raise asyncio.CancelledError()

    mock_mcp(monkeypatch, initialize, call_tool)
    search = Tavily(path, save=save)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(search.search("public options"))
    assert [record["status"] for record in observations] == ["dispatching", "unknown"]
    assert len({record["attempt_id"] for record in observations}) == 1
    with sqlite3.connect(path) as db:
        persisted = [json.loads(row[0]) for row in db.execute("SELECT saved FROM research_attempts")]
    assert len(persisted) == 1 and persisted[0]["status"] == "unknown"

    async def successful_call(tool, arguments):
        return SimpleNamespace(isError=False, structuredContent={"results": []})

    mock_mcp(monkeypatch, initialize, successful_call)
    restarted = Tavily(path)
    result = asyncio.run(restarted.search("public options"))
    assert result["status"] == "complete" and not restarted.calls[0]["cache"]
    with sqlite3.connect(path) as db:
        statuses = {json.loads(row[0])["status"] for row in db.execute("SELECT saved FROM research_attempts")}
    assert statuses == {"unknown", "complete"}


def test_public_source_projection_exposes_canonical_citations_without_diagnostic_fields():
    from schemas.research import public_sources

    source = {"candidate": "Public Resource", "url": "https://example.org/resource", "title": "Public Resource",
              "quote": "Public Resource is available.", "price": None, "price_quote": "", "retrieved_at": NOW}
    assert public_sources([{**source, "raw_content": "PRIVATE RAW", "trace": "PRIVATE TRACE", "credentials": "PRIVATE KEY"}]) == [source]
    with pytest.raises(ValidationError):
        public_sources([{**source, "quote": "x" * 1201}])


@pytest.mark.parametrize("outcome", ["success", "failed", "revoked"])
def test_shared_research_sources_are_per_turn_and_failures_never_reuse_old_citations(monkeypatch, outcome):
    from coordinator.app.conversation import research_answer
    from coordinator.app.lifecycle import Lifecycle
    from coordinator.tests.test_conversation import view

    source = {"candidate": "Public Resource", "url": "https://example.org/resource", "title": "Public Resource",
              "quote": "Public Resource is available.", "price": None, "price_quote": "", "retrieved_at": NOW}
    old = {**source, "url": "https://example.org/older", "quote": "An earlier result."}
    current = view()
    current["group"]["request"].update(web_search=True, research={"sources": [old]})

    class DB:
        def collection(self, *args): return self
        def document(self, *args): return self
        async def get(self): return []

    class Model:
        db = DB()
        async def complete_json(self, messages, schema, *args):
            return SimpleNamespace(text=json.dumps({"values": {}, "context_edits": []}))

    async def authorized(*args, **kwargs):
        return outcome != "revoked"

    async def discover(*args):
        if outcome == "failed":
            raise SearchUnavailable("Simulated failure")
        return {"status": "complete", "choices": [], "sources": [source], "question": "", "errors": []}

    monkeypatch.setattr(Lifecycle, "research_authorized", authorized)
    monkeypatch.setattr("shared.web_search.discover_options", discover)
    reply, draft, sources = asyncio.run(research_answer(Model(), current, "a", "Check the public resource"))
    if outcome == "success":
        assert draft and sources == [source] and old not in sources
    else:
        assert draft is None and sources == []
    assert current["group"]["request"]["research"]["sources"] == [old]


def test_encoded_options_get_a_bounded_correction_instead_of_an_indexing_crash():
    class Search:
        async def search(self, query):
            return {"retrieved_at": NOW, "sources": [{"url": "https://example.org/place", "title": "Public Place", "content": "Public Place has shared tables."}]}
        async def extract(self, urls, allowed, *, query=None):
            raise SearchUnavailable("unavailable")
    calls = []
    async def model(messages, schema):
        if "query" in schema["properties"]:
            return {"query": "public shared tables Pasadena"}
        calls.append(copy.deepcopy(messages))
        return {"options": "[]" if len(calls) == 1 else [], "question": "Which area should change?"}
    result = asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Find shared tables", "area": "Pasadena"}}, model))
    assert len(calls) == 2 and result["choices"] == [] and result["status"] == "partial"


@pytest.mark.parametrize("through_chat", [False, True])
def test_changed_shared_criteria_are_reviewed_before_search(monkeypatch, through_chat):
    from coordinator.app.conversation import answer, research_answer
    from coordinator.tests.test_conversation import view, patch
    from types import SimpleNamespace
    current = view()
    current["membership_candidates"] = [{"id": "outside-group", "name": "PRIVATE-FRIEND"}]
    current["group"]["request"].update(web_search=True, research={"sources": []})
    before = copy.deepcopy(current)
    class Model:
        calls = 0

        async def complete_json(self, messages, schema, *args):
            self.calls += 1
            if "intent" not in schema["properties"]:
                assert "membership_candidates" not in json.loads(messages[1]["content"])
                assert "PRIVATE-FRIEND" not in messages[1]["content"]
            changed = copy.deepcopy(current["group"]["request"])
            changed["values"]["activity"] = "Databases"
            output = patch(changed)
            if "intent" in schema["properties"]:
                output.update(intent="change_request", search_requested=True)
            return SimpleNamespace(text=json.dumps(output))
    async def forbidden(*args):
        raise AssertionError("Unapplied research criteria reached the external tool")
    monkeypatch.setattr(Tavily, "search", forbidden)
    model = Model()
    reply, draft, sources = asyncio.run((answer if through_chat else research_answer)(model, current, "b", "Find resources for Databases instead"))[:3]
    assert draft["values"]["activity"] == "Databases" and "Review" in reply
    assert current == before
    assert model.calls == 1 and sources == []


def test_large_unicode_evidence_and_corrective_turn_fit_coordinator_input_limit():
    from coordinator.app.model_client import CoordinatorModel, DEFAULT_ROUTES
    class Search:
        async def search(self, query):
            sources = [{"url": f"https://example.org/{i}", "title": f"Cafe {i}",
                        "content": f"Cafe {i} " + "食事の情報 " * 1600} for i in range(5)]
            return {"retrieved_at": NOW, "sources": sources}
        async def extract(self, urls, allowed, *, query=None):
            return await self.search(query)
    calls = []
    async def model(messages, schema):
        if "query" in schema["properties"]:
            return {"query": "Mexican dinner Pasadena"}
        body = CoordinatorModel._body(DEFAULT_ROUTES.split(",")[0], messages, schema)
        assert len(json.dumps(body, ensure_ascii=False).encode()) < 32768
        calls.append(copy.deepcopy(messages))
        if len(calls) == 1:
            source = json.loads(messages[1]["content"])["sources"][0]
            return {"options": [{"name": "Cafe 0", "url": source["url"],
                     "passage_id": "not-retrieved", "price": None, "price_passage_id": None}], "question": ""}
        return {"options": [], "question": "Which area should change?"}
    result = asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Find places for dinner", "area": "Pasadena"}}, model))
    assert len(calls) == 2 and not result["choices"] and len(calls[1]) == 4


def test_supported_options_survive_a_passage_bound_to_another_source_without_reasking_the_activity():
    class Search:
        async def search(self, query):
            return {"retrieved_at": NOW, "sources": [{"url": "https://example.org/space", "title": "North Commons",
                "content": "North Commons has public outdoor tables."}, {"url": "https://example.org/library", "title": "River Library",
                "content": "River Library has study rooms."}]}
        async def extract(self, urls, allowed, *, query=None):
            return await self.search(query)
    calls = []
    async def model(messages, schema):
        if "query" in schema["properties"]:
            return {"query": "public outdoor tables"}
        calls.append(messages)
        sources = json.loads(messages[1]["content"])["sources"]
        source = sources[0]
        return {"options": [{"name": "River Library", "url": sources[1]["url"], "passage_id": source["passages"][-1]["id"],
                             "price": None, "price_passage_id": None},
                            {"name": "North Commons", "url": source["url"], "passage_id": source["passages"][-1]["id"],
                             "price": None, "price_passage_id": None}],
                "question": "Did you mean your own activity?"}
    result = asyncio.run(discover_options(Search(), DOMAIN, {"values": {"activity": "Make something outdoors"}}, model))
    assert result["choices"] == [{"value": "North Commons", "price": None}]
    assert result["sources"][0]["candidate"] == "North Commons"
    assert result["status"] == "partial" and result["errors"] and not result["question"]
    assert len(calls) == 1


@pytest.mark.parametrize("pending", [False, True])
def test_authorized_discovery_can_replace_required_choices_without_reasking_saved_area(monkeypatch, pending):
    from coordinator.app.conversation import research_answer
    from coordinator.tests.test_conversation import view, patch
    from types import SimpleNamespace
    current = view()
    current["group"].update(domain="plan", request_fields=DOMAIN["request_fields"])
    current["group"]["request"]["values"] = {"activity": "Dinner together", "earliest": "2030-12-01T18:00:00-08:00", "latest": "2030-12-01T22:00:00-08:00",
        "duration_minutes":120, "budget_cap_usd":20, "area":"Pasadena, California", "preferences":"Mexican",
        "options":[{"value":"El Portal", "price":18}]}
    current["group"]["request"].update(web_search=True, research={"sources": []})
    if pending:
        previous = copy.deepcopy(current["group"]["request"])
        previous.pop("research")
        previous["values"]["duration_minutes"] = 90
        previous.update(domain="plan", invitees=["b"])
        current["conversation"] = [{"role":"coordinator", "text":"A revised request is ready.",
            "request_draft":{"request":previous,"request_revision":1,"proposal_version":1}}]
    class Model:
        async def complete_json(self, messages, schema, *args):
            output = patch(json.loads(messages[1]["content"])["request_preview"])
            output["values"].update(preferences="Thai", options=None)
            output["clear_fields"] = ["options"]
            return SimpleNamespace(text=json.dumps(output))
    async def forbidden(*args):
        raise AssertionError("Changed criteria cannot dispatch before organizer apply")
    monkeypatch.setattr(Tavily,"search",forbidden)
    reply, draft, sources = asyncio.run(research_answer(Model(), current, "b", "Find Thai restaurants instead, still in Pasadena"))
    assert "Review" in reply and draft["values"]["area"] == "Pasadena, California"
    assert draft["values"]["preferences"] == "Thai" and not draft["values"].get("options")
    assert draft["web_search"] and draft["values"]["duration_minutes"] == (90 if pending else 120)
