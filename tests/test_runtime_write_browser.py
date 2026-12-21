"""Live pages slice 3, step 5, in a REAL browser: a write from the page's runtime goes
frame -> gallery relay -> `POST /a/{id}/db/batch` -> back to the frame. A `set` shows at once
(pending) and survives the round trip; a refused write (a `level` refusal) rolls back and rejects
`invalid_argument`; and another frame posting `artifact-db-write` to the gallery is ignored.

Set up as `test_runtime_browser.py` is (the owner's gallery with no sign-in, every host routed to
one live server). Polling is `frame.evaluate`, never `wait_for_function` (the frame's CSP blocks
eval), and every wait is `pg.wait_for_timeout`, never `time.sleep` (the routes only run while the
test calls into Playwright). Needs the system's headless browser; without one it skips, except
where REAM_REQUIRE_BROWSER=1 (CI) makes a missing browser fail the run at start.
"""

import json

import pytest
from test_client import _LiveServer
from test_runtime_browser import (  # noqa: F401  (browser is a fixture)
    CONTENT_DOMAIN,
    GALLERY,
    _open,
    browser,
    write,
)

from ream import events, pagedb, store, thumbs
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

# the owner writes at admin: the whole tree is writable but `locked`, which needs the owner
RULES = {
    "rules": [
        {"path": "", "read": "view", "write": "admin"},
        {"path": "locked", "read": "view", "write": "owner"},
    ]
}
PAGE = """<!doctype html><html><head><title>W</title></head><body>
<p id="out">waiting</p>
<script>
window.runtime.use("db").then(function (db) {
  window.__db = db;
  db.doc("notes/a").onSnapshot(function (s) {
    document.getElementById("out").textContent =
      (s.exists ? s.data().text : "missing") + (s.metadata.hasPendingWrites ? "~" : "");
  });
});
</script></body></html>"""
BATCHES = "/db/batch"


@pytest.fixture()
def served(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", CONTENT_DOMAIN)
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", GALLERY)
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


def _text(frame):
    return frame.evaluate("document.getElementById('out').textContent")


def _poll(pg, frame, expr, want, ms=15000):
    """Poll `expr` in the frame until it equals `want`."""
    waited = 0
    got = None
    while waited < ms:
        got = frame.evaluate(expr)
        if got == want:
            return
        pg.wait_for_timeout(100)
        waited += 100
    raise AssertionError(f"{expr} never became {want!r} (last {got!r})")


def _batches(seen, page):
    return [s for s in seen if s == ("POST", f"/a/{page.id}{BATCHES}")]


def test_another_frame_posting_a_write_to_the_gallery_is_ignored(db, served, browser):
    live, page = served
    pg, frame, seen = _open(browser, live, page)
    forged = {
        "type": "artifact-db-write",
        "id": "1",
        "key": "k" * 24,
        "ops": [{"op": "set", "path": "notes/a", "data": {"text": "evil"}}],
    }
    # a same-origin child window of the gallery page is not the page's frame
    pg.evaluate(
        "(m) => { const f = document.createElement('iframe'); document.body.appendChild(f);"
        " f.contentWindow.eval('parent.postMessage(' + JSON.stringify(m) + ', \"*\")'); }",
        forged,
    )
    pg.wait_for_timeout(1500)
    assert _batches(seen, page) == [], "the gallery relayed another window's write"
    have = pagedb.get(db, "seat", page.id, "notes/a", None)
    assert have["data"] == {"text": "first"}
    # the control: the page's own frame is relayed, so the check above could have seen a relay
    frame.evaluate("window.__db.doc('notes/a').set({text: 'mine'}); 0")
    _poll(pg, frame, "document.getElementById('out').textContent", "mine")
    pg.wait_for_timeout(500)
    assert len(_batches(seen, page)) == 1


def test_a_set_from_the_page_shows_at_once_and_survives_the_round_trip(
    db, served, browser
):
    live, page = served
    pg, frame, seen = _open(browser, live, page)
    # the listener's own redraw is synchronous: read it in the same evaluate as the call
    right_away = frame.evaluate(
        "(() => { window.__p = window.__db.doc('notes/a').set({text: 'mine'}).then("
        "() => 'ok', (e) => e.code);"
        " return document.getElementById('out').textContent; })()"
    )
    assert right_away == "mine~", "the write was not shown as pending at once"
    _poll(pg, frame, "document.getElementById('out').textContent", "mine")
    assert frame.evaluate("window.__p") == "ok"
    assert len(_batches(seen, page)) == 1
    have = pagedb.get(db, "seat", page.id, "notes/a", None)
    assert have["data"] == {"text": "mine"} and have["version"] == 2
    # a second write follows the first one's version, with no conflict
    ok = frame.evaluate(
        "window.__db.doc('notes/a').set({text: 'again'}).then(() => 'ok', (e) => e.code)"
    )
    assert ok == "ok"
    assert pagedb.get(db, "seat", page.id, "notes/a", None)["data"] == {"text": "again"}


def test_a_refused_write_rolls_back_and_rejects_invalid_argument(db, served, browser):
    live, page = served
    pg, frame, _seen = _open(browser, live, page)
    frame.evaluate(
        "(() => { window.__seen = []; window.__r = null;"
        " window.__db.doc('locked/x').onSnapshot((s) => window.__seen.push("
        "[s.exists, s.metadata.hasPendingWrites]));"
        " return 0; })()"
    )
    pg.wait_for_timeout(500)
    frame.evaluate(
        "(() => { window.__db.doc('locked/x').set({a: 1}).then("
        "() => { window.__r = 'ok'; },"
        " (e) => { window.__r = e.code + '/' + e.reason; }); return 0; })()"
    )
    _poll(pg, frame, "window.__r", "invalid_argument/level")
    pg.wait_for_timeout(500)
    states = json.loads(frame.evaluate("JSON.stringify(window.__seen)"))
    assert [True, True] in states, "the write was never shown as pending"
    assert states[-1] == [False, False], "the refused write was not rolled back"
    assert pagedb.get(db, "seat", page.id, "locked/x", None) is None
