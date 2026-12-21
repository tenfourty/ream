"""Live pages slice 2, step 4: `/_db/live`, the held read of a page's database."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from ream import content, events, frame_pass, pagedb, store, viewlimits, viewtoken
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "admin"},
    ]
}
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    viewlimits.reset()
    events.clear_shutdown()
    monkeypatch.setattr(content, "LIVE_POLL_SECONDS", 0.05)
    yield
    events.clear_shutdown()
    viewlimits.reset()


@pytest.fixture()
def pg(db):
    page = store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)
    write(db, page, ("pub/a", {"n": 1}))
    return page


def write(db, pg, *docs):
    have = {}
    with db.connect() as conn:
        have = dict(
            conn.execute(
                "select path, version from page_doc where artifact_id = %s", (pg.id,)
            ).fetchall()
        )
    ops = pagedb.check_ops(
        [
            {
                "op": "set",
                "path": p,
                "data": d,
                **({"if_version": have[p]} if p in have else {}),
            }
            for p, d in docs
        ]
    )
    return pagedb.apply(db, None, "seat", pg.id, ops, None)


@pytest.fixture()
def app(db):
    return create_content_app(db)


@pytest.fixture()
def client(app, pg, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(app)
    c.headers.update({"host": f"{pg.id}.tenfourty.com"})
    return c


def reader(db, person="ana"):
    with db.connect() as conn:
        conn.execute(
            "insert into agent_person (agent, person, set_at, set_by)"
            " values (%s, %s, %s, 'jeremy')",
            ("seat", person, NOW),
        )


def mint(db, pg, person="jeremy"):
    spent = frame_pass.spend(db, frame_pass.mint(db, pg.id, person=person), pg.id)
    return viewtoken.mint_from_pass(db, spent).token


def auth(token):
    return {"authorization": f"Bearer {token}"}


def rules_version(db, pg):
    with db.connect() as conn:
        return pagedb.rules_version(conn, pg.id)


def head(client, tok):
    return client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(tok)).json()[
        "cursor"
    ]


def live(client, tok, cursor, wait="1", **extra):
    return client.get(
        "/_db/live",
        params={"cursor": cursor, "wait": wait, **extra},
        headers=auth(tok),
    )


def in_background(fn, *args, **kw):
    pool = ThreadPoolExecutor(1)
    fut = pool.submit(fn, *args, **kw)
    pool.shutdown(wait=False)
    return fut


def until(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_a_visible_agent_write_wakes_the_hold(db, pg, client):
    tok = mint(db, pg)
    cur = head(client, tok)
    started = time.monotonic()
    fut = in_background(live, client, tok, cur, "20")
    assert until(lambda: viewlimits.live_holds() == 1)
    write(db, pg, ("pub/a", {"n": 2}))
    got = fut.result(timeout=10)
    assert time.monotonic() - started < 10
    body = got.json()
    assert got.status_code == 200
    assert [c["data"] for c in body["changes"]] == [{"n": 2}]
    assert body["cursor"] > cur
    assert set(body) == {"changes", "cursor"}


def test_an_already_waiting_change_answers_at_once(db, pg, client):
    tok = mint(db, pg)
    cur = head(client, tok)
    write(db, pg, ("pub/b", {"n": 9}))
    body = live(client, tok, cur, "20").json()
    assert [c["path"] for c in body["changes"]] == ["pub/b"]


def test_a_hidden_write_does_not_wake_it_and_its_deadline_answer_is_the_quiet_one(
    db, pg, client
):
    reader(db)
    tok = mint(db, pg, "ana")
    cur = head(client, tok)
    quiet = live(client, tok, cur, "0.6")
    assert quiet.json() == {"changes": [], "cursor": cur}
    fut = in_background(live, client, tok, cur, "0.6")
    assert until(lambda: viewlimits.live_holds() == 1)
    write(db, pg, ("private/x", {"s": 1}))
    noisy = fut.result(timeout=10)
    assert noisy.status_code == quiet.status_code == 200
    assert noisy.content == quiet.content
    assert b"scanned_to" not in noisy.content
    # and again, from the same cursor, with the hidden rows already in the journal
    again = live(client, tok, cur, "0.3")
    assert again.content == quiet.content
    assert set(json.loads(again.content)) == {"changes", "cursor"}


def test_the_cursor_after_a_hidden_write_is_the_last_visible_one(db, pg, client):
    reader(db)
    tok = mint(db, pg, "ana")
    cur = head(client, tok)
    write(db, pg, ("private/x", {"s": 1}))
    write(db, pg, ("pub/a", {"n": 3}))
    write(db, pg, ("private/x", {"s": 2}))
    body = live(client, tok, cur, "0").json()
    assert [c["data"] for c in body["changes"]] == [{"n": 3}]
    with db.connect() as conn:
        seq = conn.execute(
            "select max(seq) from page_doc_change where artifact_id = %s"
            " and path = 'pub/a'",
            (pg.id,),
        ).fetchone()[0]
    assert body["cursor"] == seq  # never the journal head the hidden write moved


def test_a_pruned_journal_gives_reset(db, pg, client):
    tok = mint(db, pg)
    write(db, pg, ("pub/b", {"n": 1}))  # seq 2, its only row about to go
    write(db, pg, ("pub/a", {"n": 10}))  # seq 3
    with db.connect() as conn:
        conn.execute(
            "delete from page_doc_change where artifact_id = %s and seq < 3", (pg.id,)
        )
    got = live(client, tok, 0, "5")
    assert got.json() == {"reset": True, "rv": rules_version(db, pg)}
    # past the head is a quiet cursor, as any cursor above the newest visible change
    assert live(client, tok, 10_000, "0").json() == {"changes": [], "cursor": 10_000}


RULES2 = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "private", "read": "admin", "write": "owner"},
    ]
}


def change_rules(db, pg, rules=RULES2, body="y"):
    with db.connect() as conn:
        rev = conn.execute(
            "select v.revision from version v join artifact a on a.id = v.artifact_id"
            " and v.n = a.current_version where a.id = %s",
            (pg.id,),
        ).fetchone()[0]
    store.patch(db, "seat", pg.id, PAGE.replace("x", body), rev, db_rules=rules)


def test_a_rules_change_resets_once_and_the_new_rv_then_holds(db, pg, client):
    tok = mint(db, pg)
    rv = rules_version(db, pg)
    cur = head(client, tok)
    assert live(client, tok, cur, "0", rv=rv).json()["changes"] == []
    assert live(client, tok, cur, "0", rv=rv + 7).json() == {"reset": True, "rv": rv}
    fut = in_background(live, client, tok, cur, "20", rv=rv)
    assert until(lambda: viewlimits.live_holds() == 1)
    change_rules(db, pg)
    new = rules_version(db, pg)
    assert new != rv
    assert fut.result(timeout=10).json() == {"reset": True, "rv": new}
    # the shim renews from the answers: doc and query carry the current rv too
    assert (
        client.get("/_db/doc", params={"path": "pub/a"}, headers=auth(tok)).json()["rv"]
        == new
    )
    assert (
        client.get("/_db/query", params={"c": "pub"}, headers=auth(tok)).json()["rv"]
        == new
    )
    # a client that sends the new rv holds normally: no reset loop
    got = live(client, tok, cur, "0.3", rv=new)
    assert got.json() == {"changes": [], "cursor": cur}


def test_without_rv_a_rules_change_after_the_check_still_resets(
    db, pg, client, monkeypatch
):
    tok = mint(db, pg)
    cur = head(client, tok)
    real = viewtoken.check

    def check_then_change(*a, **kw):
        out = real(*a, **kw)
        if not state["done"]:
            state["done"] = True
            change_rules(db, pg)  # lands between the check and the first poll
        return out

    state = {"done": False}
    monkeypatch.setattr(viewtoken, "check", check_then_change)
    got = live(client, tok, cur, "0").json()
    assert got == {"reset": True, "rv": rules_version(db, pg)}


def test_a_token_revoked_mid_hold_gets_401_not_the_change(db, pg, client):
    tok = mint(db, pg)
    cur = head(client, tok)
    fut = in_background(live, client, tok, cur, "20")
    assert until(lambda: viewlimits.live_holds() == 1)
    viewtoken.revoke_person(db, "jeremy")
    write(db, pg, ("pub/a", {"n": 99}))
    got = fut.result(timeout=10)
    assert got.status_code == 401 and got.json() == {"code": "token_invalid"}
    assert viewlimits.live_holds() == 0


def test_a_reader_who_loses_read_mid_hold_gets_401_not_the_change(db, pg, client):
    reader(db)
    tok = mint(db, pg, "ana")
    cur = head(client, tok)
    fut = in_background(live, client, tok, cur, "20")
    assert until(lambda: viewlimits.live_holds() == 1)
    with db.connect() as conn:
        conn.execute("delete from agent_person where person = 'ana'")
    write(db, pg, ("pub/a", {"n": 99}))
    assert fut.result(timeout=10).status_code == 401


def test_a_fifth_hold_of_the_same_person_and_page_is_429(db, pg, client):
    tok = mint(db, pg)
    cur = head(client, tok)
    futs = [
        in_background(
            live, client, mint(db, pg), cur, "2.5"
        )  # other windows, other tokens
        for _ in range(viewlimits.MAX_HOLDS_PER_PAGE)
    ]
    assert until(lambda: viewlimits.live_holds() == viewlimits.MAX_HOLDS_PER_PAGE)
    assert live(client, tok, cur, "1").status_code == 429
    assert all(f.result(timeout=10).status_code == 200 for f in futs)
    assert live(client, tok, cur, "0").status_code == 200  # the holds are given back


def test_hidden_rows_past_max_rows_still_deliver_a_visible_write_in_one_hold(
    db, pg, client, monkeypatch
):
    monkeypatch.setattr(pagedb, "CHANGES_MAX_ROWS", 3)
    reader(db)
    tok = mint(db, pg, "ana")
    cur = head(client, tok)
    fut = in_background(live, client, tok, cur, "10")
    assert until(lambda: viewlimits.live_holds() == 1)
    for n in range(
        8
    ):  # more hidden rows than max_rows between the cursor and the write
        write(db, pg, (f"private/h{n}", {"n": n}))
    write(db, pg, ("pub/a", {"n": 99}))
    got = fut.result(timeout=15)
    assert got.status_code == 200
    assert [c["data"] for c in got.json()["changes"]] == [{"n": 99}]


def test_a_person_holds_at_most_so_many_reads_across_pages(db, pg, client, monkeypatch):
    monkeypatch.setattr(viewlimits, "MAX_HOLDS_PER_PERSON", 2)
    monkeypatch.setattr(viewlimits, "MAX_HOLDS_PER_PAGE", 1)
    assert viewlimits.try_hold("k1", "ana") == viewlimits.HOLD_OK
    assert viewlimits.try_hold("k1", "ana") == viewlimits.HOLD_TWICE
    assert viewlimits.try_hold("k2", "ana") == viewlimits.HOLD_OK
    assert viewlimits.try_hold("k3", "ana") == viewlimits.HOLD_PERSON
    assert viewlimits.try_hold("k3", "bo") == viewlimits.HOLD_OK
    viewlimits.release("k1", "ana")
    assert viewlimits.try_hold("k4", "ana") == viewlimits.HOLD_OK


def test_a_hidden_write_past_the_horizon_neither_resets_nor_wakes_a_hold(
    db, pg, client, monkeypatch
):
    monkeypatch.setattr(pagedb, "JOURNAL_KEEP", 2)
    reader(db)
    tok = mint(db, pg, "ana")
    cur = head(client, tok)
    fut = in_background(live, client, tok, cur, "1.2")
    assert until(lambda: viewlimits.live_holds() == 1)
    for n in range(5):
        write(db, pg, (f"private/h{n}", {"n": n}))
    assert fut.result(timeout=10).json() == {"changes": [], "cursor": cur}


def test_a_second_hold_on_one_token_is_429_past_the_page_cap(
    db, pg, client, monkeypatch
):
    monkeypatch.setattr(viewlimits, "MAX_HOLDS_PER_PAGE", 1)
    tok = mint(db, pg)
    cur = head(client, tok)
    fut = in_background(live, client, tok, cur, "1.5")
    assert until(lambda: viewlimits.live_holds() == 1)
    second = live(client, tok, cur, "1")
    assert second.status_code == 429
    assert second.json()["code"] == "resource_exhausted"
    assert int(second.headers["retry-after"]) >= 1
    assert fut.result(timeout=10).status_code == 200
    other = mint(db, pg)  # another token holds freely
    assert live(client, other, cur, "0").status_code == 200


def test_the_slot_is_released_after_an_answer_and_after_an_error(
    db, pg, app, client, monkeypatch
):
    tok = mint(db, pg)
    cur = head(client, tok)
    assert live(client, tok, cur, "0.2").status_code == 200
    assert viewlimits.live_holds() == 0
    assert live(client, tok, cur, "0.2").status_code == 200  # the token holds again

    def boom(*a, **kw):
        raise RuntimeError("database gone")

    monkeypatch.setattr(pagedb, "changes_since", boom)
    quiet = TestClient(app, raise_server_exceptions=False)
    quiet.headers.update(client.headers)
    assert live(quiet, tok, cur, "5").status_code == 500
    assert viewlimits.live_holds() == 0
    # the 401 path never held anything either
    assert live(client, "bad" * 10, cur, "5").status_code == 401
    assert viewlimits.live_holds() == 0


def test_past_the_process_cap_it_answers_at_once(db, pg, client, monkeypatch):
    tok = mint(db, pg)
    cur = head(client, tok)
    monkeypatch.setattr(viewlimits, "MAX_LIVE_HOLDS", 0)
    started = time.monotonic()
    got = live(client, tok, cur, "20")
    assert time.monotonic() - started < 3
    assert got.json() == {"changes": [], "cursor": cur}
    assert viewlimits.live_holds() == 0
    write(db, pg, ("pub/a", {"n": 5}))
    assert live(client, tok, cur, "20").json()["changes"]  # a change still comes back


def test_shutdown_ends_the_hold(db, pg, client):
    tok = mint(db, pg)
    cur = head(client, tok)
    started = time.monotonic()
    fut = in_background(live, client, tok, cur, "20")
    assert until(lambda: viewlimits.live_holds() == 1)
    events.begin_shutdown()
    got = fut.result(timeout=10)
    assert time.monotonic() - started < 10
    assert got.json() == {"changes": [], "cursor": cur}
    assert viewlimits.live_holds() == 0


def test_bad_arguments_and_tokens(db, pg, client):
    tok = mint(db, pg)
    for params in ({"cursor": "x"}, {"cursor": "-1"}, {"wait": "nan"}, {"rv": "z"}):
        got = client.get("/_db/live", params=params, headers=auth(tok))
        assert got.status_code == 400
        assert got.json()["code"] == "invalid_argument"
    assert viewlimits.live_holds() == 0
    assert client.get("/_db/live", params={"token": tok}).status_code == 401


def test_a_disconnect_check_that_ends_the_hold_releases_it(db, pg, client, monkeypatch):
    # TestClient cannot drop its connection mid-request, so the disconnect is simulated by the
    # request's own `is_disconnected` answering True after the first look.
    from starlette.requests import Request

    async def gone(self):
        return True

    monkeypatch.setattr(Request, "is_disconnected", gone)
    tok = mint(db, pg)
    cur = head(client, tok)
    got = live(client, tok, cur, "20")
    assert got.json() == {"changes": [], "cursor": cur}
    assert viewlimits.live_holds() == 0
