"""Live pages slice 2, step 3: `/_db/doc`, `/_db/query` and `/_db/token` on a page's content host."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import dbrules, frame_pass, pagedb, store, viewlimits, viewtoken
from ream.content import create_content_app, headers_for

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "admin"},
    ]
}
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture()
def pg(db):
    page = store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)
    write(db, page, ("pub/a", {"n": 1}), ("pub/b", {"n": 2}), ("private/x", {"s": 1}))
    return page


def write(db, pg, *docs):
    ops = pagedb.check_ops([{"op": "set", "path": p, "data": d} for p, d in docs])
    return pagedb.apply(db, None, "seat", pg.id, ops, None)


@pytest.fixture()
def client(db, pg, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{pg.id}.tenfourty.com"})
    return c


def reader(db, person="ana"):
    with db.connect() as conn:
        conn.execute(
            "insert into agent_person (agent, person, set_at, set_by)"
            " values (%s, %s, %s, 'jeremy')",
            ("seat", person, NOW),
        )


def mint(db, pg, person="jeremy", artifact=None):
    spent = frame_pass.spend(db, frame_pass.mint(db, pg.id, person=person), pg.id)
    out = viewtoken.mint_from_pass(db, spent)
    assert out is not None
    return out.token


def auth(token):
    return {"authorization": f"Bearer {token}"}


def test_reads_agree_with_pagedb_at_owner_and_view(db, pg, client):
    reader(db)
    for person, level in (("jeremy", "owner"), ("ana", "view")):
        tok = mint(db, pg, person)
        caller = dbrules.Caller(level=level)
        with db.connect() as conn:
            rules = pagedb.rules_in_force(conn, pg.id)
            for path in ("pub/a", "private/x", "pub/none"):
                want = pagedb.get_at(conn, rules, caller, pg.id, path)
                got = client.get("/_db/doc", params={"path": path}, headers=auth(tok))
                assert got.status_code == 200
                body = got.json()
                assert body["exists"] is (want is not None)
                if want:
                    assert (body["data"], body["version"]) == (
                        want["data"],
                        want["version"],
                    )
            want = pagedb.query_at(conn, rules, caller, pg.id, "pub")
        got = client.get("/_db/query", params={"c": "pub"}, headers=auth(tok))
        assert got.status_code == 200
        assert got.json()["items"] == want["items"]
        seen = client.get("/_db/query", params={"c": "private"}, headers=auth(tok))
        assert len(seen.json()["items"]) == (1 if level == "owner" else 0)


def test_query_filters_orders_and_limits(db, pg, client):
    tok = mint(db, pg)
    got = client.get(
        "/_db/query",
        params={
            "c": "pub",
            "where": json.dumps([["n", ">", 0]]),
            "order": "-n",
            "limit": "1",
        },
        headers=auth(tok),
    )
    assert got.status_code == 200
    assert [i["data"]["n"] for i in got.json()["items"]] == [2]


def test_bad_arguments_are_400_invalid_argument(db, pg, client):
    tok = mint(db, pg)
    for url, params in (
        ("/_db/doc", {"path": "pub"}),  # odd segments: a collection, not a document
        ("/_db/query", {"c": "pub", "limit": "101"}),
        ("/_db/query", {"c": "pub", "limit": "x"}),
        ("/_db/query", {"c": "pub", "where": "{not json"}),
        ("/_db/query", {"c": "pub", "where": '[["n","??",1]]'}),
        ("/_db/query", {"c": "pub", "order": "-"}),
    ):
        got = client.get(url, params=params, headers=auth(tok))
        assert got.status_code == 400, (url, params)
        assert got.json()["code"] == "invalid_argument"


def test_a_hidden_document_is_byte_identical_to_a_missing_one(db, pg, client):
    reader(db)
    tok = mint(db, pg, "ana")
    hidden = client.get("/_db/doc", params={"path": "private/x"}, headers=auth(tok))
    missing = client.get("/_db/doc", params={"path": "private/zz"}, headers=auth(tok))
    assert hidden.status_code == missing.status_code == 200
    assert hidden.json()["exists"] is False
    swapped = missing.content.replace(b"private/zz", b"private/x")
    assert hidden.content == swapped
    assert {k: v for k, v in hidden.headers.items() if k != "content-length"} == {
        k: v for k, v in missing.headers.items() if k != "content-length"
    }


def _invalid(resp):
    return (resp.status_code, resp.content, tuple(sorted(resp.headers.items())))


def test_every_token_failure_is_one_byte_identical_401(db, pg, client, monkeypatch):
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    reader(db)
    unknown = "nope" * 8
    elsewhere = mint(db, other)  # a good token, for another page
    expired = mint(db, pg)
    revoked = mint(db, pg)
    lost = mint(db, pg, "ana")
    with db.connect() as conn:
        conn.execute(
            "update view_token set expires_at = %s where token_sha256 = %s",
            (datetime.now(UTC) - timedelta(seconds=5), viewtoken._hash(expired)),
        )
        conn.execute(
            "update view_token set revoked_at = %s where token_sha256 = %s",
            (datetime.now(UTC), viewtoken._hash(revoked)),
        )
        conn.execute("delete from agent_person where person = 'ana'")
    answers = []
    for tok in (unknown, elsewhere, expired, revoked, lost, ""):
        h = auth(tok) if tok else {}
        for url, params in (
            ("/_db/doc", {"path": "pub/a"}),
            ("/_db/query", {"c": "pub"}),
        ):
            answers.append(_invalid(client.get(url, params=params, headers=h)))
    assert answers[0][0] == 401
    assert json.loads(answers[0][1]) == {"code": "token_invalid"}
    assert len(set(answers)) == 1
    # the live CSP rides on it, and nothing sets a cookie
    assert (
        dict(answers[0][2])["content-security-policy"]
        == headers_for(True)["content-security-policy"]
    )
    assert "connect-src 'self'" in dict(answers[0][2])["content-security-policy"]
    assert "set-cookie" not in dict(answers[0][2])
    # the other page's token still works on its own host
    other_client = TestClient(client.app)
    other_client.headers.update({"host": f"{other.id}.tenfourty.com"})
    ok = other_client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(elsewhere))
    assert ok.status_code == 200


def test_a_token_in_the_query_string_is_ignored(db, pg, client):
    tok = mint(db, pg)
    for name in ("token", "t", "access_token", "authorization"):
        got = client.get("/_db/doc", params={"path": "pub/a", name: tok})
        assert got.status_code == 401
    assert (
        client.get(
            "/_db/doc",
            params={"path": "pub/a"},
            headers={"authorization": f"Basic {tok}"},
        ).status_code
        == 401
    )


def test_no_cookie_is_read_or_set(db, pg, client):
    tok = mint(db, pg)
    client.cookies.set("__Host-ream_session", "whatever")
    assert client.get("/_db/doc", params={"path": "pub/a"}).status_code == 401
    got = client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(tok))
    assert got.status_code == 200
    assert "set-cookie" not in got.headers


def test_the_rate_limit_is_per_person_and_page(db, pg, client, monkeypatch):
    monkeypatch.setattr(viewlimits, "CALLS_PER_MINUTE", 3)
    a, a2 = mint(db, pg), mint(db, pg)  # one person, two tokens: one count
    reader(db)
    b = mint(db, pg, "ana")
    for _ in range(3):
        assert (
            client.get(
                "/_db/doc", params={"path": "pub/a"}, headers=auth(a)
            ).status_code
            == 200
        )
    over = client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(a))
    assert over.status_code == 429
    assert over.json()["code"] == "resource_exhausted"
    assert int(over.headers["retry-after"]) >= 1
    assert (
        client.get("/_db/query", params={"c": "pub"}, headers=auth(a)).status_code
        == 429
    )
    assert (
        client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(a2)).status_code
        == 429
    )
    assert (
        client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(b)).status_code
        == 200
    )


def test_token_mints_only_from_a_live_pass(db, pg, client):
    live = frame_pass.mint(db, pg.id, person="jeremy")
    got = client.post("/_db/token", json={"pass": live})
    assert got.status_code == 200
    body = got.json()
    assert body["level"] == "owner" and body["expires_in"] == 12 * 3600
    assert "set-cookie" not in got.headers
    assert (
        client.get(
            "/_db/doc", params={"path": "pub/a"}, headers=auth(body["token"])
        ).status_code
        == 200
    )
    # a pass is good once
    again = client.post("/_db/token", json={"pass": live})
    assert again.status_code == 401
    refused = [
        frame_pass.mint(db, pg.id, person="jeremy", version=1),
        frame_pass.mint(db, pg.id, person="jeremy", changes_from=1),
        frame_pass.mint(db, pg.id),  # no person
        frame_pass.mint(db, pg.id, person="ana"),  # may not read
        "unknown-pass",
    ]
    outs = [client.post("/_db/token", json={"pass": p}) for p in refused]
    assert {(o.status_code, o.content) for o in outs} == {(401, again.content)}
    assert client.post("/_db/token", json={}).status_code == 401
    assert client.post("/_db/token", content=b"{nope").status_code == 400
    assert client.post("/_db/token", content=b"[1]").status_code == 400
    assert client.post("/_db/token", content=b"x" * 5000).status_code == 400
    with db.connect() as conn:
        assert conn.execute("select count(*) from view_token").fetchone()[0] == 1


def test_a_pass_for_another_page_is_not_spent_here(db, pg, client):
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    foreign = frame_pass.mint(db, other.id, person="jeremy")
    assert client.post("/_db/token", json={"pass": foreign}).status_code == 401
    assert frame_pass.spend(db, foreign, other.id) is not None  # still unspent
