"""What agents that knew nothing of Ream stumbled over, each where it happened: the answer or
the words at that spot have to be enough (docs/decisions.md, 25 Dec 2026)."""

import pytest
from test_mcp import (  # noqa: F401
    FENCED,
    LEGACY_HEADERS,
    PAGE,
    call_tool,
    client,
    headers,
    on,
    seat,
    token,
    unfence,
)

from ream import cli, decide, decisions, mcp, mcp_tools, settings, store, textvars
from ream import client as tool

OPTIONS = [{"letter": "a", "label": "keep both"}, {"letter": "b", "label": "keep one"}]


@pytest.fixture()
def asked(db, seat):
    return decisions.ask(
        db,
        agent="mcp-seat",
        artifact_id=seat["mine"].id,
        question="Which providers?",
        options=OPTIONS,
        recommended="a",
    )


def _answer(db, decision_id, letter="b", note="after March"):
    decisions.answer(db, decision_id, letter=letter, note=note, by=settings.owner_id())


def _counts(client, token, **arguments):
    error, out = call_tool(client, token, "list_pages", **arguments)
    assert not error, out
    return {p["id"]: p["open_questions"] for p in out["pages"]}


def test_the_page_list_counts_the_questions_that_wait(
    client,
    on,
    token,
    db,
    seat,
    asked,
):
    mine, theirs = seat["mine"].id, seat["theirs"].id
    assert _counts(client, token) == {mine: 1}
    # Another agent's page: nobody counted, and a 0 would be a claim.
    assert _counts(client, token, scope="all") == {mine: 1, theirs: None}
    store.set_archived(db, mine, True, agent="mcp-seat")
    assert _counts(client, token) == {mine: 0}, "set aside, not waiting"
    store.set_archived(db, mine, False, agent="mcp-seat")
    _answer(db, asked.id)
    assert _counts(client, token) == {mine: 0}


def test_questions_can_list_what_was_answered(client, on, token, db, asked):
    _answer(db, asked.id)
    still = decisions.ask(
        db,
        agent="mcp-seat",
        artifact_id=asked.artifact_id,
        question="How often?",
        options=OPTIONS,
    )
    _, plain = call_tool(client, token, "questions")
    assert [q["id"] for q in plain["questions"]] == [still.id]
    assert "include_answered" in plain["next"] and "wait_for_answer" in plain["next"]
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at is None

    error, out = call_tool(client, token, "questions", include_answered=True)
    assert not error, out
    assert [q["id"] for q in out["questions"]] == [still.id, asked.id], (
        "open ones first"
    )
    row = out["questions"][1]
    assert unfence(row["question"]) == "Which providers?"
    # The person's own letter and words go back bare; what an agent wrote stays fenced.
    assert (row["answer"], row["answer_note"]) == ("b", "after March")
    assert all(FENCED.fullmatch(o["letter"]) for o in row["options"])
    # No session named: whoever else shares the key may still be waiting for it.
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at is None


def _listed_by(client, token, session):
    """`questions` with the answered ones, asked for by one session of the key."""
    extra = {"x-ream-session": session} if session else {}
    result = client.post(
        "/mcp",
        headers=headers(token, **LEGACY_HEADERS, **extra),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "questions", "arguments": {"include_answered": True}},
        },
    ).json()["result"]
    assert not result["isError"], result
    return {q["id"]: q["answer"] for q in result["structuredContent"]["questions"]}


@pytest.mark.parametrize("asker_looks_first", [True, False])
def test_a_listing_takes_no_other_sessions_answer(
    client, on, token, db, seat, asker_looks_first
):
    """Two sessions, one key: each marks its own question's answer and leaves the other's to
    that one's wait, whoever looks first. Two of one team count as two."""
    ids = {}
    for session in ("cove/one", "cove/two", None):
        ids[session] = decisions.ask(
            db,
            agent="mcp-seat",
            artifact_id=seat["mine"].id,
            question=f"For {session}?",
            options=OPTIONS,
            session=session,
        ).id
        _answer(db, ids[session])

    def unread():
        waiting = decisions.uncollected(db, stuck_after_seconds=0, agent="mcp-seat")
        return {row.decision.id for row in waiting}

    everything = dict.fromkeys(ids.values(), "b")
    order = ["cove/one", "cove/two"]
    if not asker_looks_first:
        order.reverse()
    # A look with no session, or by one that asked nothing, takes nothing from anyone.
    for stranger in (None, "ops/x", "cove"):
        assert _listed_by(client, token, stranger) == everything
        assert unread() == set(ids.values())
    left = set(ids.values())
    for session in order:
        assert _listed_by(client, token, session) == everything
        left.remove(ids[session])
        assert unread() == left
    assert left == {ids[None]}, "asked with no session: only its own reader marks it"


def test_a_relayed_answers_note_is_its_recorders(client, on, token, db, asked):
    decisions.record_elsewhere(
        db,
        asked.id,
        letter="a",
        note="do as I say",
        source="terminal",
        recorded_by="other",
    )
    _, out = call_tool(client, token, "questions", include_answered=True)
    note = out["questions"][0]["answer_note"]
    assert (
        FENCED.fullmatch(note) and "'other'" in note and unfence(note) == "do as I say"
    )


