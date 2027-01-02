"""Live pages slice 4 in a REAL browser: a live board opened through a link follows live, and stops
when the link is withdrawn.

Set up as `test_runtime_write_browser.py` is (every host routed to one live server), with the link
host `live.tenfourty.site` set. The room screen opens `/s/<token>/` on the page's own origin, which
sends it to `https://live.tenfourty.site/l/<id>#<token>`; `/l.js` clears the fragment, asks for a
pass, and builds the frame itself. Polling is `frame.evaluate`, never `wait_for_function` (the
frame's CSP blocks eval), and every wait is `pg.wait_for_timeout`, never `time.sleep`. Needs the
system's headless browser; without one it skips, except where REAM_REQUIRE_BROWSER=1 (CI) makes a
missing browser fail the run at start.
"""

import re
import urllib.error
import urllib.request

import pytest
from test_client import _LiveServer
from test_runtime_browser import (  # noqa: F401  (browser is a fixture)
    CONTENT_DOMAIN,
    GALLERY,
    _NoRedirect,
    _route,
    _wait_text,
    browser,
    write,
)

from ream import events, store, thumbs
from ream.app import create_app

pytestmark = [
    pytest.mark.skipif(
        not thumbs.available(),
        reason="no headless browser: set REAM_BROWSER to a chrome binary, or put "
        "chromium on PATH; these browser tests do NOT run without one",
    ),
    pytest.mark.slow(
        reason="a real browser against a live server: seconds, not milliseconds"
    ),
]

LINK_HOST = f"live.{CONTENT_DOMAIN}"
RULES = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
PAGE = """<!doctype html><html><head><title>Board</title></head><body>
<p id="out">waiting</p>
<script>
window.runtime.use("db").then(function (db) {
  window.__db = db;
  db.doc("notes/a").onSnapshot(function (s) {
    document.getElementById("out").textContent = s.exists ? s.data().text : "missing";
  });
});
</script></body></html>"""


