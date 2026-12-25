"""A question's options are marked, then sent, in a REAL browser.

Pressing an option used to send it at once, with no time for a remark. These hold what
markup cannot show: a press sends nothing, the unsent choice survives leaving the page, the
keyboard does the same as the mouse, and the form still works with scripts off.

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import pytest
from test_panel_browser import (  # noqa: F401  (fixtures)
    _open_page,
    browser,
    served,
)

from ream import decisions, store, thumbs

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

IDLE = "Nothing is sent until you press Send."


def _ask(db, ident, question="Where should the key live?"):
    return decisions.ask(
        db,
        agent="seat",
        artifact_id=ident,
        question=question,
        options=[
            {"letter": "a", "label": "In the house"},
            {"letter": "b", "label": "Split in two"},
            {"letter": "c", "label": "With the provider"},
        ],
        recommended="a",
    )


def _answer(db, row):
    with db.connect() as conn:
        return tuple(
            conn.execute(
                "select answer, answer_note from decision where id = %s", (row.id,)
            ).fetchone()
        )


def _form(pg, row):
    return pg.locator(f'form.choose[action="/d/{row.id}/answer"]')


def _open_settled(pg):
    """The answered questions are folded away, in a list that is folded too."""
    pg.evaluate("document.querySelectorAll('details').forEach(d => { d.open = true })")


def _said(pg, row, text):
    _form(pg, row).locator(".unsent", has_text=text).wait_for(timeout=5000)


def test_a_press_marks_and_send_sends_both(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, row)
        _said(pg, row, IDLE)
        assert form.locator(".send").is_disabled()
        form.locator("label.opt").nth(1).click()
        assert form.locator(".send").is_enabled()
        _said(pg, row, "(b) is not sent yet.")
        form.locator("label.opt").nth(2).click()
        form.locator("input[name=note]").fill("keep a printed copy too")
        _said(pg, row, "(c) and your remark are not sent yet.")
        assert _answer(db, row) == (None, "")
        with pg.expect_navigation():
            form.get_by_role("button", name="Send").click()
        assert _answer(db, row) == ("c", "keep a printed copy too")
        # Sent: nothing says "not sent", and the answered card has nothing to send.
        _open_settled(pg)
        assert form.locator(".unsent").text_content() == ""
        assert form.locator(".send").is_disabled()
        assert not errors, errors
    finally:
        ctx.close()


def test_the_unsent_choice_is_there_after_leaving_and_in_the_inbox(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        form = _form(pg, row)
        form.locator("label.opt").nth(1).click()
        form.locator("input[name=note]").fill("half a thou")
        pg.goto(f"{origin}/")
        other = ctx.new_page()  # a link from a chat opens a new tab
        for path in (f"/a/{ident}", "/inbox"):
            other.goto(f"{origin}{path}")
            _said(other, row, "(b) and your remark are not sent yet.")
            assert _form(other, row).locator("input[value=b]").is_checked()
            assert (
                _form(other, row).locator("input[name=note]").input_value()
                == "half a thou"
            )
        assert _answer(db, row) == (None, "")
        # Answered elsewhere meanwhile: the old draft must not come back over it.
        decisions.answer(db, row.id, letter="a", by="jeremy")
        other.goto(f"{origin}/a/{ident}")
        _open_settled(other)
        assert _form(other, row).locator("input[value=a]").is_checked()
        assert _form(other, row).locator("input[name=note]").input_value() == ""
        assert not errors, errors
    finally:
        ctx.close()


def test_the_keyboard_marks_by_arrow_and_letter_and_sends_with_ctrl_enter(
    browser, served, db
):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, row)
        first = form.locator("input[value=a]")
        first.focus()
        pg.keyboard.press("Enter")
        _said(pg, row, "(a) is not sent yet.")
        pg.keyboard.press("ArrowDown")
        _said(pg, row, "(b) is not sent yet.")
        pg.keyboard.press("c")
        _said(pg, row, "(c) is not sent yet.")
        pg.keyboard.press("Tab")
        pg.keyboard.type("a b c")  # letters typed in the remark stay in the remark
        assert form.locator("input[value=c]").is_checked()
        assert _answer(db, row) == (None, "")
        with pg.expect_navigation():
            pg.keyboard.press("Control+Enter")
        assert _answer(db, row) == ("c", "a b c")
        assert not errors, errors
    finally:
        ctx.close()


def test_with_scripts_off_nothing_is_sent_until_an_option_is_marked(
    browser, served, db
):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, _ = _open_page(browser, origin, ident, 1280, js=False)
    try:
        form = _form(pg, row)
        form.locator("input[name=note]").fill("no option marked")
        form.locator("input[name=note]").press("Enter")
        pg.wait_for_timeout(300)
        assert _answer(db, row) == (None, "")
        form.locator("label.opt").nth(1).click()
        with pg.expect_navigation():
            form.get_by_role("button", name="Send").click()
        assert _answer(db, row) == ("b", "no option marked")
    finally:
        ctx.close()


def test_a_question_stands_once(browser, served, db):
    """At its place in the page with one line at the top leading there; on a phone above
    the page, with the empty place saying so. One with no place has only its card."""
    origin, _ = served
    page = store.publish(
        db, "seat", "Plan", "<!doctype html><title>Plan</title><p>x</p>"
    )
    placed = _ask(db, page.id, "Where should the key live?")
    loose = _ask(db, page.id, "And the spare key?")
    store.patch(
        db,
        "seat",
        page.id,
        "<!doctype html><title>Plan</title><h1>Plan</h1>"
        + "<p>words</p>" * 40
        + f'<div data-artifact-decision="{placed.id}"></div>',
        page.revision,
    )
    note = (
        "s => getComputedStyle(document.querySelector('[data-artifact-decision]'),"
        " '::before').content"
    )
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        line = pg.locator("#open-list li:visible")
        line.first.wait_for(timeout=5000)
        assert line.count() == 1 and placed.question in line.first.inner_text()
        assert pg.get_by_text(loose.question).locator("visible=true").count() == 1
        line.first.locator("a").click()
        assert _form(pg, placed).locator(".send").is_visible()
        box = pg.locator(f"#q-{placed.id}").bounding_box()
        assert 48 <= box["y"] < 800, box  # not under the bar at the top
        assert pg.frames[-1].evaluate(note) == "none"
        assert not errors, errors
    finally:
        ctx.close()
    ctx, pg, errors = _open_page(browser, origin, page.id, 390)
    try:
        pg.frames[-1].wait_for_function(
            "() => getComputedStyle(document.querySelector('[data-artifact-decision]'),"
            " '::before').content.includes('stands above the page')"
        )
        assert pg.locator("#open-list").is_hidden()
        for row in (placed, loose):
            assert pg.get_by_text(row.question).locator("visible=true").count() == 1
        assert not errors, errors
    finally:
        ctx.close()
