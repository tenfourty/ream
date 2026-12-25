"""The line at the edge: pointing at a part of the page offers a comment on it, a part with
comments keeps a line, and with a finger a tap on a part does it.

Driven in the real gallery (a browser, the page in its own origin). The lines are in a closed
shadow root, so they are found by where they are: a press at that place."""

import pytest
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _open_page,
    browser,
    served,
)
from test_write_card_browser import _card, _mine, _select, _wait_for

from ream import comments, store

BODY = (
    "<!doctype html><title>Plan</title><style>body{max-width:30rem;margin:2rem auto}"
    ".tiles{display:grid;grid-template-columns:1fr 1fr;gap:3rem}.tile{padding:.5rem}"
    ".tile *{display:block}</style>"
    "<h1>Plan</h1><p id=a>The first paragraph says one thing.</p>"
    "<p id=b>The second one says another, with <a id=link href='#a'>a link</a> in it.</p>"
    "<div class=tiles><div class=tile id=one><span>Done</span><strong>31</strong></div>"
    "<div class=tile id=two><span>Open</span><strong>13</strong></div></div>"
    "<table id=t><tr><th>Who</th><th>What</th></tr>"
    "<tr id=ann><td>Ann</td><td>Writes the plan</td></tr>"
    "<tr id=bob><td>Bob</td><td>Reads it</td></tr></table>"
    "<div id=press style='cursor:pointer'>Turn the lights on</div>"
    + "<p>Filler.</p>"
    * 20
)
HOST = "() => document.elementFromPoint(%f, %f)?.nodeName === 'AR-EDGE-HOST'"


@pytest.fixture
def plan(db):
    return store.publish(db, "seat", "Plan", BODY)


def _box(frame, sel):
    return frame.evaluate(
        "q => {const r = document.querySelector(q).getBoundingClientRect();"
        " return {x: r.left, y: r.top, r: r.right, h: r.height}}",
        sel,
    )


def _line(pg, frame, part, edge=None, dx=8):
    """Point at `part`, then where its line is. The place in the window, and is it there."""
    f = pg.locator("#artifact-frame").bounding_box()
    b, e = _box(frame, part), _box(frame, edge or part)
    y = b["y"] + b["h"] / 2
    pg.mouse.move(f["x"] + b["x"] + 12, f["y"] + y)
    pg.wait_for_timeout(120)
    x = e["r"] + dx
    there = frame.evaluate(HOST % (x, y))
    return f["x"] + x, f["y"] + y, there


def test_pointing_at_a_part_offers_a_line_and_pressing_it_a_comment(
    browser, served, db, plan
):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        before = frame.evaluate("document.body.outerHTML")
        for part, edge in (("#a", None), ("#ann", "#t"), ("h1", None)):
            assert _line(pg, frame, part, edge)[2], part
        # A number beside another number: the line is inside its own box.
        assert _line(pg, frame, "#one", dx=-20)[2] and not _line(pg, frame, "#one")[2]
        x, y, _ = _line(pg, frame, "#ann", "#t")
        # The line stands beside its own row, not the ones around it.
        bob = _box(frame, "#bob")
        assert not frame.evaluate(HOST % (_box(frame, "#t")["r"] + 8, bob["y"] + 5))
        pg.mouse.move(x, y, steps=4)
        pg.mouse.click(x, y)
        _card(pg).wait_for(state="visible")
        assert "Ann Writes the plan" in _card(pg).locator(".wabout").inner_text()
        pg.keyboard.type("is this still so?")  # the box has the keyboard
        pg.keyboard.press("Enter")
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert (row.body, row.quote, row.kind) == (
            "is this still so?",
            "Ann Writes the plan",
            "comment",
        )
        assert row.anchor["kind"] == "element" and row.anchor["id"] == "ann"
        assert (
            frame.evaluate("document.body.outerHTML") == before
        )  # the page is untouched
        assert not errors, errors
    finally:
        ctx.close()


def test_a_request_may_be_about_a_part(browser, served, db, plan):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        x, y, there = _line(pg, pg.frames[1], "#b")
        assert there
        pg.mouse.click(x, y)
        _card(pg).get_by_role("button", name="Shorten").click()
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert row.kind == "shorten" and row.quote.startswith("The second one")
        assert not errors, errors
    finally:
        ctx.close()


