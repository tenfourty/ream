"""Live pages slice 2, step 1: `pagedb.snapshot_cursor` and `changes_since`, the journal read for
a viewer at a level."""

from __future__ import annotations

import pytest

from ream import dbrules, pagedb, store

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "admin"},
    ]
}


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)


def write(db, pg, *raw):
    with db.connect() as conn:  # an overwrite names the version it read
        have = dict(
            conn.execute(
                "select path, version from page_doc where artifact_id = %s", (pg.id,)
            ).fetchall()
        )
    raw = [
        {**r, "if_version": have[r["path"]]}
        if r["op"] in ("set", "delete") and r["path"] in have
        else r
        for r in raw
    ]
    ops = pagedb.check_ops(list(raw))
    return pagedb.apply(db, None, "seat", pg.id, ops, None)


def S(path, data):
    return {"op": "set", "path": path, "data": data}


def D(path):
    return {"op": "delete", "path": path}


def view(conn, pg):
    return pagedb.gate_level(conn, pg.id, "view", None)


def admin(conn, pg):
    return pagedb.gate_level(conn, pg.id, "admin", None)


def since(db, pg, cursor, who=view, **kw):
    with db.connect() as conn:
        rules, caller = who(conn, pg)
        return pagedb.changes_since(conn, pg.id, rules, caller, cursor, **kw)


def snap(db, pg, who=view):
    with db.connect() as conn:
        rules, caller = who(conn, pg)
        return pagedb.snapshot_cursor(conn, pg.id, rules, caller)


def test_gate_level_refuses_no_level_and_no_declaration(db, pg):
    plain = store.publish(db, "seat", "p", PAGE.format("<p>2</p>"))
    with db.connect() as conn:
        with pytest.raises(pagedb.NotFound):
            pagedb.gate_level(conn, pg.id, None, None)
        with pytest.raises(pagedb.NotFound):
            pagedb.gate_level(conn, plain.id, "view", None)
        rules, caller = pagedb.gate_level(conn, pg.id, "view", None)
        assert caller.level == "view" and rules


def test_get_at_and_query_at_follow_the_level(db, pg):
    write(db, pg, S("c/a", {"n": 1}), S("private/x", {"n": 2}))
    with db.connect() as conn:
        rules, caller = view(conn, pg)
        assert pagedb.get_at(conn, rules, caller, pg.id, "c/a")["data"] == {"n": 1}
        assert pagedb.get_at(conn, rules, caller, pg.id, "private/x") is None
        out = pagedb.query_at(conn, rules, caller, pg.id, "c")
        assert [i["path"] for i in out["items"]] == ["c/a"]


def test_a_hidden_write_yields_nothing_and_keeps_the_cursor(db, pg):
    write(db, pg, S("c/a", {"n": 1}))
    cur = snap(db, pg)
    write(db, pg, S("private/x", {"n": 2}))
    got = since(db, pg, cur)
    assert got.items == [] and got.cursor == cur and not got.reset
    assert got.scanned_to > cur  # looked at, not delivered
    assert [i["path"] for i in since(db, pg, cur, admin).items] == ["private/x"]


def test_a_delete_of_a_hidden_document_is_invisible(db, pg):
    write(db, pg, S("private/x", {"n": 2}))
    cur = snap(db, pg)
    write(db, pg, D("private/x"))
    got = since(db, pg, cur)
    assert got.items == [] and got.cursor == cur
    gone = since(db, pg, cur, admin).items
    assert [(i["path"], i["exists"]) for i in gone] == [("private/x", False)]


def test_a_visible_delete_carries_its_seq(db, pg):
    write(db, pg, S("c/a", {"n": 1}))
    cur = snap(db, pg)
    write(db, pg, D("c/a"))
    got = since(db, pg, cur)
    assert len(got.items) == 1 and got.items[0]["exists"] is False
    assert got.items[0]["version"] == got.cursor == cur + 1


