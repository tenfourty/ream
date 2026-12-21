"""A page's database over HTTP (live pages slice 1, step 5): `GET /pages/{id}/db`,
`GET /pages/{id}/db/{path}` and `POST /pages/{id}/db/batch`, both words. The store semantics are
`tests/test_pagedb.py`'s; here the routes, the levels, the errors and the sameness of a refusal."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ream import keys, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
MISSING = "abcdefghijklmnopqrstuvwxyz"
TOKEN = "AKIA" + "IOSFODNN7EXAMPLE"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "admin"},
        {"path": "open", "read": "view", "write": "interact"},
    ]
}
WORDS = ["pages", "artifacts"]


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("owner", "viewer", "reader", "other"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def page(db, heads):
    """An open page of `owner` with a database."""
    return store.publish(
        db, "owner", "Board", PAGE.format("<p>1</p>"), db_rules=RULES
    ).id


@pytest.fixture()
def closed(db, heads):
    """A page closed to agents, naming `reader`, with a database."""
    made = store.publish(
        db,
        "owner",
        "Closed",
        PAGE.format("<p>2</p>"),
        agents_can_read=False,
        db_rules=RULES,
    )
    store.set_readers(db, made.id, ["reader"], agent="owner")
    return made.id


@pytest.fixture()
def bare(db, heads):
    """A page of `owner` that declares no database."""
    return store.publish(db, "owner", "Bare", PAGE.format("<p>3</p>")).id


def batch(api, heads, who, page, *ops, word="pages", **kw):
    query = kw.pop("query", "")
    return api.post(
        f"/api/v1/{word}/{page}/db/batch{query}",
        headers={**heads[who], **kw.pop("extra", {})},
        json={"ops": list(ops)},
    )


def S(path, data, **kw):
    return {"op": "set", "path": path, "data": data, **kw}


# --- both words and the levels ---


@pytest.mark.parametrize("word", WORDS)
def test_the_publisher_writes_and_reads_under_both_words(api, heads, page, word):
    put = batch(api, heads, "owner", page, S(f"notes/{word}", {"a": 1}), word=word)
    assert put.status_code == 200, put.text
    assert put.json()["results"][0]["version"] == put.json()["seq"]
    got = api.get(f"/api/v1/{word}/{page}/db/notes/{word}", headers=heads["owner"])
    assert got.status_code == 200 and got.json()["data"] == {"a": 1}
    lst = api.get(f"/api/v1/{word}/{page}/db/notes", headers=heads["owner"])
    assert [d["path"] for d in lst.json()["items"]] == [f"notes/{word}"]
    info = api.get(f"/api/v1/{word}/{page}/db", headers=heads["owner"])
    assert info.json()["level"] == "admin" and info.json()["docs"] == 1


def test_an_agent_on_an_open_page_reads_but_does_not_write(api, heads, page):
    batch(api, heads, "owner", page, S("notes/a", {"v": 1}), S("private/a", {"s": 1}))
    assert api.get(f"/api/v1/pages/{page}/db/notes/a", headers=heads["viewer"]).json()[
        "data"
    ] == {"v": 1}
    info = api.get(f"/api/v1/pages/{page}/db", headers=heads["viewer"]).json()
    assert info["level"] == "view" and info["docs"] is None
    denied = batch(api, heads, "viewer", page, S("notes/b", {}))
    assert denied.status_code == 403
    assert denied.json()["detail"]["op"] == 0
    # An unreadable document is a missing one, and is left out of the list.
    hidden = api.get(f"/api/v1/pages/{page}/db/private/a", headers=heads["viewer"])
    none = api.get(f"/api/v1/pages/{page}/db/private/zzz", headers=heads["viewer"])
    assert hidden.status_code == none.status_code == 404
    assert hidden.content == none.content
    assert (
        api.get(f"/api/v1/pages/{page}/db/private", headers=heads["viewer"]).json()[
            "items"
        ]
        == []
    )


def test_a_named_reader_of_a_closed_page_reads(api, heads, closed):
    batch(api, heads, "owner", closed, S("notes/a", {"v": 1}))
    got = api.get(f"/api/v1/pages/{closed}/db/notes/a", headers=heads["reader"])
    assert got.status_code == 200 and got.json()["data"] == {"v": 1}
    assert (
        api.get(f"/api/v1/pages/{closed}/db", headers=heads["reader"]).json()["level"]
        == "view"
    )
    assert batch(api, heads, "reader", closed, S("notes/b", {})).status_code == 403


def test_as_view_turns_an_admins_write_into_a_403(api, heads, page):
    ok = batch(api, heads, "owner", page, S("notes/a", {"v": 1}), query="?as=view")
    assert ok.status_code == 403
    assert (
        api.get(f"/api/v1/pages/{page}/db/notes/a", headers=heads["owner"]).status_code
        == 404
    )
    assert batch(api, heads, "owner", page, S("notes/a", {"v": 1})).status_code == 200
    bad = batch(api, heads, "owner", page, S("notes/b", {}), query="?as=root")
    assert bad.status_code == 422


# --- a refusal that tells nothing ---


def _same(a, b):
    assert a.status_code == b.status_code
    assert a.content == b.content
    assert {k: v for k, v in a.headers.items() if k != "date"} == {
        k: v for k, v in b.headers.items() if k != "date"
    }


CALLS = [
    ("GET", "/db", None),
    ("GET", "/db/notes/a", None),
    ("GET", "/db/notes", None),
    ("POST", "/db/batch", {"ops": [S("notes/a", {})]}),
]


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize(("method", "tail", "body"), CALLS)
def test_ungranted_and_no_database_answer_as_a_missing_page(
    api, heads, closed, bare, word, method, tail, body
):
    def call(page, who):
        return api.request(
            method,
            f"/api/v1/{word}/{page}{tail}",
            headers=heads[who],
            json=body,
        )

    gone = call(MISSING, "other")
    assert gone.status_code == 404
    _same(call(closed, "other"), gone)  # an ungranted key
    _same(call(bare, "owner"), gone)  # a page with no database, even to its publisher
    _same(call(bare, "other"), gone)
    assert closed.encode() not in call(closed, "other").content


# --- errors ---


def test_conflict_missing_and_bad_input(api, heads, page):
    batch(api, heads, "owner", page, S("notes/a", {"v": 1}))
    stale = batch(api, heads, "owner", page, S("notes/a", {"v": 2}))
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "op": 0,
        "path": "notes/a",
        "current_version": 1,
        "detail": "the document is not at the version you read",
    }
    gone = batch(
        api, heads, "owner", page, {"op": "update", "path": "notes/z", "data": {}}
    )
    assert gone.status_code == 404 and gone.json()["detail"]["op"] == 0
    assert batch(api, heads, "owner", page, {"op": "nope"}).status_code == 422
    assert (
        api.post(
            f"/api/v1/pages/{page}/db/batch", headers=heads["owner"], json={"ops": []}
        ).status_code
        == 422
    )
    for q in ("where=notjson", "limit=0", "cursor=zz", "limit=1000"):
        r = api.get(f"/api/v1/pages/{page}/db/notes?{q}", headers=heads["owner"])
        assert r.status_code == 422, q


def test_a_cap_is_a_413(api, heads, page, monkeypatch):
    from ream import pagedb

    monkeypatch.setattr(pagedb, "MAX_DOCS", 1)
    batch(api, heads, "owner", page, S("notes/a", {}))
    r = batch(api, heads, "owner", page, S("notes/b", {}))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_many_docs"


def test_a_missing_document_is_not_the_missing_pages_answer(api, heads, page):
    r = api.get(f"/api/v1/pages/{page}/db/notes/none", headers=heads["owner"])
    assert r.status_code == 404 and r.json()["detail"] == "no such document"


# --- secrets ---


@pytest.mark.parametrize(
    "op",
    [
        S("notes/a", {"deep": ["ok", f"key {TOKEN} here"]}),
        S("notes/b", {TOKEN: 1}),
        S(f"notes/{TOKEN}", {"a": 1}),
    ],
)
def test_a_secret_is_refused_without_the_value_in_the_answer_or_the_logs(
    api, heads, page, caplog, op
):
    with caplog.at_level("DEBUG"):
        r = batch(api, heads, "owner", page, op)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "secret_in_data" and detail["op"] == 0
    assert TOKEN not in r.text and TOKEN not in caplog.text
    assert (
        api.get(f"/api/v1/pages/{page}/db", headers=heads["owner"]).json()["docs"] == 0
    )


# --- idempotency ---


def test_an_idempotency_replay_returns_the_first_answer(api, heads, page):
    extra = {"Idempotency-Key": "k-1"}
    first = batch(api, heads, "owner", page, S("notes/a", {"v": 1}), extra=extra)
    assert first.status_code == 200
    # Run again, the document would now be a 409; a replay is the first answer.
    again = batch(api, heads, "owner", page, S("notes/a", {"v": 1}), extra=extra)
    assert again.status_code == 200 and again.json() == first.json()
    assert (
        api.get(f"/api/v1/pages/{page}/db", headers=heads["owner"]).json()["docs"] == 1
    )


def test_a_reused_key_with_a_different_body_is_refused(api, heads, page):
    extra = {"Idempotency-Key": "k-2"}
    assert (
        batch(api, heads, "owner", page, S("notes/a", {}), extra=extra).status_code
        == 200
    )
    r = batch(api, heads, "owner", page, S("notes/b", {}), extra=extra)
    assert r.status_code == 422 and "different request" in json.dumps(r.json())
    assert (
        api.get(f"/api/v1/pages/{page}/db/notes/b", headers=heads["owner"]).status_code
        == 404
    )


def test_merge_and_update_on_a_write_only_path_are_403_and_seq_is_null(api, db, heads):
    drop = store.publish(
        db,
        "owner",
        "Drop",
        PAGE.format("<p>4</p>"),
        db_rules={
            "rules": [
                {"path": "", "read": "view", "write": "admin"},
                {"path": "drop", "read": "admin", "write": "view"},
            ]
        },
    ).id
    ok = batch(api, heads, "owner", drop, S("drop/a", {"a": 1}), query="?as=view")
    assert ok.status_code == 200 and ok.json()["seq"] is None
    assert ok.json()["results"][0]["version"] is None
    for kind in ("merge", "update"):
        r = batch(
            api,
            heads,
            "owner",
            drop,
            {"op": kind, "path": "drop/a", "data": {"pad": "x" * 1000}},
            query="?as=view",
        )
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["op"] == 0
    assert batch(api, heads, "owner", drop, S("drop/b", {})).json()["seq"] is not None


# --- the journal: GET /db-changes (live pages slice 3, step 4) ---


def as_person(db, page, who, *raw):
    """A reader's write the way the gallery relays it (stored as `who`)."""
    from ream import dbrules, pagedb

    limits = pagedb.READER
    ops = pagedb.check_ops(list(raw), limits=limits)
    caller = dbrules.Caller("admin")
    pagedb.apply_at(
        db,
        None,
        page,
        ops,
        gate=lambda conn: (pagedb.rules_in_force(conn, page), caller),
        writer=who,
        limits=limits,
    )


