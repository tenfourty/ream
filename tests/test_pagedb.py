"""A page's database (live pages slice 1, step 4): `pagedb` ops, batches, caps, levels, reads and
the secret scan. The store semantics only; the routes are a later step."""

from __future__ import annotations

import json

import pytest

from ream import dbquery, pagedb, scan, store

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "admin"},
        {"path": "open", "read": "view", "write": "interact"},
    ]
}
TOKEN = "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)


def _ops(*raw):
    return pagedb.check_ops(list(raw))


def write(db, pg, *raw, agent="seat", as_=None):
    ops = _ops(*raw)
    prepared = pagedb.prepare(db, agent, pg.id, ops, as_)
    pagedb.scan_writes(prepared, agent=agent, artifact_id=pg.id)
    return pagedb.apply(db, None, agent, pg.id, ops, as_)


def S(path, data, **kw):
    return {"op": "set", "path": path, "data": data, **kw}


def V(db, pg, path):
    """The document's current version, for an `if_version`."""
    return pagedb.get(db, "seat", pg.id, path, None)["version"]


def count(db, table, pg):
    with db.connect() as conn:
        return conn.execute(
            f"select count(*) from {table} where artifact_id = %s",  # noqa: S608 -- fixed names
            (pg.id,),
        ).fetchone()[0]


# --- check_ops (pure) ---


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        [1],
        [{"op": "nope", "path": "a/b", "data": {}}],
        [{"op": "set", "path": "a", "data": {}}],
        [{"op": "set", "path": "a/b/c", "data": {}}],
        [{"op": "set", "path": "a/../b", "data": {}}],
        [{"op": "set", "path": "/a/b", "data": {}}],
        [{"op": "set", "path": "a/b", "data": []}],
        [{"op": "set", "path": "a/b"}],
        [{"op": "delete", "path": "a/b", "data": {}}],
        [{"op": "set", "path": "a/b", "data": {}, "extra": 1}],
        [{"op": "set", "path": "a/b", "data": {}, "if_version": 0}],
        [{"op": "set", "path": "a/b", "data": {}, "if_version": True}],
        [S("a/b", {}), S("a/b", {})],
        [S("a/b", {"x": float("nan")})],
        [S("a/b", {"x": float("inf")})],
        [S("a/b", {"x": 2**53})],
        [S("a/b", {"x": -(2**53)})],
        [S("a/b", {"__delete__": 1})],
        [{"op": "merge", "path": "a/b", "data": {"x": {"__delete__": 1}}}],
        [{"op": "merge", "path": "a/b", "data": {"x": {"__delete__": 1.0}}}],
        [{"op": "merge", "path": "a/b", "data": {"x": {"__delete__": True, "y": 1}}}],
        [S("a/b", {"x": {"__delete__": True}})],
        [S("a/b", {"x": "\ud800"})],
        [{"op": "merge", "path": "a/b", "data": {"x": [{"__delete__": True}]}}],
        [{"op": "merge", "path": "a/b", "data": {"__delete__": True}}],
    ],
)
def test_check_ops_refuses(raw):
    with pytest.raises(pagedb.BadOps):
        pagedb.check_ops(raw)


def test_check_ops_accepts_the_edges():
    nest = cur = {}
    for _ in range(pagedb.MAX_DEPTH - 1):
        cur["n"] = {}
        cur = cur["n"]
    ops = _ops(
        S("a/b", {"x": 2**53 - 1, "y": -(2**53 - 1), "z": 1.5}),
        S("a/c", nest),
        {"op": "merge", "path": "a/d", "data": {"gone": {"__delete__": True}}},
        {"op": "delete", "path": "a/e"},
    )
    assert [o.kind for o in ops] == ["set", "set", "merge", "delete"]


def test_nesting_one_deeper_than_the_limit_is_refused():
    nest = cur = {}
    for _ in range(pagedb.MAX_DEPTH):
        cur["n"] = {}
        cur = cur["n"]
    with pytest.raises(pagedb.BadOps):
        _ops(S("a/b", nest))


def test_ops_cap_at_its_boundary():
    fifty = [S(f"a/d{i}", {}) for i in range(pagedb.MAX_OPS)]
    assert len(pagedb.check_ops(fifty)) == pagedb.MAX_OPS
    with pytest.raises(pagedb.BadOps):
        pagedb.check_ops([*fifty, S("a/extra", {})])


def _sized(n):
    """Data whose canonical text is exactly `n` bytes."""
    return {"a": "x" * (n - len('{"a":""}'))}


def test_doc_bytes_cap_at_its_boundary():
    assert _ops(S("a/b", _sized(pagedb.MAX_DOC_BYTES)))
    with pytest.raises(pagedb.Refused) as exc:
        _ops(S("a/b", _sized(pagedb.MAX_DOC_BYTES + 1)))
    assert exc.value.code == "doc_too_large"


