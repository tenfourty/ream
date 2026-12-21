"""A step-46 database comes up with the `view_token` table, empty (live pages slice 2, step 2).
SQLite runs schema step 47 once and re-running it changes nothing; Postgres runs the end of
`schema.sql` on every start. The step tests are SQLite only (`REAM_TEST_DB=sqlite`)."""

import pytest

from ream import db as dbmod
from ream import frame_pass, owner, store, viewtoken

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}


def _all(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _sqlite_only(db) -> None:
    if not db.sqlite:
        pytest.skip("SQLite's step 47; Postgres runs the end of schema.sql")


def test_step_47_is_the_highest_and_is_idempotent_by_construction():
    assert dbmod.SQLITE_SCHEMA_VERSION >= 47
    assert all(
        " if not exists " in s for s in dbmod._SQLITE_STEPS[47] if isinstance(s, str)
    )


@pytest.mark.usefixtures("fresh_schema")
def test_a_database_from_before_gets_the_table_empty(db):
    _sqlite_only(db)
    with db.connect() as conn:
        conn.execute("drop table view_token")
        conn.execute("pragma user_version = 46")
    with pytest.raises(Exception), db.connect() as conn:  # noqa: B017 -- the driver's own
        conn.execute("select 1 from view_token")
    db.migrate()
    assert _all(db, "select * from view_token") == []
    assert _all(db, "pragma user_version") == [(dbmod.SQLITE_SCHEMA_VERSION,)]


@pytest.mark.usefixtures("fresh_schema")
def test_running_step_47_again_changes_nothing(db):
    _sqlite_only(db)
    page = store.publish(db, "seat", "T", PAGE, db_rules=RULES)
    token = frame_pass.mint(db, page.id, person="jeremy")
    viewtoken.mint_from_pass(db, frame_pass.spend(db, token, page.id))
    before = _all(db, "select * from view_token order by 1")
    assert len(before) == 1
    with db.connect() as conn:
        conn.execute("pragma user_version = 46")
    db.migrate()
    assert _all(db, "select * from view_token order by 1") == before
    db.migrate()
    assert _all(db, "select * from view_token order by 1") == before
    with db.connect() as conn:
        for statement in dbmod._SQLITE_STEPS[47]:
            conn.execute(statement)
    assert _all(db, "select * from view_token order by 1") == before


def test_change_owner_deletes_every_token(db):
    page = store.publish(db, "seat", "T", PAGE, db_rules=RULES)
    token = frame_pass.mint(db, page.id, person="jeremy")
    viewtoken.mint_from_pass(db, frame_pass.spend(db, token, page.id))
    assert len(_all(db, "select 1 from view_token")) == 1
    counts = owner.change_owner(db, "newowner", dry_run=False)
    assert counts["view_token"] == 1
    assert _all(db, "select 1 from view_token") == []
