"""Changing a comment you already made: who may, what is kept, who hears of it and when."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401
from test_mcp import call_tool, on, token, unfence  # noqa: F401

from ream import (
    api,
    clientlevel,
    comments,
    decide,
    decisions,
    events,
    holds,
    keys,
    people,
    scanners,
    store,
    watches,
)
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><title>Plan</title><p>We paint on Thursday.</p>"
OLD, NEW, NEWER = "Make it Friday", "Make it Saturday", "Make it Sunday"
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
RANGE = {"kind": "range", "path": "/p[1]", "start": 0, "end": 8}
OPTIONS = [{"letter": "a", "label": "Nights"}, {"letter": "b", "label": "All day"}]


@pytest.fixture()
def page(db):
    return store.publish(
        db, "seat", "Plan", PAGE, session="seat/1", agents_can_read=True
    )


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def _his(db, page, body=OLD, who="jeremy", **kw):
    return comments.add(
        db, artifact_id=page.id, author_kind="human", author=who, body=body, **kw
    )


def _agents(db, page, body="done", author="seat", **kw):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author=author,
        agent=author,
        body=body,
        **kw,
    )


def _edit(db, row, body=NEW, who="jeremy", kind="human", **kw):
    return comments.edit(db, row.id, body, author_kind=kind, author=who, **kw)


def _heard(db, agent="seat", **kw):
    return [
        (e.kind, e.ref_id, e.note)
        for e in events.list_for_agent(db, agent, **kw)
        if "edited" in e.kind or "edited a comment" in e.summary
    ]


def _listed(db, page, ident, **kw):
    rows = comments.list_for_artifact(db, page.id, include_resolved=True, **kw)
    return next(r for r in rows if r.id == ident)


def _auth(db, agent):
    token, _ = keys.mint(db, agent=agent)
    return {"Authorization": f"Bearer {token}"}


# -- what is kept, and who hears of it ---------------------------------------------------------


def test_a_sent_comment_keeps_its_earlier_text_and_its_agent_hears(db, page):
    row = _his(db, page)
    _edit(db, row)
    got = _listed(db, page, row.id)
    assert got.body == NEW and got.edited_at is not None
    assert [e["body"] for e in got.edits] == [OLD]
    assert _heard(db) == [("comment_edited", row.id, NEW)]
    _edit(db, row, NEWER)
    assert [e["body"] for e in _listed(db, page, row.id).edits] == [OLD, NEW]
    assert len(_heard(db)) == 2


def test_the_same_words_again_change_nothing(db, page):
    row = _his(db, page)
    _edit(db, row, OLD)
    assert not _listed(db, page, row.id).edits and _heard(db) == []


def test_an_answered_thread_is_with_the_agent_again(db, page):
    row = _his(db, page)
    _agents(db, page, thread_root=row.id)
    before = decide._threads(_rows(db, page))[0]
    assert not before["needs_reply"]
    _edit(db, row)
    after = decide._threads(_rows(db, page))[0]
    assert after["needs_reply"]
    assert decide._thread_mark(after) != decide._thread_mark(before)


def _rows(db, page):
    from fastapi.encoders import jsonable_encoder

    return jsonable_encoder(
        [r.__dict__ for r in comments.list_for_artifact(db, page.id)]
    )


def test_an_agents_own_edit_does_not_change_whose_turn_it_is(db, page):
    reply = _agents(db, page, thread_root=_his(db, page).id)
    _his(db, page, "and now?", thread_root=reply.thread_root)
    _edit(db, reply, "done, in version 2", who="seat", kind="agent")
    assert decide._threads(_rows(db, page))[0]["needs_reply"]
    assert _heard(db) == []  # its own page, its own act


def test_a_watcher_hears_of_the_change(db, page):
    watches.watch(db, "other", page.id)
    row = _his(db, page)
    _edit(db, row)
    assert _heard(db, "other") == []
    told = _heard(db, "other", include_watched=True)
    assert told == [("watched_comment_added", row.id, NEW)]


def test_an_open_page_hears_of_it(db, page):
    row = _his(db, page)
    before = comments.signature(db, page.id)
    _edit(db, row)
    assert comments.signature(db, page.id) != before


# -- not sent yet ------------------------------------------------------------------------------


@pytest.fixture()
def held(db, page):
    """The page with a review that holds what people write; its id."""
    return decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held").id


def test_an_unsent_comment_just_changes(db, page, held):
    row = _his(db, page, anchor=RANGE, quote="We paint")
    assert row.held
    _edit(db, row)
    got = _listed(db, page, row.id, unsent_of="jeremy")
    assert got.body == NEW and not got.edits and _heard(db) == []


@pytest.mark.parametrize("sends", ["verdict", "live"])
def test_during_a_review_new_words_wait_like_a_comment(db, page, sends):
    row = _his(db, page)
    review = decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    assert _edit(db, row).edit_waits
    assert _listed(db, page, row.id).body == OLD, "nobody else reads them yet"
    assert "Saturday" not in repr(_listed(db, page, row.id))
    assert _listed(db, page, row.id, unsent_of="ann").body == OLD
    assert _listed(db, page, row.id, unsent_of="jeremy").body == NEW
    assert _heard(db) == []
    _edit(db, row, NEWER)  # changed once more before it goes
    if sends == "verdict":
        decisions.answer(db, review.id, letter="a", by="jeremy")
    else:
        holds.set_review_mode(db, review.id, "live", "jeremy")
    got = _listed(db, page, row.id)
    assert got.body == NEWER and [e["body"] for e in got.edits] == [OLD]
    assert _heard(db) == [("comment_edited", row.id, NEWER)]


def test_waiting_words_put_back_leave_nothing_to_send(db, page):
    row = _his(db, page)
    review = decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    _edit(db, row)
    assert not _edit(db, row, OLD).edit_waits
    decisions.answer(db, review.id, letter="a", by="jeremy")
    assert _heard(db) == [] and not _listed(db, page, row.id).edits


def test_a_verdict_sends_only_its_own_persons_words(db, page):
    row = _his(db, page, who="ann")
    review = decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    _edit(db, row, who="ann")
    decisions.answer(db, review.id, letter="a", by="jeremy")
    assert _heard(db) == [] and _listed(db, page, row.id).body == OLD
    assert _listed(db, page, row.id, unsent_of="ann").edit_waits


# -- what cannot be changed --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "kind"), [("ann", "human"), ("seat", "agent"), ("jeremy", "agent")]
)
def test_only_the_writer_changes_it(db, page, who, kind):
    row = _his(db, page)
    with pytest.raises(store.NotFound):
        _edit(db, row, who=who, kind=kind)
    assert _listed(db, page, row.id).body == OLD


def test_a_deleted_comment_reads_as_missing(db, page):
    row = _his(db, page)
    comments.delete(db, row.id, author_kind="human", author="jeremy")
    with pytest.raises(store.NotFound):
        _edit(db, row)


def test_an_answer_and_a_question_with_options_stay(db, page):
    root = _his(db, page)
    asked = _agents(db, page, "Which?", thread_root=root.id, options=OPTIONS)
    with pytest.raises(comments.EditRefused) as refused:
        _edit(db, asked, who="seat", kind="agent")
    assert refused.value.code == "options"
    answer = _his(db, page, "", thread_root=root.id, answer=(asked.id, "a"))
    with pytest.raises(comments.AnswerFinal):
        _edit(db, answer)


def test_a_resolved_thread_is_reopened_first(db, page):
    row = _his(db, page)
    comments.resolve(db, row.id, by="jeremy")
    with pytest.raises(comments.EditRefused) as refused:
        _edit(db, row)
    assert refused.value.code == "resolved"
    comments.reopen(db, row.id, agent=None, by="jeremy")
    assert _edit(db, row).body == NEW


def test_empty_too_long_and_too_often(db, page, monkeypatch):
    row = _his(db, page)
    with pytest.raises(comments.EditRefused) as refused:
        _edit(db, row, "  \n")
    assert refused.value.code == "empty"
    with pytest.raises(store.BodyTooLarge):
        _edit(db, row, "x" * (comments.MAX_COMMENT_BYTES + 1))
    monkeypatch.setattr(comments, "MAX_EDITS", 1)
    _edit(db, row)
    with pytest.raises(comments.EditRefused) as refused:
        _edit(db, row, NEWER)
    assert refused.value.code == "too_often"
    assert _listed(db, page, row.id).body == NEW


def test_a_secret_is_refused(db, page):
    row = _his(db, page)
    with pytest.raises(store.SecretFound):
        _edit(db, row, "the key is " + "AKIA" + "IOSFODNN7EXAMPLE")
    assert _listed(db, page, row.id).body == OLD


def test_deleting_takes_the_earlier_words_with_it(db, page):
    row = _his(db, page)
    _his(db, page, "a reply", thread_root=row.id)
    _edit(db, row)
    comments.delete(db, row.id, author_kind="human", author="jeremy")
    assert "Friday" not in repr(_listed(db, page, row.id))


# -- the gallery's form ------------------------------------------------------------------------


def _press(client, row, body, **kw):
    return client.post(
        f"/c/{row.id}/edit",
        data={"body": body, **kw},
        headers={**SAME, "accept": "application/json"},
        follow_redirects=False,
    )


def test_the_form_stands_only_on_ones_own(db, page, client):
    mine, theirs = _his(db, page), _his(db, page, "Anns words", who="ann")
    html = client.get(f"/a/{page.id}").text
    assert f'action="/c/{mine.id}/edit"' in html
    assert f'action="/c/{theirs.id}/edit"' not in html
    assert _press(client, mine, NEW).json() == {
        "id": mine.id,
        "edited": True,
        "waits": False,
    }
    html = client.get(f"/a/{page.id}").text
    assert "Before and now" in html
    assert _press(client, theirs, NEW).status_code == 404


def test_the_box_says_that_the_earlier_words_stay(db, page, client):
    """Only where they do: a comment not sent yet just changes."""
    line = (
        "Everyone can still see the earlier words. To remove them, delete the comment."
    )
    _his(db, page)
    assert line in client.get(f"/a/{page.id}").text
    decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    _his(db, page)
    assert client.get(f"/a/{page.id}").text.count(line) == 1


def test_without_scripts_the_form_leads_back_to_the_page(db, page, client):
    row = _his(db, page)
    got = client.post(
        f"/c/{row.id}/edit", data={"body": NEW}, headers=SAME, follow_redirects=False
    )
    assert got.status_code == 303
    assert got.headers["location"] == f"/a/{page.id}#comments"
    foreign = {"origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}
    assert (
        client.post(f"/c/{row.id}/edit", data={"body": NEWER}, headers=foreign)
    ).status_code == 403
    assert _listed(db, page, row.id).body == NEW


def test_a_form_opened_on_older_words_does_not_write_over_newer_ones(db, page, client):
    row = _his(db, page)
    html = client.get(f"/a/{page.id}").text
    form = html[html.index(f'action="/c/{row.id}/edit"') :]
    seen = form.split('name="seen" value="', 1)[1].split('"', 1)[0]
    assert _press(client, row, NEW, seen=seen).status_code == 200
    late = _press(client, row, NEWER, seen=seen)
    assert late.status_code == 409 and late.json()["code"] == "changed"
    assert _listed(db, page, row.id).body == NEW


def test_another_person_edits_theirs_and_not_the_owners(db, page, client):
    mine, anns = _his(db, page), _his(db, page, who="ann")
    ann = people.Person(id="ann", name="Ann", is_owner=False)
    client.app.dependency_overrides[people.current] = lambda: ann
    assert _press(client, mine, NEW).status_code == 404
    got = _press(client, anns, NEW)
    assert got.status_code in (200, 404)  # 404 where the page is not hers to read
    assert _listed(db, page, mine.id).body == OLD


# -- the agent's side --------------------------------------------------------------------------


def test_an_agent_edits_its_own_over_the_api(db, page, client):
    row = _agents(db, page, "In version 2", author="other")
    head = _auth(db, "other")
    got = client.patch(
        f"/api/v1/comments/{row.id}", json={"body": "In version 3"}, headers=head
    )
    assert got.status_code == 200 and got.json()["edits"][0]["body"] == "In version 2"
    assert _heard(db) == [("comment_edited", row.id, "In version 3")]
    comments.resolve(db, row.id, by="jeremy")
    got = client.patch(f"/api/v1/comments/{row.id}", json={"body": "x"}, headers=head)
    assert got.status_code == 409 and got.json()["detail"]["code"] == "resolved"


def test_someone_elses_reads_as_missing_over_the_api(db, page, client):
    head = _auth(db, "seat")
    his, gone = _his(db, page).id, "a" * 26
    answers = [
        client.patch(f"/api/v1/comments/{i}", json={"body": "x"}, headers=head)
        for i in (his, gone)
    ]
    assert [a.status_code for a in answers] == [404, 404]
    assert answers[0].json() == answers[1].json()


def test_a_page_closed_since_reads_as_missing(db, page, client):
    row = _agents(db, page, "In version 2", author="other")
    store.set_agents_can_read(db, page.id, False, agent="seat")
    got = client.patch(
        f"/api/v1/comments/{row.id}", json={"body": "x"}, headers=_auth(db, "other")
    )
    assert got.status_code == 404


def test_the_second_scan_reads_the_earlier_words_too(db, page, monkeypatch):
    row = _agents(db, page, "FIRST words")
    _edit(db, row, "SECOND words", who="seat", kind="agent")
    read = []
    monkeypatch.setattr(
        scanners, "run_named", lambda text: (read.append(text), ([], {}))[1]
    )
    comments.second_scan(db, row.id)
    assert "FIRST words" in read[0] and "SECOND words" in read[0]


# -- tools from before the new kind ------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "kind"),
    [(28, "thread_reopened"), (api.EDITED_LEVEL, "comment_edited"), (None, None)],
)
def test_an_older_tool_is_told_in_words_it_knows(db, page, client, level, kind):
    root = _his(db, page)
    reply = _his(db, page, "and the door", thread_root=root.id)
    _edit(db, reply, "and the window")
    head = _auth(db, "seat")
    if level is not None:
        head[clientlevel.CLIENT_HEADER] = str(level)
    rows = client.get("/api/v1/events?since=0", headers=head).json()
    last = SimpleNamespace(**rows[-1])
    assert last.kind == (kind or "comment_edited")
    assert last.ref_id == (root.id if level == 28 else reply.id)
    assert last.note == "and the window"


def test_the_tools_level_is_the_one_that_knows_the_kind():
    assert clientlevel.MIN_CLIENT_LEVEL >= api.EDITED_LEVEL


# -- the command -------------------------------------------------------------------------------


@pytest.fixture()
def ops(db, key_file):
    return store.publish(db, "ops-seat", "Plan", PAGE, session="cove/1")


def test_a_waiter_wakes_and_prints_both_texts(
    db, live, key_file, ops, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    row = _his(db, ops)
    _agents(db, ops, "moved it", author="ops-seat", thread_root=row.id)
    listener = on_first_listen(lambda: _edit(db, row))
    monkeypatch.setenv("REAM_SESSION", "cove/1")
    code = decide.main(
        ["--key-file", str(path), "wait", "--page", ops.id, "--timeout", "40s"]
    )
    listener.woke_the_first_hold()
    out = capsys.readouterr().out
    assert code == 0
    assert "EDITED by jeremy" in out and row.id in out
    assert NEW in out and f"before the edit: {OLD}" in out


def test_the_command_edits(db, live, key_file, ops, capsys, monkeypatch):
    path, _ = key_file
    row = _agents(db, ops, author="ops-seat")
    monkeypatch.setenv("REAM_SESSION", "cove/1")
    args = ["--key-file", str(path), "edit-comment", row.id, "In version 3"]
    assert decide.main(args) == 0
    assert f"edited {row.id}" in capsys.readouterr().out
    assert _listed(db, ops, row.id).body == "In version 3"


# -- over MCP ----------------------------------------------------------------------------------


@pytest.fixture()
def mcp_client(db):
    return TestClient(create_app(db), follow_redirects=False)


def test_the_mcp_tool_edits_and_fences_both_texts(mcp_client, on, token, db):
    page = store.publish(db, "mcp-seat", "Plan", PAGE)
    row = _agents(db, page, "In version 2", author="mcp-seat")
    error, got = call_tool(
        mcp_client, token, "comment", action="edit", comment_id=row.id, body="In v3"
    )
    assert not error, got
    assert unfence(got["comment"]["body"]) == "In v3"
    (earlier,) = got["comment"]["edits"]
    assert unfence(earlier["body"]) == "In version 2" and earlier["at"][:2] == "20"
    error, said = call_tool(
        mcp_client, token, "comment", action="edit", comment_id=row.id
    )
    assert error and "body" in said


def test_an_app_reads_the_owners_new_words_in_whats_new(mcp_client, on, token, db):
    page = store.publish(db, "mcp-seat", "Plan", PAGE)
    row = _his(db, page)
    _edit(db, row)
    _, got = call_tool(mcp_client, token, "whats_new", since=0)
    last = got["events"][-1]
    assert (last["kind"], last["ref_id"], last["note"]) == (
        "comment_edited",
        row.id,
        NEW,
    )
