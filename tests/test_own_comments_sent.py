"""Held comments are sent by the person who wrote them and by nobody else: their verdict, their
switch to live, or their own press. What another person still holds stays theirs, unsent, with the
reason on the page, and no agent hears of it."""

import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_holds import _until_waiting_on_a_lock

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


# --- deleted before it was sent: it was never said ----------------------------------------


def _by_send(db, page, who):
    holds.send(db, page.id, who)


def _delete(db, who, row):
    comments.delete(db, row.id, author_kind="human", author=who)


@pytest.mark.parametrize("who", READERS)
@pytest.mark.parametrize("end", ("send", "live", "close", "archive", "verdict"))
def test_words_deleted_before_they_were_sent_reach_nobody(db, who, end):
    page = _page(db, writers=(who,), addressed_to=who)
    _delete(db, who, page.roots[who])
    {
        "send": lambda: _by_send(db, page, who),
        "live": lambda: _by_live(db, page, who),
        "close": lambda: _close(db, page),
        "archive": lambda: _archive(db, page),
        "verdict": lambda: _by_page(db, page, who, "c"),
    }[end]()
    assert WORDS[who] not in _agent_hears(db, page)
    assert _held(db, page) == {who}


@pytest.mark.parametrize("act", (_by_page, _by_relay))
def test_a_deleted_mark_adds_no_notes_and_is_not_counted(db, act):
    page = _page(db, writers=("jeremy",))
    assert holds.held_count(db, page.id, "jeremy") == 1
    _delete(db, "jeremy", page.roots["jeremy"])
    assert holds.held_count(db, page.id, "jeremy") == 0
    act(db, page, "jeremy")
    assert decisions.get_owned(db, "seat", page.review.id).answer == "a"


def test_restored_after_the_rest_was_sent_it_is_still_unsent(db):
    page = _page(db, writers=("ann",))
    _delete(db, "ann", page.roots["ann"])
    assert holds.send(db, page.id, "ann") == 0
    back = comments.restore(db, page.roots["ann"].id, author_kind="human", author="ann")
    assert back.held
    assert WORDS["ann"] not in _agent_hears(db, page)
    assert holds.send(db, page.id, "ann") == 1
    assert WORDS["ann"] in _agent_hears(db, page)


def test_a_reply_under_a_deleted_start_goes_and_can_be_answered(db):
    page = _page(db, writers=("ann",), addressed_to="ann")
    root = page.roots["ann"]
    _write(db, page, "ann", "REPLYWORDS", thread_root=root.id)
    _delete(db, "ann", root)
    assert holds.held_count(db, page.id, "ann") == 1
    assert holds.send(db, page.id, "ann") == 1
    heard = _agent_hears(db, page)
    assert "REPLYWORDS" in heard and WORDS["ann"] not in heard
    with db.connect() as conn:
        told = conn.execute(
            "select summary from event where kind = 'comment_added'"
        ).fetchall()
    assert [r[0] for r in told] == ["REPLYWORDS"]
    page.root = root
    assert not _agent(db, page, "Done.").held
    _close(db, page)
    assert not _write(db, page, "ann", "Thanks.", thread_root=root.id).held


