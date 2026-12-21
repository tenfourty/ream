"""A step-45 database comes up with the page database's three tables, empty (live pages slice 1;
docs/agent/specs/2026-12-21-live-pages-design.md, "Schema"). SQLite runs schema step 46 once and
re-running it changes nothing; Postgres runs the end of `schema.sql` on every start. The step tests
are SQLite only (`REAM_TEST_DB=sqlite`); the table and cascade tests run on both."""

import re
from datetime import UTC, datetime
from importlib import resources

import pytest

from ream import db as dbmod
from ream import store

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
TABLES = ("page_db_rules", "page_doc", "page_doc_change")


def _all(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _old_shape(db) -> None:
    with db.connect() as conn:
        for table in reversed(TABLES):
            conn.execute(f"drop table {table}")
        conn.execute("pragma user_version = 45")


def _insert_all(db, page: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "insert into page_db_rules (artifact_id, version_n, rules) values (%s, 1, %s)",
            (page, dbmod.jsonb({"rules": []})),
        )
        conn.execute(
            "insert into page_db_rules (artifact_id, version_n, rules) values (%s, 2, null)",
            (page,),
        )
        conn.execute(
            "insert into page_doc (artifact_id, path, collection, body, bytes, version,"
            " updated_at, updated_by) values (%s, 'notes/a', 'notes', '{}', 2, 1, %s, 'owner')",
            (page, T0),
        )
        conn.execute(
            "insert into page_doc_change (artifact_id, seq, path, version, deleted)"
            " values (%s, 1, 'notes/a', 1, %s)",
            (page, False),
        )


def _sqlite_only(db) -> None:
    if not db.sqlite:
        pytest.skip("SQLite's step 46; Postgres runs the end of schema.sql")


def test_step_46_is_the_highest_and_is_this_one():
    assert dbmod.SQLITE_SCHEMA_VERSION >= 46
    text = " ".join(s for s in dbmod._SQLITE_STEPS[46] if isinstance(s, str))
    for table in TABLES:
        assert f"create table if not exists {table} " in text
    assert "create index if not exists page_doc_collection" in text
    assert all(
        " if not exists " in s for s in dbmod._SQLITE_STEPS[46] if isinstance(s, str)
    )


@pytest.mark.usefixtures("fresh_schema")
def test_a_database_from_before_the_slice_gets_the_tables_empty(db):
    _sqlite_only(db)
    _old_shape(db)
    for table in TABLES:
        with pytest.raises(Exception), db.connect() as conn:  # noqa: B017 -- the driver's own
            conn.execute(f"select 1 from {table}")  # noqa: S608
    db.migrate()
    for table in TABLES:
        assert _all(db, f"select * from {table}") == []  # noqa: S608
    assert _all(db, "pragma user_version") == [(dbmod.SQLITE_SCHEMA_VERSION,)]


@pytest.mark.usefixtures("fresh_schema")
def test_running_step_46_again_changes_nothing(db):
    _sqlite_only(db)
    page = store.publish(db, "owner", "T", PAGE).id
    _insert_all(db, page)
    before = {t: _all(db, f"select * from {t} order by 1, 2") for t in TABLES}  # noqa: S608
    assert all(before.values())
    with db.connect() as conn:
        conn.execute("pragma user_version = 45")
    db.migrate()
    assert {t: _all(db, f"select * from {t} order by 1, 2") for t in TABLES} == before  # noqa: S608
    assert _all(db, "pragma user_version") == [(dbmod.SQLITE_SCHEMA_VERSION,)]
    db.migrate()
    assert {t: _all(db, f"select * from {t} order by 1, 2") for t in TABLES} == before  # noqa: S608
    # The statements themselves can be run twice over the finished schema.
    with db.connect() as conn:
        for statement in dbmod._SQLITE_STEPS[46]:
            conn.execute(statement)


def _declared(table: str) -> tuple[list[tuple[str, str, bool]], list[str]]:
    """Columns (name, type, not null) and primary key of a table, read from `schema.sql`."""
    text = resources.files("ream").joinpath("schema.sql").read_text()
    body = re.search(
        rf"^create table if not exists {table} \((.*?)^\);",
        text,
        re.MULTILINE | re.DOTALL,
    ).group(1)
    columns, pk = [], []
    for line in body.strip().splitlines():
        line = line.strip().rstrip(",")
        if line.startswith("primary key"):
            pk = [c.strip() for c in re.search(r"\((.*)\)", line).group(1).split(",")]
            continue
        name, kind, *rest = line.split()
        columns.append((name, kind, " ".join(rest).startswith("not null")))
    # columns a later `alter table ... add column` at the end of the file adds (step 49)
    for m in re.finditer(
        rf"^alter table {table} add column if not exists (\w+) (\w+)\s*;",
        text,
        re.MULTILINE,
    ):
        columns.append((m.group(1), m.group(2), False))
    return columns, pk


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.usefixtures("fresh_schema")
def test_the_sqlite_tables_match_schema_sql(db, table):
    _sqlite_only(db)
    columns, pk = _declared(table)
    assert columns and pk
    info = _all(db, f"pragma table_info({table})")
    assert [(r[1], r[2].lower(), bool(r[3])) for r in info] == columns
    assert [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])] == pk


