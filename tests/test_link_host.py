"""The link host (live pages slice 4, step 3): its start-up checks, the router sending it to
`linkview`, the constant page and its headers, `/l.js`, `POST /l/{id}/pass` and every one of its
404s, the redirect from `/s/<token>/`, and a withdrawn link refusing the next pass."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from ream import frame_pass, hosts, links, settings, store, viewlimits, viewtoken
from ream.app import create_app

LINK = "live.tenfourty.com"
PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
FRAMED = {"sec-fetch-dest": "iframe"}


@pytest.fixture(autouse=True)
def _limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture()
def pg(db):
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


@pytest.fixture()
def app(db):
    with settings.override(link_host=LINK):
        yield TestClient(create_app(db), follow_redirects=False)


def _post_pass(app, page_id, token, host=LINK):
    headers = {"host": host}
    if token is not None:
        headers["x-ream-link"] = token
    return app.post(f"/l/{page_id}/pass", headers=headers)


# START-UP CHECKS


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({"link_host": "live.tenfourty.com"}, None),
        ({"link_host": "Live.Tenfourty.Com."}, None),
        ({"link_host": "https://live.tenfourty.com"}, "must be a host name"),
        ({"link_host": "live.tenfourty.com/x"}, "must be a host name"),
        ({"link_host": "live.tenfourty.com:8443"}, "must be a host name"),
        ({"link_host": "not a host"}, "must be a host name"),
        ({"link_host": "artifacts.tenfourty.site"}, "REAM_GALLERY_ORIGIN"),
        ({"api_host": "api.x.example", "link_host": "api.x.example"}, "REAM_API_HOST"),
        (
            {"former_host": "old.x.example", "link_host": "OLD.x.example."},
            "REAM_FORMER_HOST",
        ),
        ({"link_host": "tenfourty.com"}, "content host"),
        (
            {"partner_inbound_host": "Hook.x.example", "link_host": "hook.x.example."},
            "REAM_PARTNER_INBOUND_HOST",
        ),
        ({"link_host": "abcdefghijklmnopqrstuvwxyz.tenfourty.com"}, "page origin"),
        ({"link_host": "abcdefghijklmnopqrstuvwxy7.tenfourty.com"}, "page origin"),
        # 27 characters, or one outside the id alphabet, is not a page origin
        ({"link_host": "abcdefghijklmnopqrstuvwxyz2.tenfourty.com"}, None),
        ({"link_host": "abcdefghijklmnopqrstuvwxy1.tenfourty.com"}, None),
    ],
)
def test_link_host_is_checked_at_start(values, problem):
    with settings.override(**values) as current:
        found = [p for p in current.problems() if "REAM_LINK_HOST" in p]
    if problem is None:
        assert found == []
    else:
        assert len(found) == 1 and problem in found[0], found


def test_unset_there_is_no_link_host(app):
    with settings.override(link_host=""):
        assert not hosts.is_link("live.tenfourty.com")
        assert app.get("/l.js", headers={"host": LINK}).status_code == 404


# ROUTING


def test_the_live_name_under_the_content_domain_is_never_a_page_origin():
    assert hosts.artifact_id("live.tenfourty.com") is None
    with settings.override(link_host=LINK):
        assert hosts.is_link(hosts.normalise("LIVE.tenfourty.com:443"))
        assert not hosts.is_link(hosts.normalise("other.tenfourty.com"))


def test_the_link_host_reaches_linkview_and_only_it(app, pg):
    assert app.get("/l.js", headers={"host": LINK}).status_code == 200
    for path in ("/", "/healthz", "/api/v1/me", "/signin", f"/a/{pg.id}", "/mcp"):
        got = app.get(path, headers={"host": LINK})
        assert got.status_code == 404, path
    # the gallery host does not serve the link app
    assert (
        app.get("/l.js", headers={"host": "artifacts.tenfourty.site"}).status_code
        == 404
    )
    assert app.get("/l.js", headers={"host": "other.tenfourty.com"}).status_code == 404


def test_no_cookie_is_set_on_any_link_host_answer(app, pg, db):
    token = store.start_sharing(db, pg.id)
    for got in (
        app.get(f"/l/{pg.id}", headers={"host": LINK}),
        app.get("/l.js", headers={"host": LINK}),
        _post_pass(app, pg.id, token),
        _post_pass(app, pg.id, "x" * 30),
    ):
        assert "set-cookie" not in got.headers


# THE PAGE AND THE SCRIPT


def test_the_page_holds_no_secret_and_loads_only_its_script(app, pg):
    got = app.get(f"/l/{pg.id}", headers={"host": LINK})
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("text/html")
    assert re.findall(r"<script[^>]*>", got.text) == ['<script src="/l.js">']
    assert "</script>" in got.text and "<script>" not in got.text
    assert pg.id not in got.text  # the body is the same for every id
    csp = got.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert "connect-src 'self'" in csp
    assert f"frame-src https://{pg.id}.tenfourty.com;" in csp
    assert csp.endswith("frame-ancestors 'none'")
    assert got.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in got.headers["x-robots-tag"]
    assert got.headers["cache-control"] == "no-store"
    assert got.headers["x-content-type-options"] == "nosniff"


def test_the_page_body_is_the_same_for_any_id(app):
    a = app.get(f"/l/{'a' * 26}", headers={"host": LINK})
    b = app.get(f"/l/{'b' * 26}", headers={"host": LINK})
    assert a.text == b.text and a.status_code == 200
    assert "a" * 26 not in a.headers["content-security-policy"].replace(
        f"{'a' * 26}.tenfourty.com", ""
    )


@pytest.mark.parametrize("bad", ["short", "A" * 26, "a" * 27, "1" * 26])
def test_an_id_outside_the_alphabet_is_a_404(app, bad):
    assert app.get(f"/l/{bad}", headers={"host": LINK}).status_code == 404


def test_the_script_reads_clears_and_creates(app):
    got = app.get("/l.js", headers={"host": LINK})
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("text/javascript")
    js = got.text
    assert js.index("location.hash") < js.index("history.replaceState")
    assert 'var h={"X-Ream-Link":token}' in js and "localStorage" not in js
    assert 'createElement("iframe")' in js
    assert 'referrerpolicy","no-referrer"' in js
    sandbox = re.search(r'"sandbox","([^"]*)"', js).group(1).split()
    assert "allow-scripts" in sandbox and "allow-same-origin" in sandbox
    assert not [w for w in sandbox if "top-navigation" in w]
    assert "eval(" not in js and "innerHTML" not in js
    for message in ("artifact-view-renew", "artifact-view-pass", "artifact-db-write"):
        assert message in js
    assert "e.source!==iframe.contentWindow||e.origin!==origin" in js
    assert 'level!=="interact"' in js  # a share link answers writes 403 here


# POST /l/{id}/pass


def test_a_share_token_gets_a_frame_and_a_view_level(app, pg, db):
    token = store.start_sharing(db, pg.id)
    got = _post_pass(app, pg.id, token)
    assert got.status_code == 200
    body = got.json()
    assert body["level"] == "view"
    assert body["frame"] == f"https://{pg.id}.tenfourty.com/p/{body['pass']}/"
    spent = frame_pass.spend(db, body["pass"], pg.id)
    assert spent is not None and spent.link_ref == links.share_ref(token)
    assert spent.person is None
    assert got.headers["cache-control"] == "no-store"
    assert "x-ream-link" not in got.text.lower()


def test_a_contributor_token_gets_interact(app, pg, db):
    link_id, token = links.mint(db, pg.id, "room", "jeremy")
    body = _post_pass(app, pg.id, token).json()
    assert body["level"] == "interact"
    spent = frame_pass.spend(db, body["pass"], pg.id)
    assert spent.link_ref == f"link:{link_id}"
    minted = viewtoken.mint_from_link_pass(
        db, frame_pass.spend(db, _post_pass(app, pg.id, token).json()["pass"], pg.id)
    )
    assert minted is not None and minted.write is True


def test_a_pass_counts_an_external_view_within_the_anonymous_window(app, pg, db):
    token = store.start_sharing(db, pg.id)
    _post_pass(app, pg.id, token)
    _post_pass(app, pg.id, token)
    assert _rows(db, "select kind, views from page_view_day") == [("external", 1)]


def _same_404(got):
    assert got.status_code == 404
    return got.json(), {k: v for k, v in got.headers.items() if k != "content-length"}


def test_every_failure_is_the_same_404(app, pg, db):
    share = store.start_sharing(db, pg.id)
    link_id, token = links.mint(db, pg.id, "room", "jeremy")
    other = store.publish(db, "seat", "o", PAGE, db_rules=RULES, agents_can_read=False)
    other_share = store.start_sharing(db, other.id)
    plain = store.publish(db, "seat", "plain", PAGE)
    plain_share = store.start_sharing(db, plain.id)
    binned = store.publish(
        db, "seat", "binned", PAGE, db_rules=RULES, agents_can_read=False
    )
    binned_share = store.start_sharing(db, binned.id)
    store.set_deleted(db, binned.id, True, agent=None)
    links.withdraw(db, pg.id, link_id, "jeremy")
    cases = [
        _post_pass(app, pg.id, None),  # no header
        _post_pass(app, pg.id, ""),
        _post_pass(app, pg.id, "x" * 200),  # too long
        _post_pass(app, pg.id, "wrong-token-wrong-token"),
        _post_pass(app, pg.id, other_share),  # another page's share token
        _post_pass(app, pg.id, token),  # withdrawn
        _post_pass(app, "a" * 26, share),  # no such page
        _post_pass(app, "not-an-id", share),
        _post_pass(app, plain.id, plain_share),  # no declaration
        _post_pass(app, binned.id, binned_share),  # binned
    ]
    seen = {repr(_same_404(c)) for c in cases}
    assert len(seen) == 1, seen
    assert _rows(db, "select count(*) from frame_pass") == [(0,)]


def _rows(db, sql, params=()):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def test_a_share_link_stopped_then_restarted_refuses_the_old_token(app, pg, db):
    old = store.start_sharing(db, pg.id)
    assert _post_pass(app, pg.id, old).status_code == 200
    store.stop_sharing(db, pg.id)
    assert _post_pass(app, pg.id, old).status_code == 404
    new = store.start_sharing(db, pg.id)
    assert new != old
    assert _post_pass(app, pg.id, old).status_code == 404
    assert _post_pass(app, pg.id, new).status_code == 200


def test_withdrawal_then_refusal(app, pg, db):
    link_id, token = links.mint(db, pg.id, "room", "jeremy")
    first = _post_pass(app, pg.id, token).json()["pass"]
    assert _post_pass(app, pg.id, token).status_code == 200
    assert links.withdraw(db, pg.id, link_id, "jeremy")
    assert _post_pass(app, pg.id, token).status_code == 404
    # a pass minted before the withdrawal is refused when spent for a token
    spent = frame_pass.spend(db, first, pg.id)
    assert viewtoken.mint_from_link_pass(db, spent) is None


def test_the_pass_budget_is_one_per_link_and_a_429_mints_nothing(app, pg, db):
    token = store.start_sharing(db, pg.id)
    codes = [_post_pass(app, pg.id, token).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    last = _post_pass(app, pg.id, token)
    assert last.status_code == 429 and int(last.headers["retry-after"]) >= 1
    assert _rows(db, "select count(*) from frame_pass") == [(60,)]


# THE REDIRECT FROM /s/<token>/ ON THE CONTENT ORIGIN


def _content(app, pg):
    return {"host": f"{pg.id}.tenfourty.com"}


def test_a_share_link_of_a_live_page_goes_to_the_link_host(app, pg, db):
    token = store.start_sharing(db, pg.id)
    got = app.get(f"/s/{token}/", headers=_content(app, pg))
    assert got.status_code == 303
    assert got.headers["location"] == f"https://{LINK}/l/{pg.id}#{token}"
    assert got.headers["referrer-policy"] == "no-referrer"
    assert got.headers["cache-control"] == "no-store"


def test_a_wrong_share_token_is_still_the_plain_404(app, pg, db):
    store.start_sharing(db, pg.id)
    got = app.get("/s/nope/", headers=_content(app, pg))
    assert got.status_code == 404 and "location" not in got.headers


def test_with_no_link_host_or_no_declaration_the_inert_copy_is_served(db, pg):
    token = store.start_sharing(db, pg.id)
    plain = store.publish(db, "seat", "plain", PAGE)
    plain_token = store.start_sharing(db, plain.id)
    bare = TestClient(create_app(db), follow_redirects=False)
    got = bare.get(f"/s/{token}/", headers={"host": f"{pg.id}.tenfourty.com"})
    assert got.status_code == 200 and "x</body>" in got.text
    with settings.override(link_host=LINK):
        got = bare.get(
            f"/s/{plain_token}/", headers={"host": f"{plain.id}.tenfourty.com"}
        )
    assert got.status_code == 200 and "x</body>" in got.text


# REVIEW FIXES


def test_the_link_page_severs_the_opener_of_a_popup(app, pg):
    got = app.get(f"/l/{pg.id}", headers={"host": LINK})
    assert got.headers["cross-origin-opener-policy"] == "same-origin"


def test_one_link_origin_function_normalises_the_host():
    from ream import content, linkview

    with settings.override(link_host="Live.Example."):
        assert content.link_origin() == linkview.link_origin() == "https://live.example"
    with settings.override(link_host=""):
        assert content.link_origin() is None


def test_the_link_app_answers_404_for_any_other_path(app, pg):
    ok = {f"/l/{pg.id}", "/l.js", f"/l/{pg.id}/pass", f"/l/{pg.id}/db/batch"}
    for path in (
        "/",
        "/healthz",
        "/signin",
        "/api/v1/pages",
        "/mcp",
        "/favicon.svg",
        "/l",
        "/l/",
        f"/l/{pg.id}/x",
        f"/l/{pg.id}/db",
        f"/l/{pg.id}/db/batch/x",
        "/l.js/x",
        "/static/l.js",
    ):
        assert path not in ok
        for method in ("get", "post"):
            got = getattr(app, method)(path, headers={"host": LINK})
            assert got.status_code == 404, (method, path, got.status_code)


def test_a_renewal_pass_counts_no_view(app, pg, db):
    token = store.start_sharing(db, pg.id)
    headers = {"host": LINK, "x-ream-link": token, "x-ream-renew": "1"}
    assert app.post(f"/l/{pg.id}/pass", headers=headers).status_code == 200
    assert _rows(db, "select kind, views from page_view_day") == []
    _post_pass(app, pg.id, token)
    assert _rows(db, "select kind, views from page_view_day") == [("external", 1)]


def test_failed_credential_checks_are_limited_per_client_address(app, pg, db):
    token = store.start_sharing(db, pg.id)
    for _ in range(viewlimits.FAILED_PASSES_PER_MINUTE):
        assert _post_pass(app, pg.id, "x" * 24).status_code == 404
    over = _post_pass(app, pg.id, "x" * 24)
    assert over.status_code == 429 and "retry-after" in over.headers
    # a good link from the same address still works: only failures are limited, so one guesser
    # behind a shared address (a room's NAT, or no trusted IP header) cannot lock out live links
    assert _post_pass(app, pg.id, token).status_code == 200
    # another address is unaffected, through the trusted header
    with settings.override(trusted_ip_header="X-Real-IP"):
        good = app.post(
            f"/l/{pg.id}/pass",
            headers={"host": LINK, "x-ream-link": token, "x-real-ip": "203.0.113.9"},
        )
        assert good.status_code == 200


def test_successes_are_not_counted_as_failures(app, pg, db):
    token = store.start_sharing(db, pg.id)
    for _ in range(viewlimits.FAILED_PASSES_PER_MINUTE + 5):
        got = _post_pass(app, pg.id, token)
        assert got.status_code in (200, 429)
    assert viewlimits.failed_wait("testclient") == 0.0