def test_batch_bytes_cap_at_its_boundary():
    n = pagedb.MAX_BATCH_BYTES // pagedb.MAX_DOC_BYTES
    full = [S(f"a/d{i}", _sized(pagedb.MAX_DOC_BYTES)) for i in range(n)]
    assert len(pagedb.check_ops(full)) == n
    with pytest.raises(pagedb.Refused) as exc:
        pagedb.check_ops([*full, S("a/more", {})])
    assert exc.value.code == "batch_too_large"


# --- ops ---


def test_set_get_and_the_version_is_the_journal_seq(db, pg):
    out = write(db, pg, S("notes/n1", {"b": 1, "a": "x"}))
    assert out["results"][0]["version"] == 1 and out["seq"] == 1
    doc = pagedb.get(db, "seat", pg.id, "notes/n1", None)
    assert doc["data"] == {"a": "x", "b": 1} and doc["version"] == 1
    assert doc["updated_by"] == "seat"
    with db.connect() as conn:
        body = conn.execute(
            "select body from page_doc where artifact_id = %s", (pg.id,)
        ).fetchone()[0]
    assert body == '{"a":"x","b":1}'


def test_set_replaces_merge_deep_merges_arrays_replace_whole(db, pg):
    write(db, pg, S("notes/n1", {"a": {"x": 1, "y": 2}, "l": [1, 2, 3], "k": 1}))
    write(
        db,
        pg,
        {
            "op": "merge",
            "path": "notes/n1",
            "data": {"a": {"y": 9, "z": 3}, "l": [7], "k": {"__delete__": True}},
            "if_version": V(db, pg, "notes/n1"),
        },
    )
    assert pagedb.get(db, "seat", pg.id, "notes/n1", None)["data"] == {
        "a": {"x": 1, "y": 9, "z": 3},
        "l": [7],
    }
    write(db, pg, S("notes/n1", {"only": 1}, if_version=V(db, pg, "notes/n1")))
    assert pagedb.get(db, "seat", pg.id, "notes/n1", None)["data"] == {"only": 1}


def test_merge_creates_and_update_needs_the_document(db, pg):
    write(db, pg, {"op": "merge", "path": "notes/m", "data": {"a": 1}})
    assert pagedb.get(db, "seat", pg.id, "notes/m", None)["data"] == {"a": 1}
    with pytest.raises(pagedb.Missing):
        write(db, pg, {"op": "update", "path": "notes/none", "data": {"a": 1}})
    write(
        db,
        pg,
        {
            "op": "update",
            "path": "notes/m",
            "data": {"b": 2},
            "if_version": V(db, pg, "notes/m"),
        },
    )
    assert pagedb.get(db, "seat", pg.id, "notes/m", None)["data"] == {"a": 1, "b": 2}


def test_a_marker_over_a_missing_field_is_a_noop_and_nested_markers_strip(db, pg):
    write(
        db,
        pg,
        {
            "op": "merge",
            "path": "notes/m",
            "data": {
                "a": {"b": 1, "c": {"__delete__": True}},
                "d": {"__delete__": True},
            },
        },
    )
    assert pagedb.get(db, "seat", pg.id, "notes/m", None)["data"] == {"a": {"b": 1}}


def test_delete_and_deleting_a_missing_document(db, pg):
    write(db, pg, S("notes/n1", {"a": 1}))
    out = write(
        db,
        pg,
        {"op": "delete", "path": "notes/n1", "if_version": V(db, pg, "notes/n1")},
    )
    assert out["results"][0]["deleted"] and out["results"][0]["changed"]
    assert pagedb.get(db, "seat", pg.id, "notes/n1", None) is None
    before = count(db, "page_doc_change", pg)
    out = write(db, pg, {"op": "delete", "path": "notes/n1"})
    assert out["results"][0]["changed"] is False
    assert count(db, "page_doc_change", pg) == before


def test_a_recreated_document_gets_a_new_version(db, pg):
    write(db, pg, S("notes/n1", {"a": 1}))
    v1 = V(db, pg, "notes/n1")
    write(db, pg, {"op": "delete", "path": "notes/n1", "if_version": v1})
    write(db, pg, S("notes/n1", {"a": 1}))
    v2 = pagedb.get(db, "seat", pg.id, "notes/n1", None)["version"]
    assert v2 > v1
    with pytest.raises(pagedb.Conflict):
        write(db, pg, S("notes/n1", {"a": 2}, if_version=v1))


def test_an_identical_write_changes_nothing(db, pg):
    write(db, pg, S("notes/n1", {"a": 1}))
    out = write(db, pg, S("notes/n1", {"a": 1}, if_version=1))
    assert out["results"][0]["changed"] is False and out["results"][0]["version"] == 1
    assert count(db, "page_doc_change", pg) == 1


