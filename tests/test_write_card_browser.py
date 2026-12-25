"""The writing card: selected words open it beside them, and what is typed is sent from there.

Driven in the real gallery (a browser, the page in its own origin), on a laptop and as a touch
phone."""

import pytest
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _open_page,
    browser,
    served,
)

from ream import comments, store

BODY = (
    "<!doctype html><title>Plan</title><style>body{max-width:30rem;margin:2rem auto}</style>"
    "<h1>Plan</h1>"
    + "".join(
        f"<p id=p{n}>Paragraph {n}: some words that wrap. " + "more " * 30 + "</p>"
        for n in range(30)
    )
    + "<table id=t><tr><th>Who</th></tr><tr><td>Ann</td></tr></table>"
)


def _select(frame, sel, start=0, end=11):
    frame.evaluate(
        """([q, a, b]) => {const t = document.querySelector(q).firstChild,
             r = document.createRange(); r.setStart(t, a); r.setEnd(t, b);
             const s = getSelection(); s.removeAllRanges(); s.addRange(r)}""",
        [sel, start, end],
    )


def _mine(db, ident):
    return [
        c
        for c in comments.list_for_artifact(db, ident, include_held=True)
        if c.author_kind == "human"
    ]


def _wait_for(pg, fn, n=1):
    for _ in range(60):
        if len(fn()) >= n:
            break
        pg.wait_for_timeout(100)
    return fn()


@pytest.fixture
def plan(db):
    return store.publish(db, "seat", "Plan", BODY)


def _card(pg):
    return pg.locator(".wcard")


def test_select_and_type_sends_a_comment_beside_the_words(browser, served, db, plan):
    """No press on a button first: the card is there, the keys go into it, Enter sends."""
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        pg.locator("#artifact-frame").click(position={"x": 5, "y": 5})
        _select(frame, "#p2")
        _card(pg).wait_for(state="visible")
        box, word = _card(pg).bounding_box(), frame.locator("#p2").bounding_box()
        assert box["x"] >= word["x"] + word["width"], (box, word)  # beside, not over
        assert abs(box["y"] - word["y"]) < 40, (box, word)
        assert _card(pg).locator(".send, button[type=submit]").is_disabled()
        pg.keyboard.type("why this one?", delay=40)
        i = _card(pg).locator("input[name=body]")
        assert i.input_value() == "why this one?"
        assert _mine(db, plan.id) == []
        pg.keyboard.press("Enter")
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert (row.body, row.quote, row.kind) == (
            "why this one?",
            "Paragraph 2",
            "comment",
        )
        _card(pg).wait_for(state="hidden")
        assert pg.locator(".cchordhint").inner_text() == "Sent to the agent."
        assert not pg.evaluate("document.body.classList.contains('cpanel-open')")
        assert not errors, errors
    finally:
        ctx.close()


def test_explain_goes_at_once_and_an_empty_comment_never(browser, served, db, plan):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        _select(pg.frames[1], "#p1")
        _card(pg).wait_for(state="visible")
        _card(pg).locator("input[name=body]").press("Enter")
        pg.wait_for_timeout(300)
        assert _mine(db, plan.id) == [] and _card(pg).is_visible()
        _card(pg).get_by_role("button", name="Explain").click()
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert (row.kind, row.quote) == ("explain", "Paragraph 1")
        assert not errors, errors
    finally:
        ctx.close()


def test_words_typed_and_left_are_kept_as_unfinished(browser, served, db, plan):
    """A click elsewhere closes the card and keeps the words, over a reload too; pressing
    them in the panel opens the card again. Escape does the same. Nothing is sent."""
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        _select(frame, "#p1")
        _card(pg).wait_for(state="visible")
        _card(pg).locator("input[name=body]").fill("half a th")
        frame.locator("#p0").click()
        _card(pg).wait_for(state="hidden")
        pg.reload()
        _frame_height_settled(pg)
        pg.click(".cbtn")
        kept = pg.locator(".cdrafts button")
        assert kept.count() == 1 and "half a th" in kept.inner_text()
        assert "Paragraph 1" in kept.inner_text()
        kept.click()
        i = _card(pg).locator("input[name=body]")
        assert i.input_value() == "half a th" and pg.locator(".cdrafts").is_hidden()
        i.press("Escape")
        assert _card(pg).is_hidden() and pg.locator(".cdrafts button").count() == 1
        assert _mine(db, plan.id) == []
        pg.locator(".cdrafts button").click()
        i.fill("a whole thought")
        i.press("Enter")
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert (row.body, row.quote) == ("a whole thought", "Paragraph 1")
        assert pg.locator(".cdrafts").is_hidden()
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_the_card_is_a_sheet_at_the_bottom(browser, served, db, plan):
    origin, _ = served
    ctx = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    ctx.route("https://*.tenfourty.com/**", _forward(origin))
    pg = ctx.new_page()
    try:
        pg.goto(f"{origin}/a/{plan.id}")
        _frame_height_settled(pg)
        _select(pg.frames[1], "#p1")
        _card(pg).wait_for(state="visible")
        box = _card(pg).bounding_box()
        assert (box["x"], box["width"]) == (0, 390)
        assert abs(box["y"] + box["height"] - 800) <= 1
        assert "Paragraph 1" in _card(pg).locator(".wabout").inner_text()
        for b in _card(pg).locator(".wquick button").all():
            assert b.bounding_box()["height"] >= 44
        assert not pg.evaluate(
            "() => document.activeElement === document.querySelector('.wcard input')"
        )  # no keyboard over the words before it is asked for
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        _card(pg).locator("input[name=body]").tap()
        pg.keyboard.type("from the train")
        _card(pg).get_by_role("button", name="Send").tap()
        row = _wait_for(pg, lambda: _mine(db, plan.id))[0]
        assert (row.body, row.quote) == ("from the train", "Paragraph 1")
    finally:
        ctx.close()


def test_a_page_can_neither_write_nor_send_a_comment(browser, served, db):
    """The page is not trusted: it can open the card, and put four characters at most into
    one nobody has typed in. It cannot change typed words or send anything."""
    origin, _ = served
    page = store.publish(
        db,
        "seat",
        "Noisy",
        BODY
        + "<script>setInterval(function(){['E','V','I','L','!','EVIL','\\n',7].forEach("
        "function(k){parent.postMessage({type:'artifact-comment-type',key:k,send:true,"
        "text:'EVIL'},'*')})},20)</script>",
    )
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _frame_height_settled(pg)
        _select(pg.frames[1], "#p1")
        _card(pg).wait_for(state="visible")
        pg.wait_for_timeout(600)
        i = _card(pg).locator("input[name=body]")
        assert len(i.input_value()) <= 4
        i.fill("my own words")
        pg.wait_for_timeout(300)
        assert i.input_value() == "my own words"
        assert _mine(db, page.id) == []
        assert not errors, errors
    finally:
        ctx.close()
