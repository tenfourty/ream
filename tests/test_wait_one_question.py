"""`ream wait QUESTION-ID`: only that question's answer ends it. Agents new to Ream typed it before
it existed, and `wait --page` kept giving them another question's answer."""

import json

import pytest
from test_client import key_file, live  # noqa: F401

from ream import comments, decide, decisions, settings, store

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]


@pytest.fixture()
def page(db, key_file):
    return store.publish(db, "ops-seat", "Board", PAGE, session="cove/1")


def _ask(db, page, question, agent="ops-seat"):
    return decisions.ask(
        db,
        agent=agent,
        artifact_id=page.id,
        question=question,
        options=OPTIONS,
        recommended="a",
        session="cove/1",
    ).id


def _answer(db, decision_id, letter="b"):
    decisions.answer(db, decision_id, letter=letter, note="", by=settings.owner_id())


def _wait(key_file, *args) -> int:
    return decide.main(["--key-file", str(key_file[0]), "wait", *args])


def test_only_that_questions_answer_ends_it(
    db, live, key_file, page, capsys, on_first_listen
):
    first, second = _ask(db, page, "Which one?"), _ask(db, page, "How often?")
    _answer(db, first)  # answered and not acknowledged: `--page` would print it at once

    def later():
        comments.add(
            db,
            artifact_id=page.id,
            author_kind="human",
            author=settings.owner_id(),
            body="a remark",
        )
        _answer(db, second)

    on_first_listen(later)
    assert _wait(key_file, second, "--timeout", "40s") == 0
    out = capsys.readouterr().out
    assert "How often?" in out and "(b) no" in out
    assert "Which one?" not in out and "a remark" not in out


def test_a_remark_that_asks_back_ends_it_until_it_is_replied_to(
    db, live, key_file, page, capsys, on_first_listen
):
    """A remark without an option leaves the question open: an agent that slept on would
    never hear that the person waits for it."""
    one, other = _ask(db, page, "Which one?"), _ask(db, page, "How often?")

    def remark(decision_id, body):
        return comments.add(
            db,
            artifact_id=page.id,
            author_kind="human",
            author=settings.owner_id(),
            body=body,
            anchor={"kind": "decision", "decision_id": decision_id},
        )

    remark(other, "elsewhere")
    on_first_listen(lambda: remark(one, "what does it cost?"))
    assert _wait(key_file, one, "--timeout", "40s") == 7
    out = capsys.readouterr().out
    assert "what does it cost?" in out and f'ream reply-note {one} "..."' in out
    assert "elsewhere" not in out
    assert _wait(key_file, one, "--json", "--timeout", "5s") == 7, "still owed"
    (thread,) = json.loads(capsys.readouterr().out)["threads"]
    assert thread["decision_id"] == one
    assert (
        decide.main(["--key-file", str(key_file[0]), "reply-note", one, "4 euros"]) == 0
    )
    capsys.readouterr()
    assert _wait(key_file, one, "--timeout", "1s") == 3
    _answer(db, one)
    assert _wait(key_file, one, "--timeout", "5s") == 0
    assert "(b) no" in capsys.readouterr().out


def test_an_answer_already_there_is_printed_at_once_even_when_acknowledged(
    db, live, key_file, page, capsys
):
    one = _ask(db, page, "Which one?")
    _answer(db, one)
    decisions.acknowledge(db, "ops-seat", one)
    assert _wait(key_file, one, "--json", "--timeout", "1s") == 0
    assert json.loads(capsys.readouterr().out)["id"] == one


def test_no_answer_is_coming(db, live, key_file, page, capsys):
    gone, parked = _ask(db, page, "Which one?"), _ask(db, page, "How often?")
    decisions.close(db, "ops-seat", gone)
    assert _wait(key_file, gone, "--timeout", "5s") == 9
    assert "WITHDRAWN" in capsys.readouterr().out
    store.set_archived(db, page.id, True, agent="ops-seat")
    assert _wait(key_file, parked, "--timeout", "5s") == 9
    assert "How often?" in capsys.readouterr().out


def test_nothing_by_the_time_limit(db, live, key_file, page, capsys):
    one = _ask(db, page, "Which one?")
    assert _wait(key_file, one, "--timeout", "1s") == 3
    assert f"no answer to {one} yet" in capsys.readouterr().err


def test_another_kind_of_id(db, live, key_file, page, capsys):
    one = _ask(db, page, "Which one?")
    _answer(db, one)
    # A page's id waits for the page.
    assert _wait(key_file, page.id, "--timeout", "5s") == 0
    assert "Which one?" in capsys.readouterr().out
    # Another agent's question reads as one that is not there.
    theirs = store.publish(db, "other-seat", "Theirs", PAGE)
    foreign = _ask(db, theirs, "Whose?", agent="other-seat")
    for unknown in (foreign, "nosuchthing"):
        assert _wait(key_file, unknown, "--timeout", "5s") == 1
        said = capsys.readouterr()
        assert "no question of yours has the id" in said.err
        assert "Whose?" not in said.out + said.err
    assert _wait(key_file, one, "--page", page.id) == 2
