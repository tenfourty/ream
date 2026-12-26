"""An agent's question inside a comment, in a REAL browser: marking an option sends nothing,
the mark survives what a half-written reply survives, and Send answers in place.

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import pytest
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _mark,
    _marks_painted,
    _open_page,
    _rest_on,
    browser,
    served,
)
from test_write_card_browser import _slow_picture, _until, _with_picture

from ream import comments, thumbs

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


def _asked(db, ident, n=30):
    """His comment on paragraph `n`, with the agent's question under it."""
    root = _mark(db, ident, n, "Is that enough?")
    _ask(db, ident, root)
    return root


def _ask(db, ident, root, body="Which one?"):
    return comments.add(
        db,
        artifact_id=ident,
        author_kind="agent",
        author="seat",
        agent="seat",
        body=body,
        thread_root=root.id,
        options=[
            {"letter": "a", "label": "Nights only"},
            {"letter": "b", "label": "All day"},
        ],
    )


def _said(db, ident):
    """Every reply of his: (the option, the words)."""
    return [
        (r.answer, r.body)
        for r in comments.list_for_artifact(db, ident, include_resolved=True)
        if r.author_kind == "human" and r.thread_root
    ]


def _row(pg, root):
    pg.locator(".cbtn").click()
    row = pg.locator(f"#thread-{root.id}")
    row.locator(".crow").click()
    row.locator("label.opt").first.wait_for(state="visible", timeout=5000)
    return row


