import asyncio

import pytest

from representative.agent.conversation_state import ConversationState
from representative.tests.test_owner_chat import DOMAINS, Profile, RecordingNotifier, writes, prefs
from representative.agent.owner_chat import OwnerChat
from representative.models.client import Completion, ToolCall
from representative.agent.owner_writes import OwnerWrites
from representative.agent.private_evidence import PrivateEvidence
from langgraph.checkpoint.memory import InMemorySaver


class Notes:
    def __init__(self):
        self.records = {1: {"id": 1, "title": "Dinner", "content": "Quiet table", "etag": "one"}}
        self.creates = self.updates = 0

    def list(self):
        return list(self.records.values())

    def get(self, identity):
        return self.records[identity].copy()

    def find(self, identity):
        return self.records.get(identity)

    def create(self, title, content):
        self.creates += 1
        self.records[2] = {"id": 2, "title": title, "content": content, "etag": "two"}
        return self.get(2)

    def update(self, identity, content, etag):
        self.updates += 1
        assert self.records[identity]["etag"] == etag
        self.records[identity].update(content=content, etag="changed")
        return self.get(identity)


def writer(tmp_path, notes):
    return OwnerWrites(None, notes, tmp_path / "preferences.json", DOMAINS, RecordingNotifier(), InMemorySaver())


@pytest.mark.parametrize("action", ["create", "update"])
def test_source_write_before_result_persistence_reconciles_without_duplicate(tmp_path, action):
    notes = Notes()
    first = writer(tmp_path, notes)
    def crash(*_):
        raise SystemExit("process interrupted after source accepted the write")
    first.operations.complete_operation = crash
    def apply(target):
        return (target.create_note("Dinner", "Quiet table", "operation") if action == "create" else
                target.update_note(1, "Quiet table outside", "one", "operation"))
    with pytest.raises(SystemExit):
        apply(first)
    recovered = apply(writer(tmp_path, notes))
    assert recovered["saved"]
    assert (notes.creates, notes.updates) == ((1, 0) if action == "create" else (0, 1))
    if action == "create":
        assert recovered["record"]["id"] == 2


def test_pending_turn_retains_its_input_atomically_and_rejects_identifier_reuse(tmp_path):
    state = ConversationState(tmp_path / "turns.sqlite")
    assert state.begin("message", "Add an eye exam") == (True, None)
    restarted = ConversationState(state.path)
    assert restarted.turn_text("message") == "Add an eye exam"
    with pytest.raises(ValueError):
        restarted.begin("message", "Delete the eye exam")


def test_owner_judgment_reuse_requires_the_same_terms_and_source_inputs(tmp_path):
    evidence = PrivateEvidence(tmp_path / "evidence.sqlite")
    request = {"group_id": "group", "proposal_id": "v1", "terms": {"format": "video_call"}}
    question = evidence.ask(request, "Does this format work?", "format", "first-inputs")
    evidence.answer(question["id"], "Yes")
    assert evidence.answers(request, "first-inputs")[0]["answer"] == "Yes"
    assert evidence.answers(request, "changed-inputs") == []
    current = evidence.ask({**request, "proposal_id": "v2"}, "Does this format work?", "format", "changed-inputs")
    assert current["id"] != question["id"] and current["status"] == "pending"
    assert current["proposal_id"] == "v2"


def test_a_status_question_cannot_invoke_owner_write_tools(prefs, tmp_path):
    class Model:
        count = 0
        async def complete(self, messages, tools):
            self.count += 1
            if self.count == 1:
                calls = [ToolCall("route", "route_owner_message", {"intent": "personal", "group_ids": [], "access": "read"})]
            elif self.count == 2:
                assert not {"set_rule", "create_event", "update_note"} & {t["function"]["name"] for t in tools}
                calls = [ToolCall("bad", "set_rule", {}), ToolCall("read", "get_rules", {})]
            else:
                return Completion("Your stored limit is unchanged.", [], "stop", "test", "test", {}, 0)
            return Completion("", calls, "tool_calls", "test", "test", {}, 0)
    class Coordinator:
        async def home(self):
            return {"groups": []}
    before = prefs.read_bytes()
    chat = OwnerChat(Profile(), writes(prefs), Model(), tmp_path / "chat.jsonl")
    chat.coordinator = Coordinator()
    result = asyncio.run(chat.reply("What's my dinner limit now?", "read-message"))
    assert not result["changes"] and prefs.read_bytes() == before
    assert not asyncio.run(chat.writes.pending_confirmations())


def test_router_failure_stays_read_only_even_when_text_mentions_a_rule(prefs, tmp_path):
    class Model:
        calls = 0
        async def complete(self, messages, tools):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("router unavailable")
            assert not {"set_rule", "remove_rule", "create_note"} & {t["function"]["name"] for t in tools}
            return Completion("Your rules remain unchanged.", [], "stop", "test", "test", {}, 0)
    class Coordinator:
        async def home(self):
            return {"groups": []}
    before = prefs.read_bytes()
    chat = OwnerChat(Profile(), writes(prefs), Model(), tmp_path / "chat.jsonl")
    chat.coordinator = Coordinator()
    result = asyncio.run(chat.reply("Show me whether I always prefer quiet dinner", "failed-route"))
    assert not result["changes"] and prefs.read_bytes() == before


def test_note_delete_uses_file_etag_and_preserves_concurrent_content():
    import httpx
    from representative.tools.nextcloud import NextcloudAccount, Notes as SourceNotes, Stale
    notes = SourceNotes(NextcloudAccount("http://source", "alice", "simulated"))
    def rest(request):
        if request.url.path.endswith("settings"):
            return httpx.Response(200, json={"notesPath": "Notes"})
        assert request.method == "GET"
        return httpx.Response(200, json={"id": 1, "title": "Plan", "content": "seen", "category": "", "etag": "seen"})
    deleted = []
    def dav(request):
        if request.method == "PROPFIND":
            return httpx.Response(207, text='<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:response><d:href>/remote.php/dav/files/alice/Notes/Plan.md</d:href><d:propstat><d:prop><d:getetag>file-seen</d:getetag><oc:fileid>1</oc:fileid></d:prop></d:propstat></d:response></d:multistatus>')
        assert request.method == "DELETE" and request.headers["If-Match"] == '"file-seen"'
        deleted.append(request.url.path)
        return httpx.Response(412)
    notes.http = httpx.Client(base_url="http://source", transport=httpx.MockTransport(rest))
    notes.dav = httpx.Client(base_url="http://source", transport=httpx.MockTransport(dav))
    with pytest.raises(Stale):
        notes.delete(1, "seen")
    assert deleted == ["/remote.php/dav/files/alice/Notes/Plan.md"]
