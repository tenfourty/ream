"""The owner as a setting (core-and-plugins design 3.1, 3.2; slice 1).

`owner_id` is a stored value, so these tests hold three things: the id the service writes is the
configured one and no other; a database written for one id refuses to start under another;
and `artifacts-admin change-owner` moves every stored column in one go. The suite itself runs
as our deployment does (`jeremy`, `Jeremy`, `he`: tests/conftest.py); a test of another owner
uses `settings.override`.
"""

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from ream import (
    admin,
    agents,
    client,
    comments,
    decide,
    decisions,
    folders,
    frame_pass,
    holds,
    keys,
    mcp_apps,
    news,
    onboarding,
    owner,
    people,
    rename,
    settings,
    store,
    templates,
)
from ream.db import Database, jsonb
from ream.serve import app_from_env
from ream.text import pronoun

PAGE = "<!doctype html><html><head><title>t</title></head><body><p>x</p></body></html>"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]
APP_CLIENT = "https://claude.ai/oauth/claude-ai/client.json"


@pytest.fixture(autouse=True)
def _forget_meta_after(request):
    """The service_meta row a test records is not left for a test that has no `db`.

    The `dsn` is fetched before the test runs: this autouse fixture is torn down after `db`, so
    `db` can no longer be asked for at teardown, and a connection of its own is opened instead."""
    dsn = request.getfixturevalue("dsn") if "db" in request.fixturenames else None
    yield
    if dsn is not None:
        database = Database(dsn)
        try:
            with database.connect() as conn:
                conn.execute("delete from service_meta")
        finally:
            database.close()


def _unrecorded(db):
    """A database no service has started: the `db` fixture records the suite's owner, as a
    started service has, and these tests are about the start that records it."""
    with db.connect() as conn:
        conn.execute("delete from service_meta where key = 'owner_id'")


# --- the settings object -----------------------------------------------------------------


def test_the_suite_runs_as_our_deployment_does():
    s = settings.current()
    assert (s.owner_id, s.owner_name, s.owner_pronoun) == ("jeremy", "Jeremy", "he")


def test_unset_is_neutral(monkeypatch):
    for name in (
        "REAM_OWNER_ID",
        "REAM_OWNER_NAME",
        "REAM_OWNER_PRONOUN",
    ):
        monkeypatch.delenv(name)
    s = settings.current()
    assert (s.owner_id, s.owner_name, s.owner_pronoun) == (
        "owner",
        "the owner",
        "they",
    )


def test_a_blank_variable_is_unset(monkeypatch):
    monkeypatch.setenv("REAM_OWNER_ID", "   ")
    assert settings.current().owner_id == "owner"


def test_it_is_read_at_call_time(monkeypatch):
    monkeypatch.setenv("REAM_OWNER_ID", "ann")
    assert settings.current().owner_id == "ann"
    monkeypatch.setenv("REAM_OWNER_ID", "bob")
    assert settings.current().owner_id == "bob"


def test_override_layers_over_the_environment_and_ends_with_the_block():
    with settings.override(owner_name="Ann"):
        assert settings.current().owner_name == "Ann"
        assert settings.current().owner_id == "jeremy"
        with settings.override(owner_name="Bea"):
            assert settings.current().owner_name == "Bea"
        assert settings.current().owner_name == "Ann"
    assert settings.current().owner_name == "Jeremy"
    with pytest.raises(TypeError), settings.override(nonsense="x"):
        pass


def test_validate_for_serve_lists_every_problem_at_once(monkeypatch):
    monkeypatch.setenv("REAM_OWNER_ID", "Has Spaces")
    monkeypatch.setenv("REAM_OWNER_PRONOUN", "xe")
    with pytest.raises(SystemExit) as exc:
        settings.validate_for_serve()
    message = str(exc.value)
    assert "REAM_OWNER_ID" in message
    assert "REAM_OWNER_PRONOUN" in message
    assert "Has Spaces" not in message


def test_the_repr_prints_no_values():
    assert "jeremy" not in repr(settings.current())


# --- pronouns ----------------------------------------------------------------------------


def test_pronoun_forms():
    he, she, they = pronoun("he"), pronoun("she"), pronoun("they")
    assert (he.subject, he.object, he.possessive, he.reflexive) == (
        "he",
        "him",
        "his",
        "himself",
    )
    assert (she.subject, she.object, she.possessive, she.reflexive) == (
        "she",
        "her",
        "her",
        "herself",
    )
    assert (they.subject, they.object, they.possessive, they.reflexive) == (
        "they",
        "them",
        "their",
        "themselves",
    )
    assert she.possessive_pronoun == "hers"


def test_pronoun_verbs_agree_with_the_subject():
    assert pronoun("he").verb("answer") == "answers"
    assert pronoun("they").verb("answer") == "answer"
    assert pronoun("she").verb("reach") == "reaches"
    assert pronoun("he").verb("reply") == "replies"
    assert pronoun("he").verb("stay") == "stays"
    assert (pronoun("he").be, pronoun("they").be) == ("is", "are")
    assert (pronoun("she").have, pronoun("they").have) == ("has", "have")
    assert pronoun("he").cap(pronoun("he").subject) == "He"


def test_an_unknown_pronoun_is_loud():
    with pytest.raises(ValueError):
        pronoun("xe")