def test_rows_for_one_path_merge_to_the_newest(db, pg):
    cur = snap(db, pg)
    write(db, pg, S("c/a", {"n": 1}))
    write(db, pg, S("c/b", {"n": 5}))
    write(db, pg, S("c/a", {"n": 2}))
    got = since(db, pg, cur)
    assert [(i["path"], i["data"]) for i in got.items] == [
        ("c/b", {"n": 5}),
        ("c/a", {"n": 2}),
    ]
    assert got.cursor == cur + 3
    assert since(db, pg, got.cursor).items == []


def prune(db, pg, upto):
    with db.connect() as conn:
        conn.execute(
            "delete from page_doc_change where artifact_id = %s and seq <= %s",
            (pg.id, upto),
        )


def test_a_pruned_visible_change_past_the_cursor_resets(db, pg):
    write(db, pg, S("c/a", {"n": 1}))  # 1
    write(db, pg, S("c/b", {"n": 1}))  # 2
    write(db, pg, S("c/a", {"n": 2}))  # 3
    prune(db, pg, 2)  # c/b's only row is gone, and it still stands at version 2
    assert since(db, pg, 0).reset
    assert since(db, pg, 1).reset
    assert not since(db, pg, 2).reset
    assert [i["data"] for i in since(db, pg, 2).items] == [{"n": 2}]


def test_pruning_overwritten_or_hidden_rows_does_not_reset(db, pg):
    write(db, pg, S("c/a", {"n": 1}))  # 1, overwritten by 3
    write(db, pg, S("private/x", {"n": 1}))  # 2, hidden from a viewer
    write(db, pg, S("c/a", {"n": 2}))  # 3
    prune(db, pg, 2)
    got = since(db, pg, 0)
    assert not got.reset and [i["data"] for i in got.items] == [{"n": 2}]
    assert since(
        db, pg, 0, admin
    ).reset  # an admin can read private/x, whose row is gone


def test_a_cursor_past_the_head_is_a_quiet_cursor(db, pg):
    write(db, pg, S("c/a", {"n": 1}))
    got = since(db, pg, 99)
    assert (got.items, got.reset, got.cursor) == ([], False, 99)


def test_hidden_writes_change_no_answer_for_any_cursor(db, pg):
    write(db, pg, S("c/a", {"n": 1}))  # seq 1, the only one the viewer may read
    for n in range(5):
        write(db, pg, S(f"private/h{n}", {"n": n}))  # seqs 2..6
    for cursor in range(1, 9):
        got = since(db, pg, cursor)
        assert (got.items, got.reset, got.cursor) == ([], False, cursor), cursor
    assert since(db, pg, 0).items[0]["version"] == 1
    assert snap(db, pg) == 1


def test_hidden_writes_past_the_journal_horizon_do_not_reset(db, pg, monkeypatch):
    monkeypatch.setattr(pagedb, "JOURNAL_KEEP", 3)
    write(db, pg, S("c/a", {"n": 1}))  # seq 1
    cur = snap(db, pg)
    for n in range(8):
        write(db, pg, S(f"private/h{n}", {"n": n}))  # the journal now starts at 7
    with db.connect() as conn:
        assert pagedb._journal_bounds(conn, pg.id)[0] > cur + 1
    got = since(db, pg, cur)
    assert (got.items, got.reset, got.cursor) == ([], False, cur)
    assert (
        snap(db, pg) == cur
    )  # c/a's row is gone but it stands: older than the journal
    # ... and a viewer who has it is still told of a later visible change
    write(db, pg, S("c/a", {"n": 2}))
    assert [i["data"] for i in since(db, pg, cur).items] == [{"n": 2}]


def test_max_bytes_stops_early_but_keeps_one(db, pg):
    cur = snap(db, pg)
    for i in range(4):
        write(db, pg, S(f"c/d{i}", {"pad": "x" * 200}))
    got = since(db, pg, cur, max_bytes=1)
    assert len(got.items) == 1 and got.cursor == cur + 1
    got2 = since(db, pg, 0, max_bytes=500)
    assert 1 <= len(got2.items) < 4
    seen = []
    c = cur
    for _ in range(10):
        r = since(db, pg, c, max_bytes=300)
        if not r.items:
            break
        seen += [i["path"] for i in r.items]
        c = r.cursor
    assert seen == [f"c/d{i}" for i in range(4)]