def test_marking_sends_nothing_and_send_answers_in_place(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        assert pg.inner_text(".cbtn .cn") == "1 for you"
        row = _row(pg, root)
        assert row.locator(".cstate").inner_text() == "Needs your answer"
        send, note = (
            row.locator("form.creply > button[type=submit]"),
            row.locator(".unsent"),
        )
        assert send.is_disabled() and not note.inner_text().strip()
        opts = row.locator("label.opt")
        assert opts.nth(1).locator("input").bounding_box()["width"] < 30
        opts.nth(1).click()
        assert note.inner_text() == "(b) is not sent yet." and send.is_enabled()
        assert "Not sent yet" in row.locator(".clast").text_content()
        opts.nth(1).click()
        assert not row.locator("input:checked").count(), "pressed again, taken back"
        assert send.is_disabled()
        opts.nth(1).click()
        row.locator(".creply [name=body]").fill("Not on Friday")
        assert note.inner_text() == "(b) and your remark are not sent yet."
        assert _said(db, ident) == []
        address = pg.url
        send.click()
        row.locator(".bubbles p").filter(
            has_text="(b) All day. Not on Friday"
        ).wait_for(timeout=10000)
        assert pg.url == address, "sent in place"
        assert _said(db, ident) == [("b", "Not on Friday")]
        assert not pg.locator(f"#thread-{root.id} label.opt").count()
        assert pg.locator(f"#thread-{root.id} form.creply").is_visible()
        assert not errors, errors
    finally:
        ctx.close()


def test_letters_mark_and_enter_sends_with_words_or_without(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        row = _row(pg, root)
        row.locator("input[name=letter]").first.focus()
        pg.keyboard.press("b")
        assert row.locator("input:checked").get_attribute("value") == "b"
        row.locator(".creply [name=body]").press("Enter")
        row.locator(".bubbles p").filter(has_text="(b) All day").wait_for(timeout=10000)
        assert _said(db, ident) == [("b", "")]
        assert not errors, errors
    finally:
        ctx.close()


def test_words_alone_are_a_reply_and_the_options_go(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        row = _row(pg, root)
        row.locator(".creply [name=body]").fill("Neither, really")
        assert "You can mark an option too" in row.locator(".unsent").inner_text()
        row.locator(".creply [name=body]").press("Enter")
        pg.locator(f"#thread-{root.id} label.opt").first.wait_for(
            state="detached", timeout=10000
        )
        assert _said(db, ident) == [(None, "Neither, really")]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_mark_survives_what_arrives_meanwhile(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        row = _row(pg, root)
        row.locator("label.opt").nth(1).click()
        comments.add(
            db, artifact_id=ident, author_kind="human", author="jeremy", body="Another"
        )
        pg.locator("#comments").get_by_text("Another").first.wait_for(timeout=40000)
        assert row.locator("input:checked").get_attribute("value") == "b"
        assert row.locator(".unsent").inner_text() == "(b) is not sent yet."
        assert _said(db, ident) == []
        assert not errors, errors
    finally:
        ctx.close()


def test_the_card_at_the_words_answers_too(browser, served, db):
    origin, ident = served
    _asked(db, ident, 2)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _rest_on(pg, 2)
        card = pg.locator(".hovercard")
        card.locator("label.opt").first.click()
        assert card.locator(".unsent").inner_text() == "(a) is not sent yet."
        # The mark holds the card: the pointer leaves, the card stays.
        pg.mouse.move(5, 300)
        pg.wait_for_timeout(800)
        assert card.is_visible()
        card.locator("form.creply > button[type=submit]").click()
        card.locator(".bubbles p").filter(has_text="(a) Nights only").wait_for(
            timeout=10000
        )
        assert _said(db, ident) == [("a", "")]
        assert not errors, errors
    finally:
        ctx.close()


def test_the_card_has_a_cross_and_keeps_what_was_half_done(browser, served, db):
    origin, ident = served
    root = _asked(db, ident, 2)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        pg.locator(".cbtn").click()
        pg.locator(f"#thread-{root.id} .crow").click()
        card = pg.locator(".hovercard")
        send = card.locator("form.creply > button[type=submit]")
        green = "e => getComputedStyle(e).backgroundColor"
        before = send.evaluate(green)
        card.locator("label.opt").nth(1).click()
        card.locator(".creply [name=body]").fill("Not on Friday")
        assert send.evaluate(green) != before, (
            "Send shows that there is something to send"
        )
        card.get_by_role("button", name="Close").click()
        assert not card.count()
        assert "Not sent yet" in pg.locator(f"#thread-{root.id} .clast").text_content()
        pg.locator(".cbtn").click()
        pg.locator(f"#thread-{root.id} .crow").click()
        assert card.locator("input:checked").get_attribute("value") == "b"
        assert card.locator(".creply [name=body]").input_value() == "Not on Friday"
        send.click()
        card.locator(".bubbles p").filter(
            has_text="(b) All day. Not on Friday"
        ).wait_for(timeout=10000)
        assert card.locator(".creply [name=body]").input_value() == ""
        assert _said(db, ident) == [("b", "Not on Friday")]
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize(
    "late", ("the page answers", "the list is drawn anew", "twice")
)
def test_a_pressed_row_opens_its_card(browser, served, db, late):
    """The page can stand still for longer than anybody waits, and the list can be drawn anew
    between press and release. The card opens all the same, with what was half done."""
    origin, ident = served
    root = _asked(db, ident, 2)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    # The first answer after `slow` is set reaches the gallery that much later.
    ctx.add_init_script(
        "addEventListener('message', e => {"
        " if (!window.slow || e.data?.type !== 'artifact-mark-at') return;"
        " const {data, origin, source} = e, ms = window.slow; window.slow = 0;"
        " e.stopImmediatePropagation(); setTimeout(() => dispatchEvent("
        "new MessageEvent('message', {data, origin, source})), ms)})"
    )
    pg.reload(wait_until="load")
    try:
        pg.locator(".cbtn").click()
        row = pg.locator(f"#thread-{root.id} .crow")
        row.click()
        card = pg.locator(".hovercard")
        card.locator("label.opt").nth(1).click()
        card.get_by_role("button", name="Close").click()
        pg.locator(".cbtn").click()
        row.hover()
        if late == "the page answers":
            pg.evaluate("window.slow = 2200")
            row.click()
            # Off the page's words, or resting on them would open the card too.
            pg.mouse.move(2, 60)
        else:
            refresh = (
                "document.dispatchEvent("
                "new CustomEvent('ream-refresh', {detail: {handled: false}}))"
            )
            if late == "twice":
                # An earlier press that held an update back does not end this one's hold.
                pg.locator("#comments .chead").hover(position={"x": 4, "y": 4})
                pg.mouse.down()
                pg.evaluate(refresh)
                pg.wait_for_timeout(300)
                pg.mouse.up()
                row.hover()
            old = row.element_handle()
            pg.mouse.down()
            if late == "twice":
                pg.wait_for_timeout(500)
            pg.evaluate(refresh)
            pg.wait_for_timeout(500)
            pg.mouse.up()
            pg.wait_for_function("e => !e.isConnected", arg=old, timeout=5000)
        card.locator("input:checked").wait_for(state="attached", timeout=8000)
        assert card.locator("input:checked").get_attribute("value") == "b"
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("again", (False, True))
def test_an_update_held_back_by_a_press_is_drawn(browser, served, db, again):
    """What came during a press is drawn after it, also when the next press begins before that:
    the service does not send it a second time. The presses are made in the page, so that the
    second one always comes first."""
    origin, ident = served
    root = _asked(db, ident, 2)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    down = (
        "document.querySelector('#comments li.thread .crow').dispatchEvent("
        "new PointerEvent('pointerdown', {button: 0, bubbles: true}))"
    )
    up = "dispatchEvent(new PointerEvent('pointerup', {button: 0, bubbles: true}))"
    try:
        pg.locator(".cbtn").click()
        pg.locator(f"#thread-{root.id} .crow").wait_for()
        with pg.expect_response(lambda r: "live" in r.url, timeout=15000):
            pg.evaluate(down)
            new = _mark(db, ident, 5, "A new one meanwhile")
        pg.wait_for_timeout(150)
        row = pg.locator(f"#thread-{new.id}")
        assert row.count() == 0
        pg.evaluate(f"() => {{{up}; {down if again else ''}}}")
        pg.wait_for_timeout(200)
        pg.evaluate(up)
        row.wait_for(state="attached", timeout=5000)
        assert not errors, errors
    finally:
        ctx.close()


def test_a_thread_stands_once_when_the_refresh_comes_before_the_answer(
    browser, served, db
):
    """The panel is drawn anew while a reply is on its way, so its form is in the old
    panel: the thread that comes back takes the new one's place, never a second."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        held = []
        pg.route(f"**/c/{ident}", lambda r: held.append((r, r.fetch(max_redirects=0))))
        row = _row(pg, root)
        row.locator("label.opt").nth(1).click()
        row.locator("form.creply > button[type=submit]").click()
        row.locator(".bubbles p").filter(has_text="(b) All day").wait_for(timeout=40000)
        (route, answer) = held[0]
        route.fulfill(response=answer)
        pg.wait_for_timeout(500)
        assert pg.locator(f"#thread-{root.id}").count() == 1
        assert _said(db, ident) == [("b", "")]
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_it_all_fits(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        pg.locator(".cbtn").click()
        pg.locator(f"#thread-{root.id} .crow").click()
        # Words on the page are read in the sheet at the foot, and answered there.
        sheet = pg.locator(".hovercard")
        sheet.locator("label.opt").nth(1).click()
        assert sheet.locator(".unsent").inner_text() == "(b) is not sent yet."
        assert pg.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )
        sheet.locator("form.creply > button[type=submit]").click()
        sheet.locator(".bubbles p").filter(has_text="(b) All day").wait_for(
            timeout=10000
        )
        assert _said(db, ident) == [("b", "")]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_mark_goes_to_the_panel_with_the_reply_when_its_picture_fails(
    browser, served, db
):
    """The card is closed while the picture uploads and the upload fails: the marked option,
    the words and the picture are all in the panel's copy, and nothing was sent."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    go = _slow_picture(ctx, ["gone"])
    try:
        _frame_height_settled(pg)
        pg.locator("#artifact-frame").scroll_into_view_if_needed()
        pg.frames[1].locator("p").nth(30).scroll_into_view_if_needed()
        _marks_painted(pg.frames[1], 1)
        _rest_on(pg, 30)
        card = pg.locator(".hovercard")
        card.locator("label.opt").nth(1).click()
        _with_picture(card, "Not on Friday")
        card.locator("form.creply > button[type=submit]").click()
        _until(pg, lambda: go.held)
        pg.keyboard.press("Escape")
        assert card.count() == 0
        go()
        pg.locator(".cchordhint", has_text="Your reply is in the comments.").wait_for()
        row = _row(pg, root)
        assert row.locator("input:checked").get_attribute("value") == "b"
        assert row.locator(".creply [name=body]").input_value() == "Not on Friday"
        assert row.locator(".cpic").count() == 1
        assert (
            row.locator(".unsent").inner_text()
            == "(b) and your remark are not sent yet."
        )
        assert _said(db, ident) == []
        assert not errors, errors
    finally:
        ctx.close()


def test_a_failed_reply_with_nowhere_to_go_is_kept_as_unfinished(browser, served, db):
    """Its card is closed and its thread is no longer in the list: the mark, the
    words and the picture become an unfinished comment on the same words."""
    origin, ident = served
    _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    go = _slow_picture(ctx, ["gone"])
    try:
        _frame_height_settled(pg)
        pg.frames[1].locator("p").nth(30).scroll_into_view_if_needed()
        _marks_painted(pg.frames[1], 1)
        _rest_on(pg, 30)
        card = pg.locator(".hovercard")
        card.locator("label.opt").nth(1).click()
        _with_picture(card, "Not on Friday")
        card.locator("form.creply > button[type=submit]").click()
        _until(pg, lambda: go.held)
        pg.keyboard.press("Escape")
        assert card.count() == 0
        pg.evaluate("document.querySelector('#comments li.thread').remove()")
        go()
        pg.locator(".cchordhint", has_text="Your reply is under Unfinished").wait_for()
        pg.click(".cbtn")
        kept = pg.locator(".cdrafts button")
        assert kept.count() == 1 and "(b) Not on Friday" in kept.inner_text()
        assert "Paragraph 30" in kept.inner_text()
        kept.click()
        new = pg.locator(".wcard")
        assert new.locator("[name=body]").input_value() == "(b) Not on Friday"
        assert new.locator(".cpic").count() == 1
        new.locator(".cpicx").click()
        new.locator("[name=body]").press("Enter")
        _until(
            pg,
            lambda: (
                [
                    (r.body, r.quote[:12])
                    for r in comments.list_for_artifact(db, ident)
                    if r.author_kind == "human" and not r.thread_root
                ][1:]
                == [("(b) Not on Friday", "Paragraph 30")]
            ),
        )
        assert _said(db, ident) == []
        assert not errors, errors
    finally:
        ctx.close()
