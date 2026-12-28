"""A reply begun is one thing, wherever it shows (the card beside the words, the list's row), in
a REAL browser: a mark belongs to one question, nothing is sent twice, and no word or picture is
lost to a closed card, a refresh, a failure or a refusal.

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import re

import pytest
from test_comment_images import png
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _marks_painted,
    _open_page,
    browser,
    press,
    served,
)
from test_reply_options_browser import _asked, _row, _said
from test_write_card_browser import _until, _with_picture

from ream import comments, store, thumbs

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

GONE = "Your mark is gone, your words are still here."


def _card_at(pg, n=30):
    pg.frames[1].locator("p").nth(n).scroll_into_view_if_needed()
    _frame_height_settled(pg)
    _marks_painted(pg.frames[1], 1)
    # Pressed, so that it stays: one that came by resting goes with the pointer. And the
    # cursor put in it: a scroll closes a card nobody is in, and a test's click scrolls.
    card = pg.locator(".hovercard")
    for _ in range(5):
        pg.frames[1].locator("p").nth(n).click(position={"x": 20, "y": 8})
        card.wait_for()
        if pg.evaluate("""() => {
            const box = document.querySelector(".hovercard .creply [name=body]");
            if (box) box.focus({preventScroll: true});
            return !!box}"""):
            return card
    raise AssertionError("the card did not stay")


def _held(pg, ident):
    """Holds what is posted to the page's comments: the routes, in order."""
    held = []
    pg.route(
        re.compile(rf"/c/{ident}$"),
        lambda r: held.append(r) if r.request.method == "POST" else r.fallback(),
    )
    return held


def _send(where):
    press(where.locator("form.creply > button[type=submit]"))


def _box(where):
    return where.locator("form.creply [name=body]")


def _question(db, ident, root):
    rows = comments.list_for_artifact(db, ident, include_resolved=True)
    return next(r for r in rows if r.thread_root == root.id and r.options)