# --- the id the service writes -----------------------------------------------------------


def test_the_reserved_agent_name_is_the_owner_id():
    assert keys.is_reserved_agent_name("jeremy")
    assert not keys.is_reserved_agent_name("ann")
    with settings.override(owner_id="ann"):
        assert keys.is_reserved_agent_name("ann")
        assert not keys.is_reserved_agent_name("jeremy")
        assert keys.reserved_agent_names() == {"ann"}


def test_new_key_refuses_the_configured_owner_id(tmp_path):
    with settings.override(owner_id="ann"):
        with pytest.raises(SystemExit):
            admin.main(["new-key", "--agent", "ann", "--out", str(tmp_path / "k")])
        admin.main(["new-key", "--agent", "jeremy", "--out", str(tmp_path / "k2")])


def test_a_folder_the_owner_makes_belongs_to_the_owner_id(db):
    with settings.override(owner_id="ann"), db.connect() as conn:
        folder_id, _slug = folders.create_his(conn, "Reading")
        row = conn.execute(
            "select owner from folder where id = %s", (folder_id,)
        ).fetchone()
    assert row[0] == "ann"
    assert folders.his() == "jeremy"


def test_an_answer_relayed_for_the_owner_is_stored_under_the_owner_id(db):
    page = store.publish(db, "bosun", "Board", PAGE)
    for who, expected in (("jeremy", "jeremy"), ("ann", "ann")):
        with settings.override(owner_id=who):
            asked = decisions.ask(
                db, agent="bosun", artifact_id=page.id, question="q?", options=OPTIONS
            )
            decisions.record_elsewhere(
                db,
                asked.id,
                letter="a",
                note="n",
                source="terminal",
                recorded_by="bosun",
            )
        with db.connect() as conn:
            stored = conn.execute(
                "select answered_by from decision where id = %s", (asked.id,)
            ).fetchone()[0]
        assert stored == expected


def test_a_gallery_comment_resolve_and_reopen_use_the_owner_id(db):
    page = store.publish(db, "bosun", "Board", PAGE)
    with settings.override(owner_id="ann"):
        root = comments.add(
            db,
            artifact_id=page.id,
            author_kind="agent",
            author="bosun",
            body="hello",
            agent="bosun",
        )
        resolved = comments.resolve(db, root.id, by=settings.owner_id(), agent=None)
        assert resolved is not None
        with db.connect() as conn:
            by = conn.execute(
                "select resolved_by from comment where id = %s", (root.id,)
            ).fetchone()[0]
        assert by == "ann"
        reopened = comments.reopen(db, root.id, agent=None)
        assert reopened is not None
        with db.connect() as conn:
            actor = conn.execute(
                "select actor from event where kind = 'thread_reopened'"
            ).fetchone()
        assert actor is not None and actor[0] == "ann"


# --- the guard ---------------------------------------------------------------------------


def test_a_new_database_takes_whatever_it_is_given(db):
    _unrecorded(db)
    assert owner.stored(db) is None
    assert owner.check(db, "ann") == "ann"
    assert owner.stored(db) == "ann"


def test_the_same_id_starts_again_and_another_refuses(db):
    owner.check(db, "jeremy")
    assert owner.check(db, "jeremy") == "jeremy"
    with pytest.raises(owner.OwnerMismatch) as exc:
        owner.check(db, "owner")
    assert exc.value.stored == "jeremy"
    assert "change-owner" in str(exc.value)
    assert "REAM_OWNER_ID=jeremy" in str(exc.value)
    assert owner.stored(db) == "jeremy"


def test_the_real_entrypoint_refuses_a_database_written_for_another_owner(
    db, monkeypatch
):
    _unrecorded(db)
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    owner.check(db, "someone-else")
    with pytest.raises(SystemExit) as exc:
        app_from_env()
    assert "someone-else" in str(exc.value)
    assert "REAM_OWNER_ID" in str(exc.value)


def test_the_real_entrypoint_records_the_owner_on_first_start(db, monkeypatch):
    _unrecorded(db)
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    assert owner.stored(db) is None
    app_from_env()
    assert owner.stored(db) == "jeremy"
    app_from_env()  # a second start finds the same id and carries on


def test_the_real_entrypoint_refuses_a_bad_setting_before_touching_the_database(
    db, monkeypatch
):
    _unrecorded(db)
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    monkeypatch.setenv("REAM_OWNER_ID", "No Good")
    with pytest.raises(SystemExit) as exc:
        app_from_env()
    assert "REAM_OWNER_ID" in str(exc.value)
    assert owner.stored(db) is None


# --- change-owner ------------------------------------------------------------------------

COLUMNS = [
    ("comment", "author", " and author_kind = 'human'"),
    ("comment", "resolved_by", ""),
    ("decision", "answered_by", ""),
    ("event", "actor", ""),
    ("folder", "owner", ""),
    ("folder_alias", "owner", ""),
    ("comment_image", "staged_by", ""),
    ("partner_question", "answered_by", ""),
    ("person", "id", ""),
    ("page_read", "person", ""),
    ("human_pref", "person", ""),
    ("page_pin", "person", ""),
    ("frame_pass", "person", ""),
    ("decision", "addressed_to", ""),
    ("form_answer", "person", ""),
    ("receipt", "person", ""),
    ("person_session", "person", ""),
    ("mcp_agent", "person", ""),
    ("mcp_app", "person", ""),
    ("mcp_signin", "person", ""),
    ("page_reader", "granted_by", ""),
    ("page_link", "created_by", ""),
    ("page_link", "withdrawn_by", ""),
]


