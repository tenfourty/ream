"""A signed-in reader's write to a page's database (live pages slice 3, step 1): `Limits`,
`prepare_at`, `apply_at`, `Caller.self_id` and the writer stored in both columns. The route is a
later step; here the store layer a reader's relay will call."""

from __future__ import annotations

import json

import pytest

from ream import dbrules, idempotency, owner, pagedb, store

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "open", "read": "view", "write": "interact"},
        {"path": "data/users/{self}", "read": "self", "write": "self"},
    ]
}
TOKEN = "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)


def S(path, data, **kw):
    return {"op": "set", "path": path, "data": data, **kw}


def M(path, data, **kw):
    return {"op": "merge", "path": path, "data": data, **kw}


def person(
    db, pg, *raw, level="interact", self_id="ann", who="person:ann", limits=None
):
    """A reader's write the way the relay will make it."""
    limits = limits or pagedb.READER
    ops = pagedb.check_ops(list(raw), limits=limits)
    with db.connect() as conn:
        rules = pagedb.rules_in_force(conn, pg.id)
    caller = dbrules.Caller(level, self_id=self_id)
    prepared = pagedb.prepare_at(rules, caller, ops, limits)
    pagedb.scan_writes(prepared, agent=who, artifact_id=pg.id)
    return pagedb.apply_at(
        db,
        None,
        pg.id,
        ops,
        gate=lambda conn: (pagedb.rules_in_force(conn, pg.id), caller),
        writer=who,
        limits=limits,
    )


def agent_write(db, pg, *raw):
    ops = pagedb.check_ops(list(raw))
    prepared = pagedb.prepare(db, "seat", pg.id, ops, None)
    pagedb.scan_writes(prepared, agent="seat", artifact_id=pg.id)
    return pagedb.apply(db, None, "seat", pg.id, ops, None)


