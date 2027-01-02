"""A question's options are marked, then sent, in a REAL browser.

Pressing an option used to send it at once, with no time for a remark. These hold what
markup cannot show: a press sends nothing, the unsent choice survives leaving the page, the
keyboard does the same as the mouse, and the form still works with scripts off.

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import os
import re
from datetime import UTC, datetime

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _mark,
    _marks_painted,
    _open_page,
    browser,
    press,
    served,
)
from test_reply_options_browser import _asked, _row
from test_write_card_browser import _slow_picture, _until, _with_picture

from ream import comments, decisions, owner, settings, signin, store, thumbs
from ream import db as dbmod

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
GONE = "Your mark is gone, your words are still here."


# In the gallery: when each of these buttons last moved, and what became of each pointer's press on
# one. The rule is about time, so a test that only counts presses is wrong as soon as the machine
# stalls: the page's timer stops, the buttons stand still, and a press then counts, rightly. A
# press that got through goes no further than here, so the buttons stay for the next one.
_PRESSES = """sel => {
  const P = window.presses = {all: [], off: false};
  const of = t => t.closest && t.closest(sel);
  const where = () => JSON.stringify([...document.querySelectorAll(sel)].filter(
    b => b.checkVisibility()).map(b => {const r = b.getBoundingClientRect();
      return [b.closest("[data-mark-id]")?.dataset.markId, r.x, r.y, r.width, r.height]}));
  let was = where(), told = 0, moved = null, press = null;
  // `drawn`: the first frame after the move. The gallery counts from there or a little later.
  P.still = () => !moved || moved.drawn && performance.now() - moved.drawn > 700;
  const look = at => {const is = where(); if (is === was) return; was = is;
    const m = moved = {at, drawn: null};
    requestAnimationFrame(f => {m.drawn = Math.max(f, at)})};
  addEventListener("message", () => {told = performance.now()}, true);
  addEventListener("message", () => look(told));
  (function frame() {look(performance.now()); requestAnimationFrame(frame)})();
  addEventListener("pointerdown", e => {press = !P.off && of(e.target) ? {at: e.timeStamp, moved,
    counted: false} : null}, true);
  addEventListener("click", e => {if (press && e.detail && of(e.target)) {
    press.stood = !press.moved ? null : press.moved.drawn === null ? -1 : press.at - press.moved.drawn;
    P.all.push(press)}}, true);
  document.addEventListener("click", e => {if (P.off || !e.detail || !of(e.target)) return;
    if (press) press.counted = true;
    e.preventDefault(); e.stopImmediatePropagation()}, true)}"""

# Keeps this window's thread busy for `ms`, over and over until `calm`, as a slow machine or a big
# message does.
_STALLS = """([ms, every]) => {setTimeout(function stall() {
  const from = performance.now(); while (performance.now() - from < ms);
  if (!window.calm) setTimeout(stall, every)}, every)}"""


def _pressed(pg):
    """Every press on a watched button so far: whether it counted, and how long the buttons had
    stood where they were when it was made (None: they had not moved yet; -1: not drawn yet).
    None may have counted within half a second of a move."""
    all_ = pg.evaluate("presses.all")
    wrong = [
        p for p in all_ if p["counted"] and p["stood"] is not None and p["stood"] < 500
    ]
    assert not wrong, wrong
    return all_


def _held_and_counted(all_):
    """How many presses after a move were refused, and how many counted."""
    after = [p for p in all_ if p["moved"]]
    counted = sum(p["counted"] for p in after)
    return len(after) - counted, counted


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
    return pg.locator(f'form.choose[action^="/d/{row.id}/answer"]')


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
        press(form.locator("label.opt").nth(1))
        assert form.locator(".send").is_enabled()
        _said(pg, row, "(b) is not sent yet.")
        press(form.locator("label.opt").nth(2))
        form.locator("[name=note]").fill("keep a printed copy too")
        _said(pg, row, "(c) and your remark are not sent yet.")
        assert _answer(db, row) == (None, "")
        with pg.expect_navigation():
            press(form.get_by_role("button", name="Send"))
        assert _answer(db, row) == ("c", "keep a printed copy too")
        # Sent, said once, with the way to a remark; the options are there, off.
        toast = pg.locator(".senttoast")
        assert "Sent." in toast.inner_text()
        assert form.count() == 0
        toast.get_by_role("button", name="Add a remark").click()
        pg.keyboard.type("b after all")
        card = pg.locator(f"#set-{row.id}")
        assert card.locator("input[value=c]").is_checked()
        assert card.locator("input[name=letter]:enabled").count() == 0
        with pg.expect_navigation():
            pg.keyboard.press("Control+Enter")
        assert _answer(db, row) == ("c", "keep a printed copy too")
        assert [m.body for m in comments.note_threads(db, ident)[row.id]] == [
            "b after all"
        ]
        assert not errors, errors
    finally:
        ctx.close()


def test_the_unsent_choice_is_there_after_leaving_and_in_the_inbox(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("half a thou")
        pg.goto(f"{origin}/")
        other = ctx.new_page()  # a link from a chat opens a new tab
        for path in (f"/a/{ident}", "/inbox"):
            other.goto(f"{origin}{path}")
            _said(other, row, "(b) and your remark are not sent yet.")
            assert _form(other, row).locator("input[value=b]").is_checked()
            assert (
                _form(other, row).locator("[name=note]").input_value() == "half a thou"
            )
        assert _answer(db, row) == (None, "")
        # Answered elsewhere meanwhile: the old mark does not come back over it, the words do.
        decisions.answer(db, row.id, letter="a", by="jeremy")
        other.goto(f"{origin}/a/{ident}")
        _open_settled(other)
        card = other.locator(f"#set-{row.id}")
        card.get_by_text(f"This question was answered. {GONE}").wait_for(timeout=5000)
        assert card.locator("input[value=a]").is_checked()
        assert _form(other, row).count() == 0
        for _ in range(2):  # and they are still there after another visit
            assert card.locator(".nreply textarea").input_value() == "half a thou"
            other.reload()
            _open_settled(other)
        assert "Your mark is gone" not in card.inner_text()
        assert _answer(db, row) == ("a", "")
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("marked", (True, False))
def test_only_a_mark_that_was_there_is_said_to_be_gone(browser, served, db, marked):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, row)
        if marked:
            press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("half a thou")
        decisions.answer(db, row.id, letter="a", by="jeremy")
        pg.goto(f"{origin}/a/{ident}")
        _open_settled(pg)
        card = pg.locator(f"#set-{row.id}")
        says = "This question was answered. "
        says += GONE if marked else "Your words are still here."
        card.get_by_text(says, exact=True).wait_for(timeout=5000)
        assert card.locator(".nreply textarea").input_value() == "half a thou"
        assert not errors, errors
    finally:
        ctx.close()


def test_a_kept_mark_does_not_move_to_another_option(browser, served, db):
    """The same question with other words behind the letter he had marked."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("half a thou")
        other = [{**o, "label": "Something else"} for o in row.options]
        with db.connect() as conn:
            conn.execute(
                "update decision set options = %s where id = %s",
                (dbmod.jsonb(other), row.id),
            )
        pg.reload()
        _said(pg, row, f"This question was answered or has changed. {GONE}")
        assert _form(pg, row).locator("input:checked").count() == 0
        assert _form(pg, row).locator("[name=note]").input_value() == "half a thou"
        assert _answer(db, row) == (None, "")
        assert not errors, errors
    finally:
        ctx.close()


