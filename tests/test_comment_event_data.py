"""What the event of a comment says about it (`comment_added`, `comment_edited`,
`comment_restored`): who wrote it, the passage it is about and its thread. The writer's id is there
only when they were signed in to Ream themselves for that request, as `answered_by.id` is. The words
are cut before they could make the event too large for a webhook to send."""

import json
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from test_app_comment_sinks import CLAUDE_AI, emitted  # noqa: F401 -- fixture
from test_gallery_sign_in import ORIGIN, SAME, signed_in, web  # noqa: F401 -- fixtures
from test_oidc import provider  # noqa: F401 -- fixture

from ream import comments, decisions, events, holds, mcp_apps, sinks, store, webhook
from ream.app import create_app

PAGE = "<!doctype html><title>Plan</title><p>We paint on Friday.</p>"
RANGE = {"kind": "range", "path": "/p[1]", "start": 0, "end": 8}
KINDS = ("comment_added", "comment_edited", "comment_restored")


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "Plan", PAGE).id


@pytest.fixture()
def by_link(db, monkeypatch):
    """The gallery with sign-in off: whoever has the link counts as the owner."""
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", ORIGIN)
    return TestClient(create_app(db), base_url=ORIGIN, follow_redirects=False)


@pytest.fixture()
def mine(web, provider):
    signed_in(web, provider)
    return web


def _heard(seen, kind=None):
    return [e for e in seen if e.kind in ((kind,) if kind else KINDS)]


def _write(http, page, body="Not on Friday", *, says=None, **form):
    got = http.post(
        f"/c/{page}", data={"body": body, **form}, headers=SAME | (says or {})
    )
    assert got.status_code == 303, got.text


def _press(http, path, **form):
    got = http.post(path, data=form, headers=SAME)
    assert got.status_code in (200, 303), got.text


def _on_a_passage(quote="We paint"):
    return {"anchor": json.dumps(RANGE), "quote": quote}


def _write_edit_restore(http, page, seen, **form):
    """One comment written, changed, deleted and restored; its three events."""
    _write(http, page, **form)
    cid = _heard(seen)[0].ref_id
    _press(http, f"/c/{cid}/edit", body="Not on Monday")
    _press(http, f"/c/{cid}/delete")
    _press(http, f"/c/{cid}/restore")
    heard = _heard(seen)
    assert [e.kind for e in heard] == list(KINDS)
    assert {e.ref_id for e in heard} == {cid}
    return heard


def test_a_signed_in_persons_comment_carries_their_id(mine, page, emitted):
    for event in _write_edit_restore(mine, page, emitted, **_on_a_passage()):
        assert event.data == {
            "title": "Plan",
            "nudge_note": "",
            "author_id": "jeremy",
            "author_kind": "human",
            "quote": "We paint",
        }, event.kind


def test_a_person_by_link_without_sign_in_has_no_id(by_link, page, emitted):
    says = {"Remote-User": "jeremy", "X-Forwarded-User": "jeremy"}
    form = {"author_id": "jeremy", "person_id": "jeremy", "says": says}
    for event in _write_edit_restore(by_link, page, emitted, **form):
        assert event.actor == "jeremy" and event.data["author_kind"] == "human"
        assert "author_id" not in event.data, event.kind


def test_an_agents_comment_says_agent_and_has_no_id(db, page, emitted):
    who = {"author_kind": "agent", "author": "other"}
    row = comments.add(
        db, artifact_id=page, body="Look here", person_id="jeremy", **who
    )
    comments.edit(db, row.id, "Look there", person_id="jeremy", **who)
    comments.delete(db, row.id, **who)
    comments.restore(db, row.id, person_id="jeremy", **who)
    heard = _heard(emitted)
    assert [e.kind for e in heard] == list(KINDS)
    for event in heard:
        assert event.data["author_kind"] == "agent"
        assert "author_id" not in event.data, event.kind