def test_snapshot_cursor_is_the_last_visible_seq(db, pg):
    assert snap(db, pg) == 0
    write(db, pg, S("c/a", {"n": 1}))
    write(db, pg, S("private/x", {"n": 1}))
    assert snap(db, pg) == 1
    assert snap(db, pg, admin) == 2


def test_snapshot_cursor_with_no_visible_row_is_zero(db, pg):
    write(db, pg, S("private/x", {"n": 1}))
    write(db, pg, S("private/y", {"n": 1}))
    prune(db, pg, 1)
    cur = snap(db, pg)
    assert (
        cur == 0
    )  # not `min(seq) - 1`: that would show how far hidden writes moved the journal
    assert not since(db, pg, cur).reset


def test_snapshot_cursor_stops_at_the_first_visible_row_from_the_head(
    db, pg, monkeypatch
):
    monkeypatch.setattr(pagedb, "_CHUNK", 2)
    write(db, pg, S("c/a", {"n": 1}))
    for n in range(7):
        write(db, pg, S(f"private/h{n}", {"n": n}))
    assert snap(db, pg) == 1
    write(db, pg, S("c/b", {"n": 1}))
    for n in range(3):
        write(db, pg, S(f"private/g{n}", {"n": n}))
    assert snap(db, pg) == 9


def test_a_write_between_the_head_and_the_documents_is_delivered(db, pg, monkeypatch):
    write(db, pg, S("c/a", {"n": 1}))
    real = pagedb._journal_bounds
    state = {"done": False}

    def racing(conn, artifact_id):
        out = real(conn, artifact_id)  # the head is read here ...
        if not state["done"]:
            state["done"] = True
            write(db, pg, S("c/a", {"n": 2}))  # ... and a write lands after it
        return out

    monkeypatch.setattr(pagedb, "_journal_bounds", racing)
    cur = snap(db, pg)
    monkeypatch.undo()
    assert cur == 1
    got = since(db, pg, cur)
    assert [i["data"] for i in got.items] == [{"n": 2}]


def test_the_rules_object_is_the_one_in_force(db, pg):
    with db.connect() as conn:
        rules = pagedb.rules_in_force(conn, pg.id)
    assert isinstance(rules[0], dbrules.Rule)


def test_max_rows_is_read_at_call_time(db, pg, monkeypatch):
    cur = snap(db, pg)
    for n in range(4):
        write(db, pg, S(f"private/h{n}", {"n": n}))
    write(db, pg, S("c/a", {"n": 1}))
    monkeypatch.setattr(pagedb, "CHANGES_MAX_ROWS", 2)
    got = since(db, pg, cur)
    assert got.items == [] and got.scanned_to == cur + 2  # the patched bound applied
    got = since(db, pg, cur, scanned_from=got.scanned_to)
    got = since(db, pg, cur, scanned_from=got.scanned_to)
    assert [i["path"] for i in got.items] == ["c/a"]


def test_the_gap_check_is_not_repeated_below_what_was_checked(db, pg, monkeypatch):
    monkeypatch.setattr(pagedb, "JOURNAL_KEEP", 3)
    write(db, pg, S("c/a", {"n": 1}))
    cur = snap(db, pg)
    for n in range(8):
        write(db, pg, S(f"private/h{n}", {"n": n}))
    first = since(db, pg, cur)
    assert not first.reset and first.gap_to > cur + 1
    calls = []
    real = pagedb._newest_visible_below
    monkeypatch.setattr(
        pagedb, "_newest_visible_below", lambda *a: calls.append(a) or real(*a)
    )
    since(db, pg, cur, gap_from=first.gap_to)
    assert calls == []
    since(db, pg, cur)
    assert len(calls) == 1