def test_words_for_a_withdrawn_question_stay_until_he_removes_them(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        press(_form(pg, row).locator("label.opt").nth(1))
        _form(pg, row).locator("[name=note]").fill("half a thou")
        decisions.close(db, "seat", row.id)
        pg.reload()
        left = pg.locator(".ask.off", has_text="These words were not sent:")
        left.wait_for()
        assert "half a thou" in left.inner_text()
        pg.reload()
        left.wait_for()
        assert "half a thou" in left.inner_text()
        left.get_by_role("button", name="Remove").click()
        assert left.count() == 0 and _answer(db, row) == (None, "")
        pg.reload()
        pg.wait_for_timeout(300)
        assert left.count() == 0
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


def test_a_remark_alone_is_sent_and_the_question_stays(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        for path in (f"/a/{ident}", "/inbox"):
            pg.goto(f"{origin}{path}")
            form = _form(pg, row)
            assert form.locator(".send").is_disabled()
            form.locator("[name=note]").fill("what does b cost?")
            _said(pg, row, "Your remark is not sent yet. You can mark an option too.")
            with pg.expect_navigation():
                press(form.get_by_role("button", name="Send"))
            _said(pg, row, IDLE)  # sent: the box is empty again, the question open
            assert _form(pg, row).locator("[name=note]").input_value() == ""
            pg.locator("p", has_text="Your remark is with the agent.").wait_for(
                timeout=5000
            )
        assert _answer(db, row) == (None, "")
        assert len(comments.note_threads(db, ident)[row.id]) == 2
        assert not errors, errors
    finally:
        ctx.close()


def test_the_remark_grows_with_its_words_and_enter_is_a_new_line(browser, served, db):
    """The same box under an open question and under an answered one."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)

    def write(box, first, second):
        one = box.bounding_box()["height"]
        box.fill(first)
        box.press("Enter")
        box.press_sequentially(second)
        assert box.input_value() == f"{first}\n{second}"
        assert box.bounding_box()["height"] > one + 10
        assert box.evaluate("e => e.scrollHeight <= e.clientHeight")

    try:
        form = _form(pg, row)
        box = form.locator("[name=note]")
        write(box, "keep a copy", "and tell Ann")
        assert _answer(db, row) == (None, ""), "Enter alone sends nothing"
        # Kept over a reload, and as high as its words again.
        pg.reload()
        assert box.input_value() == "keep a copy\nand tell Ann"
        pg.wait_for_function(
            "q => {const e = document.querySelector(q);"
            " return e.scrollHeight <= e.clientHeight && e.clientHeight > 45}",
            arg=f'form[data-draft$="{row.id}"] [name=note]',
        )
        press(form.locator("label.opt").first)
        box.focus()
        with pg.expect_navigation():
            box.press("Control+Enter")
        assert _answer(db, row) == ("a", "keep a copy\nand tell Ann")
        pg.goto(f"{origin}/a/{ident}#note-{row.id}")
        more = pg.locator(f"#note-{row.id} .nreply [name=body]")
        more.evaluate(
            "e => {for (let p = e; p; p = p.parentElement) if (p.tagName === 'DETAILS')"
            " p.open = true}"
        )
        write(more, "one more thing", "and another")
        with pg.expect_navigation():
            more.press("Control+Enter")
        thread = comments.note_threads(db, ident)[row.id]
        assert thread[-1].body == "one more thing\nand another"
        # Both are on the server, line ends and all, so nothing of them is kept here.
        assert pg.evaluate("Object.keys(localStorage).length") == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_with_scripts_off_the_form_sends_the_same(browser, served, db):
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, _ = _open_page(browser, origin, ident, 1280, js=False)
    try:
        form = _form(pg, row)
        form.locator("[name=note]").fill("no option marked")
        with pg.expect_navigation():
            press(form.get_by_role("button", name="Send"))
        assert _answer(db, row) == (None, "")
        assert len(comments.note_threads(db, ident)[row.id]) == 1
        press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("this one")
        with pg.expect_navigation():
            press(form.get_by_role("button", name="Send"))
        assert _answer(db, row) == ("b", "this one")
    finally:
        ctx.close()


def test_a_question_stands_once(browser, served, db):
    """At its place in the page with one line at the top leading there, on a phone too.
    One with no place has only its card."""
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
    for width in (1280, 390):
        ctx, pg, errors = _open_page(browser, origin, page.id, width)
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


def _placed(db, tall=0):
    """A page with one question at its place, `tall` lines down."""
    page = store.publish(
        db, "seat", "Plan", "<!doctype html><title>Plan</title><p>x</p>"
    )
    row = _ask(db, page.id, "Where should the key live?")
    store.patch(
        db,
        "seat",
        page.id,
        "<!doctype html><title>Plan</title><h1>Plan</h1>"
        + "<p>words</p>" * tall
        + f'<div data-artifact-decision="{row.id}"></div><p>after</p>',
        page.revision,
    )
    return page, row


def _phone(browser, origin, ident):
    ctx = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    ctx.route("https://*.tenfourty.com/**", _forward(origin))
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{origin}/a/{ident}")
    return ctx, pg, errors


LIFTED = "() => !!document.querySelector('.sheet .ask')"


def _lifted(pg):
    """The question stands at its place, and long enough to take a press (`moved`)."""
    pg.wait_for_function(LIFTED)
    pg.wait_for_timeout(600)


LOST = "Your press didn\u2019t arrive. Please press again."


def test_a_press_the_page_got_instead_puts_the_question_above_it(browser, served, db):
    """The iPhone fault of 20 September, made here by letting taps through the card: the
    card goes above the page and is in view there, says that the press was lost, and
    keeps the marked option and the typed remark. The next visit starts there."""
    origin, _ = served
    page, row = _placed(db, tall=30)
    ctx, pg, errors = _phone(browser, origin, page.id)
    try:
        _lifted(pg)
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1), touch=True)
        form.locator("[name=note]").fill("half a rem")
        pg.add_style_tag(content=".sheet .ask,.sheet .ask *{pointer-events:none}")
        send = form.locator(".send").bounding_box()
        pg.touchscreen.tap(send["x"] + 20, send["y"] + 10)
        pg.wait_for_function("() => !document.querySelector('.sheet .ask')")
        said = pg.locator(".lostpress")
        assert said.inner_text() == LOST and said.count() == 1
        assert form.locator("input[value=b]").is_checked()
        assert form.locator("[name=note]").input_value() == "half a rem"
        card = pg.locator(f"#q-{row.id}").bounding_box()
        assert 48 <= card["y"] and card["y"] + card["height"] <= 800, card
        assert _answer(db, row)[0] is None
        with pg.expect_navigation():
            press(form.locator(".send"), touch=True)
        assert _answer(db, row) == ("b", "half a rem")
        assert not errors, errors
        _ask(db, page.id, "another")
        pg.goto(f"{origin}/a/{page.id}")
        pg.wait_for_timeout(800)
        assert not pg.evaluate(LIFTED)
    finally:
        ctx.close()


def test_a_page_cannot_do_more_than_put_the_question_above_it(browser, served, db):
    """The report comes from the page, which nobody trusts. Sent all the time, for every
    sort of id, it moves the card once; nothing is answered, and the card still works."""
    origin, _ = served
    page, row = _placed(db)
    with_noise = store.get_owned(db, "seat", page.id)
    store.patch(
        db,
        "seat",
        page.id,
        "<!doctype html><title>Plan</title>"
        f'<div data-artifact-decision="{row.id}"></div><script>setInterval(function(){{'
        f"['{row.id}','nope','__proto__',7,null,{{}},'<img src=x>'].forEach(function(i){{"
        "parent.postMessage({type:'artifact-slot-press',id:i,letter:'a',note:'x',"
        "text:'EVIL'},'*')})},5)</script>",
        with_noise.revision,
    )
    ctx, pg, errors = _phone(browser, origin, page.id)
    try:
        pg.locator(".lostpress").wait_for(timeout=10000)
        pg.wait_for_timeout(600)  # it has only just moved
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1), touch=True)
        assert pg.locator(".lostpress").count() == 0  # gone once an option is marked
        form.locator("[name=note]").tap()
        pg.keyboard.type("slowly typed", delay=30)
        assert form.locator("[name=note]").input_value() == "slowly typed"
        y = pg.evaluate("scrollY")
        pg.wait_for_timeout(400)
        assert pg.evaluate("scrollY") == y and pg.locator(".lostpress").count() == 0
        assert "EVIL" not in pg.content()
        assert pg.locator(f"#q-{row.id}").count() == 1
        assert _answer(db, row)[0] is None
        with pg.expect_navigation():
            press(form.locator(".send"), touch=True)
        assert _answer(db, row) == ("b", "slowly typed")
        assert not errors, errors
    finally:
        ctx.close()


def test_messages_that_change_nothing_are_not_measured(browser, served, db):
    """A page can send a thousand messages a second. Measuring every button for each kept the
    gallery too busy to draw, or to hear a press."""
    origin, _ = served
    page, row = _placed(db)
    store.patch(
        db,
        "seat",
        page.id,
        "<!doctype html><title>Plan</title>"
        f'<div data-artifact-decision="{row.id}"></div><script>setInterval(function(){{'
        "[{},7,null,{type:'artifact-slot-press',id:'nope'},{type:'artifact-form',form:'x'}]"
        ".forEach(function(m){parent.postMessage(m,'*')})},5)</script>",
        store.get_owned(db, "seat", page.id).revision,
    )
    for n in range(20):
        _mark(db, page.id, 3, f"note {n}")
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        heard, measured = pg.evaluate("""() => new Promise(done => {
          let heard = 0, measured = 0;
          const real = Element.prototype.getBoundingClientRect;
          Element.prototype.getBoundingClientRect = function () {
            measured++; return real.call(this)};
          const on = () => {if (++heard < 300) return;
            removeEventListener("message", on);
            Element.prototype.getBoundingClientRect = real; done([heard, measured])};
          addEventListener("message", on)})""")
        assert measured < heard, (heard, measured)
        assert not errors, errors
    finally:
        ctx.close()


def test_messages_nobody_acts_on_do_not_ask_for_the_layout(browser, served, db):
    """How far something is scrolled, and how large the window is, makes the browser look at
    its layout. Asked at every message, that alone used up the gallery's time."""
    origin, _ = served
    page, _row = _placed(db)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        pg.frames[-1].evaluate("""() => setInterval(() => [{}, 7, null, {type: "x"},
          {type: "artifact-slot-press", id: "nope"}].forEach(m => parent.postMessage(m, "*")), 5)""")
        heard, read = pg.evaluate("""() => new Promise(done => {
          let heard = 0, read = 0;
          const undo = [[window, "scrollX"], [window, "scrollY"], [window, "innerWidth"],
            [window, "innerHeight"], [Element.prototype, "scrollTop"]].map(([on, name]) => {
              const real = Object.getOwnPropertyDescriptor(on, name);
              Object.defineProperty(on, name, {...real, get() {read++; return real.get.call(this)}});
              return () => Object.defineProperty(on, name, real)});
          const on = () => {if (++heard < 300) return;
            removeEventListener("message", on); undo.forEach(f => f()); done([heard, read])};
          addEventListener("message", on)})""")
        assert read < heard / 5, (heard, read)
        assert not errors, errors
    finally:
        ctx.close()


def test_a_move_beside_messages_nobody_acts_on_is_still_found(browser, served, db):
    """What such a message does not look at is found by whoever looks next, and counts as what
    it was: a scroll nobody announced yet as a scroll, a move by the page's report as the
    page's. Each case runs in one turn, up to the press or to the drawing before it."""
    origin, _ = served
    page, row = _placed(db, tall=60)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        pg.evaluate(
            """id => {
          const f = document.getElementById("artifact-frame"), card = document.getElementById("q-" + id),
            option = card.querySelectorAll("label.opt")[1], field = option.querySelector("input"),
            frame = () => new Promise(requestAnimationFrame),
            say = data => dispatchEvent(new MessageEvent("message",
              {data, source: f.contentWindow, origin: new URL(f.src).origin})),
            report = slots => say({type: "artifact-state", height: f.clientHeight, slots}),
            idle = () => {say(7); say({type: "artifact-slot-press", id: "nope"})};
          // `after`: ms since the pause began to run, which is when the move was drawn.
          window.trial = async (what, after) => {
            field.checked = false; scrollTo(0, 0);
            await new Promise(done => setTimeout(done, 700));
            const top = option.getBoundingClientRect().top;
            idle();
            if (what === "report") report([{id, top: card.offsetTop - 200, left: 0, width: 600}]);
            else scrollBy(0, 90);
            idle();
            if (what === "scroll, then a report") report();
            if (after) {
              await frame(); await frame();
              for (const t = performance.now(); performance.now() - t < after;);
            }
            const moved = Math.abs(option.getBoundingClientRect().top - top) > 50;
            for (const [kind, name] of [[PointerEvent, "pointerdown"], [MouseEvent, "click"]])
              option.dispatchEvent(new kind(name, {bubbles: true, cancelable: true, detail: 1}));
            return [moved, field.checked]}}""",
            str(row.id),
        )
        for what, after, counts in (
            ("scroll", 0, False),
            ("scroll, then a report", 0, False),
            ("scroll, then a report", 420, True),
            ("report", 420, False),
        ):
            got = pg.evaluate("a => trial(...a)", [what, after])
            assert got == [True, counts], (what, after, got)
        assert not errors, errors
    finally:
        ctx.close()


def test_a_press_finds_a_move_that_no_change_of_the_document_tells_of(
    browser, served, db
):
    """As when a font or a picture has loaded: a button stands elsewhere, and there was no change
    in the document, no scrolling and no resize. A message nobody acts on does not see it. The
    press does: it does not count and says so, and one after the pause counts."""
    origin, _ = served
    page, row = _placed(db)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        form = _form(pg, row)
        send = form.locator(".send")
        press(form.locator("label.opt").nth(1))
        _said(pg, row, "(b) is not sent yet.")
        pg.wait_for_timeout(700)
        was = send.bounding_box()
        pg.evaluate(
            """rule => {
          window.told = []; window.heard = 0;
          window.watcher = new MutationObserver(l => told.push(...l.map(m => m.type)));
          watcher.observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
          for (const n of ["scroll", "resize"]) addEventListener(n, () => told.push(n), true);
          addEventListener("message", e => {if (e.data === 7) heard++});
          window.shift = () => {
            const sheet = [...document.styleSheets].find(s => !s.disabled && !s.media.length);
            sheet.insertRule(rule, sheet.cssRules.length)}}""",
            f"#q-{row.id} .send {{position: relative; top: 9px}}",
        )

        def idle(n):
            pg.frames[-1].evaluate("() => parent.postMessage(7, '*')")
            _until(pg, lambda: pg.evaluate("heard") == n)

        idle(1)  # what the reader's own press left is taken in
        pg.evaluate("shift()")
        idle(2)
        # Had the message seen it, its pause would be over: only the press is left to find it.
        pg.wait_for_timeout(700)
        now = send.bounding_box()
        assert now["y"] - was["y"] == pytest.approx(9, abs=0.6)
        assert pg.evaluate("[told, watcher.takeRecords().length]") == [[], 0]
        sent = []
        pg.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
        at = now["x"] + now["width"] / 2, now["y"] + now["height"] / 2
        pg.mouse.click(*at)
        hint = pg.locator(".lostpress")
        assert "This question had just moved." in hint.inner_text(timeout=2000)
        pg.wait_for_timeout(700)
        assert not sent and _answer(db, row) == (None, "")
        with pg.expect_navigation():
            pg.mouse.click(*at)
        assert _answer(db, row) == ("b", "")
        assert not errors, errors
    finally:
        ctx.close()


def test_the_keyboard_answers_on_a_page_that_keeps_moving(browser, served, db):
    """There no pointer's press counts. What is said after the third one is true: Tab and
    Enter mark and send. Tab stops at one option of the question; an arrow goes to the others."""
    origin, _ = served
    page, row = _placed(db, tall=60)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        card, form = pg.locator(f"#q-{row.id}"), _form(pg, row)
        # A few pixels, so that each press meets the option.
        pg.frames[-1].evaluate("""() => {let n = 0; setInterval(() => {
          const s = document.querySelector("[data-artifact-decision]");
          s.style.cssText = "position:absolute;left:0;width:600px;top:" + (++n % 2 ? 300 : 304) + "px";
          dispatchEvent(new Event("resize"))}, 100)}""")
        pg.wait_for_timeout(500)
        pg.evaluate(_PRESSES, f"#q-{row.id} label.opt")
        # A press before the first move it has seen would not be told as refused.
        pg.wait_for_function("() => !presses.still()")
        hint = pg.locator(".lostpress")
        # Three refused in a row: one that came after a stall counts, and the row begins again.
        for _ in range(20):
            box = form.locator("label.opt").nth(1).bounding_box()
            pg.mouse.click(box["x"] + 20, box["y"] + box["height"] / 2)
            pg.wait_for_timeout(600)
            if hint.count() and "keeps moving" in hint.inner_text():
                break
        assert _held_and_counted(_pressed(pg))[0] >= 3
        pg.evaluate("presses.off = true")
        assert hint.inner_text() == (
            "This page keeps moving. You can answer in your Inbox, on the start page, or "
            "with a keyboard: Tab to the button, then Enter."
        )
        assert form.locator("input[name=letter]:checked").count() == 0

        def tab_to(what):
            for _ in range(60):
                if form.locator(what + ":focus").count():
                    return
                pg.keyboard.press("Tab")
            pytest.fail(f"Tab did not reach {what}")

        tab_to("input[name=letter]")
        pg.keyboard.press("Enter")
        _said(pg, row, "is not sent yet.")
        for _ in range(3):
            if form.locator("input[value=b]").is_checked():
                break
            pg.keyboard.press("ArrowDown")
        _said(pg, row, "(b) is not sent yet.")
        tab_to(".send")
        tops = {card.evaluate("e => e.offsetTop") for _ in range(40)}
        assert len(tops) > 1, "the page did not move any more"
        with pg.expect_navigation():
            pg.keyboard.press("Enter")
        assert _answer(db, row) == ("b", "")
        assert not errors, errors
    finally:
        ctx.close()


def _real_focus(pg):
    """From here on the page has the focus only while it is in front: the test tool says that
    every page has it. An older headless Chromium has one focus for all pages; nothing to see there."""
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
    pg.bring_to_front()
    other = pg.context.new_page()
    try:
        pg.wait_for_function("() => !document.hasFocus()", timeout=3000)
    except PlaywrightTimeoutError:
        if os.environ.get("REAM_REQUIRE_BROWSER"):
            raise
        pytest.skip("in this browser every page always has the focus")
    finally:
        other.close()
    pg.wait_for_function("() => document.hasFocus()")
    pg.wait_for_timeout(700)


# When the window got the focus back, and when the last press or key began.
_SEEN = """() => {window.seen = {};
  (function look() {const f = document.hasFocus();
    if (f && seen.away) seen.back = performance.now();
    seen.away = !f; setTimeout(look, 5)})();
  for (const n of ["pointerdown", "keydown"])
    addEventListener(n, e => {seen.down = performance.now()}, true)}"""


@pytest.mark.parametrize("how", ["press", "Enter", "Space"])
def test_a_press_waits_once_the_window_has_the_focus_again(browser, served, db, how):
    """Another window had the focus and went away. What is pressed in the first half second
    (a key: 0.8 s) does nothing and says so; later it counts. From the page itself to
    Send nothing waits."""
    origin, _ = served
    page, row = _placed(db)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        _real_focus(pg)
        form = _form(pg, row)
        send = form.locator(".send")
        where = send.bounding_box()

        def act():
            if how == "press":
                pg.mouse.click(where["x"] + 10, where["y"] + 10)
            else:
                pg.keyboard.press(how)

        pg.evaluate(_SEEN)
        # From the page's own frame straight to the option: that counts. Both are in view
        # first, since what has just moved takes no press either.
        pg.frames[-1].locator("p").first.scroll_into_view_if_needed()
        option = form.locator("label.opt").nth(1)
        option.scroll_into_view_if_needed()
        pg.wait_for_timeout(600)
        pg.frames[-1].locator("p").first.click()
        pg.wait_for_timeout(200)
        option.click()
        expect(form.locator("input[value=b]")).to_be_checked()
        for _ in range(6):  # until the press came soon enough, on a slow machine
            pg.frames[-1].locator("p").first.click()
            other = ctx.new_page()
            pg.wait_for_function("() => !document.hasFocus()")
            if how != "press":
                send.evaluate("e => e.focus()")
            pg.wait_for_timeout(250)
            other.close()
            pg.wait_for_function("() => seen.back && !seen.away")
            act()
            if pg.evaluate("seen.down - seen.back") < 400:
                break
            assert _answer(db, row)[0] is None, (
                "a press after the pause: too slow to tell"
            )
        else:
            pytest.fail("no press came within 400 ms")
        early = pg.locator(".lostpress")
        expect(early).to_have_text("That was a little early. Please press again.")
        assert _answer(db, row)[0] is None
        pg.wait_for_timeout(700 if how == "press" else 1000)
        with pg.expect_navigation():
            act()
        assert _answer(db, row) == ("b", "")
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("then", ["closed", "left open"])
@pytest.mark.parametrize("how", ["press", "Enter", "Space"])
def test_a_press_in_the_inbox_waits_once_the_window_has_the_focus_again(
    browser, served, db, how, then
):
    """The same on the start page: a second window opens and has the focus, then it closes, or
    the Inbox comes in front of it. A press on Send at once does nothing and says so; after
    the pause it sends. Without another window an option counts at once."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        # Before the page's own script, which keeps a refused key from what listens after it.
        pg.add_init_script(f"({_SEEN})()")
        pg.goto(f"{origin}/inbox")
        _real_focus(pg)
        form = _form(pg, row)
        send = form.locator(".send")
        press(form.locator("label.opt").nth(1))
        assert form.locator("input[value=b]").is_checked()
        where = send.bounding_box()

        def act():
            if how == "press":
                pg.mouse.click(where["x"] + 10, where["y"] + 10)
            else:
                pg.keyboard.press(how)

        for _ in range(6):  # until the press came soon enough, on a slow machine
            other = ctx.new_page()
            pg.wait_for_function("() => !document.hasFocus()")
            if how != "press":
                send.evaluate("e => e.focus()")
            pg.wait_for_timeout(250)
            pg.evaluate("seen.back = 0")
            if then == "closed":
                other.close()
            else:
                pg.bring_to_front()
            pg.wait_for_function("() => seen.back && !seen.away")
            act()
            if pg.evaluate("seen.down - seen.back") < 400:
                break
            assert _answer(db, row)[0] is None, (
                "a press after the pause: too slow to tell"
            )
        else:
            pytest.fail("no press came within 400 ms")
        early = pg.locator(f"#i-{row.id} .lostpress")
        expect(early).to_have_text("That was a little early. Please press again.")
        assert _answer(db, row)[0] is None
        pg.wait_for_timeout(700 if how == "press" else 1000)
        with pg.expect_navigation():
            act()
        assert _answer(db, row) == ("b", "")
        assert not errors, errors
    finally:
        ctx.close()


def test_a_page_cannot_move_a_button_under_a_press(browser, served, db):
    """The page puts the question elsewhere, also outside itself, while the reader presses:
    it stays inside the frame, a press just after a move does nothing and says so, and
    after scrolling, or half a second later, one counts."""
    origin, _ = served
    page, row = _placed(db, tall=60)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        card, option = pg.locator(f"#q-{row.id}"), _form(pg, row).locator("label.opt")
        # The page's size stays the same, so it has to say itself that the slot is elsewhere.
        move = """y => {const s = document.querySelector("[data-artifact-decision]");
          s.style.cssText = "position:absolute;left:-400px;top:" + y + "px";
          dispatchEvent(new Event("resize"))}"""
        there = """([id, top]) => new Promise((done, no) => {const card = document.getElementById(id);
          let left = 1000;
          (function look() {
            const r = card.querySelectorAll("label.opt")[1].getBoundingClientRect();
            if (card.offsetTop === top) done({x: r.x, y: r.y});
            else if (left--) setTimeout(look, 5); else no(Error("at " + card.offsetTop))})()})"""

        def moved(y):
            pg.frames[-1].evaluate(move, y)
            return pg.evaluate(there, [f"q-{row.id}", max(y, 0)])

        pg.evaluate(_PRESSES, f"#q-{row.id} label.opt")
        tops = "f => [...f.querySelectorAll('label.opt,.send')].map(e => e.offsetTop)"
        for y in (-900, 300):
            for _ in range(6):  # until the press came soon enough, on a slow machine
                moved(900)
                stood = (
                    _form(pg, row).evaluate(tops),
                    card.evaluate("e => e.offsetHeight"),
                )
                pg.wait_for_timeout(600)
                box = moved(y)
                pg.mouse.click(box["x"] + 20, box["y"] + 10)
                if not _pressed(pg)[-1]["counted"]:
                    break
            else:
                pytest.fail("no press came within half a second of the move")
            assert not option.nth(1).locator("input").is_checked()
            assert "had just moved" in pg.locator(".lostpress").inner_text()
            # What is said takes no room.
            assert stood == (
                _form(pg, row).evaluate(tops),
                card.evaluate("e => e.offsetHeight"),
            )
            inside = """e => {const f = document.getElementById("artifact-frame");
              return e.offsetTop >= 0 && e.offsetLeft >= 0
                && e.offsetTop + e.offsetHeight <= f.clientHeight + 1
                && e.offsetLeft + e.offsetWidth <= f.clientWidth + 1}"""
            assert card.evaluate(inside)
            pg.wait_for_timeout(600)
        pg.evaluate("presses.off = true")
        pg.mouse.wheel(0, 60)
        pg.wait_for_timeout(500)
        box = option.nth(1).bounding_box()
        pg.mouse.click(box["x"] + 20, box["y"] + 10)
        assert option.nth(1).locator("input").is_checked()
        assert not errors, errors
    finally:
        ctx.close()


def test_a_page_that_scrolls_the_window_cannot_move_a_button_under_a_press(
    browser, served, db
):
    """A script in the frame brings its own element into view, or gives it the focus, and
    the window scrolls along: a press just after it does nothing and says so, one a
    moment later counts."""
    origin, _ = served
    page, row = _placed(db)
    at = "position:absolute;left:20px;width:600px;top:"
    store.patch(
        db,
        "seat",
        page.id,
        "<!doctype html><title>Plan</title><style>body{height:3000px}</style>"
        f'<div data-artifact-decision="{row.id}" style="{at}700px"></div>'
        f'<input id="far" style="{at}1000px">',
        store.get_owned(db, "seat", page.id).revision,
    )
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        pg.evaluate("""() => {window.seen = {};
          addEventListener("scroll", () => {seen.scroll = performance.now()}, true);
          addEventListener("pointerdown", () => {seen.down = performance.now()}, true)}""")
        option = _form(pg, row).locator("label.opt")

        def press(n):
            box = option.nth(n).bounding_box()
            pg.mouse.click(box["x"] + 20, box["y"] + 10)

        for n, way in enumerate(("scrollIntoView({block: 'center'})", "focus()")):
            field = option.nth(n).locator("input")
            for _ in range(6):  # until the press came soon enough, on a slow machine
                field.evaluate("e => {e.checked = false}")
                pg.frames[-1].evaluate("document.activeElement.blur()")
                pg.evaluate("scrollTo(0, 0)")
                pg.wait_for_timeout(600)
                pg.frames[-1].evaluate(f"document.getElementById('far').{way}")
                pg.wait_for_function("scrollY > 100", polling=10, timeout=3000)
                press(n)
                if pg.evaluate("seen.down - seen.scroll") < 300:
                    break
            else:
                pytest.fail("no press came within 300 ms of the scroll")
            assert not field.is_checked(), way
            assert "had just moved" in pg.locator(".lostpress").inner_text()
            pg.wait_for_timeout(400)
            press(n)
            assert field.is_checked(), way
            assert pg.locator(".lostpress").count() == 0
        assert _answer(db, row)[0] is None
        assert not errors, errors
    finally:
        ctx.close()


def test_a_card_the_page_opens_takes_no_press_at_once(browser, served, db):
    """The page says that a line was pressed, over and over and for one comment after the
    other, as a script in it can: a press on what its card offers does nothing and says so.
    Once it leaves the card alone for half a second a press counts, and a key's always does."""
    origin, ident = served
    ids = [_mark(db, ident, n, f"note {n}").id for n in (3, 5)]
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _marks_painted(pg.frames[-1], 2)
        _frame_height_settled(pg)
        pg.frames[-1].evaluate(
            """ids => {let n = 0; window.on = setInterval(() => parent.postMessage({
              type: 'artifact-mark-open', id: ids[n++ % 2],
              rect: {top: 60, left: 60, width: 200, height: 20}}, '*'), 100)}""",
            ids,
        )
        card = pg.locator(".hovercard")
        card.wait_for()
        resolve = card.get_by_role("button", name="Resolve")
        # In one step: the card is drawn anew ten times a second, so one that was looked up
        # first and measured after it is often gone.
        box = pg.evaluate("""() => {const r = [...document.querySelectorAll(".hovercard button")]
          .find(b => b.textContent === "Resolve").getBoundingClientRect();
          return {x: r.x, y: r.y}}""")
        pg.evaluate(_PRESSES, ".hovercard button")
        said, words = pg.locator(".cchordhint"), set()
        for _ in range(40):
            pg.mouse.click(box["x"] + 10, box["y"] + 10)
            words.update(said.all_inner_texts())
            pg.wait_for_timeout(130)
            if _held_and_counted(_pressed(pg))[0] >= 5:
                break
        assert _held_and_counted(_pressed(pg))[0] >= 5
        assert any("had just come up" in w for w in words), words
        assert card.count() == 1
        pg.frames[-1].evaluate("clearInterval(window.on)")
        pg.wait_for_timeout(700)
        rows = comments.list_for_artifact(db, ident, include_resolved=True)
        assert all(r.resolved_at is None for r in rows)
        pg.evaluate("presses.off = true")
        press(resolve)
        pg.locator(".ctoast", has_text="Resolved").wait_for(timeout=8000)
        assert not errors, errors
    finally:
        ctx.close()


def test_a_page_that_sorts_the_panel_cannot_move_a_button_under_a_press(
    browser, served, db
):
    """The page reports another order of its marks ten times a second, as a script in it can,
    and the list of comments is sorted by it: a press on Resolve does nothing and says so.
    Both windows stall now and then. The list stands still meanwhile, and a press counts only
    when it had stood for half a second. A row the reader opens takes a press on its Resolve
    at once."""
    origin, ident = served
    ids = [_mark(db, ident, n, f"note {n}").id for n in (3, 5)]
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _marks_painted(pg.frames[-1], 2)
        _frame_height_settled(pg)
        pg.locator(".cbtn").click()
        rows = [pg.locator(f"#comments li.thread[data-mark-id='{i}']") for i in ids]
        rows[0].locator(".crow").click()
        resolve = rows[0].get_by_role("button", name="Resolve")
        box = resolve.bounding_box()
        # While the focus is in a comment the list stays put: it goes to the search.
        pg.locator("#cfind").click()
        pg.frames[-1].evaluate(
            """ids => {let n = 0; window.on = setInterval(() => parent.postMessage({
              type: 'artifact-marks-placed', unplaced: [],
              order: n++ % 2 ? ids : ids.slice().reverse()}, '*'), 100)}""",
            ids,
        )
        pg.evaluate(_PRESSES, "#comments form.cresolve button")
        pg.evaluate(_STALLS, [600, 1700])
        pg.frames[-1].evaluate(_STALLS, [900, 1100])
        # Every other time the button is elsewhere, and the press meets the empty part of a row,
        # which says nothing. The third refusal in a row has other words.
        said, words = pg.locator(".cchordhint"), set()
        for _ in range(150):
            pg.mouse.click(box["x"] + 10, box["y"] + 10)
            pg.locator("#cfind").focus()
            words.update(said.all_inner_texts())
            pg.wait_for_timeout(130)
            held, counted = _held_and_counted(_pressed(pg))
            if held >= 5 and counted:
                break
        assert held >= 5 and counted, (held, counted)
        assert any(re.search("had just moved|keeps moving", w) for w in words), words
        pg.frames[-1].evaluate("clearInterval(window.on); window.calm = true")
        pg.evaluate("window.calm = true")
        pg.wait_for_timeout(700)
        pg.wait_for_function("presses.still()")
        left = comments.list_for_artifact(db, ident, include_resolved=True)
        assert all(r.resolved_at is None for r in left)
        pg.evaluate("presses.off = true")
        rows[1].locator(".crow").click()
        rows[1].get_by_role("button", name="Resolve").click(no_wait_after=True)
        pg.locator(".ctoast", has_text="Resolved").wait_for(timeout=8000)
        assert not errors, errors
    finally:
        ctx.close()


def test_a_tap_beside_the_question_is_not_a_lost_press(browser, served, db):
    """Tapping the page's own words, swiping over the place and a mouse report nothing."""
    origin, _ = served
    page, row = _placed(db)
    ctx, pg, errors = _phone(browser, origin, page.id)
    try:
        _lifted(pg)
        pg.wait_for_timeout(300)
        pg.frames[-1].get_by_text("after").tap()
        form = _form(pg, row)
        press(form.locator("label.opt").first, touch=True)
        assert form.locator("input[value=a]").is_checked()
        pg.add_style_tag(content=".sheet .ask,.sheet .ask *{pointer-events:none}")
        box = pg.locator(f"#q-{row.id}").bounding_box()
        pg.mouse.click(box["x"] + 30, box["y"] + 30)
        pg.wait_for_timeout(400)
        assert pg.evaluate(LIFTED) and pg.locator(".lostpress").count() == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_an_answered_question_stays_at_its_place(browser, served, db):
    """After Send the card stays where the page asks, options off and a box for a remark;
    its line in the list below says where it is. A page that marks no place has it there."""
    origin, _ = served
    page, row = _placed(db, tall=30)
    for width in (1280, 390):
        ctx, pg, errors = _open_page(browser, origin, page.id, width)
        try:
            _lifted(pg)
            if width == 1280:
                form = _form(pg, row)
                press(form.locator("label.opt").nth(1))
                with pg.expect_navigation():
                    press(form.locator(".send"))
                _lifted(pg)
            card = pg.locator(".sheet .ask.done")
            assert card.locator(".q").inner_text() == row.question
            assert card.locator("input[type=radio]:not([disabled])").count() == 0
            assert card.locator("[name=body]").is_visible()
            held = pg.frames[-1].evaluate(
                "() => parseFloat(document.querySelector('[data-artifact-decision]')"
                ".style.minHeight)"
            )
            assert abs(held - card.bounding_box()["height"]) <= 1
            entry = pg.locator(f"#set-{row.id} .settled-body")
            said = entry.evaluate("e => getComputedStyle(e, '::after').content")
            assert "at its place in the page" in said
            assert not errors, errors
        finally:
            ctx.close()


def test_two_answered_questions_each_keep_their_mark(browser, served, db):
    """The options of answered questions stand in no form, so one name for all of them made
    them one group: only the last answer on the page was marked, and a remark sent with an
    earlier one came back as not sent."""
    origin, ident = served
    first, second = _ask(db, ident), _ask(db, ident, "And the spare key?")
    decisions.answer(db, second.id, letter="a", by="jeremy")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, first)
        press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("keep a copy")
        with pg.expect_navigation():
            press(form.locator(".send"))
        assert _answer(db, first) == ("b", "keep a copy")
        _open_settled(pg)
        for row, letter in ((first, "b"), (second, "a")):
            card = pg.locator(f"#set-{row.id}")
            assert card.locator("input:checked").get_attribute("value") == letter
            assert card.locator(".nreply textarea").input_value() == ""
            assert card.locator(".unsent.on").count() == 0
        assert not errors, errors
    finally:
        ctx.close()


def _refuse_posts(ctx, times=1):
    """The next `times` posts are answered 503, as when the save fails."""
    ctx.route(
        lambda url: "/d/" in url or "/c/" in url,
        lambda route: (
            route.fulfill(status=503, content_type="text/html", body="Not saved")
            if route.request.method == "POST"
            else route.fallback()
        ),
        times=times,
    )


def _send_refused(ctx, pg, box):
    _refuse_posts(ctx)
    with pg.expect_navigation():
        press(box.locator("xpath=ancestor::form").get_by_role("button", name="Send"))
    assert "Not saved" in pg.content()


@pytest.mark.parametrize("width", (1280, 390))
def test_after_send_the_question_is_in_view_on_a_long_page(browser, served, db, width):
    """The page grows while it loads, so one jump at the start ends far above the question.
    The view goes along until the page stands still, but never against the reader."""
    origin, _ = served
    page, row = _placed(db, tall=120)
    if width == 390:
        ctx, pg, errors = _phone(browser, origin, page.id)
    else:
        ctx, pg, errors = _open_page(browser, origin, page.id, width)
    seen = (
        "() => { const r = document.querySelector('.sheet .ask').getBoundingClientRect();"
        " return r.top >= 40 && r.bottom <= innerHeight }"
    )
    try:
        _lifted(pg)
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        # The question hangs over the page's end until the page makes room for it. Only the
        # window may scroll then: the page's own box would snap back and take the view along.
        pg.add_init_script(
            "document.addEventListener('scroll', e => {"
            " if (e.target.id === 'artifact-sheet') window.inner = true}, true)"
        )
        with pg.expect_navigation():
            press(form.locator(".send"))
        _lifted(pg)
        pg.wait_for_function(seen, timeout=4000)
        pg.wait_for_timeout(600)
        assert pg.evaluate(seen)
        assert not pg.evaluate("window.inner"), "the page's own box was scrolled"
        # The reader moves on: a page that changes its size does not fetch them back.
        # (Within the five seconds, so it is the scroll that ends it.)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(100)
        pg.frames[-1].evaluate("document.body.style.paddingBottom = '700px'")
        pg.wait_for_timeout(600)
        assert pg.evaluate("scrollY") == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_the_box_around_the_page_cannot_be_scrolled(browser, served, db):
    """A question may hang over the page's end until the page makes room. The browser, going to
    the address's #note by itself, would scroll the box around the page as well as the window."""
    origin, _ = served
    page, _row = _placed(db, tall=120)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _lifted(pg)
        moved = pg.evaluate("""() => {
            const box = document.getElementById("artifact-sheet"), low = document.createElement("div");
            low.style.cssText = "position:absolute;height:300px;width:10px;top:" + box.clientHeight + "px";
            box.appendChild(low); low.scrollIntoView({block: "end"}); box.scrollTop += 50;
            const at = box.scrollTop; low.remove(); return at}""")
        assert moved == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_the_view_goes_along_after_the_page_got_shorter(browser, served, db):
    """The browser cannot leave the view below the page's end: that is not the reader's hand."""
    origin, _ = served
    page, row = _placed(db, tall=120)
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    near = (
        "() => { const r = document.querySelector('.sheet .ask').getBoundingClientRect();"
        " return Math.abs((r.top + r.bottom - innerHeight) / 2) < 150 }"
    )
    try:
        _lifted(pg)
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        with pg.expect_navigation():
            press(form.locator(".send"))
        _lifted(pg)
        pg.wait_for_function(near, timeout=4000)
        pg.frames[-1].evaluate(
            "() => {for (const p of [...document.querySelectorAll('p')].slice(-12)) p.remove()}"
        )
        pg.wait_for_timeout(200)
        moved = pg.evaluate("scrollY")
        # Then the page grows above the question.
        pg.frames[-1].evaluate("document.body.style.paddingTop = '700px'")
        pg.wait_for_function(
            f"y => scrollY > y + 300 && ({near})()", arg=moved, timeout=4000
        )
        assert not errors, errors
    finally:
        ctx.close()


def test_a_remark_with_the_same_letter_is_kept_when_the_save_fails(browser, served, db):
    """An agent wrote (a) down for him; he adds only a remark. The letter on the server is
    then the one he sent, whether the save worked or not: the remark tells the two apart."""
    origin, ident = served
    row = _ask(db, ident)
    decisions.record_elsewhere(
        db,
        row.id,
        letter="a",
        note="as he said",
        source="terminal",
        recorded_by="seat",
    )
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _open_settled(pg)
        note = _form(pg, row).locator("[name=note]")
        note.fill('only "until" spring\n& no longer')
        _send_refused(ctx, pg, note)
        pg.goto(f"{origin}/a/{ident}")
        _open_settled(pg)
        _said(pg, row, "Your remark is not sent yet.")
        assert note.input_value() == 'only "until" spring\n& no longer'
        with pg.expect_navigation():
            note.press("Control+Enter")
        assert _answer(db, row) == ("a", 'only "until" spring\n& no longer')
        assert pg.evaluate("Object.keys(localStorage).length") == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_a_remark_alone_is_kept_when_the_save_fails(browser, served, db):
    """Also on the address that names the question, where a sent remark leads too."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 390, hash_=f"#note-{row.id}")
    try:
        note = _form(pg, row).locator("[name=note]")
        note.fill("which house?")
        _send_refused(ctx, pg, note)
        pg.goto(f"{origin}/a/{ident}#note-{row.id}")
        _said(pg, row, "Your remark is not sent yet.")
        assert note.input_value() == "which house?"
        with pg.expect_navigation():
            note.press("Control+Enter")
        # Saved: gone from the box on every way back, with the agent's reply after it too.
        root = comments.note_threads(db, ident)[row.id][-1]
        comments.add(
            db,
            artifact_id=ident,
            author_kind="agent",
            author="seat",
            body="the old one",
            thread_root=root.id,
        )
        for path in (f"/a/{ident}", "/inbox"):
            pg.goto(f"{origin}{path}")
            _said(pg, row, IDLE)
            assert note.input_value() == ""
        assert [m.body for m in comments.note_threads(db, ident)[row.id]] == [
            "which house?",
            "the old one",
        ]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_remark_under_an_answer_is_kept_when_the_save_fails(browser, served, db):
    """The box under a final answer, for the first remark and for the next one."""
    origin, ident = served
    row = _ask(db, ident)
    decisions.answer(db, row.id, letter="a", by="jeremy")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    said = []
    try:
        for words in ("b after all", "or c"):
            box = pg.locator(f"#note-{row.id} .nreply textarea")
            _open_settled(pg)
            box.fill(words)
            _send_refused(ctx, pg, box)
            pg.goto(f"{origin}/a/{ident}")
            _open_settled(pg)
            assert box.input_value() == words
            with pg.expect_navigation():
                box.press("Control+Enter")
            said.append(words)
            thread = comments.note_threads(db, ident)[row.id]
            assert [m.body for m in thread] == said
            assert box.input_value() == ""
        assert not errors, errors
    finally:
        ctx.close()


DRAFTS = """() => [localStorage, sessionStorage].flatMap(s => Object.keys(s)
  .filter(k => /^ream-answer:|^artifact-form:|unsent/.test(k)).map(k => s.getItem(k)))
  .filter(v => v !== "[]").sort()"""


def _sign_in(ctx, db, person="jeremy"):
    ctx.add_cookies(
        [
            {
                "name": signin.SESSION_COOKIE,
                "value": signin.open_session(db, person, datetime.now(UTC)),
                "domain": "127.0.0.1",
                "path": "/",
                "secure": True,
            }
        ]
    )


@pytest.fixture()
def signed_in(browser, served, db):
    """A browser with sign-in on: an unsent choice, and a comment left unfinished in a tab."""
    origin, ident = served
    row = _ask(db, ident)
    with db.connect() as conn:
        owner.seed_person(conn, "jeremy")
    with settings.override(gallery_sign_in="on"):
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx.route("https://*.tenfourty.com/**", _forward(origin))
        _sign_in(ctx, db)
        pg = ctx.new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(f"{origin}/a/{ident}")
        pg.evaluate(
            """() => sessionStorage.setItem("ream.comments.unsent:"
              + location.pathname.split("/")[2],
              JSON.stringify([{quote: "words", anchor: {}, text: "half a comment"}]))"""
        )
        pg.evaluate(
            """() => sessionStorage.setItem("artifact-form:jeremy:"
              + location.pathname.split("/")[2] + ":f",
              JSON.stringify({why: "half a form"}))"""
        )
        pg.reload()
        _form(pg, row).locator("[name=note]").fill("half a remark")
        yield ctx, pg, row
        ctx.close()


def _kept(pg):
    return " ".join(pg.evaluate(DRAFTS))


def test_signing_out_deletes_what_was_not_sent_in_every_tab(signed_in, served):
    ctx, pg, row = signed_in
    origin, _ = served
    other = ctx.new_page()
    other.goto(f"{origin}/")  # the wall: no question there, and the menu is
    assert "half a remark" in _kept(pg) and "half a comment" in _kept(pg)
    assert "half a form" in _kept(pg)
    other.locator("details.profile > summary").click()
    with other.expect_navigation():
        other.get_by_role("button", name="Sign out").click()
    assert "You are signed out." in other.content()
    pg.wait_for_function("() => !Object.keys(localStorage).length", timeout=5000)
    assert _kept(pg) == _kept(other) == ""
    assert _form(pg, row).locator("[name=note]").input_value() == ""
    _said(pg, row, IDLE)
    assert "half a comment" not in pg.content()
    assert not pg.errors, pg.errors


def test_another_person_does_not_find_them_and_the_same_one_does(signed_in, served, db):
    ctx, pg, row = signed_in
    origin, ident = served
    _sign_in(ctx, db)  # the session ran out, and he signs in again
    pg.goto(f"{origin}/a/{ident}")
    _said(pg, row, "Your remark is not sent yet.")
    assert "half a comment" in _kept(pg) and "half a comment" in pg.content()
    assert "half a form" in _kept(pg)
    with db.connect() as conn:
        conn.execute(
            "insert into person (id, name, created_at) values (%s, %s, %s)",
            ("sam", "Sam", datetime.now(UTC)),
        )
    _sign_in(ctx, db, "sam")
    pg.goto(f"{origin}/")  # any page of theirs does it
    assert pg.locator("body").get_attribute("data-viewer") == "sam"
    assert _kept(pg) == ""
    assert not pg.errors, pg.errors


def test_another_person_signing_in_clears_the_tabs_of_the_one_before(
    signed_in, served, db
):
    """And a tab that did not hear of it sends nothing: the words stay in their box."""
    ctx, pg, row = signed_in
    origin, ident = served
    deaf = ctx.new_page()
    deaf.add_init_script(
        "window.addEventListener('storage',e=>e.stopImmediatePropagation(),true)"
    )
    deaf.goto(f"{origin}/a/{ident}")
    with db.connect() as conn:
        conn.execute(
            "insert into person (id, name, created_at) values (%s, %s, %s)",
            ("sam", "Sam", datetime.now(UTC)),
        )
    _sign_in(ctx, db, "sam")
    other = ctx.new_page()
    other.goto(f"{origin}/")
    pg.wait_for_function(
        "() => !document.querySelector('form.choose [name=note]').value", timeout=5000
    )
    assert "half a comment" not in pg.content()
    said = deaf.evaluate(
        """async () => {const r = await fetch(document.querySelector("form.choose").action,
          {method: "POST", body: new URLSearchParams({letter: "a"})});
          return [r.status, (await r.json()).detail]}"""
    )
    assert said[0] == 409 and said[1].startswith("Somebody else is signed in now")
    with db.connect() as conn:
        left = conn.execute("select answer from decision where id = %s", (row.id,))
        assert left.fetchone()[0] is None
    assert not pg.errors, pg.errors


@pytest.mark.parametrize("sending", [True, False])
def test_signing_out_forgets_a_picture_and_what_was_on_its_way(
    signed_in, served, sending
):
    """A comment with a picture, open or being sent in another tab: when it comes back as not
    sent after the sign-out, neither words nor picture are kept for whoever comes next."""
    ctx, pg, _ = signed_in
    origin, _ = served
    go = _slow_picture(ctx, ["gone"])
    pg.click(".cbtn")
    pg.locator(".cdrafts button").click()
    card = pg.locator(".wcard")
    _with_picture(card, "half a comment" if sending else "")
    if sending:
        # The picture was read and made the card larger: Send has only now got its place.
        press(card.get_by_role("button", name="Send"))
        _until(pg, lambda: go.held)
    other = ctx.new_page()
    other.goto(f"{origin}/")
    other.locator("details.profile > summary").click()
    with other.expect_navigation():
        other.get_by_role("button", name="Sign out").click()
    card.wait_for(state="hidden")
    if sending:
        go()
        pg.wait_for_function(
            "() => !document.querySelector('.wcard form').dataset.busy", timeout=5000
        )
    assert _kept(pg) == ""
    assert pg.locator(".cdrafts button").count() == 0
    assert pg.locator(".wcard .cpic").count() == 0
    assert card.locator("[name=body]").input_value() == ""
    assert not pg.errors, pg.errors


@pytest.mark.parametrize("sending", [True, False])
def test_signing_out_forgets_a_reply(signed_in, served, db, sending):
    """The same for a reply in the list: words, mark and picture."""
    ctx, pg, _ = signed_in
    origin, ident = served
    root = _asked(db, ident)
    pg.goto(f"{origin}/a/{ident}")
    go = _slow_picture(ctx, ["gone"])
    row = _row(pg, root)
    row.locator("label.opt").nth(1).click()
    # A change to one's own comment is unsent words too.
    row.locator(".cedit > summary").click()
    row.locator(".cedform textarea").fill("half a change")
    _with_picture(row.locator("form.creply"), "half an answer")
    if sending:
        row.locator("form.creply > button[type=submit]").click()
        _until(pg, lambda: go.held)
    other = ctx.new_page()
    other.goto(f"{origin}/")
    other.locator("details.profile > summary").click()
    with other.expect_navigation():
        other.get_by_role("button", name="Sign out").click()
    box = row.locator("form.creply [name=body]")
    _until(pg, lambda: box.input_value() == "")
    if sending:
        go()
        _until(pg, box.is_editable)
    assert box.input_value() == ""
    assert row.locator("input:checked, .cpic").count() == 0
    assert row.locator(".cpics-say").text_content() == ""
    assert "Not sent yet" not in row.locator(".clast").text_content()
    assert "half a change" not in row.locator(".cedform textarea").input_value()
    assert not pg.errors, pg.errors


def test_a_reply_begun_stays_when_the_answer_above_it_is_sent(browser, served, db):
    """An agent wrote (a) down for him and there is talk under it. He begins a reply, then
    puts the answer right: sending that takes nothing else away."""
    origin, ident = served
    row = _ask(db, ident)
    decisions.record_elsewhere(
        db, row.id, letter="a", note="", source="terminal", recorded_by="seat"
    )
    comments.add(
        db,
        artifact_id=ident,
        author_kind="agent",
        author="seat",
        body="noted",
        anchor={"kind": "decision", "decision_id": row.id},
    )
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    reply = pg.locator(f"#note-{row.id} .nreply textarea")
    try:
        _open_settled(pg)
        reply.fill("a reply not sent yet")
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        with pg.expect_navigation():
            press(form.locator(".send"))
        assert _answer(db, row) == ("b", "")
        for _ in range(2):
            assert reply.input_value() == "a reply not sent yet"
            pg.reload()
        # The answer did arrive, and only the reply is still kept here.
        assert pg.evaluate("Object.keys(localStorage)") == [
            f"ream-answer:jeremy:remark:{row.id}"
        ]
        assert not errors, errors
    finally:
        ctx.close()


def test_a_remark_is_not_taken_for_sent_because_the_card_has_its_word(
    browser, served, db
):
    """The save fails, and an app notes the same letter for him: his short remark is part of a
    word on the card, and still nobody has got it."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        note = form.locator("[name=note]")
        note.fill("a")
        _send_refused(ctx, pg, note)
        decisions.answer(db, row.id, letter="b", by="jeremy")
        pg.goto(f"{origin}/a/{ident}")
        _open_settled(pg)
        box = pg.locator(f"#set-{row.id} .nreply textarea")
        assert box.input_value() == "a"
        assert not errors, errors
    finally:
        ctx.close()


def test_words_from_an_old_tab_go_below_a_remark_begun_in_a_new_one(
    browser, served, db
):
    """Answered in one tab, where a remark is begun; the other still shows the open question
    and its Send is refused. Both texts wait in the one box, in both tabs, and are sent."""
    origin, ident = served
    row = _ask(db, ident)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    box = f"#set-{row.id} .nreply textarea"
    both = "begun in the new tab\nwords from the old tab"
    try:
        decisions.answer(db, row.id, letter="a", by="jeremy")
        new = ctx.new_page()
        new.goto(f"{origin}/a/{ident}")
        _open_settled(new)
        new.locator(box).fill("begun in the new tab")
        form = _form(pg, row)
        press(form.locator("label.opt").nth(1))
        form.locator("[name=note]").fill("words from the old tab")
        with pg.expect_navigation():
            press(form.locator(".send"))
        assert "That answer stands" in pg.content()
        pg.goto(f"{origin}/a/{ident}")
        for _ in range(2):
            _open_settled(pg)
            assert pg.locator(box).input_value() == both
            pg.reload()
        new.wait_for_function(
            "([q, t]) => document.querySelector(q).value === t", arg=[box, both]
        )
        new.locator(box).press("Control+End")
        new.keyboard.type("!")
        with new.expect_navigation():
            new.keyboard.press("Control+Enter")
        assert comments.note_threads(db, ident)[row.id][-1].body == both + "!"
        assert _answer(db, row) == ("a", "")
        assert new.evaluate("Object.keys(localStorage).length") == 0
        assert not errors, errors
    finally:
        ctx.close()
