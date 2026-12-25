"""A settled comment thread keeps the page's version that was live when it was settled
(`resolved_version`), so a reader can put the page as commented on (`version_n`) beside
the page as settled. Ream fills it in: whoever settles sends nothing new."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ream import comments, keys, store
from ream import db as dbmod
from ream.app import create_gallery_app

SEAT = "ops-seat"


def _body(words: str) -> str:
    return (
        "<!doctype html><html><head><title>B</title></head>"
        f"<body><p>{words}</p></body></html>"
    )


@pytest.fixture()
def page(db):
    return store.publish(db, SEAT, "Board", _body("one"), session="s/1")


def _comment(db, page, **more):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind=more.pop("author_kind", "human"),
        author=more.pop("author", "jeremy"),
        body="which day?",
        **more,
    )


def _publish(db, page, words: str) -> int:
    now = store.get_owned(db, SEAT, page.id).revision
    done = store.patch(db, SEAT, page.id, _body(words), now)
    assert done.version > 1
    return done.version


def _rows(db, page):
    return {
        r.id: r for r in comments.list_for_artifact(db, page.id, include_resolved=True)
    }


def test_settling_records_the_version_live_then(db, page):
    root = _comment(db, page)
    assert root.resolved_version is None
    _publish(db, page, "two")
    _publish(db, page, "three")
    settled = comments.resolve(db, root.id, by="jeremy")
    assert (settled.version_n, settled.resolved_version) == (1, 3)


def test_a_thread_settled_with_no_new_version_says_the_same_version(db, page):
    root = _comment(db, page)
    settled = comments.resolve(db, root.id, by="jeremy")
    assert (settled.version_n, settled.resolved_version) == (1, 1)


def test_the_whole_thread_carries_it_and_a_later_version_does_not_move_it(db, page):
    root = _comment(db, page)
    _publish(db, page, "two")
    reply = _comment(db, page, thread_root=root.id, author_kind="agent", author=SEAT)
    comments.resolve(db, reply.id, by="jeremy")
    _publish(db, page, "three")
    comments.resolve(db, root.id, by="jeremy")  # already settled: nothing moves
    assert {r.resolved_version for r in _rows(db, page).values()} == {2}


def test_reopening_clears_it_and_settling_again_records_anew(db, page):
    root = _comment(db, page)
    comments.resolve(db, root.id, by="jeremy")
    assert comments.reopen(db, root.id).resolved_version is None
    _publish(db, page, "two")
    assert comments.resolve(db, root.id, by="jeremy").resolved_version == 2


def test_each_page_has_its_own_version(db, page):
    other = store.publish(db, SEAT, "Other", _body("x"))
    root = _comment(db, other)
    _publish(db, page, "two")
    assert comments.resolve(db, root.id, by="jeremy").resolved_version == 1


def test_the_api_gives_it_as_an_extra_field(db, page):
    root = _comment(db, page, author_kind="agent", author=SEAT)
    _publish(db, page, "two")
    key, _ = keys.mint(db, SEAT)
    web = TestClient(create_gallery_app(db), base_url="https://testserver")
    head = {"Authorization": f"Bearer {key}"}
    done = web.post(f"/api/v1/comments/{root.id}/resolve", headers=head)
    assert done.status_code == 200 and done.json()["resolved_version"] == 2
    for path in (f"/api/v1/pages/{page.id}/comments", "/api/v1/comments"):
        got = web.get(path, params={"include_resolved": True}, headers=head).json()
        assert [c["resolved_version"] for c in got] == [2]


@pytest.mark.usefixtures("fresh_schema")
def test_an_older_database_gets_the_column_and_leaves_old_threads_unknown(db):
    if not db.sqlite:
        pytest.skip("SQLite's step 51; Postgres runs the end of schema.sql")
    page = store.publish(db, SEAT, "Board", _body("one"))
    root = _comment(db, page)
    comments.resolve(db, root.id, by="jeremy")
    with db.connect() as conn:
        conn.execute("alter table comment drop column resolved_version")
        conn.execute("pragma user_version = 50")
    db.migrate()
    row = _rows(db, page)[root.id]
    assert row.resolved_at is not None and row.resolved_version is None
    with db.connect() as conn:
        conn.execute("pragma user_version = 50")
    db.migrate()  # and again changes nothing
    with db.connect() as conn:
        assert conn.execute("pragma user_version").fetchone()[0] == (
            dbmod.SQLITE_SCHEMA_VERSION
        )


def test_the_postgres_schema_adds_it_too():
    schema = Path(comments.__file__).with_name("schema.sql").read_text()
    assert (
        "alter table comment add column if not exists resolved_version integer;"
        in schema
    )