def changes(api, heads, who, page, query="", word="pages"):
    return api.get(f"/api/v1/{word}/{page}/db-changes{query}", headers=heads[who])


@pytest.mark.parametrize("word", WORDS)
def test_a_collection_named_changes_is_listed_by_the_document_route(
    api, heads, page, word
):
    put = batch(api, heads, "owner", page, S("changes/a", {"v": 1}), word=word)
    assert put.status_code == 200, put.text
    got = api.get(f"/api/v1/{word}/{page}/db/changes", headers=heads["owner"])
    assert got.status_code == 200, got.text
    assert [d["path"] for d in got.json()["items"]] == ["changes/a"]


@pytest.mark.parametrize("word", WORDS)
def test_changes_list_the_journal_under_both_words(api, db, heads, page, word):
    batch(api, heads, "owner", page, S("notes/a", {"v": 1}))
    as_person(db, page, "person:ann", S("open/b", {"v": 2}))
    got = changes(api, heads, "owner", page, word=word)
    assert got.status_code == 200, got.text
    body = got.json()
    assert [
        (c["seq"], c["path"], c["version"], c["deleted"], c["by"])
        for c in body["changes"]
    ] == [
        (1, "notes/a", 1, False, "owner"),
        (2, "open/b", 2, False, "person:ann"),
    ]
    assert body["seq"] == 2 and body["reset"] is False
    after = changes(api, heads, "owner", page, "?since=1", word=word).json()
    assert [c["seq"] for c in after["changes"]] == [2]


