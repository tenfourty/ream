"""`ream wait` and a question a signed-in app asked on the office's page (runcove-5t3oj.181, piece 4
of .92; Jeremy, 1 Dec 2026): the wait wakes on `question_asked`, prints a fixed line and the
question's link and never the question's text (nor any other word the app wrote), exits 10, and
does not move its cursor past an event it did not report."""

import json

import pytest
from test_client import key_file, live  # noqa: F401
from test_mcp_reach import _app, _as, _tool

from ream import decide, decisions, events, settings, store

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]
# Distinctive words the app wrote: none of them may reach a waiter's output.
MARKER = "ZEBRA-QUESTION-MARKER"
LABEL = "ZEBRA-OPTION-LABEL"
TITLE = "ZEBRA-TOPIC-TITLE"


@pytest.fixture()
def page(db, key_file):
    return store.publish(db, "ops-seat", "Board", PAGE, session="cove/1")


def _app_asks(db, page_id, app=None, question=MARKER):
    app = app or _app(db)
    out = _tool(
        _as(db, app),
        "ask",
        page_id=page_id,
        question=f"{question} ship it?",
        options=[
            {"letter": "a", "label": f"{LABEL} yes"},
            {"letter": "b", "label": "no"},
        ],
        context=f"{MARKER} context",
        topic={"id": "t1", "title": TITLE},
    )
    assert out["isError"] is False, out
    return app, out["structuredContent"]["id"]


def _remember(into: dict, made) -> None:
    into["app"], into["id"] = made


def _wait(path, monkeypatch, *args, session="cove/1") -> int:
    monkeypatch.setenv("REAM_SESSION", session)
    return decide.main(["--key-file", str(path), "wait", *args])


def _no_app_words(text: str) -> None:
    for word in (MARKER, LABEL, TITLE):
        assert word not in text


def test_the_wait_wakes_on_a_question_and_prints_a_fixed_line_with_its_link(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    asked = {}
    on_first_listen(lambda: _remember(asked, _app_asks(db, page.id)))
    code = _wait(path, monkeypatch, "--page", page.id, "--timeout", "40s")
    assert code == decide._QUESTION_EXIT == 10
    captured = capsys.readouterr()
    link = f"{live}/a/{page.id}#q-{asked['id']}"
    assert f"QUESTION ASKED on your page: {link}" in captured.out
    _no_app_words(captured.out + captured.err)


def test_the_json_form_carries_ids_and_the_link_and_no_words(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    asked = {}
    on_first_listen(lambda: _remember(asked, _app_asks(db, page.id)))
    code = _wait(path, monkeypatch, "--page", page.id, "--json", "--timeout", "40s")
    assert code == 10
    out = capsys.readouterr().out
    _no_app_words(out)
    line = next(ln for ln in out.splitlines() if ln.startswith("{"))
    view = json.loads(line)
    assert view["event"] == "question_asked"
    assert view["decision"] == asked["id"]
    assert view["page"] == page.id
    assert view["by"] == asked["app"].agent
    assert view["link"] == f"{live}/a/{page.id}#q-{asked['id']}"
    assert set(view) == {"event", "decision", "page", "by", "at", "session", "link"}


def test_an_answers_only_wait_still_wakes_on_a_question(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    on_first_listen(lambda: _app_asks(db, page.id))
    code = _wait(
        path, monkeypatch, "--page", page.id, "--answers-only", "--timeout", "40s"
    )
    assert code == 10
    captured = capsys.readouterr()
    assert "QUESTION ASKED on your page" in captured.out
    _no_app_words(captured.out + captured.err)


def test_the_office_wide_wait_wakes_on_its_own_pages_question(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    on_first_listen(lambda: _app_asks(db, page.id))
    assert _wait(path, monkeypatch, "--timeout", "40s") == 10
    assert "QUESTION ASKED on your page" in capsys.readouterr().out


def test_a_question_on_another_offices_page_does_not_wake_this_office(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    theirs = store.publish(db, "ops-seat", "Theirs", PAGE, session="other/9")
    on_first_listen(lambda: _app_asks(db, theirs.id))
    assert _wait(path, monkeypatch, "--timeout", "3s") == 3
    assert "QUESTION ASKED" not in capsys.readouterr().out


def test_an_answer_that_lands_with_the_question_is_not_lost(
    db, live, key_file, page, capsys, monkeypatch
):
    # Both reach the first hold together. The wake reports the question and exits; the answer
    # was not reported, so it is still unacknowledged and the next wait prints it first.
    path, _ = key_file
    mine = decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=page.id,
        question="mine?",
        options=OPTIONS,
        session="cove/1",
    )
    real = decide._request
    done = []

    def both_land_first(method, url, *args, **kwargs):
        if "&wait=" in url and not done:
            done.append(_app_asks(db, page.id))
            decisions.answer(db, mine.id, letter="a", by=settings.owner_id())
        return real(method, url, *args, **kwargs)

    monkeypatch.setattr(decide, "_request", both_land_first)
    assert _wait(path, monkeypatch, "--page", page.id, "--timeout", "40s") == 10
    assert "QUESTION ASKED on your page" in capsys.readouterr().out
    monkeypatch.setattr(decide, "_request", real)
    assert _wait(path, monkeypatch, "--page", page.id, "--timeout", "40s") == 0
    out = capsys.readouterr().out
    assert mine.id in out and "QUESTION ASKED" not in out


def test_the_event_carries_the_pages_session(db, page):
    app, qid = _app_asks(db, page.id)
    told = [
        r
        for r in events.list_for_agent(db, "ops-seat", since=0)
        if r.kind == "question_asked"
    ]
    assert [(t.ref_id, t.actor, t.session) for t in told] == [
        (qid, app.agent, "cove/1")
    ]
    assert decisions.get_owned(db, app.agent, qid).asked_by == app.agent
