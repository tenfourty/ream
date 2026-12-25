"""Live pages slice 2, step 5 and 6, in a REAL browser: a page's `runtime.use("db").onSnapshot`
redraws when an agent writes (`pagedb.apply`), with no reload and no new page version; a hidden
tab holds no read and a visible one resumes it; and a revoked view token is renewed through
postMessage (frame -> gallery -> frame) without a reload.

The gallery runs with no sign-in (the owner's gallery), the page is framed by the real gallery
page, and every host is routed to one live server with its own Host header (as
`test_browser_session_cookie.py` does). The held read's wait is cut to one second in the router,
because the router's handler serves one request at a time.

Needs the system's headless browser; without one it skips, except where REAM_REQUIRE_BROWSER=1
(CI) makes a missing browser fail the run at start (tests/conftest.py).
"""

import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import pytest
from playwright import sync_api
from test_client import _LiveServer

from ream import events, pagedb, store, thumbs, viewtoken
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

GALLERY_HOST = "gallery.tenfourty.site"
GALLERY = f"https://{GALLERY_HOST}"
CONTENT_DOMAIN = "tenfourty.site"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
PAGE = """<!doctype html><html><head><title>B</title></head><body>
<p id="out">waiting</p>
<script>
window.__loaded = 1;
window.runtime.use("db").then(function (db) {
  db.doc("notes/a").onSnapshot(function (s) {
    document.getElementById("out").textContent = s.exists ? s.data().text : "missing";
  });
});
</script></body></html>"""


def write(db, page, text):
    # An op on an existing document needs the version read; omitted means "must not exist".
    have = pagedb.get(db, "seat", page.id, "notes/a", None)
    op = {"op": "set", "path": "notes/a", "data": {"text": text}}
    if have is not None:
        op["if_version"] = have["version"]
    ops = pagedb.check_ops([op])
    pagedb.apply(db, None, "seat", page.id, ops, None)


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


@pytest.fixture()
def browser():
    # A file that borrows this fixture and not this file's `pytestmark` still skips.
    if thumbs.browser_path() is None:
        pytest.skip("no headless browser: see this file's pytestmark")
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(
            executable_path=thumbs.browser_path(),
            args=["--no-sandbox"] if os.geteuid() == 0 else [],
        )
        try:
            yield b
        finally:
            b.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _route(live, seen):
    """Serve `https://<host>/...` from the live server with that Host; record (method, path)."""
    opener = urllib.request.build_opener(_NoRedirect)

    def handle(route):
        req = route.request
        url = urlsplit(req.url)
        host = url.hostname
        path = url.path
        # The gallery page's own held reads say nothing here and would hold the handler.
        if not path.startswith("/_db/") and path.endswith(
            ("/current", "/comments-live", "/live")
        ):
            route.abort()
            return
        seen.append((req.method, path))
        query = url.query
        if path == "/_db/live":
            query = re.sub(r"wait=\d+", "wait=1", query)
        headers = {k: v for k, v in req.all_headers().items() if not k.startswith(":")}
        headers["host"] = host
        if req.resource_type == "document" and host != GALLERY_HOST:
            headers["sec-fetch-dest"] = (
                "iframe"  # added by the network stack, absent here
            )
        if req.method == "POST" and host == GALLERY_HOST:
            headers["sec-fetch-site"] = "same-origin"  # the same
        data = req.post_data_buffer
        fwd = urllib.request.Request(  # noqa: S310
            live + path + (f"?{query}" if query else ""),
            data=data,
            headers=headers,
            method=req.method,
        )
        try:
            got = opener.open(fwd, timeout=15)
        except urllib.error.HTTPError as err:
            got = err
        with got:
            status = getattr(got, "status", None) or got.code
            out = {k: v for k, v in got.headers.items()}
            route.fulfill(status=status, headers=out, body=got.read())

    return handle


def _wait_text(pg, frame, text, timeout_ms):
    """Poll the frame's #out by `frame.evaluate` (a DevTools call the page's CSP does not govern).
    `wait_for_function` re-evaluates its predicate inside the page with eval, which the frame's CSP
    (no 'unsafe-eval') refuses once the first check is false."""
    deadline = time.time() + timeout_ms / 1000
    got = None
    while time.time() < deadline:
        got = frame.evaluate("document.getElementById('out').textContent")
        if got == text:
            return
        pg.wait_for_timeout(100)
    raise AssertionError(f"#out never became {text!r} (last {got!r})")


def _open(browser, live, page):
    ctx = browser.new_context(viewport={"width": 1000, "height": 800})
    seen: list[tuple[str, str]] = []
    ctx.route(re.compile(r"^https://[^/]+\.tenfourty\.site/"), _route(live, seen))
    pg = ctx.new_page()
    pg.goto(f"{GALLERY}/a/{page.id}")
    deadline = time.time() + 15
    frame = None
    while frame is None and time.time() < deadline:
        frame = next(
            (f for f in pg.frames if f.url.startswith(f"https://{page.id}.")), None
        )
        time.sleep(0.1)
    assert frame is not None, "the page's frame never appeared"
    _wait_text(pg, frame, "first", 15000)
    return pg, frame, seen


def _lives(seen):
    return [s for s in seen if s == ("GET", "/_db/live")]


def versions(db, page):
    with db.connect() as conn:
        return conn.execute(
            "select count(*) from version where artifact_id = %s", (page.id,)
        ).fetchone()[0]


def test_a_snapshot_listener_redraws_after_an_agent_write(db, served, browser):
    live, page = served
    pg_, frame, _seen = _open(browser, live, page)
    before = versions(db, page)
    write(db, page, "second")
    _wait_text(pg_, frame, "second", 15000)
    assert frame.evaluate("window.__loaded") == 1, "the frame was reloaded"
    assert versions(db, page) == before, "a data write made a page version"


def test_a_hidden_tab_holds_no_read_and_a_visible_one_resumes_it(db, served, browser):
    live, page = served
    pg, frame, seen = _open(browser, live, page)
    # Playwright's sync route handlers (which fill `seen`) run only while the test calls into it:
    # time.sleep would starve them, so every wait here is pg.wait_for_timeout.
    deadline = time.time() + 10
    while not _lives(seen) and time.time() < deadline:
        pg.wait_for_timeout(100)
    assert _lives(seen), "no held read while visible"
    hide = (
        "Object.defineProperty(document,'hidden',{configurable:true,get:()=>HIDDEN});"
        "document.dispatchEvent(new Event('visibilitychange'))"
    )
    frame.evaluate(hide.replace("HIDDEN", "true"))
    pg.wait_for_timeout(
        2500
    )  # a read already on the wire finishes within its one-second wait
    quiet = len(_lives(seen))
    pg.wait_for_timeout(3000)
    assert len(_lives(seen)) == quiet, "a hidden tab opened a held read"
    frame.evaluate(hide.replace("HIDDEN", "false"))
    deadline = time.time() + 10
    while len(_lives(seen)) == quiet and time.time() < deadline:
        pg.wait_for_timeout(100)
    assert len(_lives(seen)) > quiet, "the held read did not resume"


def test_a_revoked_token_is_renewed_through_the_gallery_without_a_reload(
    db, served, browser
):
    live, page = served
    pg_, frame, seen = _open(browser, live, page)
    assert viewtoken.revoke_person(db, "jeremy") >= 1
    write(db, page, "after revoke")
    _wait_text(pg_, frame, "after revoke", 20000)
    assert frame.evaluate("window.__loaded") == 1, "the frame was reloaded"
    assert ("POST", f"/a/{page.id}/view-pass") in seen
    assert ("POST", "/_db/token") in seen