def test_a_reply_names_the_first_comment_of_its_thread(mine, page, emitted):
    _write(mine, page, **_on_a_passage())
    (first,) = _heard(emitted)
    assert "thread_root" not in first.data
    emitted.clear()
    for event in _write_edit_restore(mine, page, emitted, thread_root=first.ref_id):
        assert event.data["thread_root"] == first.ref_id != event.ref_id
        assert event.data["quote"] == "We paint", "the passage its thread hangs on"


def test_an_agent_in_a_questions_thread_gets_the_same_data(db, mine, page, emitted):
    asked = decisions.ask(
        db,
        agent="seat",
        artifact_id=page,
        question="Which day?",
        options=[
            {"letter": "a", "label": "Friday"},
            {"letter": "b", "label": "Monday"},
        ],
    )
    decisions.answer(db, asked.id, letter="a", by="jeremy")
    root = comments.add(
        db,
        artifact_id=page,
        author_kind="human",
        author="jeremy",
        body="Why Friday?",
        anchor={"kind": "decision", "decision_id": asked.id},
    )
    comments.add(
        db,
        artifact_id=page,
        author_kind="agent",
        author="other",
        body="It is dry",
        thread_root=root.id,
    )
    emitted.clear()
    _write(mine, page, "Good", thread_root=root.id)
    heard = {e.agent: e.data for e in _heard(emitted, "comment_added")}
    assert set(heard) == {"seat", "other"}
    assert heard["seat"] == heard["other"]
    assert heard["other"]["author_id"] == "jeremy"
    assert heard["other"]["thread_root"] == root.id


def test_a_comment_on_the_whole_page_has_an_empty_quote(mine, page, emitted):
    # A form that sends a quote and no place for it is still about the whole page.
    for event in _write_edit_restore(mine, page, emitted, quote="We paint"):
        assert event.data["quote"] == "", event.kind


def test_a_long_quote_is_cut_at_500_characters(db, page, emitted):
    who = {"author_kind": "human", "author": "jeremy"}
    quote = "é" * 500 + "x" * 100
    row = comments.add(
        db, artifact_id=page, body="No", anchor=RANGE, quote=quote, **who
    )
    comments.edit(db, row.id, "Yes", **who)
    comments.delete(db, row.id, **who)
    comments.restore(db, row.id, **who)
    assert [e.data["quote"] for e in _heard(emitted)] == ["é" * 500] * 3


def test_a_restored_comment_comes_with_its_words(mine, db, page, emitted):
    restored = _write_edit_restore(mine, page, emitted)[-1]
    assert restored.note == "Not on Monday" and restored.summary == "restored a comment"
    row = events.list_for_agent(db, "seat")[-1]
    assert (row.kind, row.note) == ("comment_restored", "Not on Monday")


def test_an_apps_restored_comment_goes_out_without_its_words(db, page, emitted):
    app = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai").agent
    who = {"author_kind": "agent", "author": app}
    row = comments.add(db, artifact_id=page, body="APP-WORDS", **who)
    comments.delete(db, row.id, **who)
    comments.restore(db, row.id, **who)
    (event,) = _heard(emitted, "comment_restored")
    assert "APP-WORDS" in event.note
    doc = webhook.wire_event(event)
    assert "APP-WORDS" not in json.dumps(doc)
    assert doc["data"] == {"title": "Plan", events.APP_WORDS: True}


# -- who edited --------------------------------------------------------------------------------


def _waiting_edit(db, http, page, seen):
    """A sent comment whose new words wait for the review's verdict; the review's id."""
    _write(http, page)
    review = decisions.ask_review(db, agent="seat", artifact_id=page, mode="held")
    _press(http, f"/c/{_heard(seen)[0].ref_id}/edit", body="Not on Monday")
    assert _heard(seen, "comment_edited") == []
    return review.id