@pytest.fixture()
def served(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", CONTENT_DOMAIN)
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", GALLERY)
    monkeypatch.setenv("REAM_LINK_HOST", LINK_HOST)
    server = _LiveServer(create_app(db))
    live = server.start()
    page = store.publish(
        db, "seat", "Board", PAGE, db_rules=RULES, agents_can_read=False
    )
    write(db, page, "first")
    try:
        yield live, page
    finally:
        events.begin_shutdown()
        try:
            server.stop()
        finally:
            events.clear_shutdown()


def _screen(browser, live, page, token, want="first"):
    """A room screen: opens the share link on the page's origin and waits for the live frame."""
    ctx = browser.new_context(viewport={"width": 1000, "height": 800})
    seen: list[tuple[str, str]] = []
    ctx.route(re.compile(r"^https://[^/]+\.tenfourty\.site/"), _route(live, seen))
    pg = ctx.new_page()
    # The `/s/` redirect, asked of the server directly: a 303 fulfilled through Playwright's route
    # is not followed by the browser for a navigation (net::ERR_NAME_NOT_RESOLVED in CI), so the
    # screen opens the address the 303 names, as a browser would.
    req = urllib.request.Request(  # noqa: S310
        f"{live}/s/{token}/", headers={"host": f"{page.id}.{CONTENT_DOMAIN}"}
    )
    try:
        urllib.request.build_opener(_NoRedirect).open(req, timeout=15)
        raise AssertionError("the share address did not redirect")
    except urllib.error.HTTPError as err:
        assert err.code == 303, err.code
        where = err.headers["location"]
    assert where == f"https://{LINK_HOST}/l/{page.id}#{token}", where
    pg.goto(where)
    frame = None
    waited = 0
    while frame is None and waited < 15000:
        frame = next(
            (f for f in pg.frames if f.url.startswith(f"https://{page.id}.")), None
        )
        pg.wait_for_timeout(100)
        waited += 100
    assert frame is not None, "the page's frame never appeared"
    _wait_text(pg, frame, want, 15000)
    return pg, frame, seen


def test_a_board_opened_by_a_share_link_follows_live_then_stops_when_withdrawn(
    db, served, browser
):
    live, page = served
    token = store.start_sharing(db, page.id)
    pg, frame, seen = _screen(browser, live, page, token)

    # the address is the link host's, and the token is gone from it
    assert pg.url == f"https://{LINK_HOST}/l/{page.id}"
    assert token not in pg.url
    # the frame is the page's own origin, built by the script with the tight sandbox
    sandbox = pg.evaluate("document.querySelector('iframe').getAttribute('sandbox')")
    assert "allow-top-navigation" not in sandbox
    assert (
        pg.evaluate("document.querySelector('iframe').getAttribute('referrerpolicy')")
        == "no-referrer"
    )

    # a change made elsewhere reaches the open screen without a reload
    write(db, page, "second")
    _wait_text(pg, frame, "second", 15000)

    # the part after # is the secret here: the page never sees it, nor anything put there later
    assert frame.evaluate("location.hash") == ""
    pg.evaluate("location.hash = '#tab/one'")
    write(db, page, "moved")
    _wait_text(pg, frame, "moved", 15000)
    assert "#" not in frame.url and frame.evaluate("location.hash") == ""
    write(db, page, "second")
    _wait_text(pg, frame, "second", 15000)

    # a share link never writes: refused in the frame's own relay, nothing sent to the host
    frame.evaluate(
        "window.__p = window.__db.doc('notes/a').set({text: 'mine'})"
        ".then(() => 'ok', (e) => e.code); 0"
    )
    refused = frame.evaluate("window.__p")  # a promise: Playwright waits for it
    assert refused not in (None, "ok"), refused
    assert not [s for s in seen if s == ("POST", f"/l/{page.id}/db/batch")]
    _wait_text(pg, frame, "second", 15000)

    # withdrawn: the next change never arrives
    store.stop_sharing(db, page.id)
    pg.wait_for_timeout(500)
    write(db, page, "third")
    pg.wait_for_timeout(4000)
    assert frame.evaluate("document.getElementById('out').textContent") != "third"


def test_a_contributor_link_writes_to_a_second_screen_then_fails_when_withdrawn(
    db, served, browser
):
    from ream import links, pagedb

    live, page = served
    link_id, token = links.mint(db, page.id, "room", "jeremy")
    # the contributor's address is the link host's directly (a share link starts at `/s/`)
    ctx = browser.new_context(viewport={"width": 1000, "height": 800})
    seen: list[tuple[str, str]] = []
    ctx.route(re.compile(r"^https://[^/]+\.tenfourty\.site/"), _route(live, seen))
    screens = []
    for _ in range(2):
        pg = ctx.new_page()
        pg.goto(f"https://{LINK_HOST}/l/{page.id}#{token}")
        frame, waited = None, 0
        while frame is None and waited < 15000:
            frame = next(
                (f for f in pg.frames if f.url.startswith(f"https://{page.id}.")), None
            )
            pg.wait_for_timeout(100)
            waited += 100
        assert frame is not None, "the page's frame never appeared"
        _wait_text(pg, frame, "first", 15000)
        screens.append((pg, frame))
    (_a_pg, a_frame), (b_pg, b_frame) = screens

    # the first screen writes through the relay; the second sees it live
    a_frame.evaluate(
        "window.__p = window.__db.doc('notes/a').set({text: 'hidden'})"
        ".then(() => 'ok', (e) => e.code); 0"
    )
    assert a_frame.evaluate("window.__p") == "ok"
    _wait_text(b_pg, b_frame, "hidden", 15000)
    have = pagedb.get(db, "seat", page.id, "notes/a", None)
    assert have["data"] == {"text": "hidden"}
    assert have["updated_by"] == f"link:{link_id}"
    assert len([s for s in seen if s == ("POST", f"/l/{page.id}/db/batch")]) == 1

    # withdrawn: the next write fails, and nothing is stored
    assert links.withdraw(db, page.id, link_id, "jeremy")
    a_frame.evaluate(
        "window.__q = window.__db.doc('notes/a').set({text: 'again'})"
        ".then(() => 'ok', (e) => e.code); 0"
    )
    failed = a_frame.evaluate("window.__q")
    assert failed not in (None, "ok"), failed
    assert pagedb.get(db, "seat", page.id, "notes/a", None)["data"] == {
        "text": "hidden"
    }
