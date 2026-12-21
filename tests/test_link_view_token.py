"""Tokens for a reader with no person (live pages slice 4, step 2): a link pass, the token minted
from it, its re-check on every call, no `self_id`, a principal no person id can equal, the link
limits, and the live poll ending when the link goes."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from ream import (
    content,
    dbrules,
    events,
    frame_pass,
    links,
    pagedb,
    settings,
    store,
    viewlimits,
    viewtoken,
)
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "interact"},
        {"path": "mine/{self}", "read": "self", "write": "self"},
    ]
}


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
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


def _contributor(db, pg):
    link_id, _ = links.mint(db, pg.id, "room", "jeremy")
    return f"link:{link_id}"


def _share(db, pg):
    return links.share_ref(store.start_sharing(db, pg.id))


def _spend(db, pg, ref, **kw):
    return frame_pass.spend(db, frame_pass.mint(db, pg.id, link_ref=ref, **kw), pg.id)


def _mint(db, pg, ref):
    out = viewtoken.mint_from_link_pass(db, _spend(db, pg, ref))
    assert out is not None
    return out


def _rows(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def test_a_link_pass_carries_its_ref_and_no_person(db, pg):
    ref = _contributor(db, pg)
    spent = _spend(db, pg, ref)
    assert (spent.link_ref, spent.person) == (ref, None)
    assert frame_pass.spend(db, "nope", pg.id) is None


def test_mint_from_a_link_pass_writes_the_principal_ref_and_level(db, pg):
    contributor, share = _contributor(db, pg), _share(db, pg)
    c, s = _mint(db, pg, contributor), _mint(db, pg, share)
    assert (c.level, s.level) == ("interact", "view")
    assert c.expires_in == s.expires_in == viewtoken.LINK_LIFETIME_SECONDS == 3600
    assert (c.write, s.write) == (True, False)
    rows = _rows(db, "select person, link_ref, level from view_token order by level")
    assert rows == [
        (links.principal(contributor), contributor, "interact"),
        (links.principal(share), share, "view"),
    ]
    assert all("." in r[0] for r in rows)
    expires = _rows(db, "select expires_at, created_at from view_token")
    assert len(expires) == 2


def test_a_link_pass_is_refused_with_a_person_or_a_version_or_none(db, pg):
    ref = _contributor(db, pg)
    assert viewtoken.mint_from_link_pass(db, None) is None
    # `frame_pass.mint` will not make these (below); a hand-built Spent is refused too
    for odd in (
        {"person": "jeremy"},
        {"version": 1},
        {"changes_from": 1},
    ):
        spent = frame_pass.Spent(
            artifact_id=pg.id,
            **{"version": None, "link_ref": ref, **odd},
        )
        assert viewtoken.mint_from_link_pass(db, spent) is None
    # a person's pass has no ref: the link mint refuses it, as the person mint refuses a link's
    plain = frame_pass.spend(db, frame_pass.mint(db, pg.id, person="jeremy"), pg.id)
    assert viewtoken.mint_from_link_pass(db, plain) is None
    assert viewtoken.mint_from_pass(db, _spend(db, pg, ref)) is None
    assert _rows(db, "select count(*) from view_token") == [(0,)]


@pytest.mark.parametrize(
    "extra", [{"person": "jeremy"}, {"version": 1}, {"changes_from": 1}]
)
def test_mint_refuses_a_link_ref_with_a_person_a_version_or_a_base(db, pg, extra):
    with pytest.raises(ValueError):
        frame_pass.mint(db, pg.id, link_ref=_contributor(db, pg), **extra)
    assert _rows(db, "select count(*) from frame_pass") == [(0,)]


def test_a_withdrawn_or_unknown_link_mints_nothing(db, pg):
    ref = _contributor(db, pg)
    spent = _spend(db, pg, ref)
    links.withdraw(db, pg.id, ref.split(":")[1], "jeremy")
    assert viewtoken.mint_from_link_pass(db, spent) is None
    assert (
        viewtoken.mint_from_link_pass(db, _spend(db, pg, "link:zzzzzzzzzzzz")) is None
    )
    assert (
        viewtoken.mint_from_link_pass(db, _spend(db, pg, "share:" + "0" * 64)) is None
    )
    assert _rows(db, "select count(*) from view_token") == [(0,)]


def test_check_gives_a_viewer_with_no_self_id_and_is_none_right_after_withdrawal(
    db, pg
):
    ref = _contributor(db, pg)
    token = _mint(db, pg, ref).token
    viewer = viewtoken.check(db, token, pg.id)
    assert viewer.self_id is None and viewer.link_ref == ref
    assert viewer.person == links.principal(ref) and viewer.level == "interact"
    assert viewtoken.check(db, token, "elsewhere") is None
    links.withdraw(db, pg.id, ref.split(":")[1], "jeremy")
    assert viewtoken.check(db, token, pg.id) is None


def test_check_is_none_after_a_withdrawal_that_leaves_the_token_row_alone(db, pg):
    """The lookup is the control, not the revoke: with the token still live in the table, a link
    withdrawn by a bare update gives None."""
    ref = _contributor(db, pg)
    token = _mint(db, pg, ref).token
    _rows(db, "select 1")
    with db.connect() as conn:
        conn.execute("update page_link set withdrawn_at = %s", (datetime.now(UTC),))
    assert _rows(db, "select count(*) from view_token where revoked_at is null") == [
        (1,)
    ]
    assert viewtoken.check(db, token, pg.id) is None


def test_check_is_none_after_the_share_is_stopped_and_after_a_new_one(db, pg):
    token = _mint(db, pg, _share(db, pg)).token
    assert viewtoken.check(db, token, pg.id).level == "view"
    store.stop_sharing(db, pg.id)
    assert viewtoken.check(db, token, pg.id) is None
    store.start_sharing(db, pg.id)
    assert viewtoken.check(db, token, pg.id) is None


@pytest.mark.parametrize("how", ["bin", "undeclare"])
def test_check_is_none_when_the_page_is_binned_or_loses_its_declaration(db, pg, how):
    token = _mint(db, pg, _contributor(db, pg)).token
    with db.connect() as conn:
        if how == "bin":
            conn.execute("update artifact set deleted_at = %s", (datetime.now(UTC),))
        else:
            conn.execute("update page_db_rules set rules = null")
    assert viewtoken.check(db, token, pg.id) is None


def test_a_link_viewer_meets_no_self_rule_and_a_person_does(db, pg):
    link = viewtoken.check(db, _mint(db, pg, _contributor(db, pg)).token, pg.id)
    segs = ["mine", "ana", "x"]
    caller = dbrules.Caller(level=link.level, self_id=link.self_id)
    assert dbrules.allows(link.rules, segs, "read", caller) is False
    assert dbrules.allows(link.rules, segs, "write", caller) is False
    # the same as a person whose id is the segment: met
    spent = frame_pass.spend(db, frame_pass.mint(db, pg.id, person="jeremy"), pg.id)
    person = viewtoken.check(db, viewtoken.mint_from_pass(db, spent).token, pg.id)
    assert person.self_id == "jeremy" and person.link_ref is None
    mine = dbrules.Caller(level=person.level, self_id="ana")
    assert dbrules.allows(person.rules, segs, "read", mine) is True


def test_revoke_person_never_matches_a_principal(db, pg):
    ref = _contributor(db, pg)
    token = _mint(db, pg, ref).token
    principal = links.principal(ref)
    assert viewtoken.revoke_person(db, principal) == 0
    assert viewtoken.revoke_person(db, "link") == 0
    assert viewtoken.check(db, token, pg.id) is not None
    # even a person id equal to the principal's text would not touch a link's token
    with db.connect() as conn:
        conn.execute("update view_token set person = %s", ("ana",))
    assert viewtoken.revoke_person(db, "ana") == 0
    assert viewtoken.check(db, token, pg.id) is not None


def test_link_limits_are_keyed_by_principal_and_read_at_call_time(monkeypatch):
    principal = "link.abcdefghijkl"
    monkeypatch.setattr(viewlimits, "LINK_CALLS_PER_MINUTE", 3)
    monkeypatch.setattr(viewlimits, "CALLS_PER_MINUTE", 1)
    assert [viewlimits.hit_read(principal, "a1") for _ in range(3)] == [0.0] * 3
    assert viewlimits.hit_read(principal, "a1") > 0
    assert (
        viewlimits.hit_read("ana", "a1") == 0.0 and viewlimits.hit_read("ana", "a1") > 0
    )
    monkeypatch.setattr(viewlimits, "LINK_PASSES_PER_MINUTE", 2)
    assert [viewlimits.hit_pass(principal, "a1") for _ in range(2)] == [0.0, 0.0]
    assert viewlimits.hit_pass(principal, "a1") > 0
    assert viewlimits.LINK_CALLS_PER_MINUTE == 3  # the patched value is what is read
    assert viewlimits.MAX_HOLDS_PER_LINK == 32 and viewlimits.MAX_LINK_HOLDS == 128


def test_link_holds_cap_per_link_and_for_all_links_and_release(monkeypatch):
    monkeypatch.setattr(viewlimits, "MAX_HOLDS_PER_LINK", 2)
    monkeypatch.setattr(viewlimits, "MAX_LINK_HOLDS", 3)
    viewlimits.reset()
    a, b = "link.aaaaaaaaaaaa", "link.bbbbbbbbbbbb"
    ka, kb = viewlimits.key(a, "p"), viewlimits.key(b, "p")
    assert viewlimits.try_hold(ka, a) == viewlimits.HOLD_OK
    assert viewlimits.try_hold(ka, a) == viewlimits.HOLD_OK
    assert viewlimits.try_hold(ka, a) == viewlimits.HOLD_TWICE
    assert viewlimits.try_hold(kb, b) == viewlimits.HOLD_OK
    assert viewlimits.try_hold(kb, b) == viewlimits.HOLD_FULL  # 3 links' holds in all
    # a signed-in reader still gets a place
    assert viewlimits.try_hold(viewlimits.key("ana", "p"), "ana") == viewlimits.HOLD_OK
    viewlimits.release(ka, a)
    assert viewlimits.try_hold(kb, b) == viewlimits.HOLD_OK
    viewlimits.reset()
    assert viewlimits.try_hold(ka, a) == viewlimits.HOLD_OK


# --- the routes ---------------------------------------------------------------------------


@pytest.fixture()
def client(db, pg, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{pg.id}.tenfourty.com"})
    return c


def _auth(token):
    return {"authorization": f"Bearer {token}"}


def _write(db, pg, path, data):
    ops = pagedb.check_ops([{"op": "set", "path": path, "data": data}])
    return pagedb.apply(db, None, "seat", pg.id, ops, None)


def test_the_token_route_spends_a_link_pass_and_a_link_token_reads(db, pg, client):
    _write(db, pg, "pub/a", {"n": 1})
    ref = _contributor(db, pg)
    given = frame_pass.mint(db, pg.id, link_ref=ref)
    got = client.post("/_db/token", json={"pass": given})
    assert got.status_code == 200
    body = got.json()
    assert (body["level"], body["write"], body["expires_in"]) == (
        "interact",
        True,
        3600,
    )
    doc = client.get("/_db/doc", params={"path": "pub/a"}, headers=_auth(body["token"]))
    assert doc.status_code == 200
    # spent once
    assert client.post("/_db/token", json={"pass": given}).status_code == 401


def test_the_live_poll_ends_on_withdrawal_with_a_401(db, pg, client):
    _write(db, pg, "pub/a", {"n": 1})
    ref = _contributor(db, pg)
    token = _mint(db, pg, ref).token
    cursor = client.get(
        "/_db/doc", params={"path": "pub/a"}, headers=_auth(token)
    ).json()["cursor"]
    pool = ThreadPoolExecutor(1)
    started = time.monotonic()
    fut = pool.submit(
        client.get,
        "/_db/live",
        params={"cursor": cursor, "wait": "20"},
        headers=_auth(token),
    )
    pool.shutdown(wait=False)
    end = time.monotonic() + 5
    while viewlimits.live_holds() != 1 and time.monotonic() < end:
        time.sleep(0.02)
    assert viewlimits.live_holds() == 1
    # withdraw by a bare update, so the token row stays live and only the per-poll check ends it
    with db.connect() as conn:
        conn.execute("update page_link set withdrawn_at = %s", (datetime.now(UTC),))
    got = fut.result(timeout=10)
    assert got.status_code == 401
    assert time.monotonic() - started < 10
    assert viewlimits.live_holds() == 0


# THE LINK'S VIEW OF THE PAGE (`content._serve`, a pass with a `link_ref`)
FRAMED = {"sec-fetch-dest": "iframe"}
LINK_HOST = "link.example.net"


def _serve(db, pg, client, ref):
    return client.get(f"/p/{frame_pass.mint(db, pg.id, link_ref=ref)}/", headers=FRAMED)


def _config(html):
    import json
    import re

    found = re.search(r"\}\)\((\{.*?\})\);</script>", html)
    assert found, html
    return json.loads(found.group(1))


def test_a_link_pass_serves_with_the_link_origin_and_a_link_token(db, pg, client):
    ref = _contributor(db, pg)
    with settings.override(link_host=LINK_HOST):
        got = _serve(db, pg, client, ref)
    assert got.status_code == 200
    csp = got.headers["content-security-policy"]
    assert csp.endswith(f"frame-ancestors https://{LINK_HOST}")
    assert settings.current().gallery_origin not in csp
    cfg = _config(got.text)
    assert cfg["g"] == f"https://{LINK_HOST}"
    assert cfg["user"] == {"id": None, "owner": False, "write": True}
    seen = viewtoken.check(db, cfg["t"], pg.id)
    assert seen is not None and seen.link_ref == ref and seen.self_id is None
    assert "artifact-viewer" not in got.text  # no viewer report
    assert "artifact-theme" not in got.text


def test_a_share_links_view_cannot_write_and_nor_can_a_link_with_no_writable_rule(
    db, client
):
    ro = store.publish(
        db,
        "seat",
        "ro",
        PAGE,
        db_rules={"rules": [{"path": "", "read": "view", "write": "admin"}]},
        agents_can_read=False,
    )
    share = _share(db, ro)
    contributor = _contributor(db, ro)
    minted = {r: _mint(db, ro, r) for r in (share, contributor)}
    assert [m.write for m in minted.values()] == [False, False]
    assert minted[contributor].level == "interact"
    client.headers.update({"host": f"{ro.id}.tenfourty.com"})
    with settings.override(link_host=LINK_HOST):
        got = _serve(db, ro, client, share)
    assert _config(got.text)["user"]["write"] is False


def test_a_link_withdrawn_after_its_pass_was_minted_serves_the_expired_page(
    db, pg, client
):
    ref = _contributor(db, pg)
    given = frame_pass.mint(db, pg.id, link_ref=ref)
    links.withdraw(db, pg.id, ref.removeprefix("link:"), "jeremy")
    with settings.override(link_host=LINK_HOST):
        got = client.get(f"/p/{given}/", headers=FRAMED)
    assert got.status_code == 403
    assert "artifact-expired" in got.text
    assert (
        f"frame-ancestors https://{LINK_HOST}" in got.headers["content-security-policy"]
    )
    assert "x</body>" not in got.text
    assert _rows(db, "select count(*) from view_token") == [(0,)]


def test_with_the_link_host_unset_a_link_pass_is_refused(db, pg, client):
    ref = _contributor(db, pg)
    assert settings.current().link_host == ""
    got = _serve(db, pg, client, ref)
    assert got.status_code == 403
    assert "x</body>" not in got.text
    assert _rows(db, "select count(*) from view_token") == [(0,)]