def test_a_part_with_comments_keeps_its_line_which_opens_them(
    browser, served, db, plan
):
    ids = []
    for words, note in (("first paragraph", "one"), ("says one", "two")):
        c = comments.add(
            db,
            artifact_id=plan.id,
            author="jeremy",
            author_kind="human",
            body=note,
            quote=words,
            anchor={"kind": "quote"},
        )
        ids.append(c.id)
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        pg.wait_for_timeout(300)
        b, f = _box(frame, "#a"), pg.locator("#artifact-frame").bounding_box()
        x, y = b["r"] + 8, b["y"] + b["h"] / 2
        assert frame.evaluate(HOST % (x, y)), "there without pointing at anything"
        # Pointing at it shows the first, pointing away hides it.
        pg.mouse.move(f["x"] + x, f["y"] + y)
        card = pg.locator(".hovercard")
        card.wait_for(state="visible")
        assert card.get_attribute("data-mark-id") == ids[0]
        assert card.bounding_box()["x"] >= f["x"] + x, (
            "beside its line, not over the text"
        )
        pg.mouse.move(f["x"] + x, f["y"] + y + 260)
        card.wait_for(state="hidden")
        # Pressing it keeps the card; pressing again goes to the next one.
        pg.mouse.click(f["x"] + x, f["y"] + y)
        card.wait_for(state="visible")
        pg.mouse.move(f["x"] + x, f["y"] + y + 260)
        pg.wait_for_timeout(500)
        assert card.is_visible()
        pg.mouse.click(f["x"] + x, f["y"] + y)
        pg.wait_for_function(
            "i => document.querySelector('.hovercard')?.dataset.markId === i",
            arg=ids[1],
        )
        pg.mouse.click(f["x"] + x, f["y"] + y + 260)  # a press elsewhere closes it
        card.wait_for(state="hidden")
        assert not errors, errors
    finally:
        ctx.close()


def test_the_switch_turns_the_line_off(browser, served, db, plan):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        pg.evaluate("localStorage.setItem('ream.comments.offer', '0')")
        pg.reload()
        _frame_height_settled(pg)
        assert not _line(pg, pg.frames[1], "#a")[2]
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_a_tap_on_a_part_starts_a_comment(browser, served, db, plan):
    origin, _ = served
    ctx = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    ctx.route("https://*.tenfourty.com/**", _forward(origin))
    pg = ctx.new_page()

    def tap(sel):
        f, b = pg.locator("#artifact-frame").bounding_box(), _box(pg.frames[1], sel)
        pg.touchscreen.tap(f["x"] + b["x"] + 15, f["y"] + b["y"] + b["h"] / 2)
        pg.wait_for_timeout(250)

    about = _card(pg).locator(".wabout")
    try:
        pg.goto(f"{origin}/a/{plan.id}")
        _frame_height_settled(pg)
        tap("#press")
        tap("#link")
        assert _card(pg).is_hidden(), "a link, and what the page makes pressable"
        tap("#a")
        assert _card(pg).is_visible() and "first paragraph" in about.inner_text()
        tap("#b")
        assert "second one" in about.inner_text(), "another part: the card moves there"
        tap("#b")
        assert _card(pg).is_hidden(), "the same part again: it closes"
        # Words being written: a tap on another part keeps them, and moves on.
        tap("#a")
        _card(pg).locator("input[name=body]").tap()
        pg.keyboard.type("half")
        tap("#b")
        assert "second one" in about.inner_text()
        assert pg.evaluate("sessionStorage.length") == 1
        tap("#b")
        _select(pg.frames[1], "#a")
        _card(pg).wait_for(state="visible")
        tap("#b")
        assert "second one" not in about.inner_text(), "a tap lets go of selected words"
        assert _mine(db, plan.id) == []
    finally:
        ctx.close()


def test_on_a_phone_the_number_on_a_line_is_whole(browser, served, db, plan):
    origin, _ = served
    for words, note in (("first paragraph", "one"), ("says one", "two")):
        comments.add(
            db,
            artifact_id=plan.id,
            author="jeremy",
            author_kind="human",
            body=note,
            quote=words,
            anchor={"kind": "quote"},
        )
    ctx, pg, errors = _open_page(browser, origin, plan.id, 390)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        width = frame.evaluate("document.documentElement.clientWidth")
        y = _box(frame, "#a")["y"] - 8  # the number stands above the line
        hits = [x for x in range(width - 40, width) if frame.evaluate(HOST % (x, y))]
        assert len(hits) >= 16, hits
        assert hits[-1] < width - 1, (hits, width)
        assert not errors, errors
    finally:
        ctx.close()
