"""Explicit retries recover rejected creates without duplicating uncertain or saved notes."""

from concurrent.futures import ThreadPoolExecutor
import json

import httpx
from langgraph.checkpoint.memory import InMemorySaver

from representative.agent.owner_writes import OwnerWrites
from representative.tools.nextcloud import NextcloudAccount, Notes


def source(statuses):
    records, posts = {}, []

    def handle(request):
        if request.method == "POST":
            posts.append(1)
            status = statuses.pop(0) if statuses else 200
            if status != 200:
                return httpx.Response(status)
            body = json.loads(request.read())
            note = {"id": len(records) + 1, "etag": "saved", **body}
            records[note["id"]] = note
            return httpx.Response(200, json=note)
        if request.url.path.endswith("/notes"):
            return httpx.Response(200, json=list(records.values()))
        return httpx.Response(200, json=records[int(request.url.path.rsplit("/", 1)[1])])

    notes = Notes(NextcloudAccount("https://nextcloud.invalid", "simulated", "simulated-key"))
    notes.http = httpx.Client(base_url="https://nextcloud.invalid", transport=httpx.MockTransport(handle))
    return notes, records, posts


def writer(path, notes):
    return OwnerWrites(None, notes, path / "preferences.json", {}, None, InMemorySaver())


def test_quota_rejection_survives_restart_then_same_id_retry_saves_once(tmp_path):
    notes, records, posts = source([507, 200])
    first = writer(tmp_path, notes).create_note("Food", "Quiet table", "same-id")
    assert not first["saved"] and first["retryable"] and not first.get("pending_outcome")
    assert "507" in first["error"]
    restarted = writer(tmp_path, notes)
    saved = restarted.create_note("Food", "Quiet table", "same-id")
    assert saved["saved"] and len(posts) == 2 and len(records) == 1
    assert restarted.create_note("Food", "Quiet table", "same-id") == saved
    assert len(posts) == 2


def test_overlapping_same_id_retries_after_rejection_send_one_create(tmp_path):
    notes, records, posts = source([507, 200])
    writes = writer(tmp_path, notes)
    writes.create_note("Food", "Quiet table", "same-id")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: writes.create_note("Food", "Quiet table", "same-id"), range(2)))
    assert all(result["saved"] for result in results)
    assert len(posts) == 2 and len(records) == 1


def test_unknown_send_is_reconciled_without_sending_another_create(tmp_path):
    notes, records, posts = source([])

    def uncertain(*args):
        posts.append(1)
        from representative.tools.nextcloud import WriteError
        raise WriteError("The send outcome is unknown")

    notes.create = uncertain
    first = writer(tmp_path, notes).create_note("Food", "Quiet table", "same-id")
    assert first["pending_outcome"]
    assert writer(tmp_path, notes).create_note("Food", "Quiet table", "same-id")["pending_outcome"]
    assert len(posts) == 1 and records == {}