def _undo(client, row, query=""):
    return client.post(
        f"/c/{row.id}/restore{query}",
        headers={"Accept": "application/json", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )


@pytest.mark.parametrize("end", ("send", "close", "verdict"))
def test_taking_a_deletion_back_sends_no_words_unasked(db, monkeypatch, end):
    """The start of the thread was deleted unsent, and the thread went without its words. Taking
    the deletion back would send them, so the person is asked first."""
    page = _page(db, writers=("jeremy",))
    root = page.roots["jeremy"]
    _write(db, page, "jeremy", "REPLYWORDS", thread_root=root.id)
    client = _client(db, "jeremy", monkeypatch)
    _delete(db, "jeremy", root)
    {
        "send": lambda: _by_send(db, page, "jeremy"),
        "close": lambda: _close(db, page),
        "verdict": lambda: _by_page(db, page, "jeremy", "c"),
    }[end]()
    asked = _undo(client, root)
    assert (asked.status_code, asked.json()) == (409, {"code": "never_sent"})
    heard = _agent_hears(db, page)
    assert "REPLYWORDS" in heard and WORDS["jeremy"] not in heard
    assert _undo(client, root, "?send=1").json() == {"id": root.id, "deleted": False}
    assert WORDS["jeremy"] in _agent_hears(db, page)
    # The agent has the words now: from here on a deletion is taken back as any other.
    _delete(db, "jeremy", root)
    assert _undo(client, root).status_code == 200


def test_a_deletion_of_words_still_unsent_is_taken_back_without_a_question(
    db, monkeypatch
):
    page = _page(db, writers=("jeremy",))
    root = page.roots["jeremy"]
    _delete(db, "jeremy", root)
    assert _undo(_client(db, "jeremy", monkeypatch), root).status_code == 200
    assert _held(db, page) == {"jeremy"}


@pytest.mark.parametrize("answers", (True, False))
def test_a_delete_that_read_before_the_send_knows_it_was_sent(
    db, anns, monkeypatch, answers
):
    """The delete reads the comment as unsent, the send comes in between, the delete goes on."""
    mine = (
        _choose(db, anns, "ann", "a")
        if answers
        else _write(db, anns, "ann", "And on Sundays?", thread_root=anns.root.id)
    )
    assert mine.held
    real = comments._own_row

    def late(conn, *args):
        row = real(conn, *args)
        monkeypatch.setattr(comments, "_own_row", real)
        holds.send(db, anns.id, "ann")
        return row

    monkeypatch.setattr(comments, "_own_row", late)
    if answers:
        with pytest.raises(comments.AnswerFinal):
            _delete(db, "ann", mine)
        assert _said(db, anns) == [("ann", "a", "")]
        return
    _delete(db, "ann", mine)
    with db.connect() as conn:
        last = conn.execute(
            "select kind from event order by seq desc limit 1"
        ).fetchone()
    assert last[0] == "comment_deleted"


# --- counting: what is not sent counts for its writer alone -------------------------------

OPTIONS = [
    {"letter": "a", "label": "Nights only"},
    {"letter": "b", "label": "All day"},
]


@pytest.fixture()
def asked(db):
    """A sent thread of the owner's with the agent's question in it, on a page whose review
    holds comments."""
    return _asked(db, "jeremy")


@pytest.fixture()
def anns(db):
    """The same in a thread of Ann's: the question is put to her."""
    return _asked(db, "ann")


def _asked(db, writer):
    page = SimpleNamespace(
        id=store.publish(db, "seat", "Plan", PAGE, agents_can_read=True).id
    )
    page.root = _write(db, page, writer, "Is that enough?")
    page.question = _agent(db, page, "Which one?", options=OPTIONS)
    page.review = decisions.ask_review(
        db, agent="seat", artifact_id=page.id, mode="held"
    )
    return page


def _agent(db, page, body, **kw):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author="seat",
        agent="seat",
        body=body,
        thread_root=page.root.id,
        **kw,
    )


def _choose(db, page, who, letter, body=""):
    """An option chosen. By anybody but the writer of the comment: one that was stored, not
    sent, when anybody could choose (tests/test_reply_options.py has what is refused now)."""
    if who != page.root.author:
        row = _write(db, page, who, body, thread_root=page.root.id)
        with db.connect() as conn:
            conn.execute(
                "update comment set answer = %s, answer_to = %s where id = %s",
                (letter, page.question.id, row.id),
            )
        return row
    return _write(
        db,
        page,
        who,
        body,
        thread_root=page.root.id,
        answer=(page.question.id, letter),
    )


def _said(db, page):
    """What the agent reads in the thread after its question: who, the option, the words."""
    rows = comments.list_for_artifact(db, page.id, include_resolved=True)
    after = [r for r in rows if r.thread_root and r.author_kind == "human"]
    return [(r.author, r.answer, r.body) for r in after]


@pytest.mark.parametrize("first", READERS)
def test_an_unsent_answer_ends_the_question_for_its_writer_only(db, monkeypatch, first):
    asked = _asked(db, first)
    other = "ann" if first == "jeremy" else "jeremy"
    assert _choose(db, asked, first, "a").held
    with pytest.raises(comments.QuestionGone):
        _choose(db, asked, first, "b")
    assert 'name="answer_to"' not in _body(_client(db, first, monkeypatch), asked)
    # Nobody else is told: for them the question still waits.
    assert "Waits for " in _body(_client(db, other, monkeypatch), asked)
    holds.send(db, asked.id, first)
    assert "Waits for " not in _body(_client(db, other, monkeypatch), asked)


@pytest.mark.parametrize("first", READERS)
def test_the_first_answer_sent_counts_and_the_other_goes_as_a_remark(db, first):
    asked = _asked(db, first)
    other = "ann" if first == "jeremy" else "jeremy"
    # Written first, sent second: what counts is the sending.
    _choose(db, asked, other, "b", "and on Sundays")
    _choose(db, asked, first, "a")
    assert holds.send(db, asked.id, first) == 1
    assert _said(db, asked) == [(first, "a", "")]
    assert holds.send(db, asked.id, other) == 1
    assert sorted(_said(db, asked)) == sorted(
        [(first, "a", ""), (other, None, "(b) and on Sundays")]
    )
    with db.connect() as conn:
        told = conn.execute(
            "select actor, summary from event where kind = 'comment_added' order by seq"
        ).fetchall()
    assert told[-2:] == [(first, "(a) Nights only"), (other, "(b) and on Sundays")]


@pytest.mark.postgres_only  # two connections writing at once
def test_two_who_send_at_once_leave_one_answer(db):
    for _ in range(8):
        page = SimpleNamespace(id=store.publish(db, "seat", "Plan", PAGE).id)
        page.root = _write(db, page, "jeremy", "Is that enough?")
        page.question = _agent(db, page, "Which one?", options=OPTIONS)
        decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
        _choose(db, page, "jeremy", "a")
        _choose(db, page, "ann", "b")
        start = threading.Barrier(2)

        def send(who, start=start, page=page):
            start.wait()
            holds.send(db, page.id, who)

        threads = [threading.Thread(target=send, args=(who,)) for who in READERS]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        said = _said(db, page)
        assert len(said) == 2 and sum(1 for _, letter, _ in said if letter) == 1, said