def test_if_version_all_or_none_and_the_journal_too(db, pg):
    write(db, pg, S("notes/a", {"v": 1}), S("notes/b", {"v": 1}))
    docs, journal = count(db, "page_doc", pg), count(db, "page_doc_change", pg)
    va = pagedb.get(db, "seat", pg.id, "notes/a", None)["version"]
    with pytest.raises(pagedb.Conflict) as exc:
        write(
            db,
            pg,
            S("notes/a", {"v": 2}, if_version=va),
            S("notes/b", {"v": 2}, if_version=999),
            S("notes/c", {"v": 2}),
        )
    assert exc.value.op == 1 and exc.value.path == "notes/b"
    assert (
        exc.value.current_version
        == pagedb.get(db, "seat", pg.id, "notes/b", None)["version"]
    )
    assert pagedb.get(db, "seat", pg.id, "notes/a", None)["data"] == {"v": 1}
    assert pagedb.get(db, "seat", pg.id, "notes/c", None) is None
    assert (count(db, "page_doc", pg), count(db, "page_doc_change", pg)) == (
        docs,
        journal,
    )


def test_an_existing_document_needs_if_version_and_a_refusal_writes_nothing(db, pg):
    write(db, pg, S("notes/a", {"v": 1}))
    docs, journal = count(db, "page_doc", pg), count(db, "page_doc_change", pg)
    for raw in (
        S("notes/a", {"v": 2}),
        {"op": "merge", "path": "notes/a", "data": {"v": 2}},
        {"op": "update", "path": "notes/a", "data": {"v": 2}},
        {"op": "delete", "path": "notes/a"},
    ):
        with pytest.raises(pagedb.Conflict) as exc:
            write(db, pg, raw)
        assert exc.value.path == "notes/a" and exc.value.current_version == 1
        assert pagedb.get(db, "seat", pg.id, "notes/a", None)["data"] == {"v": 1}
        assert (count(db, "page_doc", pg), count(db, "page_doc_change", pg)) == (
            docs,
            journal,
        )
    # A number must match exactly; the right one writes.
    with pytest.raises(pagedb.Conflict):
        write(db, pg, S("notes/a", {"v": 2}, if_version=2))
    write(db, pg, S("notes/a", {"v": 2}, if_version=1))


def test_if_version_null_means_must_not_exist(db, pg):
    write(db, pg, S("notes/a", {"v": 1}, if_version=None))
    with pytest.raises(pagedb.Conflict) as exc:
        write(db, pg, S("notes/a", {"v": 2}, if_version=None))
    assert exc.value.current_version == 1


def test_a_failed_batch_after_a_cap_writes_nothing(db, pg, monkeypatch):
    monkeypatch.setattr(pagedb, "MAX_DOCS", 2)
    write(db, pg, S("notes/a", {}), S("notes/b", {}))
    with pytest.raises(pagedb.Refused) as exc:
        write(db, pg, S("notes/c", {}))
    assert exc.value.code == "too_many_docs"
    # At the boundary: replacing and deleting still work, and delete+create nets zero.
    write(db, pg, S("notes/a", {"x": 1}, if_version=V(db, pg, "notes/a")))
    write(
        db,
        pg,
        {"op": "delete", "path": "notes/a", "if_version": V(db, pg, "notes/a")},
        S("notes/c", {}),
    )
    assert count(db, "page_doc", pg) == 2


def test_page_bytes_cap(db, pg, monkeypatch):
    monkeypatch.setattr(pagedb, "MAX_PAGE_BYTES", 100)
    write(db, pg, S("notes/a", _sized(60)))
    with pytest.raises(pagedb.Refused) as exc:
        write(db, pg, S("notes/b", _sized(41)))
    assert exc.value.code == "page_full"
    write(db, pg, S("notes/b", _sized(40)))
    # A shrink is allowed on a full page.
    write(db, pg, S("notes/a", {}, if_version=V(db, pg, "notes/a")))


def test_merge_result_over_the_doc_cap_is_refused(db, pg):
    write(db, pg, S("notes/a", _sized(pagedb.MAX_DOC_BYTES - 100)))
    with pytest.raises(pagedb.Refused) as exc:
        write(
            db,
            pg,
            {
                "op": "merge",
                "path": "notes/a",
                "data": {"b": "y" * 200},
                "if_version": V(db, pg, "notes/a"),
            },
        )
    assert exc.value.code == "doc_too_large"


def test_journal_is_pruned_to_the_newest_rows_and_keeps_the_newest(db, pg, monkeypatch):
    monkeypatch.setattr(pagedb, "JOURNAL_KEEP", 3)
    for i in range(6):
        write(db, pg, S(f"notes/d{i}", {}))
    with db.connect() as conn:
        seqs = [
            r[0]
            for r in conn.execute(
                "select seq from page_doc_change where artifact_id = %s order by seq",
                (pg.id,),
            ).fetchall()
        ]
    assert seqs == [4, 5, 6]


