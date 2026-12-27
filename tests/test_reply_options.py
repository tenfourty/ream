"""An agent's question with options inside a comment the person made, and the version that
answers a comment (`answers` on an update). The rules: only the page's own agent asks, only in
an open thread a person started, one at a time; the person's next reply ends the question; an
answer is final; and an update that names a wrong comment publishes nothing."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401
from test_mcp import HOST, LEGACY_HEADERS, call_tool, on, token  # noqa: F401
from test_mcp import client as mcp_client  # noqa: F401

from ream import client, comments, decide, decisions, events, holds, keys, people, store
from ream import db as dbmod
from ream.app import create_gallery_app

SEAT = "ops-seat"
OPTIONS = [
    {"letter": "a", "label": "Nights only"},
    {"letter": "b", "label": "All day"},
]


def _body(words: str) -> str:
    return (
        "<!doctype html><html><head><title>B</title></head>"
        f"<body><h2>Plan</h2><p>Both disks are checked every single morning. {words}"
        " Restores are tried out once in every quarter.</p></body></html>"
    )


@pytest.fixture()
def web(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def head(db):
    return {"Authorization": f"Bearer {keys.mint(db, SEAT)[0]}"}


@pytest.fixture()
def page(db):
    return store.publish(db, SEAT, "Board", _body("The copy runs at night."))


@pytest.fixture()
def root(db, page):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body="Is that enough?",
        quote="The copy runs at night.",
        anchor={
            "kind": "quote",
            "prefix": "Both disks are checked every single morning. ",
            "suffix": " Restores are tried out once in every quarter.",
        },
    )


def _ask(web, head, page, root, **more):
    return web.post(
        f"/api/v1/pages/{page.id}/comments",
        json={
            "body": "Which one?",
            "thread_root": root.id,
            "options": OPTIONS,
            **more,
        },
        headers=head,
    )


def _press(web, page, root, **data):
    return web.post(
        f"/c/{page.id}",
        data={"thread_root": root.id, **data},
        headers={"Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )


def _rows(db, page):
    return {
        r.id: r for r in comments.list_for_artifact(db, page.id, include_resolved=True)
    }


# --- asking ---------------------------------------------------------------------------


def test_a_question_is_stored_with_its_options_and_drawn_with_a_press(
    web, head, page, root
):
    got = _ask(web, head, page, root)
    assert got.status_code == 201, got.text
    assert got.json()["options"] == OPTIONS
    html = web.get(f"/a/{page.id}").text
    assert "Needs your answer" in html and "Add a remark (optional)" in html
    assert f'name="answer_to" value="{got.json()["id"]}"' in html


def test_one_question_at_a_time_and_taking_it_back_frees_the_thread(
    web, head, page, root
):
    first = _ask(web, head, page, root).json()["id"]
    again = _ask(web, head, page, root)
    assert again.status_code == 422 and first in again.json()["detail"]["detail"]
    assert web.delete(f"/api/v1/comments/{first}", headers=head).status_code == 200
    second = _ask(web, head, page, root)
    assert second.status_code == 201
    back = web.post(f"/api/v1/comments/{first}/restore", headers=head)
    assert back.status_code == 409


def test_it_is_only_a_reply_to_a_persons_comment_on_your_own_open_thread(
    db, web, head, page, root
):
    whole = web.post(
        f"/api/v1/pages/{page.id}/comments",
        json={"body": "Which one?", "options": OPTIONS},
        headers=head,
    )
    assert whole.status_code == 422 and "hub" in whole.json()["detail"]["detail"]
    mine = comments.add(
        db, artifact_id=page.id, author_kind="agent", author=SEAT, body="note"
    )
    assert _ask(web, head, page, mine).status_code == 422
    other = {"Authorization": f"Bearer {keys.mint(db, 'other')[0]}"}
    assert _ask(web, other, page, root).status_code in (404, 422)
    comments.resolve(db, root.id, by="jeremy")
    assert _ask(web, head, page, root).status_code == 422
    assert [r for r in _rows(db, page).values() if r.options] == []


@pytest.mark.parametrize(
    "options",
    [
        [],
        OPTIONS[:1],
        [OPTIONS[0], OPTIONS[0]],
        [{"letter": "A", "label": "x"}, OPTIONS[1]],
        [{"letter": "a", "label": " "}, OPTIONS[1]],
        "ab",
        [{"letter": "a", "label": "x", "preview": "<p>x</p>"}, OPTIONS[1]],
    ],
)
def test_bad_options_are_refused(web, head, page, root, options):
    assert _ask(web, head, page, root, options=options).status_code == 422


def test_a_secret_in_a_label_is_refused(web, head, page, root):
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    got = _ask(
        web,
        head,
        page,
        root,
        options=[OPTIONS[0], {"letter": "b", "label": secret}],
    )
    assert got.status_code == 422 and secret not in got.text


# --- answering ------------------------------------------------------------------------


def test_a_press_with_a_remark_is_a_reply_and_wakes_the_agent(
    db, web, head, page, root
):
    asked = _ask(web, head, page, root).json()["id"]
    got = _press(web, page, root, answer_to=asked, letter="b", body="Not on Friday")
    assert got.status_code == 303, got.text
    said = [r for r in _rows(db, page).values() if r.answer]
    assert [(r.answer, r.answer_to, r.body) for r in said] == [
        ("b", asked, "Not on Friday")
    ]
    heard = [e for e in events.list_for_agent(db, SEAT) if e.ref_id == said[0].id]
    assert [e.kind for e in heard] == ["comment_added"]
    assert heard[0].summary == "(b) All day — Not on Friday"
    assert heard[0].note == "Not on Friday", "the label is the agent's own text"
    assert _rows(db, page)[root.id].resolved_at is None
    html = web.get(f"/a/{page.id}").text
    assert "(b) All day. Not on Friday" in html and 'name="answer_to"' not in html


def test_an_option_alone_is_enough_and_an_empty_reply_is_not(db, web, head, page, root):
    asked = _ask(web, head, page, root).json()["id"]
    assert _press(web, page, root, answer_to=asked, letter="", body="").status_code in (
        400,
        422,
    )
    assert _press(web, page, root, answer_to=asked, letter="a").status_code == 303
    assert [r.answer for r in _rows(db, page).values() if r.answer] == ["a"]


def test_it_counts_once_and_only_one_of_its_options(db, web, head, page, root):
    asked = _ask(web, head, page, root).json()["id"]
    assert _press(web, page, root, answer_to=asked, letter="z").status_code == 422
    assert _press(web, page, root, answer_to=asked, letter="a").status_code == 303
    assert _press(web, page, root, answer_to=asked, letter="b").status_code == 409
    assert [r.answer for r in _rows(db, page).values() if r.answer] == ["a"]


def test_a_remark_alone_ends_the_question_and_the_agent_may_ask_again(
    db, web, head, page, root
):
    asked = _ask(web, head, page, root).json()["id"]
    assert _press(web, page, root, body="Neither, really").status_code == 303
    assert 'name="answer_to"' not in web.get(f"/a/{page.id}").text
    assert _press(web, page, root, answer_to=asked, letter="a").status_code == 409
    assert _ask(web, head, page, root).status_code == 201


def test_an_answer_is_final_for_both(db, web, head, page, root):
    asked = _ask(web, head, page, root).json()["id"]
    _press(web, page, root, answer_to=asked, letter="a")
    said = next(r for r in _rows(db, page).values() if r.answer)
    assert web.delete(f"/api/v1/comments/{asked}", headers=head).status_code == 409
    got = web.post(
        f"/c/{said.id}/delete",
        headers={"Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert got.status_code == 409
    assert _rows(db, page)[said.id].deleted_at is None


def test_no_agent_can_send_an_answer(db, web, head, page, root):
    asked = _ask(web, head, page, root).json()["id"]
    web.post(
        f"/api/v1/pages/{page.id}/comments",
        json={
            "body": "x",
            "thread_root": root.id,
            "answer": "a",
            "answer_to": asked,
        },
        headers=head,
    )
    assert [r for r in _rows(db, page).values() if r.answer or r.answer_to] == []


# --- who may choose ---------------------------------------------------------------------


@pytest.fixture()
def ann(db, web, monkeypatch):
    """A second person who is signed in and may read the page."""
    monkeypatch.setattr(people, "OPEN_SIGN_IN", True)
    app = create_gallery_app(db)
    who = people.Person(id="ann", name="Ann", is_owner=False)
    app.dependency_overrides[people.current] = lambda: who
    return TestClient(app, base_url="https://testserver")


def test_only_the_person_who_wrote_the_comment_chooses(db, web, ann, head, page, root):
    q = _ask(web, head, page, root).json()["id"]
    seen = ann.get(f"/a/{page.id}").text
    assert "Nights only" in seen and "Waits for " in seen
    assert 'name="answer_to"' not in seen and "Needs your answer" not in seen

    got = _press(ann, page, root, letter="a", answer_to=q, body="my words")
    assert got.status_code == 403 and "who wrote the comment" in got.json()["detail"]
    assert len(_rows(db, page)) == 2  # nothing was stored

    # Words of theirs are a remark, and the question still waits for whom it was put to.
    assert _press(ann, page, root, body="I would say b").status_code == 303
    (said,) = (r for r in _rows(db, page).values() if r.author == "ann")
    assert said.answer_to is None
    assert _press(web, page, root, letter="b", answer_to=q).status_code == 303
    assert [r.author for r in _rows(db, page).values() if r.answer == "b"] == ["jeremy"]


def test_the_rule_is_in_the_code_every_way_in_shares(db, web, head, page, root):
    """`comments.add` is the only place that stores a choice, and refuses it whoever calls. No
    way in but the gallery can name a person: over the API, also with the body naming the
    owner, the comment is the agent's and holds no choice."""
    q = _ask(web, head, page, root).json()["id"]
    with pytest.raises(comments.NotAsked):
        comments.add(
            db,
            artifact_id=page.id,
            author_kind="human",
            author="ann",
            body="",
            thread_root=root.id,
            answer=(q, "a"),
        )
    owner = {"author_kind": "human", "author": "jeremy", "person": "jeremy"}
    sent = {"body": "x", "thread_root": root.id, "answer_to": q, "letter": "a"}
    got = web.post(
        f"/api/v1/pages/{page.id}/comments",
        json=sent | owner | {"answer": "a"},
        headers=head,
    )
    assert got.status_code in (201, 422), got.text
    # And the gallery's own route takes no agent's key for a person once sign-in is on
    # (tests/test_gate_covers_every_route.py).
    rows = _rows(db, page).values()
    assert not [r for r in rows if r.answer or r.answer_to]
    assert [r.author for r in rows if r.author_kind == "human"] == ["jeremy"]


