import asyncio
import json
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from representative.agent.owner_writes import OwnerWrites
from representative.tools import preferences


def test_rule_results_keep_the_validated_id_and_scope_after_confirmation(tmp_path):
    root = Path(__file__).resolve().parents[2]
    from schemas.proposals import domains as load_domains
    domains = load_domains()
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({"revision": 1, "preferences": []}))
    writes = OwnerWrites(None, None, path, domains, None, InMemorySaver())
    rule = {"id": "dinner-budget", "kind": "soft", "text": "At most $25 per person.",
            "domain": "plan", "scope": "Dinners", "field": "cost_per_person_usd", "op": "<=", "value": 25}

    soft = writes.set_rule(rule, 1)
    assert soft["saved"]
    assert (soft["record"]["id"], soft["record"]["scope"]) == (rule["id"], rule["scope"])

    async def confirm():
        pending = writes.set_rule({**rule, "kind": "hard"}, 2)
        assert pending["pending"]
        thread = await writes.ask(pending)
        result = await writes.resolve(thread, "confirm")
        stored = preferences.current(preferences.load(path), rule["id"])
        assert result["saved"] and stored["kind"] == "hard"
        assert (result["record"]["id"], result["record"]["domain"]) == (stored["id"], stored["domain"])
        replayed = writes._apply_confirmed(pending["confirm"])
        assert replayed["record"] == result["record"]

    asyncio.run(confirm())