def test_a_data_write_leaves_versions_wall_tile_and_events_alone(db, pg):
    def snapshot():
        with db.connect() as conn:
            return (
                conn.execute("select count(*) from version").fetchone()[0],
                conn.execute(
                    "select current_version, updated_at from artifact where id = %s",
                    (pg.id,),
                ).fetchone(),
                conn.execute(
                    "select * from wall_tile where artifact_id = %s", (pg.id,)
                ).fetchall(),
                conn.execute("select count(*) from event").fetchone()[0],
            )

    before = snapshot()
    write(db, pg, S("notes/a", {"v": 1}), S("notes/b", {"v": 1}))
    write(
        db,
        pg,
        {"op": "delete", "path": "notes/a", "if_version": V(db, pg, "notes/a")},
    )
    assert snapshot() == before


def test_apply_inside_a_callers_transaction(db, pg):
    ops = _ops(S("notes/a", {"v": 1}))
    with db.connect() as conn, conn.transaction():
        pagedb.apply(db, conn, "seat", pg.id, ops, None)
    assert pagedb.get(db, "seat", pg.id, "notes/a", None) is not None


# --- levels ---


def test_a_reader_holds_view_and_cannot_write(db, pg):
    write(db, pg, S("notes/a", {"v": 1}))
    assert pagedb.get(db, "other", pg.id, "notes/a", None)["data"] == {"v": 1}
    with pytest.raises(pagedb.Forbidden):
        write(db, pg, S("notes/b", {}), agent="other")


def test_as_can_only_lower(db, pg):
    write(db, pg, S("open/a", {"v": 1}))
    with pytest.raises(pagedb.Forbidden):
        write(db, pg, S("notes/b", {}), as_="interact")
    # interact is enough for `open`, so the publisher's call at that level works.
    write(db, pg, S("open/b", {}), as_="interact")
    with pytest.raises(pagedb.Forbidden):
        write(db, pg, S("open/c", {}), as_="view")
    # asking for more than held changes nothing: a reader asking admin is still view.
    with pytest.raises(pagedb.Forbidden):
        write(db, pg, S("open/d", {}), agent="other", as_="admin")


@pytest.mark.parametrize("bad", ["self", "root", ""])
def test_a_bad_as_is_a_bad_ops_not_a_crash(db, pg, bad):
    with pytest.raises(pagedb.BadOps):
        pagedb.prepare(db, "seat", pg.id, _ops(S("notes/a", {})), bad)
    with pytest.raises(pagedb.BadOps):
        pagedb.get(db, "seat", pg.id, "notes/a", bad)


def test_a_page_without_a_declaration_answers_as_a_missing_page(db):
    bare = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"))
    ops = _ops(S("notes/a", {}))
    with pytest.raises(pagedb.NotFound):
        pagedb.prepare(db, "seat", bare.id, ops, None)
    with pytest.raises(pagedb.NotFound):
        pagedb.apply(db, None, "seat", bare.id, ops, None)
    assert pagedb.get(db, "seat", bare.id, "notes/a", None) is None
    assert pagedb.list_or_query(db, "seat", bare.id, "notes", None) is None
    assert pagedb.info(db, "seat", bare.id) is None
    # ...byte for byte what a missing page gives.
    with pytest.raises(pagedb.NotFound):
        pagedb.prepare(db, "seat", "nosuchpage", ops, None)
    assert pagedb.get(db, "seat", "nosuchpage", "notes/a", None) is None
    assert pagedb.info(db, "seat", "nosuchpage") is None


def test_a_closed_page_is_missing_to_a_stranger(db):
    closed = store.publish(
        db, "seat", "t", PAGE.format("<p>1</p>"), agents_can_read=False, db_rules=RULES
    )
    assert pagedb.get(db, "other", closed.id, "notes/a", None) is None
    assert pagedb.info(db, "other", closed.id) is None
    with pytest.raises(pagedb.NotFound):
        pagedb.prepare(db, "other", closed.id, _ops(S("notes/a", {})), None)


def test_removing_the_declaration_makes_the_data_unreachable_and_redeclaring_brings_it_back(
    db, pg
):
    write(db, pg, S("notes/a", {"v": 1}))
    rev = _rev(db, pg.id)
    store.patch(db, "seat", pg.id, PAGE.format("<p>1</p>"), rev, db_rules=None)
    assert pagedb.get(db, "seat", pg.id, "notes/a", None) is None
    rev = _rev(db, pg.id)
    store.patch(db, "seat", pg.id, PAGE.format("<p>1</p>"), rev, db_rules={})
    assert pagedb.get(db, "seat", pg.id, "notes/a", None)["data"] == {"v": 1}


def _rev(db, page_id):
    with db.connect() as conn:
        return conn.execute(
            "select v.revision from artifact a join version v"
            " on v.artifact_id = a.id and v.n = a.current_version where a.id = %s",
            (page_id,),
        ).fetchone()[0]


