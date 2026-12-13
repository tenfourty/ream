"""The "Changed since you last looked" strip, in a REAL browser against a REAL served gallery
(runcove-5t3oj.56, slice 5).

Only a browser can say that a part's link makes the gallery ask the frame, that the frame scrolls
and outlines that part for two seconds without changing the page's markup, and that Show marks
puts the underline and strike-through view on a page that is not under review.

Needs the system's headless browser; without one it skips -- except where REAM_REQUIRE_BROWSER=1
(CI). Run in the `browser` job's shards (`.forgejo/scripts/browser-shards.sh`)."""

import pytest
from playwright import sync_api  # noqa: F401  (the browser fixture drives it)
from test_client import _LiveServer
from test_panel_browser import _open_page, browser  # noqa: F401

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

FILLER = "".join(
    f"<p>Filler {n}: " + "words that fill the line. " * 12 + "</p>" for n in range(30)
)


def _page(results: str, roadmap: str) -> str:
    return (
        "<!doctype html><html><head><title>Board</title></head><body>"
        '<section id="running-now"><h2>Running now</h2><p>Three jobs.</p></section>'
        + FILLER
        + f'<section id="results"><h2>Results</h2><p>{results}</p></section>'
        + FILLER
        + f"<h2>Roadmap</h2><p>{roadmap}</p>"
        + FILLER
        + "</body></html>"
    )


V1 = _page("All green.", "Ship it.")
V2 = _page("One red.", "Ship it twice.")


