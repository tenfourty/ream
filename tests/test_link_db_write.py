"""Live pages slice 4, step 4: `POST /l/{id}/db/batch`, a contributor link's writes. Written at
`interact` with no person, scanned, capped, limited, idempotent, counted, stored as `link:<id>`,
and refused the same 404 for every kind of dead or wrong credential."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ream import events, links, linkview, pagedb, settings, store, viewlimits
from ream.app import create_app

LINK = "live.tenfourty.com"
ORIGIN = f"https://{LINK}"
PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "pub", "read": "view", "write": "interact"},
    ]
}
LABEL = "kitchen-screen-label"
SECRET = "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.fixture(autouse=True)
def _limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture()
def pg(db):
    return store.publish(
        db, "seat", "The board", PAGE, db_rules=RULES, agents_can_read=False
    )


@pytest.fixture()
def app(db):
    with settings.override(link_host=LINK):
        yield TestClient(create_app(db), follow_redirects=False)


@pytest.fixture()
def link(db, pg):
    return links.mint(db, pg.id, LABEL, "jeremy")  # (id, token)


def S(path, data=None, **kw):
    return {"op": "set", "path": path, "data": data or {"n": 1}, **kw}


def post(
    app, page, token, *ops, key=None, origin=ORIGIN, ctype="application/json", raw=None
):
    headers = {"host": LINK, "content-type": ctype}
    if token is not None:
        headers["x-ream-link"] = token
    if origin is not None:
        headers["origin"] = origin
    if key:
        headers["idempotency-key"] = key
    body = raw if raw is not None else json.dumps({"ops": list(ops)}).encode()
    return app.post(f"/l/{page.id}/db/batch", content=body, headers=headers)


def doc(db, page, path):
    return pagedb.get(db, "seat", page.id, path, None)


def counts(db, link_id):
    with db.connect() as conn:
        row = conn.execute(
            "select writes, docs_written, last_write_at from page_link where id = %s",
            (link_id,),
        ).fetchone()
    return tuple(row)


def test_a_write_at_interact_lands_and_is_counted(app, db, pg, link):
    link_id, token = link
    assert counts(db, link_id) == (0, 0, None)
    got = post(app, pg, token, S("pub/a"), S("pub/b"))
    assert got.status_code == 200, got.text
    assert doc(db, pg, "pub/a")["data"] == {"n": 1}
    assert doc(db, pg, "pub/a")["updated_by"] == f"link:{link_id}"
    writes, docs, last = counts(db, link_id)
    assert (writes, docs) == (1, 2) and last is not None
    post(app, pg, token, S("pub/c"))
    assert counts(db, link_id)[:2] == (2, 3)
    assert "set-cookie" not in got.headers
    assert got.headers["cache-control"] == "no-store"


def test_a_write_the_rules_give_only_admin_is_refused_403(app, db, pg, link):
    link_id, token = link
    got = post(app, pg, token, S("adm/a"))
    assert got.status_code == 403 and got.json()["code"] == "forbidden"
    assert doc(db, pg, "adm/a") is None
    assert counts(db, link_id)[:2] == (0, 0)


def test_a_share_token_never_writes(app, db, pg):
    share = store.start_sharing(db, pg.id)
    got = post(app, pg, share, S("pub/a"))
    assert got.status_code == 404 and got.json() == {"code": "not_found"}
    assert doc(db, pg, "pub/a") is None


def test_every_dead_credential_is_the_same_404(app, db, pg, link):
    link_id, token = link
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    _, other_token = links.mint(db, other.id, "x", "jeremy")
    plain = store.publish(db, "seat", "p", PAGE)
    binned = store.publish(db, "seat", "b", PAGE, db_rules=RULES, agents_can_read=False)
    _, binned_token = links.mint(db, binned.id, "x", "jeremy")
    store.set_deleted(db, binned.id, True, agent=None)
    assert links.withdraw(db, pg.id, link_id, "jeremy")
    cases = [
        post(app, pg, None, S("pub/a")),
        post(app, pg, "", S("pub/a")),
        post(app, pg, "z" * 200, S("pub/a")),
        post(app, pg, "wrong-wrong-wrong-wrong", S("pub/a")),
        post(app, pg, other_token, S("pub/a")),  # another page's link
        post(app, pg, token, S("pub/a")),  # withdrawn
        post(app, binned, binned_token, S("pub/a")),
        post(app, plain, token, S("pub/a")),  # no declaration
    ]
    assert {(c.status_code, c.text) for c in cases} == {
        (404, json.dumps({"code": "not_found"}, separators=(",", ":")))
    }
    assert doc(db, pg, "pub/a") is None


@pytest.mark.parametrize(
    "origin", [None, "null", "https://evil.example", f"http://{LINK}"]
)
def test_a_wrong_or_missing_origin_writes_nothing(app, db, pg, link, origin):
    link_id, token = link
    got = post(app, pg, token, S("pub/a"), origin=origin)
    assert got.status_code == 404
    assert doc(db, pg, "pub/a") is None
    assert counts(db, link_id)[:2] == (0, 0)


def test_the_content_type_must_be_json(app, db, pg, link):
    _, token = link
    got = post(app, pg, token, S("pub/a"), ctype="text/plain")
    assert got.status_code == 415
    assert doc(db, pg, "pub/a") is None


def test_a_body_over_128_kib_is_413_unread(app, db, pg, link):
    _, token = link
    got = post(app, pg, token, raw=b" " * (128 * 1024 + 1))
    assert got.status_code == 413


def test_a_malformed_body_is_a_bad_ops_422(app, pg, link):
    _, token = link
    assert post(app, pg, token, raw=b"not json").status_code == 422
    assert post(app, pg, token, raw=b'{"ops": [], "as": "admin"}').status_code == 422


def test_a_document_of_16_kib_is_refused_and_one_a_little_smaller_is_not(
    app, db, pg, link
):
    link_id, token = link
    big = post(app, pg, token, S("pub/big", {"t": "x" * (16 * 1024)}))
    assert big.status_code == 413 and big.json()["code"] == "doc_too_large"
    assert doc(db, pg, "pub/big") is None
    ok = post(app, pg, token, S("pub/ok", {"t": "x" * (16 * 1024 - 64)}))
    assert ok.status_code == 200
    assert counts(db, link_id)[:2] == (1, 1)


def test_a_secret_is_refused_without_its_text(app, db, pg, link):
    link_id, token = link
    got = post(app, pg, token, S("pub/a", {"k": SECRET}))
    assert got.status_code == 422 and got.json()["code"] == "secret_in_data"
    assert SECRET not in got.text
    assert doc(db, pg, "pub/a") is None
    assert counts(db, link_id)[:2] == (0, 0)


def test_a_retry_with_the_same_key_writes_once(app, db, pg, link):
    link_id, token = link
    first = post(app, pg, token, S("pub/a"), key="retry-key-0001")
    again = post(app, pg, token, S("pub/a"), key="retry-key-0001")
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    assert doc(db, pg, "pub/a")["version"] == 1
    assert counts(db, link_id)[:2] == (1, 1)  # the replay counted nothing
    # the same key with a different body is refused, not replayed
    other = post(app, pg, token, S("pub/b"), key="retry-key-0001")
    assert other.status_code == 422
    assert doc(db, pg, "pub/b") is None


def test_over_the_budget_is_429_and_nothing_is_written(app, db, pg, link, monkeypatch):
    link_id, token = link
    monkeypatch.setattr(viewlimits, "LINK_WRITES_PER_MINUTE", 2)
    assert post(app, pg, token, S("pub/a")).status_code == 200
    assert post(app, pg, token, S("pub/b")).status_code == 200
    got = post(app, pg, token, S("pub/c"))
    assert got.status_code == 429 and got.json()["code"] == "resource_exhausted"
    assert int(got.headers["retry-after"]) >= 1
    assert doc(db, pg, "pub/c") is None
    assert counts(db, link_id)[:2] == (2, 2)


def test_the_bytes_budget_and_the_process_budget_are_read_at_call_time(
    app, db, pg, link, monkeypatch
):
    _, token = link
    monkeypatch.setattr(viewlimits, "LINK_WRITE_BYTES_PER_MINUTE", 100)
    assert post(app, pg, token, S("pub/a", {"t": "x" * 200})).status_code == 429
    monkeypatch.setattr(viewlimits, "LINK_WRITE_BYTES_PER_MINUTE", 512 * 1024)
    monkeypatch.setattr(viewlimits, "LINK_WRITES_PER_PROCESS_MINUTE", 1)
    assert post(app, pg, token, S("pub/a")).status_code == 200
    assert post(app, pg, token, S("pub/b")).status_code == 429
    assert doc(db, pg, "pub/b") is None


def test_a_link_withdrawn_between_the_check_and_the_lock_writes_nothing(
    app, db, pg, link, monkeypatch
):
    link_id, token = link
    real = pagedb.scan_writes

    def withdraw_then_scan(*args, **kwargs):
        # after the route's own level check, before the batch takes the page's lock
        assert links.withdraw(db, pg.id, link_id, "jeremy")
        return real(*args, **kwargs)

    monkeypatch.setattr(pagedb, "scan_writes", withdraw_then_scan)
    got = post(app, pg, token, S("pub/a"))
    assert got.status_code == 404
    assert doc(db, pg, "pub/a") is None
    assert counts(db, link_id)[:2] == (0, 0)


def test_withdrawn_then_refused(app, db, pg, link):
    link_id, token = link
    assert post(app, pg, token, S("pub/a")).status_code == 200
    assert links.withdraw(db, pg.id, link_id, "jeremy")
    assert post(app, pg, token, S("pub/b")).status_code == 404
    assert doc(db, pg, "pub/b") is None


def test_the_event_actor_is_the_link_and_no_label_is_in_it(app, db, pg, link):
    link_id, token = link
    assert post(app, pg, token, S("pub/a"), S("pub/b")).status_code == 200
    rows = [
        r
        for r in events.list_for_agent(db, "seat", since=0)
        if r.kind == "page_data_changed"
    ]
    (ev,) = rows
    assert ev.actor == f"link:{link_id}"
    assert ev.summary == f"contributor link {link_id} changed 2 documents: The board"
    assert LABEL not in json.dumps(ev.__dict__, default=str)


def test_failed_batch_credentials_are_limited_and_a_bad_token_reads_no_body(app, pg):
    for _ in range(viewlimits.FAILED_PASSES_PER_MINUTE):
        assert post(app, pg, "x" * 24, S("pub/a")).status_code == 404
    assert post(app, pg, "x" * 24, S("pub/a")).status_code == 429


def test_the_token_is_checked_before_the_body_is_read(app, pg, link):
    big = b"x" * (linkview.BODY_MAX + 1)
    bad = post(app, pg, "x" * 24, raw=big)
    assert bad.status_code == 404  # not 413: the body was never looked at
    assert post(app, pg, link[1], raw=big).status_code == 413
