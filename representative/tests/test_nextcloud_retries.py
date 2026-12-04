"""A write answered with a busy database is sent again only while Nextcloud does not hold it, and at most three times."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from representative.tools import nextcloud
from representative.tools.nextcloud import CalendarWriter, NextcloudAccount, Notes, WriteError, single_event

ACCOUNT = NextcloudAccount("http://nextcloud.test", "alice", "secret")
START = datetime(2030, 1, 11, 18, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    slept = []
    monkeypatch.setattr(nextcloud, "sleep", slept.append)
    return slept


def calendar(answers: list, commit_busy: bool):
    """A calendar whose PUTs answer from `answers`; a busy answer saves the event only when `commit_busy`."""
    stored, puts = {}, []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            found = stored.get(request.url.path)
            return httpx.Response(200, content=found) if found else httpx.Response(404)
        puts.append(request.url.path)
        status = answers.pop(0) if answers else 201
        if status == 201 or commit_busy:
            stored[request.url.path] = request.read()
        return httpx.Response(status)

    writer = CalendarWriter(ACCOUNT)
    writer.http = httpx.Client(base_url=ACCOUNT.url, transport=httpx.MockTransport(handle))
    return writer, stored, puts


def test_a_busy_answer_that_saved_nothing_is_sent_again_and_saved_once(waits):
    writer, stored, puts = calendar([500], commit_busy=False)
    result = writer.create(single_event("haircut", "Haircut", START, START + timedelta(hours=1), True))
    assert result["summary"] == "Haircut" and len(puts) == 2 and len(stored) == 1 and waits == [1.0]


def test_a_busy_answer_that_saved_the_event_is_not_sent_again(waits):
    writer, stored, puts = calendar([500], commit_busy=True)
    result = writer.create(single_event("haircut", "Haircut", START, START + timedelta(hours=1), True))
    assert result["summary"] == "Haircut" and len(puts) == 1 and len(stored) == 1 and waits == []


def test_a_failed_precondition_is_not_sent_again(waits):
    writer, _, puts = calendar([412], commit_busy=False)
    with pytest.raises(WriteError, match="does not hold"):
        writer.create(single_event("haircut", "Haircut", START, START + timedelta(hours=1), True))
    assert len(puts) == 1 and waits == []


def notes(handler):
    source = Notes(ACCOUNT)
    source.http = httpx.Client(base_url=ACCOUNT.url, transport=httpx.MockTransport(handler))
    return source


def test_a_note_create_that_saved_before_a_busy_answer_is_not_duplicated():
    saved, posts = {3: "older"}, []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts.append(1)
            saved[len(saved) + 3] = json.loads(request.read())["content"]
            return httpx.Response(500)
        if request.url.path.endswith("/notes"):
            return httpx.Response(200, json=[{"id": i, "title": "Food"} for i in saved])
        note_id = int(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json={"id": note_id, "title": "Food", "category": "", "content": saved[note_id],
                                         "etag": "e"})

    result = notes(handle).create("Food", "No shellfish")
    assert posts == [1] and result["id"] == 4 and list(saved.values()) == ["older", "No shellfish"]


def test_a_database_that_stays_busy_is_tried_three_times_then_refused(waits):
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request.method)
        if request.method == "PUT":
            return httpx.Response(500)
        return httpx.Response(200, json={"id": 7, "title": "Food", "category": "", "content": "old", "etag": "before"})

    with pytest.raises(WriteError, match="HTTP 500"):
        notes(handle).update(7, "new", "before")
    assert requests == ["PUT", "GET"] * 3 and waits == [1.0, 3.0]
