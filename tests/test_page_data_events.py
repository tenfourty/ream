"""Live pages slice 3, section 4: a reader's batch tells the page's agent (`page_data_changed`) and
its watchers (`watched_data_changed`); an agent's own write tells no one. No path and no body is in
any field."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from ream import events, pagedb, store, watches

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "pub", "read": "view", "write": "interact"},
        {"path": "hidden", "read": "owner", "write": "interact"},
    ]
}
BODY = "SENTINEL-BODY-TEXT"


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "The page", PAGE.format("x"), db_rules=RULES)


def _ops(*raw):
    return pagedb.check_ops(list(raw))


def S(path, data=None):
    return {"op": "set", "path": path, "data": data or {"t": BODY}}


def reader_write(db, pg, *raw, writer="person:ann", emissions=None):
    ops = _ops(*raw)

    def gate(conn):
        return pagedb.gate_level(conn, pg.id, "interact", None)

    return pagedb.apply_at(
        db,
        None,
        pg.id,
        ops,
        gate=gate,
        writer=writer,
        limits=pagedb.READER,
        emissions=emissions,
    )


def feed(db, agent, **kw):
    return events.list_for_agent(db, agent, since=0, **kw)


def of_kind(rows, kind):
    return [r for r in rows if r.kind == kind]


def test_one_event_per_batch_for_the_pages_agent(db, pg):
    reader_write(db, pg, S("pub/a"), S("pub/b"), S("pub/c"))
    got = of_kind(feed(db, "seat"), "page_data_changed")
    assert len(got) == 1
    ev = got[0]
    assert ev.agent == "seat"
    assert ev.actor == "person:ann"
    assert ev.ref_id.isdigit()
    assert "person:ann changed 3 documents" in ev.summary
    assert "The page" in ev.summary
    assert ev.note == ""


def test_the_event_carries_the_pages_session(db):
    page = store.publish(
        db, "seat", "Labelled", PAGE.format("x"), session="cove/1", db_rules=RULES
    )
    reader_write(db, page, S("pub/a"))
    (ev,) = of_kind(feed(db, "seat"), "page_data_changed")
    assert ev.session == "cove/1"


def test_the_event_is_in_the_default_feed_and_not_a_watched_kind():
    assert "page_data_changed" in events.KINDS
    assert "page_data_changed" not in events.WATCHED_KINDS
    assert "watched_data_changed" in events.WATCHED_KINDS


def test_an_agent_write_appends_no_event(db, pg):
    ops = _ops(S("pub/a"))
    pagedb.apply(db, None, "seat", pg.id, ops, None)
    rows = feed(db, "seat", include_watched=True)
    assert not of_kind(rows, "page_data_changed")
    assert not of_kind(rows, "watched_data_changed")


def test_nothing_when_every_path_is_unreadable_to_the_agent(db, pg):
    reader_write(db, pg, S("hidden/a"), S("hidden/b"))
    assert not of_kind(feed(db, "seat", include_watched=True), "page_data_changed")


def test_only_paths_the_agent_may_read_are_counted(db, pg):
    reader_write(db, pg, S("pub/a"), S("hidden/a"))
    (ev,) = of_kind(feed(db, "seat"), "page_data_changed")
    assert "changed 1 document:" in ev.summary


def test_an_identical_rewrite_appends_no_event(db, pg):
    reader_write(db, pg, S("pub/a"))
    before = len(of_kind(feed(db, "seat"), "page_data_changed"))
    doc = pagedb.get(db, "seat", pg.id, "pub/a", None)
    reader_write(db, pg, S("pub/a") | {"if_version": doc["version"]})
    assert len(of_kind(feed(db, "seat"), "page_data_changed")) == before


def test_no_path_or_body_in_any_field_and_sinks_get_seq_count_by(db, pg):
    reader_write(db, pg, S("pub/secretish-name"))
    (ev,) = of_kind(feed(db, "seat"), "page_data_changed")
    text = json.dumps(ev.__dict__)
    assert "secretish" not in text and BODY not in text and "pub/" not in text


def test_emissions_carry_the_sink_data(db, pg):
    out: list = []
    reader_write(db, pg, S("pub/a"), S("pub/b"), emissions=out)
    (em,) = [e for e in out if e.event.kind == "page_data_changed"]
    data = em.event.data
    assert set(data) == {"seq", "count", "by"}
    assert data["count"] == 2 and data["by"] == "person:ann"
    assert str(data["seq"]) == em.event.ref_id
    assert "pub" not in json.dumps(data)


def _watch(db, agent, pg):
    watches.watch(db, agent, pg.id)


def test_a_watcher_hears_once_per_window(db, pg):
    _watch(db, "watcher", pg)
    reader_write(db, pg, S("pub/a"))
    reader_write(db, pg, S("pub/b"))
    got = of_kind(feed(db, "watcher", include_watched=True), "watched_data_changed")
    assert len(got) == 1
    assert got[0].actor == "person:ann"
    assert BODY not in json.dumps(got[0].__dict__)
    assert not of_kind(feed(db, "watcher"), "watched_data_changed")
    # The page's own agent hears page_data_changed for both batches, never the watched kind.
    assert len(of_kind(feed(db, "seat"), "page_data_changed")) == 2
    assert not of_kind(feed(db, "seat", include_watched=True), "watched_data_changed")
    # The window ends: the next batch is announced again.
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "update page_watch set data_notified_at = %s",
            (
                watches.datetime.now(watches.UTC)
                - watches.WINDOW
                - timedelta(seconds=1),
            ),
        )
    reader_write(db, pg, S("pub/c"))
    got = of_kind(feed(db, "watcher", include_watched=True), "watched_data_changed")
    assert len(got) == 2


def test_the_page_change_window_is_separate_from_the_data_window(db, pg):
    _watch(db, "watcher", pg)
    reader_write(db, pg, S("pub/a"))
    with db.connect() as conn:
        row = conn.execute(
            "select changed_notified_at, data_notified_at from page_watch"
        ).fetchone()
    assert row[0] is None and row[1] is not None


def test_a_watcher_that_may_read_no_written_path_hears_nothing(db):
    rules = {
        "rules": [
            {"path": "", "read": "view", "write": "admin"},
            {"path": "pub", "read": "admin", "write": "interact"},
        ]
    }
    pg = store.publish(db, "seat", "T", PAGE.format("x"), db_rules=rules)
    _watch(db, "watcher", pg)
    reader_write(db, pg, S("pub/a"))
    assert of_kind(feed(db, "seat"), "page_data_changed")
    assert not feed(db, "watcher", include_watched=True)
    with db.connect() as conn:
        assert (
            conn.execute("select data_notified_at from page_watch").fetchone()[0]
            is None
        )


def test_the_actor_is_skipped(db, pg):
    # `fan_out` skips `watcher == actor` and the page's own agent: the latter watching its own
    # page is never sent the watched kind.
    _watch(db, "seat", pg)
    reader_write(db, pg, S("pub/a"))
    assert not of_kind(feed(db, "seat", include_watched=True), "watched_data_changed")


def test_a_watcher_counts_only_the_paths_it_may_read(db):
    rules = {
        "rules": [
            {"path": "", "read": "view", "write": "admin"},
            {"path": "pub", "read": "view", "write": "interact"},
            {"path": "adm", "read": "admin", "write": "interact"},
        ]
    }
    pg = store.publish(db, "seat", "T", PAGE.format("x"), db_rules=rules)
    _watch(db, "watcher", pg)
    reader_write(db, pg, S("pub/a"), S("adm/a"), S("adm/b"))
    (mine,) = of_kind(feed(db, "seat"), "page_data_changed")
    assert "changed 3 documents" in mine.summary
    (theirs,) = of_kind(
        feed(db, "watcher", include_watched=True), "watched_data_changed"
    )
    assert "changed 1 document:" in theirs.summary