@pytest.mark.parametrize("sends", ["verdict", "live", "send"])
def test_an_edit_its_writer_sends_later_carries_their_id(
    db, mine, page, emitted, sends
):
    review = _waiting_edit(db, mine, page, emitted)
    if sends == "verdict":
        _press(mine, f"/d/{review}/answer", letter="a")
    elif sends == "live":
        _press(mine, f"/d/{review}/mode", mode="live")
    else:
        _press(mine, f"/a/{page}/comments/send")
    (event,) = _heard(emitted, "comment_edited")
    assert event.data["author_id"] == "jeremy" and event.note == "Not on Monday"


def test_an_edit_somebody_else_sends_carries_no_id(db, mine, page, emitted):
    review = _waiting_edit(db, mine, page, emitted)
    decisions.close(
        db, "seat", review
    )  # the agent ends the review: nobody is signed in
    (event,) = _heard(emitted, "comment_edited")
    assert event.actor == "jeremy" and "author_id" not in event.data


def test_the_id_of_another_person_is_never_put_on_an_edit(db, mine, page, emitted):
    _waiting_edit(db, mine, page, emitted)
    with db.connect() as conn, conn.transaction():
        comments.send_edits(conn, page, "jeremy", person_id="ann")
    (event,) = _heard(emitted, "comment_edited")
    assert event.actor == "jeremy" and "author_id" not in event.data


# -- comments a review held ---------------------------------------------------------------------


@pytest.fixture()
def hook(monkeypatch):
    """An outbox sink for a comment's events, as a webhook is; what waits for it, oldest first."""
    sinks.registered()  # core's own sinks first
    sink = sinks.Sink("hook", KINDS, deliver=lambda event: None)
    monkeypatch.setitem(sinks._sinks, "hook", sink)

    def waiting(db):
        with db.connect() as conn:
            return [
                events.Event.from_json(r[0])
                for r in conn.execute(
                    "select event_json from outbox where sink = 'hook' order by created_at"
                ).fetchall()
            ]

    return waiting


def _review(db, page):
    return decisions.ask_review(db, agent="seat", artifact_id=page, mode="held").id


def _holds(db, page, who="jeremy", body="Not on Friday", **more):
    row = comments.add(
        db, artifact_id=page, author_kind="human", author=who, body=body, **more
    )
    assert row.held
    return row


@pytest.mark.parametrize("sends", ["live", "send"])
def test_a_held_comment_reaches_a_sink_once_its_writer_sends_it(
    db, mine, page, hook, rings, sends
):
    review = _review(db, page)
    _write(mine, page, **_on_a_passage())
    assert hook(db) == [] and rings == []
    if sends == "live":
        _press(mine, f"/d/{review}/mode", mode="live")
    else:
        _press(mine, f"/a/{page}/comments/send")
    (event,) = hook(db)
    assert (event.kind, event.agent, event.actor) == ("comment_added", "seat", "jeremy")
    assert event.note == "Not on Friday"
    assert event.data == {
        "title": "Plan",
        "nudge_note": "",
        "author_id": "jeremy",
        "author_kind": "human",
        "quote": "We paint",
    }
    assert len(rings) == 1
    (row,) = events.list_for_agent(db, "seat")
    assert event.id == str(row.seq)


def test_two_people_holding_each_send_their_own_with_their_own_id(db, page, hook):
    _review(db, page)
    his, hers = _holds(db, page), _holds(db, page, "ann", "Nor on Monday")
    holds.send(db, page, "ann", person_id="ann")
    assert [(e.ref_id, e.data["author_id"]) for e in hook(db)] == [(hers.id, "ann")]
    holds.send(
        db, page, "jeremy", person_id="ann"
    )  # somebody else's press names nobody
    last = hook(db)[-1]
    assert (last.ref_id, last.actor) == (his.id, "jeremy")
    assert "author_id" not in last.data and len(hook(db)) == 2