def test_a_question_under_another_persons_comment_is_theirs(db, web, ann, head, page):
    root = comments.add(
        db, artifact_id=page.id, author_kind="human", author="ann", body="Which?"
    )
    q = _ask(web, head, page, root).json()["id"]
    assert f'name="answer_to" value="{q}"' in ann.get(f"/a/{page.id}").text
    assert 'name="answer_to"' not in web.get(f"/a/{page.id}").text
    assert _press(web, page, root, letter="a", answer_to=q).status_code == 403
    assert _press(ann, page, root, letter="a", answer_to=q).status_code == 303


def test_an_unsent_choice_of_somebody_else_goes_as_a_remark(db, web, head, page, root):
    """One that was stored, not sent, before the rule."""
    q = _ask(web, head, page, root).json()["id"]
    late = comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="ann",
        body="Yes",
        thread_root=root.id,
    )
    with db.connect() as conn:
        conn.execute(
            "update comment set held = true, answer = 'a', answer_to = %s where id = %s",
            (q, late.id),
        )
        with conn.transaction():
            holds.release(conn, page.id, "ann", emit=False, emissions=[])
    sent = _rows(db, page)[late.id]
    assert (sent.answer, sent.answer_to, sent.body) == (None, None, "(a) Yes")


# --- the version that answers a comment -----------------------------------------------