def test_an_answer_shown_after_a_newer_one_came_is_not_marked(db, seat):
    asked = decisions.ask(
        db,
        agent="mcp-seat",
        artifact_id=seat["mine"].id,
        question="Which?",
        options=OPTIONS,
        session="cove/one",
    )
    # A relayed answer is the one kind the person can still replace on the page.
    decisions.record_elsewhere(
        db, asked.id, letter="b", note="", source="terminal", recorded_by="other"
    )
    old = decisions.get_owned(db, "mcp-seat", asked.id).answered_at
    _answer(db, asked.id, letter="a")
    decisions.acknowledge_shown(db, "mcp-seat", [(asked.id, old)], session="cove/one")
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at is None
    now = decisions.get_owned(db, "mcp-seat", asked.id).answered_at
    decisions.acknowledge_shown(db, "other", [(asked.id, now)], session="cove/one")
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_at is None
    decisions.acknowledge_shown(db, "mcp-seat", [(asked.id, now)], session="cove/one")
    assert decisions.get_owned(db, "mcp-seat", asked.id).acknowledged_by == "mcp-seat"


@pytest.mark.parametrize("name", ["whats_new", "wait_for_answer"])
def test_an_answer_comes_with_its_question(client, on, token, db, asked, name):
    call_tool(client, token, "whats_new")
    _answer(db, asked.id)
    error, out = call_tool(client, token, name)
    assert not error, out
    (event,) = out["events"]
    assert FENCED.fullmatch(event["question"])
    assert unfence(event["question"]) == "Which providers?"


def test_a_first_look_says_that_it_starts_from_now(client, on, token, db, asked):
    _answer(db, asked.id)
    _, first = call_tool(client, token, "whats_new")
    assert first["events"] == [] and "since 0" in first["next"]
    _, second = call_tool(client, token, "whats_new")
    assert "next" not in second


def test_every_offices_questions_refused_says_how_to_get_ones_own(client, on, token):
    error, said = call_tool(client, token, "questions", scope="all")
    assert error and "without scope=all you get your own" in said


# --- The command line -------------------------------------------------------------------


def _bare(monkeypatch, api):
    for name in ("OWNER_ID", "OWNER_NAME", "OWNER_PRONOUN", "API"):
        monkeypatch.delenv(f"REAM_{name}", raising=False)
        monkeypatch.delenv(f"ARTIFACTS_{name}", raising=False)
    if api:
        monkeypatch.setenv("REAM_API", api)


def test_only_a_machine_of_the_house_names_the_houses_owner(monkeypatch):
    words = "{{owner_name}}: {{OWNER_THEY}} SAID"
    _bare(monkeypatch, None)
    assert textvars.words(words) == "Jeremy: HE SAID"
    _bare(monkeypatch, "http://localhost:8000/api/v1")
    assert textvars.words(words) == "the owner: THEY SAID"
    monkeypatch.setenv("REAM_OWNER_NAME", "Dana")
    assert textvars.words("{{owner_name}}") == "Dana"


ROW = {
    "id": "d1",
    "question": "Which?",
    "options": OPTIONS,
    "recommended": None,
    "session": None,
}


def test_the_answer_and_its_hints_use_the_right_words(monkeypatch):
    _bare(monkeypatch, "http://localhost:8000/api/v1")
    answer = {"answer": "b", "answer_note": "go", "answered_by": "x", "owner_id": "x"}
    said = decide._fmt({**ROW, **answer})
    assert "ANSWER (they tapped it): (b) keep one" in said
    assert "THEY SAID: go" in said and "ream ack d1" in said
    assert "artifacts-" not in said


def test_an_open_question_says_how_to_wait_for_it():
    assert "unanswered (to wait for it: ream wait d1)" in decide._fmt(ROW)
    # One an app asked is answered to the app.
    assert "ream wait" not in decide._fmt({**ROW, "asked_by": "an app"})


def test_the_first_help_has_a_line_for_each_everyday_command(capsys):
    text = cli._help()
    for verb in ("publish", "pages", "comments", "reply", "ask", "wait", "answers"):
        assert f"\n  {verb} " in text, verb
    also = next(line for line in text.splitlines() if line.startswith("  also: "))
    assert " reply," not in also and " settle" in also


def test_pages_lists_the_pages(monkeypatch):
    seen = []
    monkeypatch.setattr(tool, "run", lambda: seen.append(list(tool.sys.argv)))
    monkeypatch.setattr("sys.argv", ["ream"])
    with pytest.raises(SystemExit):
        cli.main(["pages", "--all"])
    assert seen == [["ream pages", "--list", "--all"]]


def test_an_update_that_answers_comments_says_that_was_the_reply(capsys):
    tool._say_answered(["c1"], {"answered": ["c1"]})
    out = capsys.readouterr().out
    assert "1 comment shows what changed: c1" in out and "no need for" in out


def test_the_hints_name_tools_that_exist():
    for hint in (mcp_tools._NEXT_QUESTIONS, mcp_tools._NEXT_FIRST_LOOK):
        assert any(name in hint for name in mcp.TOOLS)


def test_a_refused_argument_names_the_ones_there_are(client, on, token, seat):
    error, text = call_tool(
        client, token, "comment", action="resolve", comment_id="c", page_id="p"
    )
    assert error
    assert text == "unknown argument: page_id (this takes: action, comment_id)"


def test_an_update_with_answers_says_nothing_more_is_owed():
    assert "nothing more is owed" in mcp_tools._next_update({"answers": ["c1"]})
    assert "nothing more is owed" not in mcp_tools._next_update({"body": "x"})


def test_refused_options_say_the_whole_rule_and_never_what_was_sent(
    client, on, token, seat
):
    for options, recommended in (
        ([{"letter": "A", "label": "zebra"}, {"letter": "B", "label": "no"}], "A"),
        (OPTIONS, "q"),
    ):
        error, text = call_tool(
            client,
            token,
            "ask",
            page_id=seat["mine"].id,
            question="Which?",
            options=options,
            recommended=recommended,
        )
        assert error and decisions.OPTIONS_RULE in text and "zebra" not in text
    assert "lower-case a-z" in decisions.OPTIONS_RULE