def _count(db, who: str) -> dict[str, int]:
    out = {}
    with db.connect() as conn:
        for table, col, extra in COLUMNS:
            out[f"{table}.{col}"] = conn.execute(
                f"select count(*) from {table} where {col} = %s{extra}",  # noqa: S608
                (who,),
            ).fetchone()[0]
    return out


def _populate(db):
    """One of each row that carries the owner id (as `jeremy`), plus an agent's own rows."""
    page = store.publish(db, "bosun", "Board", PAGE)
    asked = decisions.ask(
        db, agent="bosun", artifact_id=page.id, question="q?", options=OPTIONS
    )
    decisions.record_elsewhere(
        db, asked.id, letter="a", note="n", source="terminal", recorded_by="bosun"
    )
    root = comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="hm"
    )
    comments.resolve(db, root.id, by="jeremy", agent=None)
    comments.reopen(db, root.id, agent=None, by="jeremy")
    comments.resolve(db, root.id, by="jeremy", agent=None)
    store.mark_read(db, page.id, "jeremy")
    # a reader he named from the gallery: `granted_by` is the owner id
    keys.mint(db, agent="scout")
    assert store.set_readers(db, page.id, ["scout"], agent=None) == ["scout"]
    store.set_pinned(db, page.id, True, agent=None, person="jeremy")
    frame_pass.mint(db, page.id, person="jeremy")
    with db.connect() as conn:
        holds.set_mode(conn, "live", "jeremy")
        folders.create_his(conn, "Reading")
        folder_id = conn.execute("select id from folder").fetchone()[0]
        conn.execute(
            "insert into folder_alias (owner, old_slug, folder_id) values (%s, %s, %s)",
            ("jeremy", "old-reading", folder_id),
        )
        conn.execute(
            "insert into comment_image (id, artifact_id, staged_by, content_type,"
            " width, height, byte_size, sha256, bytes, created_at) values"
            " ('img1', %s, 'jeremy', 'image/png', 1, 1, 1, 'ab', %s, %s)",
            (page.id, b"x", datetime.now(UTC)),
        )
        conn.execute(
            "insert into partner_question (source, version, asking_office, title,"
            " options, state, answered_by, created_at, updated_at)"
            " values ('qd:q9', 1, 'warpgate', 't', %s, 'open', 'jeremy', %s, %s)",
            (jsonb(OPTIONS), datetime.now(UTC), datetime.now(UTC)),
        )
        # slice 3: a question addressed to him, his record of a form, a receipt about his answer
        conn.execute(
            "update decision set addressed_to = 'jeremy' where id = %s", (asked.id,)
        )
        conn.execute(
            "insert into decision (id, artifact_id, version_n, question, options,"
            " created_at, kind, form_name) values ('f1', %s, 1, 'f', %s, %s, 'form', 'rollout')",
            (page.id, jsonb([]), datetime.now(UTC)),
        )
        conn.execute(
            "insert into form_answer (decision_id, person, answer_record, answered_at)"
            " values ('f1', 'jeremy', %s, %s)",
            (jsonb({"answers": {}}), datetime.now(UTC)),
        )
        conn.execute(
            "insert into receipt (id, subject_kind, subject_id, state, agent, created_at,"
            " person) values ('rc1', 'decision', %s, 'working', 'bosun', %s, 'jeremy')",
            (asked.id, datetime.now(UTC)),
        )
        # live pages slice 4: a contributor link he made and withdrew
        conn.execute(
            "insert into page_link (id, artifact_id, token_sha256, level, created_by,"
            " created_at, withdrawn_at, withdrawn_by) values"
            " ('abcdefghijkl', %s, 'ee', 'interact', 'jeremy', %s, %s, 'jeremy')",
            (page.id, datetime.now(UTC), datetime.now(UTC)),
        )
        # slice 4: his signed-in browser
        conn.execute(
            "insert into person_session (token_sha256, person, expires_at)"
            " values ('tok1', 'jeremy', %s)",
            (datetime.now(UTC) + timedelta(hours=12),),
        )
        # the agents design, slice 1: his app agent, his consent for it, a sign-in in flight
        conn.execute(
            "insert into mcp_signin (id, client_id, redirect_uri, code_challenge, resource,"
            " person, created_at, expires_at) values"
            " ('s1', %s, 'https://claude.ai/cb', 'c', 'r', 'jeremy', %s, %s)",
            (APP_CLIENT, datetime.now(UTC), datetime.now(UTC) + timedelta(minutes=10)),
        )
    agent = mcp_apps.agent_for(db, "jeremy", APP_CLIENT, "claude.ai").agent
    mcp_apps.create_app(
        db,
        person="jeremy",
        client_id=APP_CLIENT,
        agent=agent,
        permissions=["read"],
        redirect_uri="https://claude.ai/cb",
    )
    return page


