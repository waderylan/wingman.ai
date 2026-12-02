"""A note update makes its ETag check inside the write: one request to save, one to read the note back."""

import json

import httpx
import pytest

from representative.tools.nextcloud import MissingRecord, NextcloudAccount, Notes, Stale


def notes_with(handler):
    notes = Notes(NextcloudAccount("http://nextcloud.test", "alice", "secret"))
    notes.http = httpx.Client(base_url="http://nextcloud.test", transport=httpx.MockTransport(handler))
    return notes


def nextcloud(stored: dict, requests: list):
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.headers.get("If-Match")))
        if request.method == "PUT":
            if request.headers["If-Match"] != f'"{stored["etag"]}"':
                return httpx.Response(412)
            stored.update(content=json.loads(request.read())["content"], etag="after")
        return httpx.Response(200, json={"id": 7, "title": "Food", "category": "", **stored})
    return handle


def test_an_update_with_the_owners_etag_makes_two_requests():
    stored, requests = {"content": "old", "etag": "before"}, []
    result = notes_with(nextcloud(stored, requests)).update(7, "new", "before")
    assert requests == [("PUT", '"before"'), ("GET", None)] and result["content"] == "new"


def test_an_update_with_an_old_etag_is_refused_and_changes_nothing():
    stored, requests = {"content": "old", "etag": "changed"}, []
    with pytest.raises(Stale):
        notes_with(nextcloud(stored, requests)).update(7, "new", "before")
    assert requests == [("PUT", '"before"')] and stored["content"] == "old"


def test_an_update_without_an_etag_reads_the_current_one_first():
    stored, requests = {"content": "old", "etag": "before"}, []
    notes_with(nextcloud(stored, requests)).update(7, "new")
    assert [method for method, _ in requests] == ["GET", "PUT", "GET"]


def test_updating_a_missing_note_says_so():
    with pytest.raises(MissingRecord):
        notes_with(lambda request: httpx.Response(404)).update(7, "new", "before")