def test_an_unreadable_document_is_missing_and_left_out_of_lists(db, pg):
    write(db, pg, S("private/a", {"s": 1}), S("notes/a", {"s": 1}))
    assert pagedb.get(db, "other", pg.id, "private/a", None) is None
    listed = pagedb.list_or_query(db, "other", pg.id, "private", None)
    assert listed["items"] == []
    assert pagedb.get(db, "seat", pg.id, "private/a", None) is not None
    # A stale if_version against a path the caller cannot read tells it nothing.
    w = pagedb.Conflict
    with pytest.raises(w) as exc:
        # the publisher cannot write as `view`-level here; use as_ to read as `view`.
        write(db, pg, S("private/a", {}, if_version=99), as_=None)
    assert exc.value.current_version == 1
    # Reading as a lowered level hides it from the publisher too.
    assert pagedb.get(db, "seat", pg.id, "private/a", "view") is None


def test_a_write_only_path_hides_its_version_in_a_conflict(db):
    rules = {"rules": [{"path": "box", "read": "admin", "write": "interact"}]}
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=rules)
    write(db, pg, S("box/a", {"v": 1}))
    with pytest.raises(pagedb.Conflict) as exc:
        write(db, pg, S("box/a", {"v": 2}, if_version=99), as_="interact")
    assert exc.value.current_version is None


# --- lists and queries ---


def _fill(db, pg, n=7):
    write(
        db,
        pg,
        *[
            S(f"notes/n{i}", {"n": i, "tag": "even" if i % 2 == 0 else "odd"})
            for i in range(n)
        ],
    )


def test_list_pages_by_path_with_a_cursor(db, pg):
    _fill(db, pg)
    first = pagedb.list_or_query(db, "seat", pg.id, "notes", None, limit=3)
    assert [i["path"] for i in first["items"]] == ["notes/n0", "notes/n1", "notes/n2"]
    second = pagedb.list_or_query(
        db, "seat", pg.id, "notes", None, limit=3, cursor=first["next"]
    )
    assert [i["path"] for i in second["items"]] == ["notes/n3", "notes/n4", "notes/n5"]
    last = pagedb.list_or_query(
        db, "seat", pg.id, "notes", None, limit=3, cursor=second["next"]
    )
    assert [i["path"] for i in last["items"]] == ["notes/n6"] and last["next"] is None


def test_query_filters_and_orders(db, pg):
    _fill(db, pg)
    out = pagedb.list_or_query(
        db,
        "seat",
        pg.id,
        "notes",
        None,
        where=[["tag", "==", "even"]],
        order="-n",
        limit=2,
    )
    assert [i["data"]["n"] for i in out["items"]] == [6, 4]
    rest = pagedb.list_or_query(
        db,
        "seat",
        pg.id,
        "notes",
        None,
        where=[["tag", "==", "even"]],
        order="-n",
        limit=2,
        cursor=out["next"],
    )
    assert [i["data"]["n"] for i in rest["items"]] == [2, 0]


def test_a_cursor_with_another_query_is_refused(db, pg):
    _fill(db, pg)
    first = pagedb.list_or_query(db, "seat", pg.id, "notes", None, limit=2)
    with pytest.raises(dbquery.QueryError):
        pagedb.list_or_query(
            db,
            "seat",
            pg.id,
            "notes",
            None,
            where=[["n", ">", 1]],
            cursor=first["next"],
        )
    with pytest.raises(dbquery.QueryError):
        pagedb.list_or_query(db, "seat", pg.id, "other", None, cursor=first["next"])


def test_list_refuses_a_bad_collection_and_limit(db, pg):
    with pytest.raises(pagedb.BadOps):
        pagedb.list_or_query(db, "seat", pg.id, "notes/n1", None)
    for bad in (0, pagedb.MAX_LIMIT + 1, True):
        with pytest.raises(pagedb.BadOps):
            pagedb.list_or_query(db, "seat", pg.id, "notes", None, limit=bad)


def test_info(db, pg):
    write(db, pg, S("notes/a", {"v": 1}))
    mine = pagedb.info(db, "seat", pg.id)
    assert mine["level"] == "admin" and mine["docs"] == 1 and mine["bytes"] > 0
    assert mine["rules"] == store.db_rules_in_force(db, pg.id)
    theirs = pagedb.info(db, "other", pg.id)
    assert theirs["level"] == "view" and theirs["docs"] is None


# --- the secret scan ---


def test_a_secret_in_data_names_the_op_path_and_field_never_the_value(db, pg):
    ops = _ops(
        S("notes/ok", {"a": "fine"}),
        S("notes/bad", {"x": {"deep": ["fine", f"key {TOKEN} here"]}}),
    )
    prepared = pagedb.prepare(db, "seat", pg.id, ops, None)
    with pytest.raises(pagedb.SecretInData) as exc:
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    e = exc.value
    assert (e.op, e.where, e.index) == (1, "data", 1)
    assert e.shapes and TOKEN not in str(e) and TOKEN not in repr(e.__dict__)
    assert count(db, "page_doc", pg) == 0


def test_a_secret_in_a_key_is_found(db, pg):
    prepared = pagedb.prepare(db, "seat", pg.id, _ops(S("notes/a", {TOKEN: 1})), None)
    with pytest.raises(pagedb.SecretInData) as exc:
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    assert (exc.value.where, exc.value.index) == ("data", 0)
    assert TOKEN not in str(exc.value) and TOKEN not in repr(exc.value.__dict__)