@pytest.mark.parametrize("where", ["list", "card"])
@pytest.mark.parametrize("what", ["another", "withdrawn", "answered"])
def test_a_mark_belongs_to_one_question(browser, served, db, where, what):
    """He marks (b) and writes. Before he sends, the question is taken back and another one is
    asked, or it is only taken back, or he answers it in another window: the mark is gone, the
    words are there, the page says so, and nothing he did not choose is sent."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        at = _row(pg, root) if where == "list" else _card_at(pg)
        press(at.locator("label.opt").nth(1))
        _box(at).fill("Not on Friday")
        old = _question(db, ident, root)
        if what == "answered":
            comments.add(
                db,
                artifact_id=ident,
                author_kind="human",
                author="jeremy",
                body="",
                thread_root=root.id,
                answer=(old.id, "a"),
            )
        else:
            comments.delete(db, old.id, author_kind="agent", author="seat")
        if what == "another":
            comments.add(
                db,
                artifact_id=ident,
                author_kind="agent",
                author="seat",
                agent="seat",
                body="And the data?",
                thread_root=root.id,
                options=[
                    {"letter": "a", "label": "Keep it"},
                    {"letter": "b", "label": "Delete everything"},
                ],
            )
        at.locator(".cpics-say", has_text=GONE).wait_for(timeout=40000)
        assert at.locator("input[name=letter]:checked").count() == 0
        assert _box(at).input_value() == "Not on Friday"
        if what == "another":
            assert (
                at.locator("label.opt").nth(1).inner_text() == "(b) Delete everything"
            )
        if where == "card":
            press(at.get_by_role("button", name="Close"))
            at = (
                _row(pg, root)
                if what == "another"
                else pg.locator(f"#thread-{root.id}")
            )
            assert at.locator("input[name=letter]:checked").count() == 0
            assert _box(at).input_value() == "Not on Friday"
            assert "Not sent yet: Not on Friday" in at.locator(".clast").text_content()
            if what != "another":
                pg.locator(".cbtn").click()
                at.locator(".crow").click()
        _send(at)
        at.locator(".bubbles p").filter(has_text="Not on Friday").wait_for(
            timeout=10000
        )
        assert _said(db, ident)[-1] == (None, "Not on Friday")
        assert _box(at).input_value() == ""
        assert not errors, errors
    finally:
        ctx.close()


def test_a_reply_on_its_way_can_be_sent_only_once(browser, served, db):
    """Its card is closed while it is being sent. The row and a new card show it as on its way,
    neither can send it again or be written in, and when it has arrived both are empty."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        held = _held(pg, ident)
        card = _card_at(pg)
        _box(card).fill("hello")
        _send(card)
        _until(pg, lambda: held)
        pg.keyboard.press("Escape")
        assert card.count() == 0
        row = _row(pg, root)
        assert row.locator(".clast").text_content() == "Sending: hello"
        assert not _box(row).is_editable()
        assert row.locator("form.creply > button[type=submit]").is_disabled()
        pg.locator(".cbtn").click()
        card = _card_at(pg)
        assert _box(card).input_value() == "hello" and not _box(card).is_editable()
        _box(card).press("Enter")
        held[0].continue_()
        card.locator(".bubbles p").filter(has_text="hello").wait_for(timeout=10000)
        assert _box(card).input_value() == "" and _box(card).is_editable()
        assert _box(row).input_value() == ""
        assert len(held) == 1 and _said(db, ident) == [(None, "hello")]
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("closed", [True, False])
def test_a_send_that_fails_keeps_everything_and_says_why(browser, served, db, closed):
    """The connection drops. Nothing is posted again by itself: the mark and the words are where
    they were, with the reason, and he can write on and send."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        held = _held(pg, ident)
        at = _card_at(pg)
        press(at.locator("label.opt").nth(1))
        _box(at).fill("hello")
        _send(at)
        _until(pg, lambda: held)
        if closed:
            pg.keyboard.press("Escape")
            at = _row(pg, root)
        held[0].abort()
        at.locator(".cpics-say", has_text="Not sent.").wait_for(timeout=5000)
        assert _box(at).input_value() == "hello"
        assert at.locator("input:checked").get_attribute("value") == "b"
        _box(at).press("End")
        pg.keyboard.type(". And a second thought")
        assert at.locator(".cpics-say").text_content() == ""
        pg.wait_for_timeout(300)
        assert len(held) == 1 and _said(db, ident) == []
        _send(at)
        _until(pg, lambda: len(held) == 2)
        held[1].continue_()
        at.locator(".bubbles p").filter(has_text="a second thought").wait_for(
            timeout=10000
        )
        assert _said(db, ident) == [("b", "hello. And a second thought")]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_picture_stays_with_its_words_when_the_card_closes(browser, served, db):
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        card = _card_at(pg)
        _with_picture(card, "see this")
        card.locator(".cpic").wait_for()
        press(card.get_by_role("button", name="Close"))
        row = _row(pg, root)
        assert _box(row).input_value() == "see this"
        assert row.locator(".cpic").count() == 1
        pg.locator(".cbtn").click()
        card = _card_at(pg)
        assert card.locator(".cpic").count() == 1
        _send(card)
        card.locator(".bubbles p").filter(has_text="see this").wait_for(timeout=10000)
        assert card.locator(".cpic").count() == 0 and row.locator(".cpic").count() == 0
        last = comments.list_for_artifact(db, ident, include_resolved=True)[-1]
        assert last.body == "see this" and len(last.images) == 1
        assert not errors, errors
    finally:
        ctx.close()


PNG = {"name": "a.png", "mimeType": "image/png"}


@pytest.mark.parametrize("where", ["list", "card"])
def test_a_picture_without_words_keeps_its_passage(browser, served, db, where):
    """Its thread goes away: the picture waits under Unfinished with the words it was about,
    not in the box for the whole page."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        at = _row(pg, root) if where == "list" else _card_at(pg)
        at.locator("input.cfile").set_input_files({**PNG, "buffer": png(20, 20)})
        at.locator(".cpic").wait_for()
        # A thread is gone once nothing in it is left.
        old = _question(db, ident, root)
        comments.delete(db, old.id, author_kind="agent", author="seat")
        comments.delete(db, root.id, author_kind="human", author="jeremy")
        pg.locator(".cchordhint", has_text="under Unfinished").wait_for(timeout=40000)
        assert pg.locator("#comment-new .cpic").count() == 0
        if where == "card":
            pg.locator(".cbtn").click()
        kept = pg.locator(".cdrafts button")
        assert kept.count() == 1 and root.quote[:20] in kept.inner_text()
        assert not errors, errors
    finally:
        ctx.close()


