"""Contributor links and `level_now` (live pages slice 4, step 1): minting, the cap, hashing, the
live check for every refusal, withdrawal, and principals."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from ream import dbrules, links, store

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


def _level(db, page, ref):
    with db.connect() as conn:
        return links.level_now(conn, page.id, ref)


def test_mint_stores_only_the_hash(db, pg):
    link_id, token = links.mint(db, pg.id, " Room screen ", "jeremy")
    assert re.fullmatch(r"[a-z2-7]{12}", link_id)
    assert len(token) >= 43
    with db.connect() as conn:
        row = conn.execute(
            "select token_sha256, label, level, created_by, writes from page_link"
        ).fetchone()
    assert tuple(row) == (
        links.token_hash(token),
        "Room screen",
        "interact",
        "jeremy",
        0,
    )
    assert token not in tuple(row)
    assert _level(db, pg, f"link:{link_id}") == "interact"


def test_at_most_four_live_links_and_a_withdrawn_one_frees_a_place(db, pg):
    ids = [links.mint(db, pg.id, f"l{i}", "jeremy")[0] for i in range(4)]
    with pytest.raises(links.Refused) as e:
        links.mint(db, pg.id, "five", "jeremy")
    assert e.value.status == 409
    assert links.withdraw(db, pg.id, ids[0], "jeremy")
    links.mint(db, pg.id, "five", "jeremy")


def test_mint_locks_the_page_row_before_it_counts(db, pg, monkeypatch):
    """The cap's count and insert run under the page row's lock (`conn.for_update()`), so two
    concurrent mints on Postgres cannot both count 3 and make 5. This is a serial test of the lock
    path: it proves the lock clause is asked for on the page's own select, in the minting
    transaction. It cannot prove the race itself, and on SQLite (whose clause is empty: the
    write lock is taken up front) nothing here could."""
    from ream import db as dbmod

    seen = []
    for cls in (dbmod.Connection, dbmod.SqliteConnection):
        real = cls.for_update

        def spy(self, suffix="", _real=real):
            seen.append(suffix)
            return _real(self, suffix)

        monkeypatch.setattr(cls, "for_update", spy)
    links.mint(db, pg.id, "room", "jeremy")
    assert seen == [""]


def test_refuses_a_page_with_no_declaration_a_missing_one_and_a_binned_one(db, pg):
    plain = store.publish(db, "seat", "p", PAGE)
    with pytest.raises(links.Refused) as e:
        links.mint(db, plain.id, "", "jeremy")
    assert e.value.status == 409
    with pytest.raises(links.Refused) as e:
        links.mint(db, "nope", "", "jeremy")
    assert e.value.status == 404
    with db.connect() as conn:
        conn.execute("update artifact set deleted_at = %s where id = %s", (NOW, pg.id))
    with pytest.raises(links.Refused) as e:
        links.mint(db, pg.id, "", "jeremy")
    assert e.value.status == 404


def test_a_bad_label_is_refused(db, pg):
    for label in ("x" * 61, "a\nb", "a\x00"):
        with pytest.raises(links.Refused) as e:
            links.mint(db, pg.id, label, "jeremy")
        assert e.value.status == 400


def test_level_now_for_a_share_link_hashes_the_current_token(db, pg):
    token = store.start_sharing(db, pg.id)
    ref = links.share_ref(token)
    assert ref == "share:" + links.token_hash(token)
    assert _level(db, pg, ref) == "view"
    assert _level(db, pg, links.share_ref("another")) is None
    store.stop_sharing(db, pg.id)
    assert _level(db, pg, ref) is None
    # sharing again mints a new token: the old ref stays dead
    assert store.start_sharing(db, pg.id) != token
    assert _level(db, pg, ref) is None


@pytest.mark.parametrize(
    "ref", [None, "", "x", "link:", "link:abc", "share:", "link:" + "a" * 12, "a" * 200]
)
def test_level_now_refuses_malformed_and_unknown_refs(db, pg, ref):
    store.start_sharing(db, pg.id)
    assert _level(db, pg, ref) is None


def test_level_now_refuses_every_way_a_link_can_stop(db, pg):
    token = store.start_sharing(db, pg.id)
    share = links.share_ref(token)
    link_id, _ = links.mint(db, pg.id, "", "jeremy")
    mine = f"link:{link_id}"
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    # a link names its own page only
    assert _level(db, other, mine) is None
    assert _level(db, other, share) is None
    assert (_level(db, pg, mine), _level(db, pg, share)) == ("interact", "view")
    with db.connect() as conn:
        conn.execute(
            "update page_db_rules set rules = null where artifact_id = %s", (pg.id,)
        )
    assert (_level(db, pg, mine), _level(db, pg, share)) == (None, None)
    assert _level(db, pg, "link:zzzzzzzzzzzz") is None


def test_level_now_refuses_a_binned_page_and_a_missing_one(db, pg):
    link_id, _ = links.mint(db, pg.id, "", "jeremy")
    with db.connect() as conn:
        assert links.level_now(conn, "missing", f"link:{link_id}") is None
        conn.execute("update artifact set deleted_at = %s", (NOW,))
    assert _level(db, pg, f"link:{link_id}") is None


def test_withdraw_stops_the_link_and_revokes_its_tokens_together(db, pg):
    link_id, _ = links.mint(db, pg.id, "", "jeremy")
    other_id, _ = links.mint(db, pg.id, "", "jeremy")
    with db.connect() as conn:
        for ref in (f"link:{link_id}", f"link:{other_id}"):
            conn.execute(
                "insert into view_token (token_sha256, artifact_id, person, level, expires_at,"
                " created_at, link_ref) values (%s, %s, %s, 'interact', %s, %s, %s)",
                (ref, pg.id, links.principal(ref), NOW.replace(year=2030), NOW, ref),
            )
    assert links.withdraw(db, pg.id, link_id, "jeremy") is True
    assert _level(db, pg, f"link:{link_id}") is None
    assert _level(db, pg, f"link:{other_id}") == "interact"
    with db.connect() as conn:
        rows = dict(
            conn.execute(
                "select link_ref, revoked_at is not null from view_token"
            ).fetchall()
        )
        w = conn.execute(
            "select withdrawn_by, withdrawn_at is not null from page_link where id = %s",
            (link_id,),
        ).fetchone()
    assert rows == {f"link:{link_id}": True, f"link:{other_id}": False}
    assert tuple(w) == ("jeremy", True)
    # twice, or on another page's id, is no live link
    assert links.withdraw(db, pg.id, link_id, "jeremy") is False
    elsewhere = store.publish(
        db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False
    )
    assert links.withdraw(db, elsewhere.id, other_id, "jeremy") is False
    assert _level(db, pg, f"link:{other_id}") == "interact"


def test_listing_keeps_withdrawn_links_and_never_shows_a_token(db, pg):
    a, tok_a = links.mint(db, pg.id, "first", "jeremy")
    b, tok_b = links.mint(db, pg.id, "second", "jeremy")
    links.withdraw(db, pg.id, a, "jeremy")
    rows = links.listing(db, pg.id)
    assert {r["id"] for r in rows} == {a, b}
    assert {r["id"]: r["withdrawn_by"] for r in rows} == {a: "jeremy", b: None}
    text = repr(rows)
    assert tok_a not in text and tok_b not in text
    assert links.listing(db, "missing") == []


def test_principal_is_never_a_person_id():
    assert links.principal("link:abcdefghijkl") == "link.abcdefghijkl"
    ref = links.share_ref("tok")
    assert links.principal(ref) == "share." + links.token_hash("tok")[:16]
    for r in ("link:abcdefghijkl", ref):
        assert "." in links.principal(r)


def test_link_level_beside_person_level():
    assert dbrules.link_level("share") == "view"
    assert dbrules.link_level("contributor") == "interact"
    with pytest.raises(ValueError):
        dbrules.link_level("other")