def test_a_secret_in_a_path_segment_names_the_segment_never_the_text(db, pg, caplog):
    ops = _ops(S(f"notes/{TOKEN}", {"a": 1}))
    prepared = pagedb.prepare(db, "seat", pg.id, ops, None)
    with caplog.at_level("DEBUG"), pytest.raises(pagedb.SecretInData) as exc:
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    e = exc.value
    assert (e.where, e.index) == ("path", 1)
    assert TOKEN not in str(e) and TOKEN not in repr(e.__dict__)
    assert TOKEN not in caplog.text


def test_merge_data_is_scanned_too(db, pg):
    ops = _ops({"op": "merge", "path": "notes/a", "data": {"k": TOKEN}})
    prepared = pagedb.prepare(db, "seat", pg.id, ops, None)
    with pytest.raises(pagedb.SecretInData):
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)


def _scan_one(db, pg, data):
    prepared = pagedb.prepare(db, "seat", pg.id, _ops(S("notes/a", data)), None)
    pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)


@pytest.mark.parametrize(
    "wrap",
    [
        "<b>{}",
        "{}</b>",
        "<![CDATA[ {}",
        "<table><tr>{}",
        "<!-- {} -->",
        "<script>{}</script>",
        "a &amp; b {}",
        "<svg><style>{}",
        '<noscript><p title="</noscript><img src=x onerror=alert(1)>">{}',
    ],
)
def test_markup_around_a_token_does_not_hide_it(db, pg, wrap):
    with pytest.raises(pagedb.SecretInData):
        _scan_one(db, pg, {"k": wrap.format(TOKEN)})


def test_a_pem_key_with_escaped_newlines_is_found(db, pg):
    pem = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        + "MIIEowIBAAKCAQEA" * 8
        + "\n-----END RSA PRIVATE KEY-----"
    )
    with pytest.raises(pagedb.SecretInData):
        _scan_one(db, pg, {"key": pem})