@pytest.mark.postgres_only  # waits for a lock through pg_stat_activity
@pytest.mark.parametrize("act", ("resolve", "reopen"))
@pytest.mark.parametrize("stored", ("start first", "start last"))
def test_a_question_taken_back_and_its_thread_settled_do_not_block_each_other(
    db, asked, monkeypatch, stored, act
):
    """Settling or reopening updates the whole thread, its rows in the order they are stored in.
    The delete stops between its two locks until the other statement waits for one."""
    root = asked.root.id
    if act == "reopen":
        comments.resolve(db, root, by="jeremy")
    with db.connect() as conn:
        if stored == "start last":  # an updated row is stored anew, after the others
            conn.execute("update comment set body = body where id = %s", (root,))
        kind = type(conn)
    real, locks, out = kind.for_update, [], {}
    between, go = threading.Event(), threading.Event()

    def for_update(conn, *args):
        if threading.current_thread() is back:
            locks.append(1)
            if len(locks) == 2:
                between.set()
                assert go.wait(20)
        return real(conn, *args)

    def run(name, call):
        try:
            call()
            out[name] = "done"
        except Exception as exc:  # noqa: BLE001 -- the assertion below shows which
            out[name] = type(exc).__name__

    def take_back():
        comments.delete(db, asked.question.id, author_kind="agent", author="seat")

    def settle():
        getattr(comments, act)(db, root, by="jeremy")

    back = threading.Thread(target=run, args=("back", take_back))
    other = threading.Thread(target=run, args=("other", settle))
    monkeypatch.setattr(kind, "for_update", for_update)
    back.start()
    assert between.wait(10)
    other.start()
    _until_waiting_on_a_lock(db)
    go.set()
    back.join(20)
    other.join(20)
    assert out == {"back": "done", "other": "done"}


def test_the_writer_reads_who_was_first(db, asked, monkeypatch):
    _choose(db, asked, "ann", "b", "and on Sundays")
    client = _client(db, "ann", monkeypatch)
    assert 'class="clate"' not in _body(client, asked)
    _choose(db, asked, "jeremy", "a")
    assert 'class="clate"' not in _body(client, asked), "nothing of an unsent answer"
    holds.send(db, asked.id, "jeremy")
    line = "Jeremy answered this question first, so yours goes as a remark."
    assert line in _body(client, asked)
    holds.send(db, asked.id, "ann")
    body = _body(client, asked)
    assert line not in body and "(b) and on Sundays" in body
    assert "(a) Nights only" in body


def test_an_answer_whose_question_was_taken_back_goes_as_a_remark(
    db, anns, monkeypatch
):
    _choose(db, anns, "ann", "b")
    # The agent is told nothing of the unsent answer: its question is still its own to take back.
    comments.delete(db, anns.question.id, author_kind="agent", author="seat")
    body = _body(_client(db, "ann", monkeypatch), anns)
    assert "The agent took this question back, so yours goes as a remark." in body
    holds.send(db, anns.id, "ann")
    assert _said(db, anns) == [("ann", None, "(b)")]


def test_an_unsent_answer_can_be_deleted_and_a_sent_one_cannot(db, anns):
    unsent = _choose(db, anns, "ann", "b")
    comments.delete(db, unsent.id, author_kind="human", author="ann")
    again = _choose(db, anns, "ann", "a")
    holds.send(db, anns.id, "ann")
    with pytest.raises(comments.AnswerFinal):
        comments.delete(db, again.id, author_kind="human", author="ann")


@pytest.mark.parametrize("writer", READERS)
def test_a_deleted_thread_stays_only_for_the_writer_of_an_unsent_reply(
    db, monkeypatch, writer
):
    other = "ann" if writer == "jeremy" else "jeremy"
    page = _page(db, writers=())
    page.root = _write(db, page, other, "TAKENBACK")
    holds.send(db, page.id, other)
    _write(db, page, writer, "STILLHERE", thread_root=page.root.id)
    comments.delete(db, page.root.id, author_kind="human", author=other)
    assert comments.list_for_artifact(db, page.id, include_resolved=True) == []
    assert comments.list_for_agent(db, "seat", include_resolved=True) == []
    seen = {
        who: [
            comments.list_for_artifact(db, page.id, unsent_of=who),
            [r for g in comments.across_pages(db, unsent_of=who) for r in g.rows],
        ]
        for who in READERS
    }
    assert seen[other] == [[], []]
    assert [len(rows) for rows in seen[writer]] == [2, 2]
    assert "Comment deleted" not in _body(_client(db, other, monkeypatch), page)
    with pytest.raises(comments.NoSuchThread):
        _write(db, page, other, "more", thread_root=page.root.id)
    # Sent, it keeps the thread for everybody.
    holds.send(db, page.id, writer)
    assert len(comments.list_for_agent(db, "seat", include_resolved=True)) == 2