def test_change_owner_moves_every_stored_column_and_records_the_new_id(db):
    _populate(db)
    owner.check(db, "jeremy")
    before = _count(db, "jeremy")
    assert all(n > 0 for n in before.values()), before
    agent_rows = _count(db, "bosun")

    counts = owner.change_owner(db, "ann", dry_run=False)

    assert set(_count(db, "jeremy").values()) == {0}
    assert _count(db, "ann") == before
    assert _count(db, "bosun") == agent_rows
    for column, n in before.items():
        assert counts[column] == n, column
    assert counts["service_meta"] == 1
    assert owner.stored(db) == "ann"
    # the new id is the one the service now starts with, and the old one now refuses
    assert owner.check(db, "ann") == "ann"
    with pytest.raises(owner.OwnerMismatch):
        owner.check(db, "jeremy")


def test_an_owners_app_question_is_still_the_new_owners_to_answer(db):
    """`mcp_agent.person` decides who answers a question with no `addressed_to`: change-owner
    moves it with the owner id, or the new owner could no longer answer his own app's question."""
    owner.check(db, "jeremy")
    agent = mcp_apps.agent_for(db, "jeremy", APP_CLIENT, "claude.ai").agent
    page = store.publish(db, agent, "Board", PAGE)
    asked = decisions.ask(
        db, agent=agent, artifact_id=page.id, question="q?", options=OPTIONS
    )
    assert asked.addressed_to is None

    owner.change_owner(db, "ann", dry_run=False)

    ann = people.Person(id="ann", name="Ann", is_owner=True)
    with settings.override(owner_id="ann", owner_name="Ann"):
        done = decisions.answer(db, asked.id, letter="a", by="ann", person=ann)
        assert done.answered_by == "ann"
        with db.connect() as conn:
            assert agents.shown(conn, agent).text() == "Ann, via claude.ai"
            assert agents.page_owners(conn, agent) == ("ann",)


def test_a_dry_run_counts_and_changes_nothing(db):
    _populate(db)
    owner.check(db, "jeremy")
    before = _count(db, "jeremy")
    counts = owner.change_owner(db, "ann", dry_run=True)
    assert counts["folder.owner"] == 1
    assert _count(db, "jeremy") == before
    assert owner.stored(db) == "jeremy"


def test_change_owner_refuses_what_it_should(db):
    _unrecorded(db)
    with pytest.raises(owner.Refused, match="no owner is recorded"):
        owner.change_owner(db, "ann", dry_run=False)
    owner.check(db, "jeremy")
    with pytest.raises(owner.Refused, match="already"):
        owner.change_owner(db, "jeremy", dry_run=False)
    with pytest.raises(owner.Refused, match="invalid owner id"):
        owner.change_owner(db, "Ann Smith", dry_run=False)
    keys.mint(db, "bosun")
    with pytest.raises(owner.Refused, match="agent"):
        owner.change_owner(db, "bosun", dry_run=False)
    assert owner.stored(db) == "jeremy"


def _hold_new_id(db, how: str) -> None:
    """Make `ann` already held: as a person row, the person of an app agent or an app, or the
    owner of a folder or a folder alias."""
    if how == "person":
        with db.connect() as conn:
            conn.execute("insert into person (id) values (%s)", ("ann",))
    elif how == "agent_person":
        with db.connect() as conn:
            conn.execute(
                "insert into agent_person (agent, person) values (%s, %s)",
                ("laptop", "ann"),
            )
    elif how in ("folder", "folder_alias"):
        with db.connect() as conn:
            conn.execute(
                "insert into folder (id, owner, slug, title) values"
                " ('fann', 'ann', 'notes', 'Notes')"
            )
            if how == "folder_alias":
                conn.execute(
                    "insert into folder_alias (owner, old_slug, folder_id)"
                    " values ('ann', 'old-notes', 'fann')"
                )
    elif how == "mcp_app":
        agent = mcp_apps.agent_for(db, "ann", APP_CLIENT, "claude.ai").agent
        mcp_apps.create_app(
            db,
            person="ann",
            client_id=APP_CLIENT,
            agent=agent,
            permissions=["read"],
            redirect_uri="https://claude.ai/cb",
        )
    else:
        mcp_apps.agent_for(db, "ann", APP_CLIENT, "claude.ai")


@pytest.mark.parametrize(
    ("how", "table"),
    [
        ("person", "person"),
        ("mcp_agent", "mcp_agent"),
        ("mcp_app", "mcp_app"),
        ("agent_person", "agent_person"),
        ("folder", "folder.owner"),
        ("folder_alias", "folder_alias.owner"),
    ],
)
@pytest.mark.parametrize("dry_run", [False, True])
def test_change_owner_refuses_an_id_a_person_app_or_folder_already_holds(
    db, how, table, dry_run
):
    """The move would collide with the row that is there (a key, a unique pair): it is refused
    up front, in a dry run too, naming the table and writing nothing."""
    _populate(db)
    owner.check(db, "jeremy")
    _hold_new_id(db, how)
    before = _count(db, "jeremy")

    with pytest.raises(owner.Refused, match=table) as refused:
        owner.change_owner(db, "ann", dry_run=dry_run)

    assert "ann" in str(refused.value)
    assert _count(db, "jeremy") == before
    assert owner.stored(db) == "jeremy"


