"""A signed-in app's words in a question or an answer reach a webhook without them
(`events.APP_WORDS`, `webhook.wire_event`): `asked`, `answered` and `decision_answered`. A key
agent's question and the owner's tap on it keep theirs. Through the MCP tools and the outbox."""

from __future__ import annotations

import json

import pytest
from test_app_comment_sinks import PAGE, _app_call

from ream import decisions, events, keys, mcp, sinks, store, webhook

Q = "APP-QUESTION-WORDS"
LABEL = "APP-OPTION-LABEL"
NOTE = "APP-RELAY-WORDS"
OPTIONS = [{"letter": "a", "label": LABEL}, {"letter": "b", "label": "Beta"}]
KINDS = ("asked", "answered", "decision_answered")


@pytest.fixture()
def page(db):
    return store.publish(db, "owner", "Board", PAGE).id


def _tool(call, name, arguments):
    status, out = mcp._dispatch(
        call,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert status == 200, out
    assert not out["result"].get("isError"), out
    for later in call.after:
        later()
    return out["result"]


def _ask_as_app(call, page_id):
    result = _tool(
        call,
        "ask",
        {"page_id": page_id, "question": Q, "options": OPTIONS, "recommended": "a"},
    )
    return json.loads(result["content"][0]["text"])["id"]


def _ask_as_key(db, page_id):
    keys.mint(db, agent="owner")
    return decisions.ask(
        db,
        agent="owner",
        artifact_id=page_id,
        question="KEY-QUESTION-WORDS",
        options=[
            {"letter": "a", "label": "KEY-LABEL"},
            {"letter": "b", "label": "Beta"},
        ],
        recommended="a",
    ).id


def _delivered(db, act) -> list[dict]:
    sent: list[dict] = []
    sink = sinks.Sink(
        "capture", KINDS, deliver=lambda ev: sent.append(webhook.wire_event(ev))
    )
    with sinks.isolated(sink):
        act()
        sinks.deliver_due(db)
    return sent


def _only(sent, kind):
    docs = [d for d in sent if d["kind"] == kind]
    assert len(docs) == 1, sent
    return docs[0]


def _blank(doc):
    assert doc["summary"] == "" and doc["note"] == ""
    assert doc["data"].get(events.APP_WORDS) is True
    assert set(doc["data"]) <= {"title", events.APP_WORDS}


def test_an_apps_question_reaches_an_asked_sink_without_its_words(db, page):
    call = _app_call(db)
    sent = _delivered(db, lambda: _ask_as_app(call, page))
    doc = _only(sent, "asked")
    _blank(doc)
    for words in (Q, LABEL):
        assert words not in json.dumps(sent)


def test_a_tap_on_an_apps_question_sends_decision_answered_without_the_label(db, page):
    call = _app_call(db)
    holder: dict = {}

    def act():
        holder["id"] = _ask_as_app(call, page)
        decisions.answer(db, holder["id"], letter="a", note="HIS-WORDS", by="jeremy")

    sent = _delivered(db, act)
    _blank(_only(sent, "decision_answered"))
    answered = _only(sent, "answered")
    assert events.APP_WORDS not in answered["data"]
    assert "HIS-WORDS" in json.dumps(answered["data"])
    assert LABEL not in json.dumps(sent) and "HIS-WORDS" not in json.dumps(
        _only(sent, "decision_answered")
    )


def test_an_apps_relay_on_a_key_agents_question_sends_answered_without_its_words(
    db, page
):
    call = _app_call(db)
    decision_id = _ask_as_key(db, page)
    sent = _delivered(
        db,
        lambda: _tool(
            call,
            "record_answer",
            {"decision_id": decision_id, "letter": "b", "words": NOTE},
        ),
    )
    _blank(_only(sent, "answered"))
    assert NOTE not in json.dumps(sent)


def test_a_key_agents_question_and_the_owners_tap_keep_their_words(db, page):
    holder: dict = {}

    def act():
        holder["id"] = _ask_as_key(db, page)
        decisions.answer(db, holder["id"], letter="a", note="HIS-WORDS", by="jeremy")

    sent = _delivered(db, act)
    for kind in KINDS:
        doc = _only(sent, kind)
        assert events.APP_WORDS not in doc["data"]
    assert "KEY-LABEL" in _only(sent, "decision_answered")["summary"]
    assert _only(sent, "decision_answered")["note"] == "HIS-WORDS"
    assert "KEY-QUESTION-WORDS" in json.dumps(_only(sent, "asked")["data"])
    assert "HIS-WORDS" in json.dumps(_only(sent, "answered")["data"])


def test_a_key_agents_relay_on_its_own_question_keeps_its_words(db, page):
    decision_id = _ask_as_key(db, page)
    sent = _delivered(
        db,
        lambda: decisions.record_elsewhere(
            db, decision_id, letter="b", note=NOTE, source="terminal", recorded_by="ops"
        ),
    )
    doc = _only(sent, "answered")
    assert events.APP_WORDS not in doc["data"] and NOTE in json.dumps(doc["data"])


def test_a_key_agents_relay_on_an_apps_question_keeps_its_words_on_answered(db, page):
    call = _app_call(db)
    holder: dict = {}

    def act():
        holder["id"] = _ask_as_app(call, page)
        decisions.record_elsewhere(
            db,
            holder["id"],
            letter="b",
            note=NOTE,
            source="terminal",
            recorded_by="ops",
        )

    doc = _only(_delivered(db, act), "answered")
    assert events.APP_WORDS not in doc["data"] and NOTE in json.dumps(doc["data"])


def test_an_app_relaying_on_its_own_question_is_blanked(db, page):
    call = _app_call(db)
    holder: dict = {}

    def act():
        holder["id"] = _ask_as_app(call, page)
        _tool(
            call,
            "record_answer",
            {"decision_id": holder["id"], "letter": "b", "words": NOTE},
        )

    sent = _delivered(db, act)
    _blank(_only(sent, "answered"))
    assert NOTE not in json.dumps(sent)
