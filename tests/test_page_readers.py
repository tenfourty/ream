"""A page closed to agents can name extra agents as readers (`page_reader`; design
docs/agent/specs/2026-11-30-page-readers-design.md, slices 1-2: the table, the predicate and the
store). A named reader READS the page as it would a page open to agents and changes nothing of it;
an agent that is not named gets exactly the answer a missing page gets. Both databases (the `db`
fixture)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ream import (
    access,
    agents,
    comments,
    events,
    keys,
    owner,
    reach,
    rename,
    settings,
    store,
    watches,
)
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
MISSING = "abcdefghijklmnopqrstuvwxyz"


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("owner", "reader", "other", "second"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def page(db, heads):
    """A page of `owner`, closed to agents."""
    made = store.publish(
        db, "owner", "Board", PAGE.format("one"), agents_can_read=False
    )
    return made.id


def _rows(db, sql="select artifact_id, agent, granted_by from page_reader order by 2"):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql).fetchall()]


def _can_read(db, agent, page_id) -> bool:
    try:
        store.get_owned(db, agent, page_id, as_reader=True)
    except store.NotFound:
        return False
    return True


def _listed(db, agent) -> set[str]:
    return {row.id for row in store.list_readable(db, agent)}


def _feed(db, agent):
    return [
        e
        for e in events.list_for_agent(db, agent, include_watched=True)
        if e.kind in events.WATCHED_KINDS
    ]


# --- the grant and what it lets through -------------------------------------------------


def test_a_closed_page_is_unread_by_an_agent_not_named(db, page):
    assert not _can_read(db, "reader", page)
    assert page not in _listed(db, "reader")


def test_a_named_reader_reads_and_lists_the_page_and_nobody_else_does(db, page):
    assert store.set_readers(db, page, ["reader"], agent="owner") == ["reader"]
    assert _can_read(db, "reader", page)
    assert page in _listed(db, "reader")
    assert not _can_read(db, "other", page)
    assert page not in _listed(db, "other")
    assert store.get_body(db, "reader", page, as_reader=True)


def test_a_named_reader_can_post_a_plain_comment(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    made = comments.add(
        db,
        artifact_id=page,
        author_kind="agent",
        author="reader",
        agent="reader",
        body="a remark",
    )
    assert made.body == "a remark"
    with pytest.raises(store.NotFound):
        comments.add(
            db,
            artifact_id=page,
            author_kind="agent",
            author="other",
            agent="other",
            body="a remark",
        )


def test_a_named_reader_changes_nothing(db, api, heads, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    revision = store.get_owned(db, "owner", page).revision
    with pytest.raises(store.NotFound):
        store.get_owned(db, "reader", page)  # not as_reader: the writer's check
    with pytest.raises(store.NotFound):
        store.patch(db, "reader", page, PAGE.format("two"), revision)
    assert not store.set_deleted(db, page, True, agent="reader")
    assert not store.destroy(db, page, agent="reader")
    assert not store.set_agents_can_read(db, page, True, agent="reader")
    assert store.set_readers(db, page, ["other"], agent="reader") is None
    assert store.transfer(db, page, "other", agent="reader") is None
    # the stats route is the publisher's: the same answer a page that is not there gets
    got = api.get(f"/api/v1/pages/{page}/stats", headers=heads["reader"])
    assert got.status_code == 404
    assert (
        got.content
        == api.get(f"/api/v1/pages/{MISSING}/stats", headers=heads["reader"]).content
    )
    assert store.get_owned(db, "owner", page).agent == "owner"
    assert _rows(db) == [(page, "reader", "owner")]


def test_an_agent_not_named_is_refused_as_a_missing_page_is(db, api, heads, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    assert api.get(f"/api/v1/pages/{page}", headers=heads["reader"]).status_code == 200
    closed = api.get(f"/api/v1/pages/{page}", headers=heads["other"])
    missing = api.get(f"/api/v1/pages/{MISSING}", headers=heads["other"])
    assert closed.status_code == missing.status_code == 404
    assert closed.content == missing.content


def test_the_grant_reaches_only_the_named_key_never_its_persons_other_keys(db, page):
    """A personal key reads as its person does, but a grant names an agent: naming one of Ann's
    machines does not let her other machine read the page, and naming a shared agent widens
    nothing."""
    owner.check(db, settings.owner_id())
    with db.connect() as conn:
        conn.execute("insert into person (id) values (%s)", ("ann",))
    agents.set_person(db, "other", "ann", by="owner")
    agents.set_person(db, "second", "ann", by="owner")
    store.set_readers(db, page, ["other"], agent="owner")

    def reads(who: str) -> bool:
        with db.connect() as conn:
            wide = agents.key_reach(conn, who)
        with reach.acting(wide):
            return _can_read(db, who, page) and page in _listed(db, who)

    assert reads("other")
    assert not reads("second")
    assert not reads("reader")


def test_revoking_the_grant_stops_the_reading_and_the_watch_fan_out(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    assert [e.kind for e in _feed(db, "reader")] == ["page_shared"]  # the grant itself
    assert watches.watch(db, "reader", page)
    revision = store.get_owned(db, "owner", page).revision
    store.patch(db, "owner", page, PAGE.format("two"), revision)
    assert len(_feed(db, "reader")) == 2  # page_shared, then the change
    # the named reader goes: reading stops at once, and the next change reaches nobody
    store.set_readers(db, page, [], agent="owner")
    assert not _can_read(db, "reader", page)
    assert page not in _listed(db, "reader")
    before = len(_feed(db, "reader"))
    revision = store.get_owned(db, "owner", page).revision
    store.patch(db, "owner", page, PAGE.format("three"), revision)
    assert len(_feed(db, "reader")) == before
    with pytest.raises(store.NotFound):
        watches.watch(db, "reader", page)


def test_a_reader_hears_the_answer_in_a_thread_only_while_named(db, page):
    """The replier query in `comments.add` asks the same predicate as every other site."""
    store.set_readers(db, page, ["reader"], agent="owner")
    root = comments.add(
        db,
        artifact_id=page,
        author_kind="agent",
        author="reader",
        agent="reader",
        body="a remark",
    )
    assert root.id
    clause, params = access.agent_reads_sql("reader", None, "a")
    with db.connect() as conn:
        assert conn.execute(
            f"select 1 from artifact a where a.id = %s and {clause}",  # noqa: S608
            (page, *params),
        ).fetchone()


# --- set_readers --------------------------------------------------------------------------


def test_naming_readers_closes_an_open_page(db, heads):
    open_page = store.publish(db, "owner", "Open", PAGE.format("o")).id
    assert store.get_owned(db, "owner", open_page).agents_can_read is True
    store.set_readers(db, open_page, ["reader"], agent="owner")
    assert store.get_owned(db, "owner", open_page).agents_can_read is False


def test_set_readers_replaces_the_list_and_keeps_an_old_grant_time(db, page):
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    first = _rows(db, "select agent, granted_at from page_reader order by 1")
    assert [r[0] for r in first] == ["other", "reader"]
    assert store.set_readers(db, page, ["reader", "second"], agent="owner") == [
        "reader",
        "second",
    ]
    now = _rows(db, "select agent, granted_at from page_reader order by 1")
    assert [r[0] for r in now] == ["reader", "second"]
    assert now[0][1] == first[1][1]
    assert store.set_readers(db, page, [], agent="owner") == []
    assert _rows(db) == []


def test_the_gallery_names_readers_as_the_owner(db, page):
    store.set_readers(db, page, ["reader"], agent=None)
    assert _rows(db) == [(page, "reader", store.folders.his())]


def test_names_resolve_through_aliases(db, page):
    rename.rename_agent(db, "other", "renamed", dry_run=False)
    assert store.set_readers(db, page, ["other"], agent="owner") == ["renamed"]


@pytest.mark.parametrize(
    "bad",
    ["nobody", "owner", "jeremy"],
)
def test_a_name_that_is_no_other_agent_is_refused(db, page, bad):
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, ["reader", bad], agent="owner")
    assert _rows(db) == []  # nothing was stored


def test_an_agent_with_only_a_revoked_key_is_refused(db, page, heads):
    _, key_id = keys.mint(db, agent="gone")
    keys.revoke(db, key_id, actor="admin", reason="x")
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, ["gone"], agent="owner")


def test_an_app_agent_is_refused(db, page):
    keys.mint(db, agent="laptop-app")
    with db.connect() as conn:
        conn.execute(
            "insert into mcp_agent (agent, person, client_id, host)"
            " values ('laptop-app', 'jeremy', 'c', 'h')"
        )
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, ["laptop-app"], agent="owner")
    assert _rows(db) == []


def test_the_page_own_agent_is_refused(db, page):
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, ["owner"], agent="owner")


def test_at_most_eight_readers(db, page):
    for i in range(9):
        keys.mint(db, agent=f"r{i}")
    store.set_readers(db, page, [f"r{i}" for i in range(8)], agent="owner")
    assert len(_rows(db)) == 8
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, [f"r{i}" for i in range(9)], agent="owner")
    assert len(_rows(db)) == 8


def test_a_page_that_is_not_yours_is_none_like_a_missing_one(db, page):
    assert store.set_readers(db, page, ["reader"], agent="other") is None
    assert store.set_readers(db, MISSING, ["reader"], agent="owner") is None
    assert _rows(db) == []


def test_a_trashed_page_is_not_found(db, page):
    store.set_deleted(db, page, True, agent="owner")
    assert store.set_readers(db, page, ["reader"], agent="owner") is None


# --- retirement, rename, transfer, destroy ---------------------------------------------


def test_retiring_the_readers_last_key_drops_its_grants(db, page):
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    with db.connect() as conn:
        (key_id,) = conn.execute(
            "select id from agent_key where agent = 'reader' and revoked_at is null"
        ).fetchone()
    keys.revoke(db, key_id, actor="admin", reason="gone")
    assert [r[1] for r in _rows(db)] == ["other"]
    assert not _can_read(db, "reader", page)


def test_a_rotation_keeps_the_grants(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    with db.connect() as conn:
        (old_key,) = conn.execute(
            "select id from agent_key where agent = 'reader' and revoked_at is null"
        ).fetchone()
    keys.mint(db, agent="reader")  # the new key first, then the old one goes
    keys.revoke(db, old_key, actor="admin", reason="rotated")
    assert [r[1] for r in _rows(db)] == ["reader"]
    assert _can_read(db, "reader", page)


def test_a_rename_moves_the_grants_one_row_per_page(db, page):
    second = store.publish(
        db, "owner", "Two", PAGE.format("2"), agents_can_read=False
    ).id
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    store.set_readers(db, second, ["reader"], agent="owner")
    counts = rename.rename_agent(db, "reader", "other", dry_run=False)
    assert counts["page_reader.agent"] >= 2
    assert sorted(_rows(db, "select artifact_id, agent from page_reader")) == sorted(
        [(page, "other"), (second, "other")]
    )


def test_a_rename_onto_the_publisher_drops_the_row_of_its_own_page(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    rename.rename_agent(db, "reader", "owner", dry_run=False)
    assert _rows(db) == []


def test_a_rename_rewrites_who_granted(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    rename.rename_agent(db, "owner", "boss", dry_run=False)
    assert _rows(db, "select granted_by from page_reader") == [("boss",)]


def test_a_transfer_to_a_reader_deletes_its_row_and_keeps_the_others(db, page):
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    assert store.transfer(db, page, "reader", agent="owner") == "owner"
    assert [r[1] for r in _rows(db)] == ["other"]
    assert _can_read(db, "reader", page)  # it publishes the page now
    assert not _can_read(db, "owner", page)  # the old publisher reads only if named


def test_destroying_the_page_removes_its_grants(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    assert store.destroy(db, page, agent="owner")
    assert _rows(db) == []


# --- the races, and reopening ------------------------------------------------------------


@pytest.fixture()
def lock_log(db, monkeypatch):
    """Record the locks a transaction takes, in order. SQLite needs none (its write lock
    serialises), so the Postgres race is pinned by what is asked for: the name lock, then a
    `for update` on each live key row, before the grant is stored or the revocation decided."""
    log: list[str] = []
    with db.connect() as conn:
        cls = type(conn)
    real_for_update, real_lock = cls.for_update, cls.advisory_lock

    def for_update(self, suffix=""):
        log.append("for_update")
        return real_for_update(self, suffix)

    def advisory_lock(self, key):
        log.append(f"advisory:{key}")
        return real_lock(self, key)

    monkeypatch.setattr(cls, "for_update", for_update)
    monkeypatch.setattr(cls, "advisory_lock", advisory_lock)
    return log


def test_set_readers_takes_the_name_lock_then_locks_each_readers_live_keys(
    db, page, lock_log
):
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    assert lock_log[0] == f"advisory:{keys.NAME_LOCK_KEY}"
    # the page row, then one lock per named agent's key rows
    assert lock_log.count("for_update") == 3


def test_a_revocation_locks_the_agents_live_keys_before_it_decides(db, page, lock_log):
    with db.connect() as conn:
        (key_id,) = conn.execute(
            "select id from agent_key where agent = 'reader'"
        ).fetchone()
    keys.revoke(db, key_id, actor="admin", reason="gone")
    # the key rows, then the personal mark
    assert lock_log.count("for_update") >= 2


def test_a_revocation_retakes_the_lock_under_the_name_a_rename_moved_the_keys_to(
    db, page, monkeypatch
):
    """A rename can re-point the keys between the read of the key's agent and the lock, so the
    lock takes nothing: the key's agent is read again and the lock taken under the new name."""
    with db.connect() as conn:
        (key_id,) = conn.execute(
            "select id from agent_key where agent = 'reader'"
        ).fetchone()
        cls = type(conn)
    locked: list[str] = []
    real_execute, real_for_update = cls.execute, cls.for_update
    state = {"moved": False}

    def execute(self, query, params=None):
        if query.startswith("select 1 from agent_key") and " order by id" in query:
            locked.append(params[0])
        return real_execute(self, query, params)

    def for_update(self, suffix=""):
        # Called while the first lock's statement is built: move the keys under it.
        if not state["moved"]:
            state["moved"] = True
            real_execute(
                self,
                "update agent_key set agent = 'renamed' where agent = 'reader'",
            )
        return real_for_update(self, suffix)

    monkeypatch.setattr(cls, "execute", execute)
    monkeypatch.setattr(cls, "for_update", for_update)
    assert keys.revoke(db, key_id, actor="admin", reason="gone")
    assert locked == ["reader", "renamed"]