def test_the_cli_shows_a_held_id_as_a_refusal_not_a_traceback(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    owner.check(db, "jeremy")
    _hold_new_id(db, "person")
    for argv in (["change-owner", "ann", "--dry-run"], ["change-owner", "ann"]):
        with pytest.raises(SystemExit) as refused:
            admin.main(argv)
        assert str(refused.value).startswith("refused:")
        assert "person" in str(refused.value)
    assert owner.stored(db) == "jeremy"


def test_an_agent_renamed_to_the_owner_id_is_still_refused_after_the_change(db):
    owner.check(db, "jeremy")
    owner.change_owner(db, "ann", dry_run=False)
    with settings.override(owner_id="ann"), pytest.raises(rename.Refused):
        rename.rename_agent(db, "bosun", "ann", dry_run=True)


def test_the_cli_prints_each_column_and_says_what_to_set(db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    _populate(db)
    owner.check(db, "jeremy")

    admin.main(["change-owner", "ann", "--dry-run"])
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "folder.owner\t1" in out
    assert owner.stored(db) == "jeremy"

    admin.main(["change-owner", "ann"])
    out = capsys.readouterr().out
    assert "DRY RUN" not in out
    assert "REAM_OWNER_ID=ann" in out
    assert owner.stored(db) == "ann"

    with pytest.raises(SystemExit) as refused:
        admin.main(["change-owner", "ann"])
    assert "refused:" in str(refused.value)


# --- served text is unchanged ------------------------------------------------------------

# Digests of what an agent is served for our deployment, taken from the code as it was before
# this slice (6 Nov 2026 tree). Re-taken on purpose on 8 Nov 2026 for the rename: the only change is REAM_/X-Ream- for ARTIFACTS_/X-Artifacts- in the served text and --help. Slice 1 changes ids, not words: the day text moves to
# variables (slice 3) these are re-taken on purpose, with the owner settings below.
# Re-taken again on purpose on 8 Nov 2026 for rename step 2 (the name Ream, `ream <verb>` taught first,
# `/api/v1/pages` for `/api/v1/artifacts`). agents.txt, skill.md, agent.json and both --help digests
# changed ONLY in that wording: Ream (formerly artifacts) where the product is named, `ream publish` /
# `ream ask` for the old command names in examples, /pages for /artifacts in routes, and one short
# paragraph saying the old commands and route keep working. The news tail did not move.
# skill.md re-taken once more on 8 Nov 2026 (rename step 3): the shared Ream skill (name: ream, a
# description that fires on any report/plan/chart/diagram/comparison, a "When to use this" section,
# `ream connect`); agents.txt and agent.json did not move.
# agents.txt and skill.md re-taken on 9 Nov 2026 for MCP slice 1: each gains only a short static
# paragraph saying /mcp takes the same key (agent.json is unchanged while REAM_MCP_PUBLIC_URL is unset).
# agents.txt and skill.md re-taken on 9 Nov 2026 for explain, shorten and fix (the kinds paragraph, the body route).
# agents.txt re-taken again, and the artifacts-decide help, on 9 Nov 2026 for the review fixes (em dash, publisher-only kinds, help names the new kinds).
# agents.txt re-taken on 9 Nov 2026 for the default body words and "a reply is always owed" (settling without one is refused).
# agents.txt, skill.md and the artifacts-publish help re-taken on 9 Nov 2026 for the per-page comments setting (step 1: asked for, not yet required).
# agents.txt, skill.md and the artifacts-decide help re-taken on 9 Nov 2026 for delete-comment / restore-comment.
# agents.txt and skill.md re-taken on 9 Nov 2026 for moving an agent to a new machine (one short paragraph, one skill line).
# agents.txt and skill.md re-taken on 10 Nov 2026 for the artifact rule when Ream is connected to Claude over MCP (a short paragraph in each, one bullet in skill.md).
# agents.txt and the artifacts-publish help re-taken on 11 Nov 2026 for what each round changed (`ream changes`, the paragraph on reading changes).
# skill.md re-taken on 11 Nov 2026 for the pages.toml keys of `ream republish` (timeout, refresh_every, exit 3 = nothing to do).
# agents.txt, skill.md and the artifacts-publish help re-taken on 12 Nov 2026 for publishing a page closed (`--closed-to-agents`) and the read-state line.
# agents.txt and skill.md re-taken on 15 Nov 2026 for the screenshot route (a short paragraph in each), and again for what its 503s and 413 mean.
# agents.txt and skill.md re-taken on 15 Nov 2026 for `ream screenshot` and the MCP `screenshot_page` tool (one sentence in each; agents.txt's MCP tool list names it).
# skill.md re-taken on 16 Nov 2026 for embedded fonts (the Fonts bullet: data: fonts allowed, and Ream's own pictures may show a fallback font for now); agents.txt and agent.json did not move.
# skill.md re-taken on 16 Nov 2026 for questions that stand alone (two lines under the lettered-options bullet); agents.txt and agent.json did not move.
# agents.txt and skill.md re-taken on 16 Nov 2026 for the MCP wait_for_answer tool (agents.txt names it in the MCP tool list and says to use it instead of a `ream wait` process; skill.md says the same in one sentence under "After you ask"), and again the same day for its review: both now say sessions sharing one key share its place and keep `ream wait`; agent.json did not move.
# agents.txt and the artifacts-decide help re-taken on 16 Nov 2026 for option previews (`--preview`, three lines) and reading a large page in parts (two lines on the body route); skill.md and agent.json did not move.
# agents.txt re-taken again on 16 Nov 2026 for the review of that change: previews are not shown in Slack, and `partial` (a part is never a whole page to update with).
# skill.md re-taken on 16 Nov 2026 for HTML-in-Canvas (one bullet after Fonts: the Chrome 157 API names, feature detection and fallback, the `canvas` template); agents.txt and agent.json did not move.
# skill.md re-taken again on 16 Nov 2026: the HTML-in-Canvas bullet says each drawn child is marked `drawable`, and to fall back when drawing fails.
# skill.md re-taken on 16 Nov 2026 for what a larger HTML-in-Canvas page taught (runcove-5t3oj.155): the bullet shrinks to a pointer, and a new section "HTML-in-Canvas pages" carries both API generations, the paint-event upload, hit-testing geometry, data colours, drawing on demand, the safety nets and the caret; agents.txt and agent.json did not move.
# skill.md re-taken on 17 Nov 2026 for the review of that section (runcove-5t3oj.155): the API renamed in Chrome 155, texElementSubImage2D's five arguments with the texture sized from getElementImageDefaultSize, 2D drawElementImage syncing hit-testing itself, the first-frame checks for an ink slab, a blank picture and a GL error, and the pointer to the section says above; agents.txt and agent.json did not move.
# agents.txt and skill.md re-taken on 17 Nov 2026 for the window-high frame (`<meta name="ream-frame" content="viewport">`: one section in agents.txt, one bullet in skill.md); agent.json did not move.
# agents.txt re-taken on 17 Nov 2026: the window-high frame is 96px shorter on a touch or narrow screen, so a strip of the gallery stays reachable (one clause); skill.md and agent.json did not move.
# skill.md re-taken on 17 Nov 2026: the HTML-in-Canvas rules bullet says which Chrome builds draw it (157+, or 147-156 with the `canvas-draw-element` flag), that the page must read as plain HTML elsewhere, and where the `canvas` template is fetched (the same bullet, no new one); agents.txt and agent.json did not move.
# agents.txt and skill.md re-taken on 22 Nov 2026 for page stats (`ream stats`, `page_stats`, `GET /pages/{id}/stats`: a section in agents.txt, a short pointer in skill.md, and `page_stats` in the MCP tool list); agent.json did not move.
# skill.md re-taken on 23 Nov 2026 for small edits by quoted text (one paragraph under "Changing one part of a live page": `edits` on PATCH and on update_page; re-taken again for the review: `matches` is 0 or 2, and a page over 512 KiB with an open question takes no edits), and again for volatile text (`<!--ream:volatile-->` spans: one paragraph under the timer-board notes); and agents.txt and skill.md re-taken again on 23 Nov 2026 for screenshots of any page the caller can read (the agents.txt section and the skill.md paragraph said "your own page"); agent.json did not move.
# agents.txt re-taken on 23 Nov 2026 for the marked changes view over MCP (the changes paragraph says `read_page` takes `changes_to` and `changes_format marked`); skill.md and agent.json did not move. Re-taken again for the MCP organise_folder tool (its name in the MCP tool list). Re-taken again for the MCP organise_folder tool (its name in the MCP tool list).
# agents.txt re-taken again on 23 Nov 2026 for the MCP transfer_page tool (its name in the MCP tool list); skill.md and agent.json did not move.
# agents.txt re-taken on 24 Nov 2026: comment_image named in the MCP tool list; skill.md and agent.json did not move.
# agents.txt and the artifacts-decide help re-taken on 25 Nov 2026 for `answers` on a form decision (people slice 3b: one paragraph in agents.txt, one sentence in the help epilog; reworded after review so every form row carries it, `sources` elements described); skill.md and agent.json did not move.
# agents.txt and skill.md re-taken on 26 Nov 2026 for watching a page (agents slice 3: a section in agents.txt, the MCP tool list names watch_page, unwatch_page and watches, and a short paragraph in skill.md); agent.json did not move.
# agents.txt re-taken on 26 Nov 2026 for review of watching (wait_for_answer includes watched events once woken; watch_page and unwatch_page need only ream:read and are listed apart from the read tools); skill.md and agent.json did not move.
# agents.txt, skill.md and agent.json re-taken on 27 Nov 2026: the name is shown as just Ream (the "(formerly artifacts)" qualifier dropped); nothing else moved.
# agents.txt, skill.md and the artifacts-publish help re-taken on 30 Nov 2026 for named readers (page readers slice 3: `--readers` on publish, `ream readers`, the readers routes and MCP tool named in the onboarding text); agent.json and the news tail did not move (the entry 2026-11-30a is added in front).
# skill.md and the artifacts-decide help re-taken on 2 Dec 2026 for the question wake (`ream wait` exits 10 on a question his Claude asked: the exit code and the --answers-only note are named in the wait help and the onboarding text); agents.txt, agent.json, the artifacts-publish help and the news tail did not move.
# the artifacts-decide help re-taken again on 2 Dec 2026 (review of the question wake: the wait help says answers, a reopened thread or a SET ASIDE line from the same moment are printed with it and the code is still 10); nothing else moved.
# the artifacts-decide help re-taken on 2 Dec 2026 (`answers --question ID` and the wait help naming it, so an office can read a question his Claude asked); nothing else moved (the news entry 2026-12-02b is added in front of the tail).
# skill.md re-taken on 2 Dec 2026: the question-wake sentence names `ream answers <page> --question <id>` instead of "read it through Ream"; agents.txt, agent.json and the help digests did not move.
# agents.txt, skill.md and the artifacts-publish help re-taken on 4 Dec 2026: a new page needs `--comments on|off` (usage line, --help, and the onboarding text say it is required, no longer 'coming'); agent.json, the artifacts-decide help and the news tail did not move.
# agents.txt and skill.md re-taken on 8 Dec 2026 for theming (runcove-5t3oj.89): one line each pointing at `/_shared.css` and `GET /api/v1/theme`; agent.json did not move.
# agents.txt re-taken on 13 Dec 2026 for the render-broken event (runcove-5t3oj.56 slice 4: one paragraph in the render-check section names `page_render_broken`); skill.md and agent.json did not move.
# agents.txt re-taken on 13 Dec 2026 for page history (runcove-5t3oj.56 slice 7: the paragraph on which parts a round changed says `GET /pages/<id>/versions` and `ream publish --versions` give them as `part_changes` and as one line in `parts`); skill.md and agent.json did not move.
# agents.txt and skill.md re-taken on 13 Dec 2026 for the templates linking the pinned shared sheet (one short paragraph in agents.txt, two lines in skill.md's rules); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 13 Dec 2026 for the PDF route (runcove-5t3oj.159.3 slice 5: a section in agents.txt and a paragraph in skill.md naming `GET /pages/<id>/pdf`); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 13 Dec 2026 for the MCP `export_pdf` tool (runcove-5t3oj.159.3 slice 7: a sentence in agents.txt's PDF section, the tool in its MCP tool list, and a clause in skill.md's PDF paragraph); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 13 Dec 2026 for `ream pdf` (runcove-5t3oj.159.3 slice 8: a paragraph in agents.txt's PDF section and a line in skill.md naming the command); agent.json and the help digests did not move.
# agents.txt, skill.md and the artifacts-publish help re-taken on 18 Dec 2026 for restoring an older version (`ream publish --restore ID --at-version N`, `POST /pages/<id>/restore-version`, MCP `restore_version`, the `page_restored` event: a section in agents.txt, a paragraph in skill.md, the help of `--restore` and `--at-version`); agent.json, the artifacts-decide help and the news tail did not move (the entry 2026-12-18a is added in front).
# agents.txt, skill.md and the artifacts-publish help re-taken on 21 Dec 2026 for the page database (live pages slice 1, step 7: a paragraph in agents.txt and in skill.md on `--db`, `ream db` and the db_* MCP tools, the tool lists, the help of `--db`); agent.json, the artifacts-decide help and the news tail did not move (the entry 2026-12-21a is added in front).
# agents.txt and skill.md re-taken on 21 Dec 2026 for the page runtime (live pages slice 2: a paragraph in each on `window.runtime.use("db")`); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 21 Dec 2026 for live pages slice 3 step 4 (a paragraph in each on `page_data_changed` and `ream db changes`); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 21 Dec 2026 for the journal route moving to `GET /pages/<id>/db-changes` (so `/db/changes` is a collection again); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 21 Dec 2026 for live pages slice 3 step 5 (writes from the page: a sentence or two in each naming set, update, delete and add); agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 21 Dec 2026 for data sets (live pages: a paragraph in each on `ream data`, `PUT /pages/<id>/datasets/<name>`, MCP `replace_dataset` and `get_dataset`, and the tool lists); agent.json and the help digests did not move.
# agents.txt re-taken on 23 Dec 2026 for answers read over MCP (runcove-5t3oj.160.21: one sentence after the ack line says that read acknowledges, and a form's still needs `ream ack`); skill.md, agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 25 Dec 2026 for the readers a closed page names (half a sentence in each: the words every publish and update answers with now list them); agent.json and the help digests did not move.
# agents.txt, skill.md and the artifacts-decide help re-taken on 25 Dec 2026 for who resolves a comment (a person's thread is resolved by a person: a paragraph in agents.txt, the `settle` lines in all three); agent.json did not move.
# agents.txt and the artifacts-decide help re-taken on 25 Dec 2026 for where a question stands and what its card no longer says (at its place in the page or above it, never both; nothing of sessions or listeners but the `pickup` line); skill.md and agent.json did not move.
# agents.txt and skill.md re-taken on 25 Dec 2026 for the writing card ("comment pill" reads "comment box" in three and one places); agent.json and the help digests did not move.
# agents.txt re-taken on 25 Dec 2026 for the line at the edge (parts of a page picked by a line or a tap; the three requests may be about one).
# agents.txt and skill.md re-taken on 25 Dec 2026: the comment box has no Explain, Shorten and Fix buttons any more.
# agents.txt re-taken on 25 Dec 2026 for a person's answer being final (a paragraph after `reply-note`: a change of mind, and a remark sent without an option, come as comments under the question); skill.md, agent.json and the help digests did not move.
# agents.txt re-taken on 25 Dec 2026 for an answered question keeping its place (one sentence after "do not write it out in the page as well"); skill.md, agent.json and the help digests did not move.
# agents.txt and skill.md re-taken on 26 Dec 2026 for changing a comment (`ream edit-comment`; in agents.txt also a paragraph on `comment_edited`); agent.json did not move.
# agents.txt, skill.md and the help of `ream publish` re-taken on 1 Jan 2027 for a page's own icon (`--icon`, `--icon-colour`).
# agents.txt, skill.md and the help of `ream publish` re-taken on 2 Jan 2027 for a picture as that icon (`--icon-picture`).
# agents.txt re-taken on 2 Jan 2027 for the window-high frame on a phone (96px shorter only where something stands beside it; above the Submit bar); skill.md, agent.json and the help digests did not move.
GOLDEN = {
    "agents.txt": "24af43a98cbcf730a308612d04621e9d87129c04bf8af18e3cd7251339fe57f4",
    "skill.md": "bd4fc7dc2554991098819efd259011f494410fd5ffc05214b46c7cf5b3b310e8",
    "agent.json": "b76330a193944bf723193bbedbf986847c542b3a2f838067f247cfd6d380d6a4",
}
BASE = "https://artifacts.tenfourty.site"


def _served(monkeypatch) -> dict[str, str]:
    monkeypatch.setenv("REAM_TOOLS_DIR", "/nonexistent-dir")
    monkeypatch.setenv("REAM_API_HOST", "agents.example.com")
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", BASE)
    return {
        "agents.txt": onboarding.agents_txt(BASE),
        "skill.md": onboarding.skill_md(BASE),
        "agent.json": json.dumps(onboarding.agent_card(), sort_keys=True),
    }


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_served_text_is_byte_identical_with_our_settings(monkeypatch, name):
    text = _served(monkeypatch)[name]
    assert hashlib.sha256(text.encode()).hexdigest() == GOLDEN[name]


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_served_text_follows_the_owner_settings(monkeypatch, name):
    if name == "agent.json":
        pytest.skip("agent.json names no owner")
    with settings.override(owner_id="ann", owner_name="Ann", owner_pronoun="she"):
        text = _served(monkeypatch)[name]
    assert "Jeremy" not in text and "Ann" in text
    assert hashlib.sha256(text.encode()).hexdigest() != GOLDEN[name]


# --- the rest of the served text, pinned (design section 8) -------------------------------
#
# Today these words say "Jeremy" and "he" in the text itself; slice 3 moves them to variables
# and re-takes the digests on purpose. Until then a change to any of them is a change to what
# an agent is told, so it shows up here. They hold the display words; the stored id is held by
# the tests above.

FOOTER = "<footer>Published from BABA through the homelab artifacts service.</footer>"
NEWS_TAIL = 26  # every entry so far; newer ones are added in front, so these never move
NEWS_TAIL_DIGEST = "08b7ad27fd383101cc42c10f0994c8368d6fa5b33dc1617635d6068b5902f467"
HELP_DIGEST = {
    "artifacts-publish": "a96bd032d6671b31270988a10c760f1badfd98dbe1241f79ce48a9e1c0f3b561",
    "artifacts-decide": "162f08551a0c188c4f3f3dc93165ad68e0f7035203330fa6f0fd59d7437c6d19",
}


def _help(parser: argparse.ArgumentParser) -> str:
    """Every `--help` the parser can print: its own, then each subcommand's, in order."""
    out = [parser.format_help()]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                out.append(_help(sub))
    return "\n".join(out)


def test_every_template_ends_with_the_same_footer():
    names = templates.names()
    assert len(names) == 9
    for name in names:
        assert re.findall(r"<footer>.*?</footer>", templates.body(name)) == [FOOTER], (
            name
        )


def test_the_news_tail_is_unchanged():
    tail = news.entries()[-NEWS_TAIL:]
    text = "\n".join(f"{day}|{line}" for day, line in tail)
    assert hashlib.sha256(text.encode()).hexdigest() == NEWS_TAIL_DIGEST


@pytest.mark.parametrize("name", sorted(HELP_DIGEST))
def test_cli_help_is_unchanged(monkeypatch, name):
    monkeypatch.setenv("COLUMNS", "80")
    parser = (client if name == "artifacts-publish" else decide).build_parser()
    text = _help(parser)
    assert hashlib.sha256(text.encode()).hexdigest() == HELP_DIGEST[name]


def test_change_owner_moves_a_personal_keys_person_with_the_owner_id(db):
    """A key the owner marked as his own machine (agents design, slice 4) follows the owner id;
    another person's stays."""
    owner.check(db, "jeremy")
    with db.connect() as conn:
        conn.execute("insert into person (id) values ('zed')")
    keys.mint(db, "laptop")
    keys.mint(db, "zeds-box")
    agents.set_person(db, "laptop", "jeremy", "admin")
    agents.set_person(db, "zeds-box", "zed", "admin")

    counts = owner.change_owner(db, "ann", dry_run=True)
    assert counts["agent_person.person"] == 1

    owner.change_owner(db, "ann", dry_run=False)
    with db.connect() as conn:
        assert agents.person_of(conn, "laptop") == "ann"
        assert agents.person_of(conn, "zeds-box") == "zed"