def test_a_picture_on_its_way_cannot_be_taken_off(browser, served, db):
    """Not from the row, nor from a card opened again meanwhile: it is sent all the same."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        held = _held(pg, ident)
        card = _card_at(pg)
        _with_picture(card, "see this")
        _send(card)
        _until(pg, lambda: held)
        pg.keyboard.press("Escape")
        assert _row(pg, root).locator(".cpicx").is_disabled()
        pg.locator(".cbtn").click()
        card = _card_at(pg)
        assert card.locator(".cpicx").is_disabled()
        # After a reply that failed the list is read once more, and that draws the card's
        # pictures anew: the button to press is the one drawn then.
        reads = []
        pg.route(re.compile(r"/comments-live\?"), lambda r: reads.append(r))
        held[0].abort()
        card.locator(".cpics-say", has_text="Not sent.").wait_for(timeout=5000)
        before = card.locator(".cpicx").element_handle()
        _until(pg, lambda: reads)
        reads[0].continue_()
        before.wait_for_element_state("hidden", timeout=10000)
        press(card.locator(".cpicx"))  # not sent, so it can go again
        assert card.locator(".cpic").count() == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_with_all_pages_listed_a_thread_stays_with_its_page(browser, served, db):
    origin, ident = served
    comments.add(
        db, artifact_id=ident, author_kind="human", author="jeremy", body="Here too"
    )
    other = store.publish(db, "seat", "Budget", "<title>Budget</title><p>Numbers</p>")
    root = comments.add(
        db, artifact_id=other.id, author_kind="human", author="jeremy", body="Why?"
    )
    comments.add(
        db,
        artifact_id=other.id,
        author_kind="agent",
        author="seat",
        agent="seat",
        body="Because",
        thread_root=root.id,
    )
    ctx, pg, errors = _open_page(browser, origin, f"{ident}?comments=all", 1280)
    try:
        if not pg.locator("#cfind").is_visible():
            pg.locator(".cbtn").click()
        # The refresh would put it right a moment later; the answer itself must.
        pg.route(re.compile(r"/(comments-)?live\?"), lambda r: r.abort())
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        group = f'.cgroup[data-page="{other.id}"]'
        row = pg.locator(f"{group} #thread-{root.id}")
        row.locator(".crow").click()
        _box(row).fill("I see")
        _send(row)
        pg.locator(f"#thread-{root.id} .bubbles p").filter(has_text="I see").wait_for(
            timeout=10000
        )
        assert pg.locator(f"#thread-{root.id}").count() == 1
        assert row.count() == 1, "still under its own page"
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("where", ["list", "card"])
def test_a_refused_answer_stays_on_the_page(browser, served, db, where):
    """The question was answered a moment ago, elsewhere: the page stays, says why, has the
    words, and shows the thread as it is now."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        held = _held(pg, ident)
        at = _row(pg, root) if where == "list" else _card_at(pg)
        press(at.locator("label.opt").nth(1))
        _box(at).fill("Not on Friday")
        _send(at)
        _until(pg, lambda: held)
        comments.add(
            db,
            artifact_id=ident,
            author_kind="human",
            author="jeremy",
            body="",
            thread_root=root.id,
            answer=(_question(db, ident, root).id, "a"),
        )
        held[0].continue_()
        said = at.locator(".cpics-say", has_text=GONE)
        said.wait_for(timeout=10000)
        assert said.text_content().startswith("Not sent. This question no longer waits")
        assert pg.url.startswith(f"{origin}/a/{ident}")
        at.locator(".bubbles p").filter(has_text="(a) Nights only").wait_for(
            timeout=10000
        )
        assert _box(at).input_value() == "Not on Friday"
        assert at.locator("label.opt").count() == 0
        assert len(held) == 1 and _said(db, ident) == [("a", "")]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_reply_that_was_saved_is_not_offered_again(browser, served, db):
    """The server took it, but its answer could not be read: the words are gone from the box,
    as they are in the thread, and the page was not loaded again over what else is open."""
    origin, ident = served
    root = _asked(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        pg.route(
            re.compile(rf"/c/{ident}$"),
            lambda r: (r.fetch(), r.fulfill(status=201, json={"html": 1})),
        )
        pg.evaluate("window.stillHere = true")
        row = _row(pg, root)
        _box(row).fill("hello")
        _send(row)
        row.locator(".bubbles p").filter(has_text="hello").wait_for(timeout=40000)
        assert _box(row).input_value() == "" and _box(row).is_editable()
        assert pg.evaluate("window.stillHere") is True
        assert _said(db, ident) == [(None, "hello")]
        assert not errors, errors
    finally:
        ctx.close()
