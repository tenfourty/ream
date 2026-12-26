"""A comment that is not sent yet (made while a page's review holds comments back) is its writer's
alone: a page, its source, the live updates, the list over all pages and the marks handed to the
frame name it to the person who wrote it, and to no other reader until it is sent."""

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ream import comments, decisions, holds, people, store
from ream.app import create_gallery_app

PAGE = (
    "<!doctype html><title>Plan</title>"
    "<p>Rotate the keys every 90 days.</p><p>Email the team when done.</p>"
)
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
ROTATE = {"kind": "range", "path": "/p[1]", "start": 0, "end": 6}
EMAIL = {"kind": "range", "path": "/p[2]", "start": 0, "end": 5}
ANN = people.Person(id="ann", name="Ann", is_owner=False)
WORDS = {"jeremy": "MORNINGWORDS", "ann": "EVENINGWORDS"}
QUOTES = {"jeremy": "Rotate", "ann": "Email"}


@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return create_gallery_app(db=db)


def _write(db, page, author, body, **kw):
    kind = "agent" if author == "seat" else "human"
    if kind == "agent":
        kw["agent"] = author
    return comments.add(
        db, artifact_id=page.id, author_kind=kind, author=author, body=body, **kw
    )


@pytest.fixture()
def page(db):
    """A page under a held review: a sent thread, and one unsent comment of each reader's, with
    an unsent reply of each in the sent thread."""
    made = store.publish(db, "seat", "Plan", PAGE, agents_can_read=True)
    page = SimpleNamespace(id=made.id, roots={}, replies={})
    page.sent = _write(db, page, "seat", "SENTTHREAD")
    page.review = decisions.ask_review(
        db, agent="seat", artifact_id=page.id, mode="held"
    )
    for who, anchor in (("jeremy", ROTATE), ("ann", EMAIL)):
        root = _write(db, page, who, WORDS[who], anchor=anchor, quote=QUOTES[who])
        reply = _write(db, page, who, f"{WORDS[who]} too", thread_root=page.sent.id)
        assert root.held and reply.held
        page.roots[who], page.replies[who] = root, reply
    return page


READERS = ("jeremy", "ann")


def _client(app, who):
    app.dependency_overrides.clear()
    if who == "ann":
        app.dependency_overrides[people.current] = lambda: ANN
    return TestClient(app)


def _other(who):
    return "ann" if who == "jeremy" else "jeremy"


def _only_own(text, page, who):
    other = _other(who)
    assert WORDS[who] in text
    assert "SENTTHREAD" in text
    assert WORDS[other] not in text
    assert page.roots[other].id not in text
    assert page.replies[other].id not in text


@pytest.mark.parametrize("who", READERS)
def test_the_page_and_its_source_name_only_the_readers_own(app, page, who):
    html = _client(app, who).get(f"/a/{page.id}").text
    _only_own(html, page, who)
    marks = json.loads(
        re.search(r'id="artifact-marks"[^>]*>(.*?)</script>', html, re.DOTALL)[1]
    )
    assert [m["quote"] for m in marks] == [QUOTES[who]]


@pytest.mark.parametrize("who", READERS)
@pytest.mark.parametrize("scope", ("this", "all"))
@pytest.mark.parametrize("path", ("comments-live?", "live?csig=&"))
def test_the_live_updates_name_only_the_readers_own(app, page, who, scope, path):
    got = _client(app, who).get(f"/a/{page.id}/{path}comments={scope}").json()
    _only_own(got["panel"], page, who)
    assert [m["quote"] for m in got["marks"]] == [QUOTES[who]]
    assert got["open"] == 2, "the sent thread and the reader's own"


@pytest.mark.parametrize("who", READERS)
def test_the_list_over_all_pages_names_only_the_readers_own(app, page, who):
    _only_own(_client(app, who).get(f"/a/{page.id}?comments=all").text, page, who)


@pytest.mark.parametrize("who", READERS)
def test_the_answer_to_a_post_names_only_the_readers_own(app, page, who):
    got = _client(app, who).post(
        f"/c/{page.id}",
        data={"body": "one more", "thread_root": page.sent.id},
        headers={**SAME, "accept": "application/json"},
    )
    assert got.status_code == 201
    _only_own(got.json()["html"], page, who)
    assert [m["quote"] for m in got.json()["marks"]] == [QUOTES[who]]


def test_the_token_of_the_live_updates_moves_only_for_what_the_reader_sees(db, page):
    mine = comments.signature(db, page.id, unsent_of="jeremy")
    hers = comments.signature(db, page.id, unsent_of="ann")
    _write(db, page, "ann", "another")
    assert comments.signature(db, page.id, unsent_of="jeremy") == mine
    assert comments.signature(db, page.id, unsent_of="ann") != hers


@pytest.mark.parametrize("who", READERS)
def test_the_review_card_counts_the_readers_own(app, db, page, who):
    _write(db, page, "ann", "a second one", anchor=ROTATE, quote="Rotate")
    count = {"jeremy": 1, "ann": 2}[who]
    assert holds.held_count(db, page.id, who) == count


@pytest.mark.parametrize("who", READERS)
def test_an_unsent_thread_is_no_thread_to_another_reader(app, db, page, who):
    client, other = _client(app, who), page.roots[_other(who)]
    reply = client.post(
        f"/c/{page.id}", data={"body": "hi", "thread_root": other.id}, headers=SAME
    )
    unknown = client.post(
        f"/c/{page.id}",
        data={"body": "hi", "thread_root": "nothread0000"},
        headers=SAME,
    )
    assert (reply.status_code, reply.text) == (unknown.status_code, unknown.text)
    assert reply.status_code >= 400
    for verb in ("resolve", "reopen", "delete", "restore"):
        got = client.post(f"/c/{other.id}/{verb}", headers=SAME)
        missing = client.post(f"/c/nocomment000/{verb}", headers=SAME)
        assert got.status_code == 404
        assert (got.status_code, got.text) == (missing.status_code, missing.text), verb
    # Their own is theirs to answer and to resolve.
    own = page.roots[who]
    assert (
        client.post(
            f"/c/{page.id}",
            data={"body": "and", "thread_root": own.id},
            headers=SAME,
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.post(
            f"/c/{own.id}/resolve", headers=SAME, follow_redirects=False
        ).status_code
        == 303
    )


def test_sent_comments_are_everybodys(app, db, page):
    for who in READERS:
        assert holds.send(db, page.id, who) == 2
    for who in READERS:
        html = _client(app, who).get(f"/a/{page.id}").text
        assert all(words in html for words in WORDS.values())


def test_a_listing_that_names_no_reader_holds_nothing_unsent(db, page):
    rows = comments.list_for_artifact(db, page.id, include_resolved=True)
    rows += [
        r for g in comments.across_pages(db, include_resolved=True) for r in g.rows
    ]
    assert rows and not any(r.held for r in rows)
    assert comments.marks_for_page(db, page.id) == []
