"""An answer an agent is given over MCP is marked as picked up (runcove-5t3oj.160.21).

Only the asking agent's own read of the answer itself marks it: never another agent's read, a
look that was cut short before the answer, a list that only says an answer exists (a form's
event), nor the read of an answer that a newer one has replaced."""

import pytest
from test_mcp import (  # noqa: F401
    PAGE,
    call_tool,
    client,
    on,
    token,
)
from test_mcp_reach import _app, _as, _as_key, _tool
from test_mcp_relay import _form

from ream import decisions, events, formanswer, keys, mcp_tools, settings, store

OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]


@pytest.fixture()
def asked(db, token):
    page = store.publish(db, "mcp-seat", "Mine", PAGE.format("my body"))
    return decisions.ask(
        db, agent="mcp-seat", artifact_id=page.id, question="Ship it?", options=OPTIONS
    )


def _answer(db, decision_id, letter="a"):
    decisions.answer(db, decision_id, letter=letter, by=settings.owner_id())


def _seen_by(db, decision_id, agent="mcp-seat"):
    row = decisions.get_owned(db, agent, decision_id)
    return row.acknowledged_by


def _start(client, token):
    """The key's first look, so its feed starts before the answer."""
    error, out = call_tool(client, token, "whats_new")
    assert not error, out


@pytest.mark.parametrize("tool", ["whats_new", "wait_for_answer"])
def test_the_askers_read_marks_the_answer(client, on, token, db, asked, tool):
    _start(client, token)
    _answer(db, asked.id)
    assert _seen_by(db, asked.id) is None
    error, out = call_tool(client, token, tool)
    assert not error, out
    assert [e["ref_id"] for e in out["events"]] == [asked.id]
    assert _seen_by(db, asked.id) == "mcp-seat"
    assert decisions.get_owned(db, "mcp-seat", asked.id).closed_at is None


def test_a_second_read_does_not_move_the_time(client, on, token, db, asked):
    _start(client, token)
    _answer(db, asked.id)
    call_tool(client, token, "whats_new")
    first = decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at
    error, out = call_tool(client, token, "whats_new", since=0)
    assert not error and out["events"], out
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at == first


def test_an_answer_past_the_limit_is_not_marked(client, on, token, db, asked):
    second = decisions.ask(
        db,
        agent="mcp-seat",
        artifact_id=asked.artifact_id,
        question="And this?",
        options=OPTIONS,
    )
    _start(client, token)
    _answer(db, asked.id)
    _answer(db, second.id)
    error, out = call_tool(client, token, "whats_new", limit=1)
    assert not error and out["more"], out
    assert _seen_by(db, asked.id) == "mcp-seat"
    assert _seen_by(db, second.id) is None


def test_another_agents_read_marks_nothing(client, on, db, asked):
    other = keys.mint(db, agent="other")[0]
    _start(client, other)
    _answer(db, asked.id)
    for tool, args in (
        ("whats_new", {"since": 0}),
        ("read_page", {"page_id": asked.artifact_id}),
    ):
        error, out = call_tool(client, other, tool, **args)
        assert not error, out
    assert _seen_by(db, asked.id) is None


def test_the_question_list_marks_nothing(client, on, token, db, asked):
    _answer(db, asked.id)
    error, out = call_tool(client, token, "questions")
    assert not error, out
    assert _seen_by(db, asked.id) is None


def test_reading_an_older_answer_does_not_mark_the_newer_one(db, asked):
    decisions.record_elsewhere(
        db, asked.id, letter="a", note="", source="terminal", recorded_by="mcp-seat"
    )
    old = events.list_for_agent(db, "mcp-seat")
    _answer(db, asked.id, "b")
    decisions.acknowledge_read(db, "mcp-seat", old)
    assert _seen_by(db, asked.id) is None
    decisions.acknowledge_read(db, "mcp-seat", events.list_for_agent(db, "mcp-seat"))
    assert _seen_by(db, asked.id) == "mcp-seat"


def test_a_forms_event_does_not_mark_its_answers(db):
    """The event says how many fields were answered, never what was: nobody has read it."""
    _page, did = _form(db)
    formanswer.submit(db, did, version=1, values={"why": "mine"})
    out = _tool(_as_key(db, "office"), "whats_new", since=0)["structuredContent"]
    assert did in [e["ref_id"] for e in out["events"]]
    assert _seen_by(db, did, "office") is None


def test_an_app_marks_only_the_question_it_asked(db):
    app = _app(db)
    page = store.publish(db, "office", "Theirs", PAGE.format("x"))
    asked = _tool(
        _as(db, app), "ask", page_id=page.id, question="Ship?", options=OPTIONS
    )
    did = asked["structuredContent"]["id"]
    _answer(db, did)
    _tool(_as_key(db, "office"), "whats_new", since=0)
    assert _seen_by(db, did, app.agent) is None
    _tool(_as(db, app), "whats_new")
    assert _seen_by(db, did, app.agent) == app.agent


def test_an_answer_lost_to_a_hung_up_client_is_not_marked(db, monkeypatch):
    page = store.publish(db, "office", "Mine", PAGE.format("x"))
    did = decisions.ask(
        db, agent="office", artifact_id=page.id, question="Ship?", options=OPTIONS
    ).id
    app = _app(db)
    asked = _tool(
        _as(db, app), "ask", page_id=page.id, question="Ship?", options=OPTIONS
    )["structuredContent"]["id"]
    _answer(db, did)
    _answer(db, asked)
    monkeypatch.setattr(mcp_tools, "_gone", lambda _call: True)
    out = _tool(_as(db, app), "wait_for_answer", seconds=5)["structuredContent"]
    assert [e["ref_id"] for e in out["events"]] == [asked]
    assert _seen_by(db, asked, app.agent) is None