def test_by_goes_only_to_the_pages_own_agent(api, db, heads, page):
    as_person(db, page, "person:ann", S("open/b", {"v": 2}))
    mine = changes(api, heads, "owner", page).json()["changes"]
    theirs = changes(api, heads, "viewer", page).json()["changes"]
    assert mine[0]["by"] == "person:ann"
    assert theirs[0]["path"] == "open/b" and theirs[0]["by"] is None


def test_the_levels_filter_the_changes_and_seq_ignores_hidden_ones(
    api, db, heads, page
):
    batch(api, heads, "owner", page, S("private/a", {"s": 1}))
    batch(api, heads, "owner", page, S("notes/a", {"v": 1}))
    batch(api, heads, "owner", page, S("private/b", {"s": 2}))
    seen = changes(api, heads, "viewer", page).json()
    assert [c["path"] for c in seen["changes"]] == ["notes/a"]
    assert seen["seq"] == 2
    quiet = changes(api, heads, "viewer", page, "?since=2").json()
    assert quiet == {"changes": [], "seq": 2, "reset": False}
    # `as` lowers the owner's own level
    low = changes(api, heads, "owner", page, "?as=view").json()
    assert [c["path"] for c in low["changes"]] == ["notes/a"]


def test_limit_is_capped_and_checked(api, db, heads, page, monkeypatch):
    from ream import pagedb

    for n in range(3):
        batch(api, heads, "owner", page, S(f"notes/n{n}", {"v": n}))
    got = changes(api, heads, "owner", page, "?limit=2").json()
    assert [c["seq"] for c in got["changes"]] == [1, 2] and got["seq"] == 2
    monkeypatch.setattr(pagedb, "JOURNAL_MAX", 1)
    capped = changes(api, heads, "owner", page, "?limit=500").json()
    assert len(capped["changes"]) == 1
    assert changes(api, heads, "owner", page, "?limit=0").status_code == 422
    assert changes(api, heads, "owner", page, "?since=-1").status_code == 422


def test_a_page_not_there_answers_as_a_missing_page(api, heads, page, bare, closed):
    refused = [
        changes(api, heads, "owner", bare),
        changes(api, heads, "owner", MISSING),
        changes(api, heads, "other", closed),
    ]
    assert {r.status_code for r in refused} == {404}
    assert len({r.content for r in refused}) == 1


def test_documents_say_what_kind_of_writer_wrote_them(api, db, heads, page):
    batch(api, heads, "owner", page, S("open/a", {"v": 1}))
    as_person(db, page, "link:abc", S("open/b", {"v": 2}))
    as_person(db, page, "person:ann", S("open/c", {"v": 3}))
    kinds = {
        d["path"]: d["updated_by_kind"]
        for d in api.get(
            f"/api/v1/pages/{page}/db/open", headers=heads["owner"]
        ).json()["items"]
    }
    assert kinds == {"open/a": "agent", "open/b": "link", "open/c": "person"}
    one = api.get(f"/api/v1/pages/{page}/db/open/c", headers=heads["owner"]).json()
    assert one["updated_by_kind"] == "person"
