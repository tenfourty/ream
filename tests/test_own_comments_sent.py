"""Held comments are sent by the person who wrote them and by nobody else: their verdict, their
switch to live, or their own press. What another person still holds stays theirs, unsent, with the
reason on the page, and no agent hears of it."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ream import comments, decisions, holds, people, review, store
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
WHERE = {"jeremy": (ROTATE, "Rotate"), "ann": (EMAIL, "Email")}
READERS = ("jeremy", "ann")


def _write(db, page, who, body, **kw):
    return comments.add(
        db, artifact_id=page.id, author_kind="human", author=who, body=body, **kw
    )


def _page(db, *, writers=READERS, addressed_to=None, mode="held"):
    made = store.publish(db, "seat", "Plan", PAGE, agents_can_read=True)
    page = SimpleNamespace(id=made.id, roots={})
    page.review = decisions.ask_review(db, agent="seat", artifact_id=page.id, mode=mode)
    if addressed_to:
        with db.connect() as conn:
            conn.execute(
                "update decision set addressed_to = %s where id = %s",
                (addressed_to, page.review.id),
            )
    for who in writers:
        anchor, quote = WHERE[who]
        page.roots[who] = _write(db, page, who, WORDS[who], anchor=anchor, quote=quote)
        assert page.roots[who].held
    return page


def _held(db, page):
    """Whose comments on the page are not sent."""
    with db.connect() as conn:
        rows = conn.execute(
            "select distinct author from comment where artifact_id = %s and held",
            (page.id,),
        ).fetchall()
    return {r[0] for r in rows}


def _agent_hears(db, page):
    """Everything the page's agent and one that watches the page can read of it."""
    listed = comments.list_for_artifact(db, page.id, include_resolved=True)
    listed += comments.list_for_agent(db, "seat", include_resolved=True)
    with db.connect() as conn:
        told = conn.execute("select summary, note, ref_id from event").fetchall()
    return repr(listed) + repr(told)


