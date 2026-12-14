"""Only a page's newest picture is kept (Jeremy, 14 Dec 2026, runcove-5t3oj.159.6).

Only the live version's picture is ever shown and any picture can be redrawn, so a
picture is dropped once a newer version of its page has one. Every version's text stays.
"""

import pytest

from ream import store

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


def page(word):
    return f"<!doctype html><html><head><title>T</title></head><body><p>{word}</p></body></html>"


def pictures(db, artifact_id):
    with db.connect() as conn:
        rows = conn.execute(
            "select n from version where artifact_id = %s and thumbnail is not null"
            " order by n",
            (artifact_id,),
        ).fetchall()
    return [r[0] for r in rows]


def versions(db, artifact_id):
    with db.connect() as conn:
        return conn.execute(
            "select count(*) from version where artifact_id = %s", (artifact_id,)
        ).fetchone()[0]


def three_versions(db):
    art = store.publish(db, "seat", "T", page("one"))
    two = store.patch(db, "seat", art.id, page("two"), art.revision)
    store.patch(db, "seat", art.id, page("three"), two.revision)
    return art


def test_a_new_picture_clears_the_older_ones_and_keeps_every_version(db):
    art = three_versions(db)
    assert store.save_thumbnail(db, art.id, 1, PNG)
    assert store.save_thumbnail(db, art.id, 2, PNG)
    assert pictures(db, art.id) == [2]
    assert store.save_thumbnail(db, art.id, 3, PNG)
    assert pictures(db, art.id) == [3]
    assert store.live_thumbnail(db, art.id) == PNG
    assert versions(db, art.id) == 3


def test_a_late_picture_of_an_older_version_is_not_stored(db):
    art = three_versions(db)
    assert store.save_thumbnail(db, art.id, 3, PNG)
    assert store.save_thumbnail(db, art.id, 1, PNG) is False
    assert pictures(db, art.id) == [3]


def test_a_picture_waits_while_no_newer_version_has_one(db):
    art = three_versions(db)
    assert store.save_thumbnail(db, art.id, 2, PNG)
    assert pictures(db, art.id) == [2]


def test_another_page_keeps_its_pictures(db):
    art = three_versions(db)
    other = store.publish(db, "seat", "O", page("other"))
    assert store.save_thumbnail(db, other.id, 1, PNG)
    assert store.save_thumbnail(db, art.id, 3, PNG)
    assert pictures(db, other.id) == [1]


def _old_layout(db, artifact_id, ns):
    """Pictures as an image before this change left them: one on every version."""
    with db.connect() as conn, conn.transaction():
        for n in ns:
            conn.execute(
                "update version set thumbnail = %s where artifact_id = %s and n = %s",
                (PNG, artifact_id, n),
            )


def test_the_sweep_clears_superseded_pictures_only(db):
    art = three_versions(db)
    lone = store.publish(db, "seat", "L", page("lone"))
    _old_layout(db, art.id, [1, 2, 3])
    _old_layout(db, lone.id, [1])
    dry = store.drop_superseded_thumbnails(db, dry_run=True)
    assert (dry.pages, dry.pictures, dry.bytes) == (1, 2, 2 * len(PNG))
    assert pictures(db, art.id) == [1, 2, 3]
    done = store.drop_superseded_thumbnails(db)
    assert (done.pages, done.pictures) == (1, 2)
    assert pictures(db, art.id) == [3] and pictures(db, lone.id) == [1]
    assert versions(db, art.id) == 3
    again = store.drop_superseded_thumbnails(db)
    assert (again.pages, again.pictures, again.bytes) == (0, 0, 0)


def test_the_sweep_keeps_an_older_picture_when_newer_versions_have_none(db):
    art = three_versions(db)
    _old_layout(db, art.id, [1])
    assert store.drop_superseded_thumbnails(db).pictures == 0
    assert pictures(db, art.id) == [1]


def test_the_admin_command_prints_counts(db, monkeypatch, capsys):
    from ream import admin

    art = three_versions(db)
    _old_layout(db, art.id, [1, 2, 3])
    monkeypatch.setattr(admin, "_database_url", lambda: db.dsn)
    admin.main(["drop-old-thumbnails", "--dry-run"])
    assert "would clear 2 pictures on 1 pages" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        admin.main(["drop-old-thumbnails", "--dry-run", "--compact"])
    if db.sqlite:
        admin.main(["drop-old-thumbnails", "--compact"])
        out = capsys.readouterr().out
        assert "cleared 2 pictures on 1 pages" in out and "compacted" in out
    else:
        with pytest.raises(SystemExit):
            admin.main(["drop-old-thumbnails", "--compact"])
        admin.main(["drop-old-thumbnails"])
        assert "cleared 2 pictures on 1 pages" in capsys.readouterr().out
    assert pictures(db, art.id) == [3]
