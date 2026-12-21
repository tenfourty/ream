"""SQLite step 50 (live pages slice 4): `page_link` and the two `link_ref` columns, once and again.
SQLite only; Postgres runs the end of `schema.sql`."""

from datetime import UTC, datetime

import pytest

from ream import db as dbmod
from ream import store

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"


def _all(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _sqlite_only(db) -> None:
    if not db.sqlite:
        pytest.skip("SQLite's step 50; Postgres runs the end of schema.sql")


def _columns(db, table):
    return {r[1] for r in _all(db, f"pragma table_info({table})")}


def _old_shape(db) -> None:
    with db.connect() as conn:
        conn.execute("drop table page_link")
        conn.execute("alter table view_token drop column link_ref")
        conn.execute("alter table frame_pass drop column link_ref")
        conn.execute("pragma user_version = 49")


def test_step_50_is_the_highest_and_can_run_twice():
    assert dbmod.SQLITE_SCHEMA_VERSION >= 50
    text = " ".join(s for s in dbmod._SQLITE_STEPS[50] if isinstance(s, str))
    assert "create table if not exists page_link " in text
    assert "create index if not exists page_link_artifact" in text


@pytest.mark.usefixtures("fresh_schema")
def test_an_older_database_gets_the_table_and_columns(db):
    _sqlite_only(db)
    _old_shape(db)
    assert "link_ref" not in _columns(db, "view_token")
    db.migrate()
    assert _all(db, "select * from page_link") == []
    assert "link_ref" in _columns(db, "view_token")
    assert "link_ref" in _columns(db, "frame_pass")
    assert _all(db, "pragma user_version") == [(dbmod.SQLITE_SCHEMA_VERSION,)]


@pytest.mark.usefixtures("fresh_schema")
def test_running_step_50_again_changes_nothing(db):
    _sqlite_only(db)
    page = store.publish(db, "owner", "T", PAGE).id
    with db.connect() as conn:
        conn.execute(
            "insert into page_link (id, artifact_id, token_sha256, level, label, created_by,"
            " created_at) values ('abcdefghijkl', %s, 'h', 'interact', 'l', 'owner', %s)",
            (page, T0),
        )
    before = _all(db, "select * from page_link")
    with db.connect() as conn:
        conn.execute("pragma user_version = 49")
    db.migrate()
    db.migrate()
    assert _all(db, "select * from page_link") == before
    with db.connect() as conn:
        for statement in dbmod._SQLITE_STEPS[50]:
            if isinstance(statement, str):
                conn.execute(statement)
            else:
                statement(conn)
    assert _all(db, "select * from page_link") == before


@pytest.mark.usefixtures("fresh_schema")
def test_the_level_check_and_cascade(db):
    page = store.publish(db, "owner", "T", PAGE).id
    with pytest.raises(Exception), db.connect() as conn:  # noqa: B017 -- the driver's own
        conn.execute(
            "insert into page_link (id, artifact_id, token_sha256, level, created_by,"
            " created_at) values ('abcdefghijkl', %s, 'h', 'admin', 'o', %s)",
            (page, T0),
        )
    with db.connect() as conn:
        conn.execute(
            "insert into page_link (id, artifact_id, token_sha256, level, created_by,"
            " created_at) values ('abcdefghijkl', %s, 'h', 'interact', 'o', %s)",
            (page, T0),
        )
        conn.execute("delete from artifact where id = %s", (page,))
    assert _all(db, "select * from page_link") == []
