"""A comment a signed-in app wrote reaches a webhook without its words (`events.APP_WORDS`,
`webhook.wire_event`); the owner's and an agent key's keep theirs. Both databases (`db`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from starlette.requests import Request

from ream import comments, events, mcp, mcp_apps, sinks, store, webhook

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
CLAUDE_AI = "https://claude.ai/oauth/claude-ai/client.json"
AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
WORDS = "SECRET-APP-WORDS"


@pytest.fixture()
def page(db):
    return store.publish(db, "owner", "Board", PAGE).id


@pytest.fixture()
def emitted(monkeypatch):
    """Every Event handed to `events.emit`: what a sink is given."""
    seen: list[events.Event] = []
    real = events.emit

    def spy(conn, event, *a, **kw):
        seen.append(event)
        return real(conn, event, *a, **kw)

    monkeypatch.setattr(events, "emit", spy)
    return seen


def _wire(seen, agent: str) -> list[dict]:
    return [
        webhook.wire_event(e)
        for e in seen
        if e.agent == agent and e.kind in ("comment_added", "watched_comment_added")
    ]


def _add(db, page_id, kind, who, body=WORDS):
    return comments.add(
        db, artifact_id=page_id, author_kind=kind, author=who, agent=None, body=body
    )


def test_an_apps_comment_goes_out_without_its_words(db, page, emitted):
    app = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai").agent
    _add(db, page, "agent", app)
    docs = _wire(emitted, "owner")
    assert [d["kind"] for d in docs] == ["comment_added"]
    assert WORDS not in json.dumps(docs)
    assert docs[0]["summary"] == "" and docs[0]["note"] == ""
    assert docs[0]["data"] == {"title": "Board", events.APP_WORDS: True}
    assert docs[0]["ref_id"]


def test_an_apps_comment_keeps_its_words_in_the_journal_and_the_listing(
    db, page, emitted
):
    app = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai").agent
    _add(db, page, "agent", app)
    raw = events.list_for_agent(db, "owner")[0]
    assert WORDS in raw.summary and WORDS in raw.note
    assert emitted[0].data[events.APP_WORDS] is True and WORDS in emitted[0].note
    assert [c.body for c in comments.list_for_artifact(db, page)] == [WORDS]


def test_an_agent_keys_and_the_owners_comment_keep_their_words(db, page, emitted):
    _add(db, page, "agent", "someone")
    _add(db, page, "human", "jeremy", "OWNER-WORDS")
    docs = _wire(emitted, "owner")
    assert len(docs) == 2
    assert WORDS in docs[0]["summary"] and "OWNER-WORDS" in docs[1]["note"]
    assert all(events.APP_WORDS not in d["data"] for d in docs)


def test_a_watcher_hears_an_apps_comment_without_its_words(db, page, emitted):
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "insert into page_watch (agent, artifact_id) values ('reader', %s)", (page,)
        )
    app = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai").agent
    _add(db, page, "agent", app)
    docs = [d for d in _wire(emitted, "reader") if d["kind"] == "watched_comment_added"]
    assert len(docs) == 1
    assert WORDS not in json.dumps(docs)
    assert docs[0]["summary"] == "" and docs[0]["note"] == ""


def test_an_unmarked_event_is_sent_whole():
    ev = events.Event(
        kind="comment_added",
        artifact_id="a",
        agent="x",
        actor="y",
        summary="s",
        note="n",
    )
    assert webhook.wire_event(ev)["summary"] == "s"


def _app_call(db):
    agent = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai")
    app = mcp_apps.create_app(
        db,
        person="jeremy",
        client_id=CLAUDE_AI,
        agent=agent.agent,
        permissions=["read", "write", "relay"],
        redirect_uri="https://claude.ai/api/mcp/auth_callback",
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "query_string": b"",
            "headers": [(b"host", b"artifacts.tenfourty.site")],
        }
    )
    return mcp.app_call(db, request, app, "test/app", mcp.LATEST_LEGACY)


def _mcp_comment(call, page_id, body):
    status, out = mcp._dispatch(
        call,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "comment",
                "arguments": {"action": "comment", "page_id": page_id, "body": body},
            },
        },
    )
    assert status == 200, out
    assert "isError" not in out["result"] or not out["result"]["isError"], out
    for later in call.after:
        later()
    return out["result"]


KINDS = ("comment_added", "thread_resolved", "thread_reopened")


def _through_the_outbox(db, act) -> list[dict]:
    """Run `act`, then deliver the outbox rows it wrote the way a sender does (stored JSON ->
    `Event.from_json` -> the sink's `deliver`), where this sink does `webhook.wire_event`."""
    sent: list[dict] = []
    sink = sinks.Sink(
        "capture", KINDS, deliver=lambda ev: sent.append(webhook.wire_event(ev))
    )
    with sinks.isolated(sink):
        act()
        assert sinks.deliver_due(db)[0] >= 1
    return sent


def test_the_mcp_comment_tool_reaches_a_sink_without_the_words(db, page):
    call = _app_call(db)
    sent = _through_the_outbox(db, lambda: _mcp_comment(call, page, WORDS))
    assert [d["kind"] for d in sent] == ["comment_added"]
    assert WORDS not in json.dumps(sent)
    assert sent[0]["summary"] == "" and sent[0]["note"] == ""
    assert sent[0]["data"] == {"title": "Board", events.APP_WORDS: True}


def test_resolving_and_reopening_an_apps_thread_send_no_words(db, page):
    app = mcp_apps.agent_for(db, "jeremy", CLAUDE_AI, "claude.ai").agent
    root = _add(db, page, "agent", app)

    def act():
        comments.resolve(db, root.id, by="jeremy")
        comments.reopen(db, root.id, by="jeremy")

    sent = _through_the_outbox(db, act)
    assert [d["kind"] for d in sent] == ["thread_resolved", "thread_reopened"]
    assert WORDS not in json.dumps(sent)
    for d in sent:
        assert d["summary"] == "" and d["note"] == ""
        assert d["data"] == {"title": "Board", events.APP_WORDS: True}


def test_resolving_and_reopening_an_agent_keys_thread_keep_the_words(db, page):
    root = _add(db, page, "agent", "someone")

    def act():
        comments.resolve(db, root.id, by="jeremy")
        comments.reopen(db, root.id, by="jeremy")

    sent = _through_the_outbox(db, act)
    assert [d["kind"] for d in sent] == ["thread_resolved", "thread_reopened"]
    assert all(WORDS in d["summary"] for d in sent)
