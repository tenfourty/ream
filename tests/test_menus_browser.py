"""Every gallery menu shuts on a click away, in a REAL browser (runcove-5t3oj.204).

The owner's bug: a menu opened by its button and shut only by that same button. The
script that shut it lived in gallery.js, which only a page's detail view loads, so on
the wall (and every other list) nothing did. Markup cannot say whether a click on the
page's bare area shuts a menu; only a browser can, so it is checked where it is true
or false, on the wall (a card's menu and the profile menu) and on a page (its title
menu, and focus moving into the page's own frame).

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import pytest
from test_panel_browser import (  # noqa: F401  (fixtures)
    _open_page,
    browser,
    served,
)

from ream import keys, thumbs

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

OPEN = "details.menu[open]"


def _wall(browser, origin):
    ctx = browser.new_context(viewport={"width": 1200, "height": 800})
    pg = ctx.new_page()
    pg.goto(f"{origin}/")
    pg.wait_for_load_state("load")
    return ctx, pg


def test_a_card_menu_on_the_wall_shuts_on_a_click_away_and_on_escape(browser, served):
    origin, _ = served
    ctx, pg = _wall(browser, origin)
    try:
        card = pg.locator(".tile-wrap details.menu > summary").first
        card.click()
        assert pg.locator(OPEN).count() == 1
        # Inside the panel, on a part that is not an action: stays open.
        pg.locator(f"{OPEN} .mpanel").first.click(position={"x": 2, "y": 2})
        assert pg.locator(OPEN).count() == 1
        # Anywhere else on the page: shut.
        pg.mouse.click(600, 700)
        assert pg.locator(OPEN).count() == 0
        # Escape shuts it and gives focus back to its button.
        card.click()
        assert pg.locator(OPEN).count() == 1
        pg.keyboard.press("Escape")
        assert pg.locator(OPEN).count() == 0
        assert (
            pg.evaluate("document.activeElement && document.activeElement.tagName")
            == "SUMMARY"
        )
    finally:
        ctx.close()


def test_opening_the_profile_menu_shuts_a_card_menu_and_it_shuts_on_a_click_away(
    browser, served
):
    origin, _ = served
    ctx, pg = _wall(browser, origin)
    try:
        pg.locator(".tile-wrap details.menu > summary").first.click()
        pg.locator("details.menu.profile > summary").click()
        assert pg.locator(OPEN).count() == 1
        assert pg.locator("details.menu.profile[open]").count() == 1
        pg.mouse.click(300, 700)
        assert pg.locator(OPEN).count() == 0
    finally:
        ctx.close()


def test_a_page_menu_shuts_on_a_click_away_on_escape_and_when_the_frame_takes_focus(
    browser, served
):
    origin, ident = served
    ctx, pg, errors = _open_page(browser, origin, ident, 1200)
    try:
        title = pg.locator('details.menu > summary[aria-label="Page actions"]')
        title.click()
        assert pg.locator(OPEN).count() == 1
        # The title's own <details> stretches across the bar: blank bar inside that
        # box is "elsewhere on the page" too, and so is the bar's bare edge.
        pg.locator("header.bar").click(position={"x": 700, "y": 20})
        assert pg.locator(OPEN).count() == 0
        title.click()
        assert pg.locator(OPEN).count() == 1
        pg.locator("header.bar").click(position={"x": 1195, "y": 20})
        assert pg.locator(OPEN).count() == 0
        title.click()
        pg.keyboard.press("Escape")
        assert pg.locator(OPEN).count() == 0
        # The framed page's own clicks never reach this document: focus moving
        # into the frame is what the gallery can see.
        title.click()
        assert pg.locator(OPEN).count() == 1
        pg.evaluate("document.getElementById('artifact-frame').focus()")
        pg.wait_for_function(f"document.querySelectorAll('{OPEN}').length === 0")
        assert not errors
    finally:
        ctx.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_each_agents_box_is_beside_its_own_name(browser, served, db, width):
    """The checklist of who can read a closed page. The boxes took the width of a text field, so
    each sat on a line of its own, as near the name above it as its own: he could let the wrong
    agent read the page."""
    origin, page_id = served
    for name in ("security", "ch", "a-very-long-agent-name-that-fills-the-line"):
        keys.mint(db, agent=name)
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    pg = ctx.new_page()
    try:
        pg.goto(f"{origin}/a/{page_id}/readers")
        rows = pg.evaluate(
            """() => [...document.querySelectorAll("input[name=reader]")].map(box => {
                const label = box.closest("label"), words = document.createRange();
                words.selectNodeContents(label); words.setStartAfter(box);
                const b = box.getBoundingClientRect(), t = words.getBoundingClientRect();
                return {name: label.innerText.trim(), height: label.offsetHeight,
                        off: Math.abs((b.top + b.bottom) / 2 - (t.top + t.bottom) / 2),
                        gap: t.left - b.right, box: b.width}})"""
        )
        assert {r["name"] for r in rows} >= {"security", "ch"}
        for row in rows:
            assert row["off"] <= 3, row  # on the same line
            assert 0 <= row["gap"] <= 16, row  # and next to it
            assert 12 <= row["box"] <= 28 and row["height"] >= 32, row
        # Pressing the name ticks its own box and no other.
        pg.get_by_text("security", exact=True).click()
        ticked = "[...document.querySelectorAll('input[name=reader]:checked')].map(b => b.value)"
        assert pg.evaluate(ticked) == ["security"]
    finally:
        ctx.close()