def _update(web, head, page, words, answers, **more):
    return web.patch(
        f"/api/v1/pages/{page.id}",
        json={
            "body": _body(words),
            "expected_revision": page.revision,
            "answers": answers,
            **more,
        },
        headers=head,
    )


def test_an_update_says_what_it_changed_under_the_comment(db, web, head, page, root):
    got = _update(web, head, page, "The copy runs all day.", [root.id], note="Done")
    assert got.status_code == 200, got.text
    assert got.json()["answered"] == [root.id]
    reply = next(r for r in _rows(db, page).values() if r.changed)
    assert (reply.thread_root, reply.author, reply.body) == (root.id, SEAT, "Done")
    assert reply.changed["version"] == 2
    assert reply.changed["was"] == "The copy runs at night."
    assert "all day" in reply.changed["now"]
    html = web.get(f"/a/{page.id}").text
    assert "Changed in version 2" in html and "Changed since version" not in html


def test_edits_and_a_section_take_it_too(db, web, head, page, root):
    got = web.patch(
        f"/api/v1/pages/{page.id}",
        json={
            "edits": [{"old_str": "at night", "new_str": "all day"}],
            "answers": [root.id],
        },
        headers=head,
    )
    assert got.status_code == 200 and got.json()["answered"] == [root.id]


def test_a_wrong_comment_publishes_nothing(db, web, head, page, root):
    other = store.publish(db, SEAT, "Other", _body("x"))
    away = comments.add(
        db, artifact_id=other.id, author_kind="human", author="jeremy", body="y"
    )
    for wrong in ("nosuchcomment", away.id):
        got = _update(web, head, page, "New.", [root.id, wrong])
        assert got.status_code == 422 and got.json()["detail"]["field"] == "answers"
    comments.resolve(db, root.id, by="jeremy")
    assert _update(web, head, page, "New.", [root.id]).status_code == 422
    assert store.get_owned(db, SEAT, page.id).current_version == 1
    assert not [r for r in _rows(db, page).values() if r.changed]


def test_the_same_page_again_says_nothing(db, web, head, page, root):
    got = _update(web, head, page, "The copy runs at night.", [root.id])
    assert got.status_code == 200 and got.json()["answered"] == []
    assert len(_rows(db, page)) == 1