def test_a_held_reply_reaches_a_sink_with_its_thread(db, page, hook, rings):
    _review(db, page)
    root = _holds(db, page, anchor=RANGE, quote="We paint")
    reply = _holds(db, page, body="It rains", thread_root=root.id)
    holds.send(db, page, "jeremy")
    first, second = hook(db)
    assert (first.ref_id, second.ref_id) == (root.id, reply.id)
    assert second.note == "It rains" and second.data["quote"] == "We paint"
    assert second.data["thread_root"] == root.id and "thread_root" not in first.data
    assert first.id and second.id and first.id != second.id
    # the journal and the doorbell tell of the thread once
    assert [e.ref_id for e in events.list_for_agent(db, "seat")] == [root.id]
    assert len(rings) == 1


def test_a_verdict_gives_no_comment_event_beside_its_own(db, page, hook):
    review = _review(db, page)
    root = _holds(db, page)
    _holds(db, page, body="It rains", thread_root=root.id)
    decisions.answer(db, review, letter="b", by="jeremy")
    assert hook(db) == []
    assert [e.kind for e in events.list_for_agent(db, "seat")] == ["decision_answered"]


@pytest.mark.parametrize("gone", ["resolved", "deleted", "withdrawn"])
def test_a_held_thread_that_is_gone_reaches_no_sink(db, page, hook, gone):
    _review(db, page)
    root = _holds(db, page)
    reply = _holds(db, page, body="It rains", thread_root=root.id)
    if gone == "resolved":
        comments.resolve(db, root.id, by="jeremy", agent=None)
    elif gone == "withdrawn":
        assert comments.withdraw(db, root.id, kind="ggshield_test")
    else:
        for row in (reply, root):
            comments.delete(db, row.id, author_kind="human", author="jeremy")
    holds.send(db, page, "jeremy")
    assert hook(db) == []
    told = [e.kind for e in events.list_for_agent(db, "seat")]
    assert "comment_added" not in told


# -- the size of an event ----------------------------------------------------------------------


def _sent(event) -> dict:
    hook = webhook.Webhook(
        name="hook",
        kinds=KINDS,
        url="https://hooks.example/in",
        key_id="k1",
        private_key=Ed25519PrivateKey.generate(),
    )
    body, _ = webhook.build_request(hook, event, datetime.now(UTC))
    return json.loads(body)["event"]


def test_words_that_would_make_the_event_too_large_are_cut(db, page, emitted):
    # A control character takes six bytes in JSON, so 8 KB of them is 48 KB, twice.
    who = {"author_kind": "human", "author": "jeremy"}
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "update artifact set title = %s where id = %s", ("\x01" * 512, page)
        )
    row = comments.add(
        db,
        artifact_id=page,
        body="\x01" * 8000,
        anchor=RANGE,
        quote="\x01" * 600,
        **who,
    )
    comments.edit(db, row.id, "\x02" * 8000, **who)
    comments.delete(db, row.id, **who)
    comments.restore(db, row.id, **who)
    heard = _heard(emitted)
    assert [e.kind for e in heard] == list(KINDS)
    for event in heard:
        doc = _sent(event)
        assert doc["data"]["note_cut"] is True, event.kind
        assert doc["note"].endswith("…") and len(doc["note"]) > 1000


def test_the_longest_ordinary_comment_is_sent_whole(db, page, emitted):
    body = '"\n' * (comments.MAX_COMMENT_BYTES // 2)
    who = {"author_kind": "human", "author": "jeremy"}
    row = comments.add(db, artifact_id=page, body=body, **who)
    comments.edit(db, row.id, body[::-1], **who)
    comments.delete(db, row.id, **who)
    comments.restore(db, row.id, **who)
    for event, words in zip(
        _heard(emitted), (body, body[::-1], body[::-1]), strict=True
    ):
        doc = _sent(event)
        assert doc["note"] == words and "note_cut" not in doc["data"]