def test_a_token_in_the_middle_of_a_long_string_is_found_in_a_window(db, pg):
    pad = "word " * (pagedb.SCAN_WINDOW // 5)
    with pytest.raises(pagedb.SecretInData) as exc:
        _scan_one(db, pg, {"long": pad + TOKEN + pad})
    assert (exc.value.where, exc.value.index) == ("data", 0)


def test_a_token_across_a_window_seam_is_found(db, pg):
    step = pagedb.SCAN_WINDOW - pagedb.SCAN_OVERLAP
    text = "a" * (step - len(TOKEN) // 2) + TOKEN + "b" * 3000
    with pytest.raises(pagedb.SecretInData):
        _scan_one(db, pg, {"long": text})


def test_markup_never_sends_the_scan_down_its_exact_path(db, pg, monkeypatch):
    """The control first: the same text, unescaped, does go to the exact reading; then the escaped
    units `scan_writes` sends never do."""
    raw = "<table><td>a</td>foo<![CDATA[ <select><option>x <svg><style> <noscript>"
    calls = []
    real = scan._exact_views

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(scan, "_exact_views", spy)
    scan.scan(raw)
    assert calls, "the control text must reach the exact reading"
    calls.clear()
    _scan_one(db, pg, {"k": raw, "j": "<table><tr>foo<![CDATA[ x"})
    assert not calls


def test_unicode_and_entities_pass_clean(db, pg):
    _scan_one(db, pg, {"k": "caf\u00e9 &lt;b&gt; &amp; \u2603 <i>fine</i>"})


def test_the_scan_holds_a_slot_for_the_whole_batch(db, pg, monkeypatch):
    sizes = []
    real = pagedb.scanslots.slot

    def spy(size=None, wait=None):
        sizes.append(size)
        return real(size=size, wait=wait)

    monkeypatch.setattr(pagedb.scanslots, "slot", spy)
    _scan_one(db, pg, {"a": "x", "b": "y"})
    # The batch's own slot comes first; the scan inside it asks again, re-entrantly.
    assert sizes[0] > 0 and all(sizes[0] >= other for other in sizes[1:])


def test_stored_text_is_canonical_json(db, pg):
    write(db, pg, S("notes/a", {"z": 1, "a": [{"y": 2, "b": 1}], "u": "\u00e9"}))
    with db.connect() as conn:
        body = conn.execute(
            "select body, bytes from page_doc where artifact_id = %s", (pg.id,)
        ).fetchone()
    assert body[0] == json.dumps(
        {"a": [{"b": 1, "y": 2}], "u": "\u00e9", "z": 1},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    assert body[1] == len(body[0].encode())


def _unit_sizes(db, pg, data):
    prepared = pagedb.prepare(db, "seat", pg.id, _ops(S("notes/a", data)), None)
    units = list(pagedb._units(prepared))
    return prepared, [
        len(pagedb._esc("\n".join(line for _, _, line in unit))) for unit in units
    ]


@pytest.mark.parametrize("fill", ["<", "&", "\x00", '"<&'])
def test_every_scan_unit_is_at_most_the_cap_once_escaped(db, pg, fill):
    value = (fill * pagedb.MAX_DOC_BYTES)[: pagedb.MAX_DOC_BYTES // 8]
    _, sizes = _unit_sizes(db, pg, {"k": value})
    assert len(sizes) > 1 and max(sizes) <= pagedb.SCAN_UNIT_MAX


def test_a_secret_across_a_window_edge_of_escaped_text_is_found(db, pg):
    probe = "<" * 100_000
    first = next(
        line for f, line in pagedb._lines(_ops(S("notes/a", {"k": probe}))[0]) if f == 0
    )
    n1 = len(json.loads("{" + first + "}")["k"])
    assert n1 < len(probe)
    for edge in (n1 - len(TOKEN) // 2, n1 - 100, n1 - pagedb.SCAN_OVERLAP + 5):
        value = list(probe)
        value[edge : edge + len(TOKEN)] = TOKEN
        with pytest.raises(pagedb.SecretInData):
            _scan_one(db, pg, {"k": "".join(value)})


@pytest.mark.parametrize("order", [None, "n"])
@pytest.mark.parametrize("budget", [1, 400])
def test_a_list_stops_at_the_byte_budget_and_pages_on(
    db, pg, monkeypatch, order, budget
):
    write(db, pg, *[S(f"notes/d{i}", {"n": i, "pad": "x" * 100}) for i in range(8)])
    monkeypatch.setattr(pagedb, "MAX_LIST_BYTES", budget)
    seen, cursor, pages = [], None, 0
    while True:
        out = pagedb.list_or_query(
            db, "seat", pg.id, "notes", None, order=order, limit=100, cursor=cursor
        )
        assert out["items"], "at least one document a call"
        if budget > 1:
            assert len(out["items"]) < 8
        seen += [d["path"] for d in out["items"]]
        pages += 1
        cursor = out["next"]
        if cursor is None:
            break
    assert pages > 1 and sorted(seen) == [f"notes/d{i}" for i in range(8)]
    assert len(seen) == len(set(seen))


# --- scan amplification ---


def test_a_key_and_a_dotted_field_path_are_capped():
    assert _ops(S("a/b", {"k" * pagedb.MAX_KEY_CHARS: 1}))
    with pytest.raises(pagedb.BadOps) as exc:
        _ops(S("a/b", {"k" * (pagedb.MAX_KEY_CHARS + 1): 1}))
    assert exc.value.op == 0 and "k" * 10 not in str(exc.value)
    deep = cur = {}
    for _ in range(6):
        cur["k" * 200] = {}
        cur = cur["k" * 200]
    with pytest.raises(pagedb.BadOps):
        _ops(S("a/b", deep))
    # Up to the cap passes: 1024 = 4 keys of 255 plus three dots.
    ok = cur = {}
    for _ in range(3):
        cur["k" * 255] = {}
        cur = cur["k" * 255]
    cur["k" * 255] = 1
    assert 4 * 255 + 3 <= pagedb.MAX_FIELD_CHARS
    assert _ops(S("a/b", ok))


def test_many_tiny_leaves_are_refused_before_the_scan(db, pg):
    doc = {"a": [1] * 125_000}
    ops = _ops(*[S(f"a/d{i}", doc) for i in range(16)])
    prepared = pagedb.prepare(db, "seat", pg.id, ops, None)
    with pytest.raises(pagedb.Refused) as exc:
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    assert exc.value.code == "batch_too_large" and exc.value.op is not None


def test_an_ordinary_256_kib_document_scans_and_writes(db, pg):
    data = {f"k{i}": "word " * 50 for i in range(1000)}
    assert (
        250_000 < len(json.dumps(data, separators=(",", ":"))) <= pagedb.MAX_DOC_BYTES
    )
    write(db, pg, S("notes/big", data))
    assert pagedb.get(db, "seat", pg.id, "notes/big", None)["data"] == data


# --- results never tell a caller about a document it may not read ---

DROP = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "drop", "read": "admin", "write": "view"},
    ]
}


def test_results_for_an_unreadable_path_are_the_same_whether_or_not_it_exists(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=DROP)
    write(db, pg, S("drop/there", {"a": 1}))
    v = V(db, pg, "drop/there")
    for kind in ("set", "delete"):
        data = {} if kind == "delete" else {"data": {"a": 1}}
        there = write(
            db,
            pg,
            {"op": kind, "path": "drop/there", "if_version": v, **data},
            as_="view",
        )["results"][0]
        v = None  # a viewer never sees the version; the writer re-reads it below
        gone = write(
            db, pg, {"op": kind, "path": f"drop/none-{kind}", **data}, as_="view"
        )["results"][0]
        assert {k: x for k, x in there.items() if k not in ("op", "path")} == {
            k: x for k, x in gone.items() if k not in ("op", "path")
        }
        assert there["version"] is None
        if kind != "delete":
            v = V(db, pg, "drop/there")
        else:
            write(db, pg, S("drop/there", {"a": 1}))
            v = V(db, pg, "drop/there")


def test_an_identical_write_to_an_unreadable_path_still_writes(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=DROP)
    write(db, pg, S("drop/a", {"a": 1}))
    v = V(db, pg, "drop/a")
    out = write(db, pg, S("drop/a", {"a": 1}, if_version=v), as_="view")
    assert out["results"][0]["changed"] is True and out["seq"] is None
    assert V(db, pg, "drop/a") > v


# --- the scan reads what a person reads ---

FULLWIDTH = [
    {"note": "password＝Hunter2Secret99!x"},
    {"note": 'private_key＝"9f8e7d6c5b4a39281706"'},
    {"note": "password\u3000=\u3000Hunter2Secret99!x"},
    {"note": f"key {TOKEN}"},
    {"list": ["ok", {"deep": "password = Hunter2Secret99!x"}]},
    {"fine": "nothing to see ＝ here"},
]


@pytest.mark.parametrize("data", FULLWIDTH)
def test_whatever_the_page_scan_refuses_the_data_scan_refuses_too(db, pg, data):
    refused = bool(scan.scan(pagedb._canon(data)))
    if (
        "password" in json.dumps(data)
        or "private_key" in json.dumps(data)
        or TOKEN in str(data)
    ):
        assert refused, "the probe is meant to be a secret"
    prepared = pagedb.prepare(db, "seat", pg.id, _ops(S("notes/a", data)), None)
    if refused:
        with pytest.raises(pagedb.SecretInData):
            pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    else:
        pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)


def test_one_huge_key_repeated_on_every_line_is_refused_without_building_it(db, pg):
    data = {"k" * 100_000: {str(i): 0 for i in range(15_000)}}
    assert len(pagedb._canon(data)) < pagedb.MAX_DOC_BYTES + 100_000
    with pytest.raises(pagedb.BadOps):
        _ops(S("a/b", data))


def test_apply_in_a_callers_transaction_is_a_savepoint(db, pg):
    with db.connect() as conn, conn.transaction():
        pagedb.apply(db, conn, "seat", pg.id, _ops(S("notes/a", {"v": 1})), None)
        with pytest.raises(pagedb.Conflict):
            pagedb.apply(db, conn, "seat", pg.id, _ops(S("notes/a", {"v": 2})), None)
        # the refused batch undid only itself
        pagedb.apply(db, conn, "seat", pg.id, _ops(S("notes/b", {"v": 1})), None)
    assert count(db, "page_doc", pg) == 2


def test_merge_and_update_on_an_unreadable_path_are_forbidden_and_write_nothing(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=DROP)
    write(db, pg, S("drop/there", {"a": 1}))
    v = V(db, pg, "drop/there")
    before = count(db, "page_doc_change", pg)
    for kind in ("merge", "update"):
        for path in ("drop/there", "drop/none"):
            with pytest.raises(pagedb.Forbidden):
                write(
                    db,
                    pg,
                    {"op": kind, "path": path, "data": {"pad": "x"}, "if_version": v},
                    as_="view",
                )
    assert V(db, pg, "drop/there") == v
    assert pagedb.get(db, "seat", pg.id, "drop/none", None) is None
    assert count(db, "page_doc_change", pg) == before
    # the same ops are fine for a caller who may read the path
    write(
        db, pg, {"op": "merge", "path": "drop/there", "data": {"b": 2}, "if_version": v}
    )


def test_seq_is_left_out_when_a_batch_touches_an_unreadable_path(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=DROP)
    out = write(db, pg, S("drop/a", {"a": 1}), as_="view")
    assert out["seq"] is None
    two = write(db, pg, S("drop/b", {}), S("drop/c", {}), as_="view")
    assert two["seq"] is None
    assert write(db, pg, S("notes/b", {"v": 1}))["seq"] is not None


def test_a_set_on_an_unreadable_path_is_judged_on_the_new_body_alone(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=DROP)
    write(db, pg, S("drop/big", {"pad": "x" * 200_000}))
    v = V(db, pg, "drop/big")
    small = write(db, pg, S("drop/big", {"a": 1}, if_version=v), as_="view")
    gone = write(db, pg, S("drop/none", {"a": 1}), as_="view")
    strip = lambda r: {k: x for k, x in r.items() if k not in ("op", "path")}
    assert strip(small["results"][0]) == strip(gone["results"][0])
    assert small["seq"] is None and gone["seq"] is None
    huge = {"pad": "x" * (pagedb.MAX_DOC_BYTES + 1)}
    for path in ("drop/big", "drop/none"):
        with pytest.raises(pagedb.Refused) as e:
            write(db, pg, S(path, huge), as_="view")
        assert e.value.code == "doc_too_large"
