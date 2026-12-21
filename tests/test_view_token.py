"""The view token (live pages slice 2, step 2): `viewtoken` mints from a spent live frame pass,
stores only the hash, and re-derives the level on every `check`."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from ream import frame_pass, store, viewtoken

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


def _reader(db, person="ana", agent="seat"):
    with db.connect() as conn:
        conn.execute(
            "insert into agent_person (agent, person, set_at, set_by)"
            " values (%s, %s, %s, 'jeremy')",
            (agent, person, NOW),
        )


def _spend(db, pg, person="jeremy", **kw):
    token = frame_pass.mint(db, pg.id, person=person, **kw)
    return frame_pass.spend(db, token, pg.id)


def _mint(db, pg, person="jeremy"):
    out = viewtoken.mint_from_pass(db, _spend(db, pg, person))
    assert out is not None
    return out


def _one(db, sql, params=()):
    with db.connect() as conn:
        return conn.execute(sql, params).fetchall()


def test_only_a_live_pass_with_a_person_mints(db, pg):
    assert viewtoken.mint_from_pass(db, None) is None
    assert viewtoken.mint_from_pass(db, _spend(db, pg, None)) is None
    assert viewtoken.mint_from_pass(db, _spend(db, pg, version=1)) is None
    assert viewtoken.mint_from_pass(db, _spend(db, pg, changes_from=1)) is None
    assert _one(db, "select count(*) from view_token")[0][0] == 0
    assert viewtoken.mint_from_pass(db, _spend(db, pg)) is not None


def test_no_declaration_no_token(db):
    plain = store.publish(db, "seat", "p", PAGE)
    assert viewtoken.mint_from_pass(db, _spend(db, plain)) is None


def test_the_owner_gets_owner_a_reader_view_anyone_else_nothing(db, pg):
    owner = _mint(db, pg)
    assert owner.level == "owner"
    assert owner.expires_in == viewtoken.LIFETIME_SECONDS <= 12 * 3600
    assert viewtoken.check(db, owner.token, pg.id).level == "owner"
    assert viewtoken.mint_from_pass(db, _spend(db, pg, "ana")) is None
    _reader(db)
    reader = _mint(db, pg, "ana")
    assert reader.level == "interact"
    seen = viewtoken.check(db, reader.token, pg.id)
    assert (seen.person, seen.level) == ("ana", "interact")
    assert seen.rules


def test_only_the_hash_is_stored(db, pg):
    minted = _mint(db, pg)
    rows = _one(db, "select token_sha256, person, level from view_token")
    assert rows == [
        (hashlib.sha256(minted.token.encode()).hexdigest(), "jeremy", "owner")
    ]
    assert minted.token not in repr(rows)


def test_expired_rows_are_swept_on_the_next_mint(db, pg):
    old = _mint(db, pg)
    with db.connect() as conn:
        conn.execute(
            "update view_token set expires_at = %s", (NOW - timedelta(days=1),)
        )
    _mint(db, pg)
    assert len(_one(db, "select 1 from view_token")) == 1
    assert viewtoken.check(db, old.token, pg.id) is None


def _expire(db, pg):
    with db.connect() as conn:
        conn.execute("update view_token set expires_at = %s", (NOW,))


def _revoke(db, pg):
    assert viewtoken.revoke_person(db, "ana") == 1


def _lose_read(db, pg):
    with db.connect() as conn:
        conn.execute("delete from agent_person")


def _bin(db, pg):
    with db.connect() as conn:
        conn.execute("update artifact set deleted_at = %s", (NOW,))


def _undeclare(db, pg):
    with db.connect() as conn:
        conn.execute("update page_db_rules set rules = null")


@pytest.mark.parametrize("break_it", [_expire, _revoke, _lose_read, _bin, _undeclare])
def test_every_failure_is_the_same_none(db, pg, break_it):
    _reader(db)
    minted = _mint(db, pg, "ana")
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    assert viewtoken.check(db, minted.token, pg.id) is not None
    break_it(db, pg)
    assert viewtoken.check(db, minted.token, pg.id) is None
    assert viewtoken.check(db, minted.token, other.id) is None
    assert viewtoken.check(db, "nope", pg.id) is None
    assert viewtoken.check(db, "", pg.id) is None
    assert viewtoken.check(db, "x" * 200, pg.id) is None


def test_a_token_for_another_page_is_refused_and_still_works_at_home(db, pg):
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    minted = _mint(db, pg)
    assert viewtoken.check(db, minted.token, other.id) is None
    assert viewtoken.check(db, minted.token, pg.id) is not None


def test_a_binned_page_stops_the_owner_too(db, pg):
    minted = _mint(db, pg)
    _bin(db, pg)
    assert viewtoken.check(db, minted.token, pg.id) is None


def test_revoke_person_revokes_only_that_person(db, pg):
    _reader(db)
    ana = _mint(db, pg, "ana")
    jeremy = _mint(db, pg)
    assert viewtoken.revoke_person(db, "ana") == 1
    assert viewtoken.revoke_person(db, "ana") == 0
    assert viewtoken.check(db, ana.token, pg.id) is None
    assert viewtoken.check(db, jeremy.token, pg.id) is not None


def test_a_non_owner_reads_a_read_interact_document_the_owner_level_is_unchanged(db):
    from ream import dbrules

    rules = {"rules": [{"path": "", "read": "interact", "write": "admin"}]}
    pg = store.publish(db, "seat", "t", PAGE, db_rules=rules, agents_can_read=False)
    _reader(db)
    reader = _mint(db, pg, "ana")
    assert reader.level == "interact"
    assert _mint(db, pg).level == "owner"
    seen = viewtoken.check(db, reader.token, pg.id)
    caller = dbrules.Caller(level=seen.level, self_id=seen.person)
    segs = ["data", "x"]
    assert dbrules.allows(seen.rules, segs, "read", caller) is True
    assert (
        dbrules.allows(seen.rules, segs, "read", dbrules.Caller(level="view")) is False
    )
