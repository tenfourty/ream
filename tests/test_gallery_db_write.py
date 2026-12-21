"""Live pages slice 3, step 3: `POST /a/{id}/db/batch`, a signed-in person's writes into a live
page's database, relayed by the gallery page. Session (or proxy) only, the owner capped at admin,
another person at interact, scanned, capped, limited, idempotent, and told to the page's agent."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_oidc import provider  # noqa: F401 -- a fixture

from ream import events, owner, pagedb, people, settings, store, viewlimits
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hi</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "pub", "read": "view", "write": "interact"},
        {"path": "adm", "read": "view", "write": "admin"},
        {"path": "own", "read": "view", "write": "owner"},
    ]
}
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
ANN = people.Person(id="ann", name="Ann", is_owner=False)
TOKEN = "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.fixture(autouse=True)
def _fresh_limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "The page", PAGE, db_rules=RULES)


def owner_web(db):
    return TestClient(create_gallery_app(db))


def ann_web(db):
    app = create_gallery_app(db)
    app.dependency_overrides[people.current] = lambda: ANN
    return TestClient(app)


def post(web, page, *ops, headers=None, **kw):
    return web.post(
        f"/a/{page.id}/db/batch",
        json={"ops": list(ops)},
        headers={**SAME, **(headers or {})},
        **kw,
    )


def S(path, data=None, **kw):
    return {"op": "set", "path": path, "data": data or {"n": 1}, **kw}


def doc(db, page, path):
    return pagedb.get(db, "seat", page.id, path, None)


def test_a_cross_origin_write_is_refused_and_writes_nothing(db, page):
    web = owner_web(db)
    got = post(
        web,
        page,
        S("pub/a"),
        headers={"origin": "https://evil.example", "sec-fetch-site": "cross-site"},
    )
    assert got.status_code == 403
    assert doc(db, page, "pub/a") is None


def test_a_bearer_view_token_alone_is_refused_with_sign_in_on(db, page, provider):
    with db.connect() as conn:
        owner.seed_person(conn, "jeremy")
    with settings.override(gallery_sign_in="on"):
        web = TestClient(
            create_app(db),
            base_url="https://artifacts.tenfourty.site",
            follow_redirects=False,
        )
        got = web.post(
            f"/a/{page.id}/db/batch",
            json={"ops": [S("pub/a")]},
            headers={"sec-fetch-site": "same-origin", "authorization": "Bearer abc"},
        )
    assert got.status_code == 401
    assert doc(db, page, "pub/a") is None


def test_a_person_writes_at_interact_and_is_refused_at_admin(db, page):
    web = ann_web(db)
    ok = post(web, page, S("pub/a"))
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["results"][0]["path"] == "pub/a" and body["seq"] == 1
    assert ok.headers["cache-control"] == "no-store"
    refused = post(web, page, S("adm/a"))
    assert refused.status_code == 403
    assert refused.json() == {"code": "forbidden", "op": 0, "path": "adm/a"}
    assert doc(db, page, "adm/a") is None


def test_the_owner_writes_at_admin_but_not_on_an_owner_only_rule(db, page):
    web = owner_web(db)
    assert post(web, page, S("adm/a")).status_code == 200
    refused = post(web, page, S("own/a"))
    assert refused.status_code == 403
    assert doc(db, page, "own/a") is None


def test_updated_by_and_the_journal_name_the_person(db, page):
    post(ann_web(db), page, S("pub/a"))
    with db.connect() as conn:
        by = conn.execute(
            "select updated_by from page_doc where artifact_id = %s", (page.id,)
        ).fetchone()[0]
        jby = conn.execute(
            "select by from page_doc_change where artifact_id = %s", (page.id,)
        ).fetchone()[0]
    assert by == jby == "person:ann"
    post(owner_web(db), page, S("pub/b"))
    with db.connect() as conn:
        assert (
            conn.execute(
                "select updated_by from page_doc where path = 'pub/b'"
            ).fetchone()[0]
            == "person:jeremy"
        )


def test_a_document_over_16_kib_is_refused_and_a_big_one_just_under_is_kept(db, page):
    web = owner_web(db)
    big = post(web, page, S("pub/big", {"t": "x" * (16 * 1024)}))
    assert big.status_code == 413
    assert big.json()["code"] == "doc_too_large"
    assert post(web, page, S("pub/fit", {"t": "x" * 16000})).status_code == 200


def test_a_secret_is_refused_without_its_text(db, page):
    got = post(owner_web(db), page, S("pub/a", {"k": TOKEN}))
    assert got.status_code == 422
    assert got.json()["code"] == "secret_in_data"
    assert TOKEN not in got.text and "AKIA" not in got.text
    assert doc(db, page, "pub/a") is None


def test_an_idempotent_retry_returns_the_same_answer_and_writes_once(db, page):
    web = owner_web(db)
    key = {"idempotency-key": "k-1"}
    first = post(web, page, S("pub/a"), headers=key)
    again = post(web, page, S("pub/a"), headers=key)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    with db.connect() as conn:
        assert conn.execute("select count(*) from page_doc_change").fetchone()[0] == 1
    other = post(web, page, S("pub/zzz"), headers=key)
    assert other.status_code == 422


def test_past_the_limit_is_a_429_with_retry_after_and_nothing_written(
    db, page, monkeypatch
):
    monkeypatch.setattr(viewlimits, "WRITES_PER_MINUTE", 2)
    web = owner_web(db)
    assert post(web, page, S("pub/a")).status_code == 200
    assert post(web, page, S("pub/b")).status_code == 200
    got = post(web, page, S("pub/c"))
    assert got.status_code == 429
    assert got.json() == {"code": "resource_exhausted"}
    assert int(got.headers["retry-after"]) >= 1
    assert doc(db, page, "pub/c") is None


def test_the_byte_limit_and_the_person_limit(db, page, monkeypatch):
    monkeypatch.setattr(viewlimits, "WRITE_BYTES_PER_MINUTE", 100)
    assert post(owner_web(db), page, S("pub/a", {"t": "y" * 300})).status_code == 429
    monkeypatch.setattr(viewlimits, "WRITE_BYTES_PER_MINUTE", 256 * 1024)
    monkeypatch.setattr(viewlimits, "WRITES_PER_PERSON_MINUTE", 1)
    web = owner_web(db)
    assert post(web, page, S("pub/a")).status_code == 200
    assert post(web, page, S("pub/b")).status_code == 429


def test_a_batch_appends_page_data_changed_for_the_agent(db, page):
    post(ann_web(db), page, S("pub/a"), S("pub/b"))
    rows = [
        e for e in events.list_for_agent(db, "seat") if e.kind == "page_data_changed"
    ]
    assert len(rows) == 1
    assert rows[0].actor == "person:ann" and "changed 2 documents" in rows[0].summary
    assert "pub/" not in json.dumps(rows[0].__dict__)


def test_an_oversized_body_is_413_unread_and_a_missing_declaration_is_a_404(db, page):
    web = owner_web(db)
    huge = web.post(
        f"/a/{page.id}/db/batch",
        content=b"x" * (129 * 1024),
        headers={**SAME, "content-type": "application/json"},
    )
    assert huge.status_code == 413
    plain = store.publish(db, "seat", "plain", PAGE)
    nodb = web.post(f"/a/{plain.id}/db/batch", json={"ops": [S("pub/a")]}, headers=SAME)
    missing = web.post("/a/nopage/db/batch", json={"ops": [S("pub/a")]}, headers=SAME)
    assert nodb.status_code == missing.status_code == 404
    assert nodb.text == missing.text


def test_a_chunked_body_with_no_length_stops_at_the_cap_unread(db, page):
    """No Content-Length: the route counts the stream and stops reading once it passes 128 KiB
    (the whole 12 MiB is never pulled in)."""
    import asyncio

    app = create_gallery_app(db)
    pulled = []
    sent = []
    chunk = b"x" * 65536

    async def receive():
        pulled.append(1)
        if len(pulled) > 150:  # 9.4 MiB offered; a read to the end would take them all
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": f"/a/{page.id}/db/batch",
        "raw_path": f"/a/{page.id}/db/batch".encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("testserver", 443),
        "client": ("127.0.0.1", 1),
        "headers": [
            (b"host", b"testserver"),
            (b"origin", SAME["origin"].encode()),
            (b"sec-fetch-site", b"same-origin"),
            (b"content-type", b"application/json"),
            (b"transfer-encoding", b"chunked"),
        ],
    }
    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413
    assert len(pulled) <= 4


def test_a_deeply_nested_body_is_a_422_bad_ops_not_a_500(db, page):
    web = owner_web(db)
    got = web.post(
        f"/a/{page.id}/db/batch",
        content=b"[" * 60000,
        headers={**SAME, "content-type": "application/json"},
    )
    assert got.status_code == 422, got.text
    assert got.json()["code"] == "bad_ops"