@pytest.mark.usefixtures("fresh_schema")
def test_the_collection_index_matches_schema_sql(db):
    _sqlite_only(db)
    text = resources.files("ream").joinpath("schema.sql").read_text()
    declared = re.search(
        r"create index if not exists page_doc_collection on page_doc \((.*?)\);", text
    ).group(1)
    cols = [r[2] for r in _all(db, "pragma index_info(page_doc_collection)")]
    assert cols == [c.strip() for c in declared.split(",")]


@pytest.mark.usefixtures("fresh_schema")
def test_the_tables_take_rows_and_the_keys_refuse_a_repeat(db):
    page = store.publish(db, "owner", "T", PAGE).id
    _insert_all(db, page)
    assert _all(
        db, "select version_n, rules is null from page_db_rules order by 1"
    ) == [
        (1, False),
        (2, True),
    ]
    assert _all(
        db, "select path, collection, body, bytes, version, updated_by from page_doc"
    ) == [("notes/a", "notes", "{}", 2, 1, "owner")]
    assert [r[0] for r in _all(db, "select seq from page_doc_change")] == [1]
    for sql, params in (
        ("insert into page_db_rules (artifact_id, version_n) values (%s, 1)", (page,)),
        (
            (
                "insert into page_doc (artifact_id, path, collection, body, bytes, version,"
                " updated_at, updated_by) values (%s, 'notes/a', 'notes', '{}', 2, 1, %s, 'o')"
            ),
            (page, T0),
        ),
        (
            (
                "insert into page_doc_change (artifact_id, seq, path, version, deleted)"
                " values (%s, 1, 'p', 1, %s)"
            ),
            (page, True),
        ),
    ):
        with pytest.raises(Exception), db.connect() as conn:  # noqa: B017 -- primary key
            conn.execute(sql, params)


@pytest.mark.usefixtures("fresh_schema")
def test_the_foreign_keys_refuse_a_missing_page_and_cascade_on_destroy(db):
    with pytest.raises(Exception), db.connect() as conn:  # noqa: B017 -- foreign key
        conn.execute(
            "insert into page_db_rules (artifact_id, version_n) values ('nope', 1)"
        )
    page = store.publish(db, "owner", "T", PAGE).id
    _insert_all(db, page)
    assert store.destroy(db, page, agent="owner")
    for table in TABLES:
        assert _all(db, f"select * from {table}") == []  # noqa: S608


# --- step 49 (live pages slice 3): who wrote a journal row, when a watcher was last told ---


def test_step_49_adds_two_columns_idempotently_by_construction():
    assert dbmod.SQLITE_SCHEMA_VERSION >= 49
    assert len(dbmod._SQLITE_STEPS[49]) == 2


@pytest.mark.usefixtures("fresh_schema")
def test_step_49_adds_both_columns_to_a_step_48_database_once(db):
    _sqlite_only(db)
    page = store.publish(db, "owner", "T", PAGE).id
    _insert_all(db, page)
    with db.connect() as conn:
        conn.execute("alter table page_doc_change drop column by")
        conn.execute("alter table page_watch drop column data_notified_at")
        conn.execute("pragma user_version = 48")
    db.migrate()
    changes = [r[1] for r in _all(db, "pragma table_info(page_doc_change)")]
    watches = [r[1] for r in _all(db, "pragma table_info(page_watch)")]
    assert changes.count("by") == 1
    assert watches.count("data_notified_at") == 1
    before = _all(db, "select * from page_doc_change")
    assert before and before[0][-1] is None  # old rows: null
    db.migrate()
    with db.connect() as conn:
        for statement in dbmod._SQLITE_STEPS[49]:
            statement(conn) if callable(statement) else conn.execute(statement)
    assert _all(db, "select * from page_doc_change") == before
    assert _all(db, "pragma user_version") == [(dbmod.SQLITE_SCHEMA_VERSION,)]