# --- the columns ----------------------------------------------------------------------


@pytest.mark.usefixtures("fresh_schema")
def test_an_older_database_gets_the_columns(db):
    if not db.sqlite:
        pytest.skip("SQLite's step 52; Postgres runs the end of schema.sql")
    page = store.publish(db, SEAT, "Board", _body("one"))
    comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="x"
    )
    with db.connect() as conn:
        for name in ("options", "answer_to", "answer", "changed"):
            conn.execute(f"alter table comment drop column {name}")
        conn.execute("pragma user_version = 51")
    db.migrate()
    db.migrate()  # and again changes nothing
    row = next(iter(_rows(db, page).values()))
    assert (row.options, row.answer_to, row.answer, row.changed) == (None,) * 4
    with db.connect() as conn:
        assert conn.execute("pragma user_version").fetchone()[0] == (
            dbmod.SQLITE_SCHEMA_VERSION
        )


def test_the_postgres_schema_adds_them_too():
    schema = Path(comments.__file__).with_name("schema.sql").read_text()
    for name in ("options jsonb", "answer_to text", "answer text", "changed jsonb"):
        assert f"alter table comment add column if not exists {name};" in schema


# --- the commands and MCP -------------------------------------------------------------


def _decide(key_path, *args) -> int:
    return decide.main(["--key-file", str(key_path), *args])


def test_reply_ask_and_what_the_agent_reads_back(
    db, live, key_file, page, root, capsys
):
    path, _ = key_file
    given = ["--option", "a=Nights only", "--option", "b=All day = and night"]
    assert _decide(path, "reply", root.id, "--ask", "Which one?", *given) == 0
    assert "one press" in capsys.readouterr().out
    asked = next(r for r in _rows(db, page).values() if r.options)
    assert asked.body == "Which one?"
    assert [o["label"] for o in asked.options] == ["Nights only", "All day = and night"]
    comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body="Not on Friday",
        thread_root=root.id,
        answer=(asked.id, "b"),
    )
    assert _decide(path, "comments") == 0
    out = capsys.readouterr().out
    assert "options: (a) Nights only, (b) All day = and night" in out
    assert "ANSWER (b) All day = and night" in out and "remark: Not on Friday" in out


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["words", "--ask", "Which?", "--option", "a=x", "--option", "b=y"],
        ["words", "--option", "a=x"],
        ["--ask", "Which?", "--option", "a=x"],
        ["--ask", "Which?", "--option", "a=x", "--option", "a=y"],
        ["--ask", "Which?", "--option", "yes", "--option", "b=y"],
    ],
)
def test_a_wrong_reply_ask_sends_nothing(db, live, key_file, page, root, args):
    path, _ = key_file
    assert _decide(path, "reply", root.id, *args) == 2
    assert len(_rows(db, page)) == 1


def test_publish_update_answers(db, live, key_file, page, root, tmp_path, capsys):
    path, _ = key_file
    file = tmp_path / "page.html"
    file.write_text(_body("The copy runs all day."))
    base = ["--key-file", str(path), str(file), "--update", page.id, "--answers"]
    assert client.main([*base, "nosuchcomment"]) != 0
    assert store.get_owned(db, SEAT, page.id).current_version == 1
    capsys.readouterr()
    assert client.main([*base, root.id, "--note", "Longer now"]) == 0
    assert f"1 comment shows what changed: {root.id}" in capsys.readouterr().out
    assert _decide(path, "comments") == 0
    assert "changed the page in version 2: Longer now" in capsys.readouterr().out


def test_answers_needs_an_update(key_file, tmp_path):
    path, _ = key_file
    file = tmp_path / "page.html"
    file.write_text(_body("x"))
    got = client.main(["--key-file", str(path), str(file), "--answers", "abc"])
    assert got == 2


def test_mcp_takes_both(db, on, mcp_client, token):
    page = store.publish(db, "mcp-seat", "Board", _body("The copy runs at night."))
    root = comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="Enough?"
    )
    sent = {"page_id": page.id, "thread_root": root.id, "body": "Which one?"}
    call_tool(mcp_client, token, "comment", options=OPTIONS, **sent)
    asked = next(r for r in _rows(db, page).values() if r.options)
    assert asked.options == OPTIONS
    call_tool(
        mcp_client,
        token,
        "update_page",
        page_id=page.id,
        edits=[{"old_str": "at night", "new_str": "all day"}],
        answers=[root.id],
    )
    assert [r.changed["version"] for r in _rows(db, page).values() if r.changed] == [2]


def test_no_more_options_than_a_question_has(web, head, page, root):
    many = [{"letter": c, "label": c} for c in "abcdefg"]
    assert len(many) > decisions.MAX_OPTIONS
    assert _ask(web, head, page, root, options=many).status_code == 422
