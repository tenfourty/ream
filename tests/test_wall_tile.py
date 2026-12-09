"""`wall_tile`: the wall reads a page's live head, session and thumbnail flag from a narrow row,
never from the wide `version` row (9 Dec 2026; `src/ream/walltile.py`)."""

import pytest
from fastapi.testclient import TestClient

from ream import db as dbmod
from ream import store, text, walltile
from ream.app import create_gallery_app

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


def page(word="alpha", extra=""):
    return (
        f"<!doctype html><html><head><title>T</title></head><body><p>{word}</p>"
        f"{extra}</body></html>"
    )


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def tile(db, page_id):
    with db.connect() as conn:
        row = conn.execute(
            "select version_n, head, session, has_thumb from wall_tile"
            " where artifact_id = %s",
            (page_id,),
        ).fetchone()
    return None if row is None else (row[0], row[1], row[2], bool(row[3]))


def test_publish_and_patch_write_the_tile_with_the_version(db):
    art = store.publish(db, "seat", "T", page("one"), session="seat/s1")
    n, head, session, thumb = tile(db, art.id)
    assert (n, session, thumb) == (1, "seat/s1", False)
    assert head == page("one")
    store.patch(db, "seat", art.id, page("two"), art.revision, session="seat/s2")
    assert tile(db, art.id) == (2, page("two"), "seat/s2", False)


def test_a_section_update_writes_its_part_and_flag_to_the_tile(db):
    art = store.publish(db, "seat", "T", page("one"))
    second = store.patch(
        db, "seat", art.id, page("two"), art.revision, section="Status", notify=True
    )
    with db.connect() as conn:
        row = conn.execute(
            "select section, notify from wall_tile where artifact_id = %s", (art.id,)
        ).fetchone()
    assert (row[0], bool(row[1])) == ("Status", True)
    store.patch(db, "seat", art.id, page("three"), second.revision)
    with db.connect() as conn:
        row = conn.execute(
            "select section, notify from wall_tile where artifact_id = %s", (art.id,)
        ).fetchone()
    assert (row[0], bool(row[1])) == (None, False)


def test_the_head_is_cut_where_the_old_query_cut_it(db):
    art = store.publish(db, "seat", "T", page("big", "x" * (text.SEARCH_LIMIT + 500)))
    assert len(tile(db, art.id)[1]) == text.SEARCH_LIMIT
    with db.connect() as conn:
        expected = conn.execute(
            "select substr(body, 1, %s) from version where artifact_id = %s and n = 1",
            (text.SEARCH_LIMIT, art.id),
        ).fetchone()[0]
    assert tile(db, art.id)[1] == expected


def test_a_thumbnail_sets_the_flag_and_a_new_version_clears_it(db):
    art = store.publish(db, "seat", "T", page("one"))
    assert store.save_thumbnail(db, art.id, 1, PNG)
    assert tile(db, art.id)[3] is True
    patched = store.patch(db, "seat", art.id, page("two"), art.revision)
    assert tile(db, art.id)[0] == 2 and tile(db, art.id)[3] is False
    # a late picture of the superseded version must not mark the new one
    assert store.save_thumbnail(db, art.id, 1, PNG)
    assert tile(db, art.id)[3] is False
    assert store.save_thumbnail(db, art.id, 2, PNG)
    assert tile(db, art.id)[3] is True
    assert patched is not None


def test_deleting_the_page_takes_the_tile(db):
    art = store.publish(db, "seat", "T", page())
    assert store.destroy(db, art.id, agent="seat")
    assert tile(db, art.id) is None


def test_the_wall_never_reads_version_body_or_session(db, client, monkeypatch):
    art = store.publish(db, "seat", "Wall", page("zebra"), session="seat/s1")
    store.save_thumbnail(db, art.id, 1, PNG)
    seen: list[str] = []
    real = dbmod.Connection.execute
    real_sqlite = dbmod.SqliteConnection.execute

    def spy(real):
        def run(self, query, params=None):
            seen.append(query)
            return real(self, query, params)

        return run

    monkeypatch.setattr(dbmod.Connection, "execute", spy(real))
    monkeypatch.setattr(dbmod.SqliteConnection, "execute", spy(real_sqlite))
    html = client.get("/").text
    assert art.id in html
    wall = [q for q in seen if "from artifact a" in q and "wall_tile" in q]
    assert wall, "the wall query was not seen"
    for q in wall:
        for column in ("v.body", "v.session", "v.thumbnail", "v.section", "v.notify"):
            assert column not in q, (column, q)
    # and a search narrows on the stored head
    seen.clear()
    assert art.id in client.get("/?q=zebra").text
    assert "v.body" not in " ".join(q for q in seen if "wall_tile" in q)


def test_search_and_tile_text_come_from_the_tile(db, client):
    art = store.publish(db, "seat", "Plain", page("quokka"))
    assert art.id in client.get("/?q=quokka").text
    assert art.id not in client.get("/?q=nomatchword").text


def test_a_missing_tile_is_rebuilt_on_the_next_wall_load(db, client):
    art = store.publish(db, "seat", "T", page("okapi"), session="seat/s1")
    store.save_thumbnail(db, art.id, 1, PNG)
    with db.connect() as conn:
        conn.execute("delete from wall_tile")
    assert art.id in client.get("/?q=okapi").text
    assert tile(db, art.id) == (1, page("okapi"), "seat/s1", True)
    # a healthy database: nothing to rebuild
    with db.connect() as conn:
        assert walltile.ensure(conn) == 0


def test_a_stale_tile_is_rebuilt_too(db):
    art = store.publish(db, "seat", "T", page("one"))
    with db.connect() as conn:
        conn.execute(
            "update wall_tile set version_n = 0 where artifact_id = %s", (art.id,)
        )
        assert walltile.ensure(conn) == 1
    assert tile(db, art.id)[0] == 1


def test_the_step_is_45_and_backfills_the_current_version_only(db):
    if not db.sqlite:
        pytest.skip("SQLite step; Postgres runs the end of schema.sql")
    assert dbmod.SQLITE_SCHEMA_VERSION >= 45
    art = store.publish(db, "seat", "T", page("one"), session="seat/s1")
    store.save_thumbnail(db, art.id, 1, PNG)
    store.patch(db, "seat", art.id, page("two"), art.revision, session="seat/s2")
    with db.connect() as conn:
        conn.execute("drop table wall_tile")
        conn.execute("pragma user_version = 44")
    db.migrate()
    assert tile(db, art.id) == (2, page("two"), "seat/s2", False)
    with db.connect() as conn:
        assert conn.execute("select count(*) from wall_tile").fetchone()[0] == 1
