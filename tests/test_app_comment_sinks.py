"""A comment a signed-in app wrote reaches a webhook without its words (`events.APP_WORDS`,
`webhook.wire_event`); the owner's and an agent key's keep theirs. Both databases (`db`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from ream import comments, events, mcp_apps, store, webhook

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