def rows(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def test_limits_values():
    a, r = pagedb.AGENT, pagedb.READER
    assert (a.doc_bytes, a.max_ops, a.batch_bytes, a.page_bytes, a.max_docs) == (
        256 * 1024,
        50,
        4 * 1024 * 1024,
        64 * 1024 * 1024,
        25_000,
    )
    assert (r.doc_bytes, r.max_ops, r.batch_bytes, r.page_bytes, r.max_docs) == (
        16 * 1024,
        20,
        64 * 1024,
        48 * 1024 * 1024,
        20_000,
    )


def test_a_reader_document_over_16_kib_is_refused_and_an_agents_is_not():
    big = {"t": "x" * (17 * 1024)}
    with pytest.raises(pagedb.Refused) as e:
        pagedb.check_ops([S("open/a", big)], limits=pagedb.READER)
    assert e.value.code == "doc_too_large"
    assert pagedb.check_ops([S("open/a", big)])  # AGENT default


def test_a_merge_that_grows_an_agents_large_document_is_refused_for_a_reader(db, pg):
    agent_write(db, pg, S("open/a", {"t": "x" * (20 * 1024)}))
    before = rows(db, "select version, bytes from page_doc where path = 'open/a'")
    with pytest.raises(pagedb.Refused) as e:
        person(db, pg, M("open/a", {"u": "y"}, if_version=before[0][0]))
    assert e.value.code == "doc_too_large"
    assert (
        rows(db, "select version, bytes from page_doc where path = 'open/a'") == before
    )
    # the agent may grow it
    agent_write(db, pg, M("open/a", {"u": "y"}, if_version=before[0][0]))


def test_a_reader_merge_staying_under_16_kib_is_allowed(db, pg):
    agent_write(db, pg, S("open/a", {"t": "x" * 1000}))
    v = rows(db, "select version from page_doc where path = 'open/a'")[0][0]
    out = person(db, pg, M("open/a", {"u": "y"}, if_version=v))
    assert out["results"][0]["changed"] is True


def test_max_ops_is_20_for_a_reader_and_50_for_an_agent():
    ops = [S(f"open/d{i}", {"n": i}) for i in range(21)]
    with pytest.raises(pagedb.BadOps):
        pagedb.check_ops(ops, limits=pagedb.READER)
    assert len(pagedb.check_ops(ops[:20], limits=pagedb.READER)) == 20
    assert len(pagedb.check_ops(ops)) == 21
    with pytest.raises(pagedb.BadOps):
        pagedb.check_ops(
            [S(f"open/d{i}", {"n": i}) for i in range(51)], limits=pagedb.AGENT
        )


def test_batch_bytes_is_64_kib_for_a_reader():
    chunk = {"t": "x" * (15 * 1024)}
    ok = [S(f"open/d{i}", chunk) for i in range(4)]  # just under 64 KiB
    assert pagedb.check_ops(ok, limits=pagedb.READER)
    with pytest.raises(pagedb.Refused) as e:
        pagedb.check_ops([*ok, S("open/d9", chunk)], limits=pagedb.READER)
    assert e.value.code == "batch_too_large"
    assert pagedb.check_ops([*ok, S("open/d9", chunk)])  # AGENT


def test_a_reader_batch_of_merges_is_judged_by_bytes_written_too(db, pg):
    for i in range(5):
        agent_write(db, pg, S(f"open/d{i}", {"t": "x" * 14 * 1024}))
    ops = [
        M(f"open/d{i}", {"k": "y" * 13 * 1024}, if_version=v)
        for i, (v,) in enumerate(rows(db, "select version from page_doc order by path"))
    ]
    # each op's patch is 13 KiB (the check_ops total is 65 KiB: refused up front)
    with pytest.raises(pagedb.Refused):
        pagedb.check_ops(ops, limits=pagedb.READER)


def test_the_reader_page_headroom_is_refused_while_the_agent_has_more(
    db, pg, monkeypatch
):
    small = pagedb.Limits(16 * 1024, 20, 64 * 1024, 3000, 2)
    monkeypatch.setattr(pagedb, "MAX_DOCS", 4)
    monkeypatch.setattr(pagedb, "MAX_PAGE_BYTES", 6000)
    person(db, pg, S("open/a", {"t": "x" * 100}), limits=small)
    person(db, pg, S("open/b", {"t": "x" * 100}), limits=small)
    with pytest.raises(pagedb.Refused) as e:
        person(db, pg, S("open/c", {"t": "x"}), limits=small)
    assert e.value.code == "too_many_docs"
    with pytest.raises(pagedb.Refused) as e:
        person(db, pg, S("open/a2", {"t": "x" * 100}), limits=small)
    assert e.value.code in ("too_many_docs", "page_full")
    # bytes: replace one document with one that would take the page past the reader's 3000
    with pytest.raises(pagedb.Refused) as e:
        person(
            db,
            pg,
            S("open/b", {"t": "x" * 3000}, if_version=2),
            limits=pagedb.Limits(16 * 1024, 20, 64 * 1024, 3000, 20),
        )
    assert e.value.code == "page_full"
    # the agent's headroom is still open (monkeypatched AGENT: 4 docs, 6000 bytes)
    pagedb.apply(
        db,
        None,
        "seat",
        pg.id,
        pagedb.check_ops([S("open/c", {"t": "x" * 100}), S("open/d", {"t": "y"})]),
        None,
    )
    assert len(rows(db, "select 1 from page_doc")) == 4


def test_self_id_meets_the_self_segment_and_not_another_persons(db, pg):
    out = person(db, pg, S("data/users/ann/profile", {"n": 1}), level="view")
    assert out["results"][0]["version"]
    with pytest.raises(pagedb.Forbidden):
        person(db, pg, S("data/users/bob/profile", {"n": 1}), level="view")
    # a reader with no self_id never meets `self`
    with pytest.raises(pagedb.Forbidden):
        person(
            db, pg, S("data/users/ann/profile", {"n": 2}), level="view", self_id=None
        )


def test_an_agent_key_still_has_no_self_id(db, pg):
    with pytest.raises(pagedb.Forbidden):
        pagedb.prepare(
            db,
            "seat",
            pg.id,
            pagedb.check_ops([S("data/users/ann/p", {"n": 1})]),
            "interact",
        )


def test_self_id_does_not_widen_a_plain_rule(db, pg):
    with pytest.raises(pagedb.Forbidden):
        person(db, pg, S("elsewhere/a", {"n": 1}), level="interact")


def test_the_writer_is_stored_in_both_columns(db, pg):
    person(db, pg, S("open/a", {"n": 1}))
    agent_write(db, pg, S("open/b", {"n": 1}))
    assert rows(db, "select path, updated_by from page_doc order by path") == [
        ("open/a", "person:ann"),
        ("open/b", "seat"),
    ]
    assert rows(db, "select path, by from page_doc_change order by seq") == [
        ("open/a", "person:ann"),
        ("open/b", "seat"),
    ]


def test_apply_for_agents_is_unchanged_in_signature_and_result(db, pg):
    ops = pagedb.check_ops([S("open/a", {"n": 1})])
    out = pagedb.apply(db, None, "seat", pg.id, ops, None)
    assert out == {
        "results": [
            {"op": 0, "path": "open/a", "changed": True, "deleted": False, "version": 1}
        ],
        "seq": 1,
    }


def test_apply_at_refuses_when_the_level_function_returns_a_lower_level_under_the_lock(
    db, pg
):
    ops = pagedb.check_ops([S("open/a", {"n": 1})], limits=pagedb.READER)
    with db.connect() as conn:
        rules = pagedb.rules_in_force(conn, pg.id)
    assert pagedb.prepare_at(
        rules, dbrules.Caller("interact"), ops
    )  # passed before the lock

    def lowered(conn):
        return pagedb.rules_in_force(conn, pg.id), dbrules.Caller("view")

    with pytest.raises(pagedb.Forbidden):
        pagedb.apply_at(
            db,
            None,
            pg.id,
            ops,
            gate=lowered,
            writer="person:ann",
            limits=pagedb.READER,
        )
    assert rows(db, "select 1 from page_doc") == []


def test_apply_at_on_a_missing_declaration_is_not_found(db, pg):
    ops = pagedb.check_ops([S("open/a", {"n": 1})])

    def gone(conn):
        raise pagedb.NotFound()

    with pytest.raises(pagedb.NotFound):
        pagedb.apply_at(db, None, pg.id, ops, gate=gone, writer="person:ann")


def test_the_scan_runs_on_reader_writes_through_prepare_at(db, pg):
    with pytest.raises(pagedb.SecretInData):
        person(db, pg, S("open/a", {"k": TOKEN}))
    assert rows(db, "select 1 from page_doc") == []


def test_prepare_at_counts_ops_and_bytes_against_its_limits(db, pg):
    with db.connect() as conn:
        rules = pagedb.rules_in_force(conn, pg.id)
    ops = pagedb.check_ops([S(f"open/d{i}", {"n": i}) for i in range(3)])
    tiny = pagedb.Limits(1024, 2, 1024, 10**6, 10)
    with pytest.raises(pagedb.BadOps):
        pagedb.prepare_at(rules, dbrules.Caller("interact"), ops, tiny)


def test_change_owner_rewrites_the_person_writer_and_drops_person_idempotency(db, pg):
    owner.check(db, "jeremy")
    person(db, pg, S("open/a", {"n": 1}), who="person:jeremy", self_id="jeremy")
    person(db, pg, S("open/b", {"n": 1}), who="person:ann")
    agent_write(db, pg, S("open/c", {"n": 1}))
    for who in ("person:jeremy", "seat"):
        idempotency.run(db, who, "r", "k1", {}, lambda conn: (200, {"ok": True}))
    counts = owner.change_owner(db, "newboss", dry_run=False)
    assert counts["page_doc.updated_by"] == 1
    assert counts["page_doc_change.by"] == 1
    assert counts["event.actor (person)"] == 1
    assert rows(
        db, "select actor from event where kind = 'page_data_changed' order by actor"
    ) == [("person:ann",), ("person:newboss",)]
    assert counts["idempotency"] == 1
    assert rows(db, "select path, updated_by from page_doc order by path") == [
        ("open/a", "person:newboss"),
        ("open/b", "person:ann"),
        ("open/c", "seat"),
    ]
    assert rows(db, "select by from page_doc_change order by seq") == [
        ("person:newboss",),
        ("person:ann",),
        ("seat",),
    ]
    assert rows(db, "select agent from idempotency") == [("seat",)]


def test_a_dry_run_of_change_owner_writes_nothing_here(db, pg):
    owner.check(db, "jeremy")
    person(db, pg, S("open/a", {"n": 1}), who="person:jeremy", self_id="jeremy")
    counts = owner.change_owner(db, "newboss", dry_run=True)
    assert counts["page_doc.updated_by"] == 1
    assert rows(db, "select updated_by from page_doc") == [("person:jeremy",)]


def test_json_body_roundtrips_after_a_reader_write(db, pg):
    person(db, pg, S("open/a", {"n": [1, 2]}))
    assert json.loads(rows(db, "select body from page_doc")[0][0]) == {"n": [1, 2]}