@pytest.fixture()
def served(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    server = _LiveServer(create_app(db))
    origin = server.start()
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", origin)
    page = store.publish(db, "seat", "Board", V1)
    try:
        yield origin, page.id
    finally:
        events.begin_shutdown()
        try:
            server.stop()
        finally:
            events.clear_shutdown()


def _read_v1_then_publish_v2(browser, db, origin, ident):
    """He opens the page at v1 (so it is read), then the agent republishes."""
    ctx, pg, _errors = _open_page(browser, origin, ident, 1200)
    try:
        pg.frame_locator("#artifact-frame").locator("#results").wait_for(
            state="attached"
        )
    finally:
        ctx.close()
    page = store.get_owned(db, "seat", ident)
    store.patch(db, "seat", ident, V2, page.revision)


def _frame(pg):
    return pg.query_selector("#artifact-frame").content_frame()


def _outlines(pg):
    return _frame(pg).evaluate(
        "() => document.querySelectorAll('[data-ream-outline]').length"
    )


def test_a_part_link_scrolls_the_frame_and_outlines_it_for_two_seconds(
    browser, served, db
):
    origin, ident = served
    _read_v1_then_publish_v2(browser, db, origin, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1200)
    try:
        strip = pg.locator("#artifact-changes")
        strip.wait_for(timeout=10000)
        assert "Changed since you last looked (1 version)" in strip.inner_text()
        frame = pg.frame_locator("#artifact-frame")
        frame.locator("#results").wait_for(state="attached", timeout=10000)
        pg.wait_for_function(
            "() => parseFloat(document.getElementById('artifact-frame').style.height) >= 300",
            timeout=10000,
        )
        before = _frame(pg).evaluate(
            "() => document.getElementById('results').outerHTML"
        )
        body_before = _frame(pg).evaluate("() => document.body.children.length")
        assert pg.evaluate("() => window.scrollY") == 0

        strip.locator('a[data-part-id="results"]').click()
        # The gallery asked the frame; the frame answered where the part is and the gallery
        # scrolled its own page there.
        pg.wait_for_function("() => window.scrollY > 100", timeout=10000)
        for _ in range(50):
            if _outlines(pg) == 1:
                break
            pg.wait_for_timeout(50)
        assert _outlines(pg) == 1
        # The outline sits over the part, in the frame's own coordinates.
        fits = _frame(pg).evaluate(
            """() => {
              const o = document.querySelector('[data-ream-outline]').getBoundingClientRect();
              const r = document.getElementById('results').getBoundingClientRect();
              return Math.abs(o.top - r.top) < 12 && Math.abs(o.left - r.left) < 12
                && o.height >= r.height - 1;
            }"""
        )
        assert fits
        # Two seconds, then gone; the page's own markup is exactly what it was.
        pg.wait_for_timeout(2600)
        assert _outlines(pg) == 0
        assert (
            _frame(pg).evaluate("() => document.getElementById('results').outerHTML")
            == before
        )
        assert _frame(pg).evaluate("() => document.body.children.length") == body_before

        # A part with no id is found by the words of its heading.
        strip.locator('a[data-part-label="Roadmap"]').click()
        for _ in range(50):
            if _outlines(pg) == 1:
                break
            pg.wait_for_timeout(50)
        assert _outlines(pg) == 1
        assert not errors, errors
    finally:
        ctx.close()


def test_a_message_from_another_window_or_origin_is_not_obeyed(browser, served, db):
    """The frame obeys the gallery's window at the gallery's origin only; the gallery obeys the
    frame's window at the content origin only."""
    origin, ident = served
    _read_v1_then_publish_v2(browser, db, origin, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1200)
    try:
        pg.locator("#artifact-changes").wait_for(timeout=10000)
        pg.frame_locator("#artifact-frame").locator("#results").wait_for(
            state="attached", timeout=10000
        )
        # The frame's own window asking itself (not the parent): refused.
        _frame(pg).evaluate(
            """() => window.postMessage({type: 'artifact-part-show', seq: 1, id: 'results'},
                                        '*')"""
        )
        pg.wait_for_timeout(400)
        assert _outlines(pg) == 0
        # The gallery's own window being told a part is at some place by itself: not obeyed.
        pg.evaluate(
            """() => window.postMessage({type: 'artifact-part-at', seq: 0,
                                         rect: {top: 5000}}, '*')"""
        )
        pg.wait_for_timeout(400)
        assert pg.evaluate("() => window.scrollY") == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_show_marks_marks_the_changes_on_a_page_that_is_not_under_review(
    browser, served, db
):
    origin, ident = served
    _read_v1_then_publish_v2(browser, db, origin, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1200)
    try:
        pg.locator("#artifact-changes").wait_for(timeout=10000)
        frame = pg.frame_locator("#artifact-frame")
        frame.locator("#results").wait_for(state="attached", timeout=10000)
        assert frame.locator("ins.ar-diff-ins").count() == 0  # the plain page
        pg.click("text=Show marks")
        pg.wait_for_load_state("load")
        assert pg.url.endswith("?marks=1")
        frame = pg.frame_locator("#artifact-frame")
        ins = frame.locator("ins.ar-diff-ins").first
        ins.wait_for(timeout=10000)
        assert "red" in frame.locator("#results").inner_text()
        assert frame.locator("del.ar-diff-del").count() >= 1
        assert (
            ins.evaluate("e => getComputedStyle(e).backgroundColor")
            == "rgba(46, 157, 87, 0.22)"
        )
        # The strip stays, to turn the marks off again.
        assert "Hide marks" in pg.locator("#artifact-changes").inner_text()
        pg.click("text=Hide marks")
        pg.wait_for_load_state("load")
        frame = pg.frame_locator("#artifact-frame")
        frame.locator("#results").wait_for(state="attached", timeout=10000)
        assert frame.locator("ins.ar-diff-ins").count() == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_an_unsolicited_reply_from_the_page_does_not_scroll_the_gallery(
    browser, served, db
):
    origin, ident = served
    _read_v1_then_publish_v2(browser, db, origin, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1200)
    try:
        pg.locator("#artifact-changes").wait_for(timeout=10000)
        pg.frame_locator("#artifact-frame").locator("#results").wait_for(
            state="attached", timeout=10000
        )
        for seq in (0, 1):
            _frame(pg).evaluate(
                """(seq) => parent.postMessage({type: 'artifact-part-at', seq: seq,
                                                rect: {top: 3000}}, '*')""",
                seq,
            )
        pg.wait_for_timeout(600)
        assert pg.evaluate("() => window.scrollY") == 0
        assert not errors, errors
    finally:
        ctx.close()