def _client(db, who, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    app = create_gallery_app(db=db)
    if who == "ann":
        app.dependency_overrides[people.current] = lambda: ANN
    return TestClient(app)


def _by_page(db, page, who, letter="a"):
    decisions.answer(db, page.review.id, letter=letter, by=who)


def _by_relay(db, page, _who, letter="a"):
    decisions.record_elsewhere(
        db,
        page.review.id,
        letter=letter,
        note="",
        source="terminal",
        recorded_by="seat",
    )


def _by_live(db, page, who):
    holds.set_review_mode(db, page.review.id, "live", who)


@pytest.mark.parametrize("who", READERS)
@pytest.mark.parametrize("act", (_by_page, _by_relay, _by_live))
def test_only_the_persons_own_are_sent(db, who, act):
    page = _page(db, addressed_to=who)
    other = "ann" if who == "jeremy" else "jeremy"
    act(db, page, who)
    assert _held(db, page) == {other}
    heard = _agent_hears(db, page)
    assert WORDS[who] in heard
    assert WORDS[other] not in heard and page.roots[other].id not in heard


@pytest.mark.parametrize("act", (_by_page, _by_relay))
def test_the_message_of_the_verdict_carries_only_what_was_sent(db, act):
    page = _page(db)
    act(db, page, "jeremy", "b")
    message, data = review.render(db, page.review.id, agent="seat")
    assert "He left 1 mark:" in message and WORDS["jeremy"] in message
    assert WORDS["ann"] not in message + repr(data)


@pytest.mark.parametrize("act", (_by_page, _by_relay))
@pytest.mark.parametrize(
    ("writers", "letter"), [(("ann",), "a"), (("jeremy",), "b"), (READERS, "b")]
)
def test_approved_has_notes_only_through_the_persons_own(db, act, writers, letter):
    page = _page(db, writers=writers)
    act(db, page, "jeremy")
    assert decisions.get_owned(db, "seat", page.review.id).answer == letter


def _close(db, page):
    decisions.close(db, "seat", page.review.id)


def _archive(db, page):
    store.set_archived(db, page.id, True, agent=None)


def _bin(db, page):
    store.set_deleted(db, page.id, True, agent=None)


@pytest.mark.parametrize("who", READERS)
@pytest.mark.parametrize("end", (_close, _archive, _bin))
def test_a_review_nobody_answers_sends_those_of_the_person_it_was_for(db, who, end):
    page = _page(db, addressed_to=who)
    end(db, page)
    assert _held(db, page) == {"ann" if who == "jeremy" else "jeremy"}


def test_the_writer_sends_the_rest(db, monkeypatch):
    page = _page(db)
    _by_page(db, page, "jeremy")
    client = _client(db, "ann", monkeypatch)
    sent = client.post(
        f"/a/{page.id}/comments/send", headers=SAME, follow_redirects=False
    )
    assert (sent.status_code, sent.headers["location"]) == (
        303,
        f"/a/{page.id}#comments",
    )
    assert _held(db, page) == set()
    with db.connect() as conn:
        told = conn.execute(
            "select actor, agent from event where kind = 'comment_added' and ref_id = %s",
            (page.roots["ann"].id,),
        ).fetchall()
    assert told == [("ann", "seat")], "the agent hears it as any comment, once"
    assert "cunsent" not in _body(client, page)


def test_a_press_sends_nobody_elses(db, monkeypatch):
    page = _page(db)
    _client(db, "ann", monkeypatch).post(f"/a/{page.id}/comments/send", headers=SAME)
    assert _held(db, page) == {"jeremy"}
    # Pressed again, or with nothing held: nothing happens.
    assert holds.send(db, page.id, "ann") == 0


def test_sending_needs_the_page_and_its_own_origin(db, monkeypatch):
    page = _page(db)
    client = _client(db, "ann", monkeypatch)
    assert client.post(f"/a/{page.id}/comments/send").status_code == 403
    store.set_agents_can_read(db, page.id, False, agent=None)
    closed = client.post(f"/a/{page.id}/comments/send", headers=SAME)
    missing = client.post("/a/nosuchpage00/comments/send", headers=SAME)
    assert (closed.status_code, closed.text) == (404, missing.text)
    assert _held(db, page) == set(READERS)


def test_a_reply_in_an_unsent_thread_is_unsent_after_the_review(db):
    page = _page(db)
    _by_page(db, page, "jeremy")
    more = _write(db, page, "ann", "and this", thread_root=page.roots["ann"].id)
    assert more.held and more.id not in _agent_hears(db, page)
    assert holds.send(db, page.id, "ann") == 2
    # A new comment on a page with no open review is sent as it is written.
    assert not _write(db, page, "ann", "a new one").held


def _body(client, page):
    return client.get(f"/a/{page.id}").text.partition('<aside class="cpanel"')[2]


WHY = {
    "theirs": "The review on this page is somebody else\u2019s",
    "ended": "The review ended before you sent them.",
    "live": "The review now sends comments as they are written",
}


@pytest.mark.parametrize("why", WHY)
def test_the_page_says_why_they_are_unsent(db, monkeypatch, why):
    page = _page(db)
    {"theirs": lambda *_: None, "ended": _by_page, "live": _by_live}[why](
        db, page, "jeremy"
    )
    client = _client(db, "ann", monkeypatch)
    for body in (
        _body(client, page),
        client.get(f"/a/{page.id}/comments-live").json()["panel"],
    ):
        assert "1 comment of yours is not sent." in body and WHY[why] in body
        assert f'action="/a/{page.id}/comments/send"' in body
        assert '<span class="htag">not sent</span>' in body
        assert '<p class="cstate">Not sent yet</p>' in body
        assert f'action="/c/{page.roots["ann"].id}/delete"' in body
    # The other person's page says nothing of it.
    monkeypatch.undo()
    his = _body(_client(db, "jeremy", monkeypatch), page)
    assert "cunsent" not in his and "Not sent yet" not in his
    assert WORDS["ann"] not in his


def test_a_persons_own_review_needs_no_note(db, monkeypatch):
    page = _page(db, writers=("jeremy",))
    body = _body(_client(db, "jeremy", monkeypatch), page)
    assert "cunsent" not in body
    assert '<span class="htag">held</span>' in body and "With the agent" in body


def test_the_open_page_hears_that_the_review_is_over(db):
    page = _page(db)
    before = comments.signature(db, page.id, unsent_of="ann")
    _by_page(db, page, "jeremy")
    assert comments.signature(db, page.id, unsent_of="ann") != before


def test_an_unsent_comment_can_be_deleted_after_the_review(db, monkeypatch):
    page = _page(db)
    _by_page(db, page, "jeremy")
    client = _client(db, "ann", monkeypatch)
    root = page.roots["ann"].id
    assert client.post(f"/c/{root}/delete", headers=SAME).status_code == 200
    body = _body(client, page)
    assert WORDS["ann"] not in body and "cunsent" not in body
    assert root not in _agent_hears(db, page)