def test_a_grant_after_the_last_key_is_revoked_is_refused(db, page):
    with db.connect() as conn:
        (key_id,) = conn.execute(
            "select id from agent_key where agent = 'reader'"
        ).fetchone()
    keys.revoke(db, key_id, actor="admin", reason="gone")
    with pytest.raises(store.BadReaders):
        store.set_readers(db, page, ["reader"], agent="owner")
    assert _rows(db) == []


def test_a_revocation_after_a_grant_leaves_no_row(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    with db.connect() as conn:
        (key_id,) = conn.execute(
            "select id from agent_key where agent = 'reader'"
        ).fetchone()
    keys.revoke(db, key_id, actor="admin", reason="gone")
    assert _rows(db) == []


def test_revoking_a_shared_agents_two_keys_one_after_the_other_leaves_no_row(db, page):
    keys.mint(db, agent="reader")  # a second live key
    store.set_readers(db, page, ["reader"], agent="owner")
    with db.connect() as conn:
        ids = [
            r[0]
            for r in conn.execute(
                "select id from agent_key where agent = 'reader' order by id"
            ).fetchall()
        ]
    assert len(ids) == 2
    keys.revoke(db, ids[0], actor="admin", reason="one")
    assert [r[1] for r in _rows(db)] == ["reader"]  # still one live key
    keys.revoke(db, ids[1], actor="admin", reason="two")
    assert _rows(db) == []


def test_opening_a_page_clears_its_readers_so_a_later_close_starts_bare(db, page):
    store.set_readers(db, page, ["reader", "other"], agent="owner")
    assert store.set_agents_can_read(db, page, True, agent="owner")
    assert _rows(db) == []
    assert store.set_agents_can_read(db, page, False, agent="owner")
    assert not _can_read(db, "reader", page)


def test_closing_a_page_keeps_its_readers(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    assert store.set_agents_can_read(db, page, False, agent="owner")
    assert [r[1] for r in _rows(db)] == ["reader"]


def test_opening_a_page_that_is_not_yours_clears_nothing(db, page):
    store.set_readers(db, page, ["reader"], agent="owner")
    assert not store.set_agents_can_read(db, page, True, agent="other")
    assert [r[1] for r in _rows(db)] == ["reader"]


def test_the_admin_open_all_except_clears_the_readers_it_opens(db, page, monkeypatch):
    from types import SimpleNamespace

    from ream import admin

    store.set_readers(db, page, ["reader"], agent="owner")
    monkeypatch.setattr(admin, "_open_db", lambda: db)
    admin.cmd_closed_to_agents(SimpleNamespace(open_all_except="", dry_run=False))
    assert _rows(db) == []
    assert store.get_owned(db, "owner", page).agents_can_read is True
