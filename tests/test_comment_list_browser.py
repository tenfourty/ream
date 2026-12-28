"""The one list of comments, in a REAL browser.

One list in place of the Open and Resolved tabs: what waits for the person, what is with the
agent, and what is resolved. These hold what markup cannot show: a row opens in place and
takes the page to its words, the search looks everywhere, the page's questions have rows
too, and all of it stays right while the page is open.

Needs the system's headless browser, as test_panel_browser.py does (same fixtures).
"""

import re

import pytest
from playwright.sync_api import expect
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _mark,
    _marks_painted,
    _open_page,
    _rest_on,
    browser,
    press,
    served,
)

from ream import comments, decisions, holds, people, thumbs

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


def _say(db, ident, body, *replies, at=None):
    """A thread of the person's, with the agent's replies under it."""
    root = (
        _mark(db, ident, at, body)
        if at
        else comments.add(
            db, artifact_id=ident, author_kind="human", author="jeremy", body=body
        )
    )
    for words in replies:
        comments.add(
            db,
            artifact_id=ident,
            author_kind="agent",
            author="seat",
            body=words,
            agent="seat",
            thread_root=root.id,
        )
    return root


def _ask(db, ident, question):
    return decisions.ask(
        db,
        agent="seat",
        artifact_id=ident,
        question=question,
        options=[
            {"letter": "a", "label": "In the house"},
            {"letter": "b", "label": "Split in two"},
        ],
    )


def _rows(pg, group):
    return [
        t.strip()
        for t in pg.locator(
            f"#comments .{group} .threads > li:visible"
        ).all_inner_texts()
    ]


def _panel(pg):
    pg.locator(".cbtn").click()
    pg.locator("#cfind").wait_for(state="visible", timeout=5000)


def test_the_list_has_what_waits_for_him_first_and_a_row_opens_in_place(
    browser, served, db
):
    origin, ident = served
    far = _say(db, ident, "Why so much?", "Because.", at=30)
    mine = _say(db, ident, "Thanks for this")
    done = _say(db, ident, "Old matter")
    comments.resolve(db, done.id, by="jeremy", agent=None)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        assert pg.inner_text(".cbtn .cn") == "1 for you"
        _panel(pg)
        (you,), (sent,) = _rows(pg, "cg-you"), _rows(pg, "cg-sent")
        assert "Paragraph 30" in you and "Because." in you
        assert "Thanks for this" in sent
        assert not pg.locator(f"#thread-{done.id}").is_visible()

        before = pg.evaluate("scrollY")
        li = pg.locator(f"#thread-{far.id}")
        assert not li.locator("form.creply").is_visible()
        li.locator(".crow").click()
        assert li.locator(".cstate").inner_text() == "The agent answered"
        # Every open thread has its own reply box, picture button and note, and Resolve.
        for part in (".creply [name=body]", ".cattach", "form.cresolve button"):
            assert li.locator(part).first.is_visible(), part
        pg.wait_for_function("b => Math.abs(scrollY - b) > 400", arg=before)
        # One open at a time, and pressing the row again shuts it where it is.
        pg.locator(f"#thread-{mine.id} .crow").click()
        assert not li.locator(".creply [name=body]").is_visible()
        pg.locator(f"#thread-{mine.id} .crow").click()
        assert not pg.locator(f"#thread-{mine.id} .creply [name=body]").is_visible()
        assert not errors, errors
    finally:
        ctx.close()


def test_the_search_looks_in_everything_and_escape_empties_it_first(
    browser, served, db
):
    origin, ident = served
    _say(db, ident, "About the backup", "It runs at night")
    _say(db, ident, "Something else")
    done = _say(db, ident, "The backup of last year")
    comments.resolve(db, done.id, by="jeremy", agent=None)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        find = pg.locator("#cfind")
        find.fill("BACKUP")
        assert len(_rows(pg, "cg-you")) == 1
        assert _rows(pg, "cg-sent") == []
        assert not pg.locator(".cg-sent").is_visible(), "an empty group has no heading"
        assert len(_rows(pg, "cpane-resolved")) == 1, "resolved ones are found too"
        find.fill("at night")
        assert len(_rows(pg, "cg-you")) == 1 and not _rows(pg, "cpane-resolved")
        find.fill("zebra")
        assert (
            pg.inner_text("#comments .cnone")
            == "No comment has \u201czebra\u201d in it."
        )
        find.press("Escape")
        assert find.input_value() == "" and find.is_visible()
        assert len(_rows(pg, "cg-sent")) == 1
        assert _rows(pg, "cpane-resolved") == [], "the fold is shut again"
        find.press("Escape")
        assert not find.is_visible(), "the second one closes the list"
        assert not errors, errors
    finally:
        ctx.close()


def test_a_question_has_a_row_that_leads_to_its_card(browser, served, db):
    origin, ident = served
    row = _ask(db, ident, "Where should the key live?")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        assert pg.inner_text(".cbtn .cn") == "1 for you"
        _panel(pg)
        ask = pg.locator(f'#comments li[data-ask="{row.id}"]')
        assert "Where should the key live?" in ask.inner_text()
        assert "Answer it on the page." in ask.inner_text()
        ask.locator("button").click()
        card = pg.locator(f'form.choose[action="/d/{row.id}/answer"]')
        pg.wait_for_function(
            "() => document.activeElement && document.activeElement.type === 'radio'"
        )
        press(card.locator("label.opt").nth(1))
        ask.get_by_text("(b) is not sent yet.").wait_for(timeout=5000)
        with pg.expect_navigation():
            press(card.get_by_role("button", name="Send"))
        assert pg.locator(".cbtn .cn").count() == 0
        pg.locator("#cpane-resolved > summary").click()
        assert "Your answer: (b) Split in two" in ask.inner_text()
        assert not errors, errors
    finally:
        ctx.close()


def test_a_half_typed_reply_shows_on_its_row_and_an_answer_moves_it_up(
    browser, served, db
):
    """The agent's reply arrives while the page is open: the thread moves under "For you",
    stays open, and what was being typed is still there."""
    origin, ident = served
    root = _say(db, ident, "Say more here")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        li.locator(".creply [name=body]").fill("half a rep")
        comments.add(
            db,
            artifact_id=ident,
            author_kind="agent",
            author="seat",
            body="MORE SAID",
            agent="seat",
            thread_root=root.id,
        )
        pg.locator(f".cg-you #thread-{root.id}").wait_for(timeout=10000)
        assert li.locator(".creply [name=body]").input_value() == "half a rep"
        assert li.locator(".creply [name=body]").is_visible(), "it is still open"
        assert pg.inner_text(".cbtn .cn") == "1 for you"
        li.locator(".crow").click()
        assert li.locator(".clast").inner_text() == "Not sent yet: half a rep"
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_a_row_shows_the_comment_at_its_place(browser, served, db):
    origin, ident = served
    far = _say(db, ident, "Why so much?", "Because.", at=30)
    whole = _say(db, ident, "Good page")
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        _panel(pg)
        # The whole page has no place to go to: that one opens in the list.
        pg.locator(f"#thread-{whole.id} .crow").click()
        assert pg.locator(f"#thread-{whole.id} .creply [name=body]").is_visible()
        pg.locator(f"#thread-{far.id} .crow").click()
        card = pg.locator(".hovercard")
        card.wait_for(state="visible", timeout=8000)
        assert "Because." in card.inner_text()
        assert not pg.locator("#cfind").is_visible(), "the list closed"
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    finally:
        ctx.close()


def test_all_pages_leads_to_older_conversations_and_stays_there(browser, served, db):
    """203 on this page: the newest 200, then the other three. The bar's number stays the
    page's own, the search says it looked only in what is listed, and a comment made
    meanwhile does not take the reader back to the newest."""
    origin, ident = served
    for n in range(203):
        _say(db, ident, f"word{n:03d}")
    ctx, pg, errors = _open_page(browser, origin, f"{ident}?comments=all", 1280)
    try:
        _panel(pg)
        rows = pg.locator("#comments li.thread")
        bar = pg.locator(".cbtn .cn")
        assert rows.count() == 200 and bar.inner_text() == "203"
        pg.locator("#cfind").fill("word001")
        assert (
            pg.inner_text("#comments .cnone")
            == "No comment listed here has \u201cword001\u201d in it."
        )
        pg.get_by_role("link", name="Older ones").click()
        pg.wait_for_url("**older=**")
        pg.locator("#cfind").wait_for(state="visible", timeout=5000)
        assert rows.count() == 3 and bar.inner_text() == "203"
        _say(db, ident, "a new one")
        expect(bar).to_have_text("204", timeout=8000)
        assert rows.count() == 3 and "word001" in rows.nth(1).inner_text()
        pg.get_by_role("link", name="Newest").click()
        pg.wait_for_url("**?comments=all#comments")
        pg.get_by_text("a new one").first.wait_for(timeout=5000)
        assert rows.count() == 200
        assert not errors, errors
    finally:
        ctx.close()


def test_a_key_typed_measures_nothing_in_the_closed_rows(browser, served, db):
    """Measuring one control in a closed row makes the browser lay that row out. Done for
    every row at each key, a page with 200 comments stood still while the reader typed."""
    origin, ident = served
    for n in range(5):
        _say(db, ident, f"word{n}")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator("#comments li.thread").first
        li.locator(".crow").click()
        box = li.locator(".creply [name=body]")
        box.click()
        pg.evaluate(
            """()=>{var real=Element.prototype.getBoundingClientRect;window.nDrawn=window.nClosed=0;
            Element.prototype.getBoundingClientRect=function(){
              if(this.closest("#comments"))this.checkVisibility()?window.nDrawn++:window.nClosed++;
              return real.call(this)}}"""
        )
        box.press("a")
        assert box.input_value() == "a"
        assert pg.evaluate("window.nDrawn") > 0, "the panel is still watched"
        assert pg.evaluate("window.nClosed") == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_a_row_the_page_had_opened_takes_no_press_at_once(browser, served, db):
    """What is in a closed row is not measured. When a row opens for a message or a refresh, what
    comes up in it is new: a press on it at once does nothing, one after the pause counts. So
    too right after a message that no script acts on."""
    origin, ident = served
    for n in range(2):
        _say(db, ident, f"word{n}")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        pg.wait_for_timeout(700)
        got = pg.evaluate("""async () => {
          const row = document.querySelector("#comments li.thread details.cit"), through = [],
            button = [...row.querySelectorAll("button")].find(b => b.textContent === "Resolve"),
            wait = ms => new Promise(done => setTimeout(done, ms));
          // Whether the press counts, seen where it would arrive; nothing is sent.
          button.addEventListener("click", e => {through.push(e.detail); e.preventDefault()});
          const press = () => {
            for (const [kind, name] of [[PointerEvent, "pointerdown"], [MouseEvent, "click"]])
              button.dispatchEvent(new kind(name, {bubbles: true, cancelable: true, detail: 1}));
            return through.length};
          const all = [];
          for (const message of [false, true]) {
            const drawn = button.checkVisibility();
            if (message) dispatchEvent(new MessageEvent("message", {data: 7}));
            row.open = true;
            document.dispatchEvent(new CustomEvent("ream-look"));  // as after each of the page's
            const before = through.length, at_once = press() - before;
            await wait(700);
            all.push([drawn, at_once, press() - before]);
            row.open = false; await wait(700);
          }
          return all}""")
        assert got == [[False, 0, 1], [False, 0, 1]]
        assert not errors, errors
    finally:
        ctx.close()


def test_with_scripts_off_the_list_still_opens_and_its_rows_too(browser, served, db):
    origin, ident = served
    root = _say(db, ident, "Say more here")
    ctx, pg, _errors = _open_page(
        browser, origin, ident, 1280, js=False, hash_="#comments"
    )
    try:
        assert not pg.locator("#cfind").is_visible(), "a search that cannot search"
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        assert li.locator("form.creply [name=body]").is_visible()
        assert pg.locator("#cwhole [name=body]").is_visible()
        assert pg.locator("#comments .cscope a", has_text="All pages").is_visible()
    finally:
        ctx.close()


def test_comments_left_unsent_say_so_and_are_sent_from_the_list(
    browser, served, db, monkeypatch
):
    """A person's own comments that no verdict sends: the open page learns that the review is
    over, says how many are not sent and why, and one press sends them."""
    origin, ident = served
    ann = people.Person(id="ann", name="Ann", is_owner=False)
    monkeypatch.setattr(people, "owner_person", lambda: ann)
    review = decisions.ask_review(db, agent="seat", artifact_id=ident, mode="held")
    with db.connect() as conn:
        conn.execute(
            "update decision set addressed_to = 'ann' where id = %s", (review.id,)
        )
    for body in ("Shorter, please", "And a date"):
        comments.add(
            db, artifact_id=ident, author_kind="human", author="ann", body=body
        )
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        note = pg.locator("#comments .cunsent")
        assert note.count() == 0 and pg.locator("#comments .htag").count() == 2
        # The page's owner ends it elsewhere, so nothing of Ann's goes with it.
        with db.connect() as conn:
            conn.execute(
                "update decision set addressed_to = null where id = %s", (review.id,)
            )
        decisions.answer(db, review.id, letter="a", by="jeremy")
        expect(note).to_contain_text("2 comments of yours are not sent.", timeout=8000)
        expect(note).to_contain_text("The review ended before you sent them.")
        assert holds.held_count(db, ident, "ann") == 2
        press(note.get_by_role("button", name="Send them now"))
        pg.wait_for_url("**#comments")
        expect(pg.locator("#comments .htag")).to_have_count(0, timeout=8000)
        assert note.count() == 0 and holds.held_count(db, ident, "ann") == 0
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("key", [False, True])
def test_undo_asks_before_it_sends_words_that_were_never_sent(browser, served, db, key):
    """The start of a thread is deleted unsent and the review ends: the thread goes without its
    words. Undo says that it would send them, and only another press does, not the second one
    of a double click."""
    origin, ident = served
    review = decisions.ask_review(db, agent="seat", artifact_id=ident, mode="held")
    root = _mark(db, ident, 3, "Shorter, please")
    comments.add(
        db,
        artifact_id=ident,
        author_kind="human",
        author="jeremy",
        body="And a date",
        thread_root=root.id,
    )
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        row = pg.locator(f"#comments li.thread[data-mark-id='{root.id}']")
        row.locator(".crow").click()
        row.locator("form.cdel button").first.click()
        toast = pg.locator(".ctoast")
        expect(toast).to_contain_text("Deleted")
        decisions.close(db, "seat", review.id)
        spot = toast.get_by_role("button", name="Undo").bounding_box()
        toast.get_by_role("button", name="Undo").click()
        pg.wait_for_function(
            "() => /never sent/.test(document.querySelector('.ctoast').textContent)"
        )
        assert "Shorter" not in repr(comments.list_for_artifact(db, ident))
        # Undo sends now, and its right end is still a button: what was meant for Undo does nothing.
        send = toast.get_by_role("button", name="Undo and send")
        if key:
            send.focus()
            pg.keyboard.press("Enter")
        else:
            x, y = spot["x"] + spot["width"] - 10, spot["y"] + 10
            assert send.evaluate(
                "(e, [x, y]) => document.elementFromPoint(x, y) === e", [x, y]
            )
            pg.mouse.click(x, y)
        expect(pg.locator(".cchordhint")).to_have_text(
            "That was a little early. Please press again."
        )
        pg.wait_for_timeout(900 if key else 600)
        assert "Shorter" not in repr(comments.list_for_artifact(db, ident))
        send.press("Enter") if key else send.click()
        expect(toast).to_have_count(0)
        assert "Shorter" in repr(comments.list_for_artifact(db, ident))
        assert not errors, errors
    finally:
        ctx.close()


@pytest.mark.parametrize("act", ("Delete", "Resolve"))
def test_undo_arrives_with_the_first_tap_on_a_phone(browser, served, db, act):
    """The notice stands above the card at the bottom. The tap on Undo closed the card first, so
    the notice moved down and the tap reached whatever came under the finger. The notice comes
    up in its place and stays there while the list is fetched anew, so the first tap counts,
    however soon."""
    origin, ident = served
    root = _mark(db, ident, 3, "Shorter, please")
    comments.add(
        db,
        artifact_id=ident,
        author_kind="human",
        author="jeremy",
        body="And a date",
        thread_root=root.id,
    )
    ctx = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    ctx.route("https://*.tenfourty.com/**", _forward(origin))
    pg = ctx.new_page()
    try:
        pg.goto(f"{origin}/a/{ident}")
        pg.locator(".cbtn").tap()
        pg.locator(f"#comments li.thread[data-mark-id='{root.id}'] .crow").tap()
        card = pg.locator(".hovercard")
        # Where Undo is, from when it is there and as often as the window is drawn.
        pg.evaluate("""() => {window.stood = []; (function look() {
          const u = document.querySelector(".ctoast button");
          if (u) {const y = Math.round(u.getBoundingClientRect().top);
            if (y !== stood[stood.length - 1]) stood.push(y)}
          requestAnimationFrame(look)})()}""")
        press(card.get_by_role("button", name=act).first, touch=True)
        toast = pg.locator(".ctoast")
        expect(toast).to_contain_text("Undo")
        expect(card).to_have_count(1 if act == "Delete" else 0)
        toast.get_by_role("button", name="Undo").tap()
        expect(toast).to_have_count(0)
        assert len(pg.evaluate("stood")) == 1, pg.evaluate("stood")
        row = comments.list_for_artifact(db, ident, include_resolved=True)[0]
        assert (row.deleted_at, row.resolved_at) == (None, None)
    finally:
        ctx.close()


def test_a_finger_on_the_card_leaves_it_and_undo_where_they_are(browser, served, db):
    """The card closes when a mouse leaves it. A finger leaves it each time it is lifted: once
    it had moved over the card the card closed, and Undo dropped to the bottom of the window."""
    origin, ident = served
    root = _mark(db, ident, 3, "Shorter, please")
    comments.add(
        db,
        artifact_id=ident,
        author_kind="human",
        author="jeremy",
        body="And a date",
        thread_root=root.id,
    )
    ctx = browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
    )
    ctx.route("https://*.tenfourty.com/**", _forward(origin))
    pg = ctx.new_page()
    try:
        pg.goto(f"{origin}/a/{ident}")
        pg.locator(".cbtn").tap()
        pg.locator(f"#comments li.thread[data-mark-id='{root.id}'] .crow").tap()
        card = pg.locator(".hovercard")
        press(card.get_by_role("button", name="Delete").first, touch=True)
        undo = pg.locator(".ctoast").get_by_role("button", name="Undo")
        expect(undo).to_be_visible()
        expect(card).to_contain_text("Comment deleted")
        pg.wait_for_timeout(1000)  # the list has been fetched anew and the card redrawn
        stood = undo.bounding_box()["y"]
        pg.evaluate("""() => {window.left = 0; document.querySelector(".hovercard")
          .addEventListener("pointerleave", () => {left++})}""")
        top = card.bounding_box()["y"]
        finger = ctx.new_cdp_session(pg)
        for kind, y in (
            ("Start", 90),
            ("Move", 80),
            ("Move", 65),
            ("Move", 50),
            ("Move", 35),
            ("End", None),
        ):
            at = [] if y is None else [{"x": 60, "y": top + y}]
            finger.send(
                "Input.dispatchTouchEvent", {"type": f"touch{kind}", "touchPoints": at}
            )
            pg.wait_for_timeout(
                30
            )  # as a hand moves, so that the window scrolls with it
        pg.wait_for_function("() => left > 0", timeout=5000)
        pg.wait_for_timeout(600)  # the card used to close a quarter of a second later
        expect(card).to_have_count(1)
        assert undo.bounding_box()["y"] == stood
        undo.tap()
        expect(pg.locator(".ctoast")).to_have_count(0)
        row = comments.list_for_artifact(db, ident, include_resolved=True)[0]
        assert row.deleted_at is None
    finally:
        ctx.close()


# -- changing a comment that is already there --------------------------------------------------


def _edit_box(where):
    press(where.locator(".cedit > summary").first)
    box = where.locator(".cedform textarea").first
    expect(box).to_be_focused()
    return box


def _body(db, ident, comment_id):
    rows = comments.list_for_artifact(db, ident, include_resolved=True)
    return next(r.body for r in rows if r.id == comment_id)


def test_ones_own_comment_is_changed_in_its_place(browser, served, db):
    """The words become a box; what is typed survives an answer that arrives meanwhile, and once
    sent "edited" stays where it is when it opens to before and now."""
    origin, ident = served
    root = _say(db, ident, "Make it Friday")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        box = _edit_box(li)
        assert box.input_value() == "Make it Friday"
        box.fill("Make it Saturday")
        box.evaluate("i => i.setSelectionRange(4, 6)")
        comments.add(
            db,
            artifact_id=ident,
            author_kind="agent",
            author="seat",
            body="IT IS FRIDAY NOW",
            agent="seat",
            thread_root=root.id,
        )
        li.get_by_text("IT IS FRIDAY NOW").last.wait_for(timeout=10000)
        assert box.is_visible() and box.input_value() == "Make it Saturday"
        expect(box).to_be_focused()
        assert box.evaluate("i => [i.selectionStart, i.selectionEnd]") == [4, 6]
        assert _body(db, ident, root.id) == "Make it Friday", "nothing went by itself"
        press(li.locator(".cedform").get_by_role("button", name="Send"))
        word = li.locator(".cedited > summary")
        word.wait_for(timeout=8000)
        assert _body(db, ident, root.id) == "Make it Saturday"
        assert li.locator(".cstate").inner_text() == "With the agent"
        # In one step: the list may be drawn anew between finding the word and measuring it.
        at = """id => {const r = document.querySelector('#thread-' + id + ' .cedited > summary')
          .getBoundingClientRect(); return [r.x, r.y, r.width, r.height]}"""
        shut = pg.evaluate(at, root.id)
        word.click()
        assert li.locator(".cedited del").inner_text() == "Friday"
        assert li.locator(".cedited ins").inner_text() == "Saturday"
        assert pg.evaluate(at, root.id) == shut, "the word itself does not move"
        _say(
            db, ident, "ANOTHER ONE"
        )  # the list is drawn anew: what was opened stays open
        pg.get_by_text("ANOTHER ONE").first.wait_for(state="attached", timeout=10000)
        assert li.locator(".cedited ins").is_visible()
        # Other people's comments have no Edit.
        assert li.locator(".cedit").count() == 1
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_a_comment_is_changed_in_its_card(browser, served, db):
    origin, ident = served
    root = _say(db, ident, "Make it Friday", at=3)
    ctx, pg, errors = _open_page(browser, origin, ident, 390)
    try:
        _panel(pg)
        pg.locator(f"#thread-{root.id} .crow").click()
        card = pg.locator(".hovercard")
        card.wait_for(state="visible", timeout=8000)
        _edit_box(card).fill("Make it Saturday")
        press(card.locator(".cedform").get_by_role("button", name="Send"))
        card.locator(".cedited").wait_for(timeout=8000)
        assert _body(db, ident, root.id) == "Make it Saturday"
        assert "Make it Saturday" in card.locator(".cwords").inner_text()
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    finally:
        ctx.close()


def test_a_change_that_does_not_arrive_keeps_its_words(browser, served, db):
    origin, ident = served
    root = _say(db, ident, "Make it Friday")
    ctx, pg, _errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        box = _edit_box(li)
        box.fill("Make it Saturday")
        send = li.locator(".cedform").get_by_role("button", name="Send")
        pg.route("**/c/*/edit", lambda route: route.fulfill(status=503, body=""))
        send.click()
        expect(li.locator(".cedsay")).not_to_be_empty(timeout=8000)
        assert box.is_enabled() and box.input_value() == "Make it Saturday"
        pg.unroute("**/c/*/edit")
        # Meanwhile it was changed in another window: this one says so and loses nothing.
        comments.edit(
            db, root.id, "Make it Sunday", author_kind="human", author="jeremy"
        )
        send.click()
        expect(li.locator(".cedsay")).to_contain_text("another window", timeout=8000)
        assert box.input_value() == "Make it Saturday"
        assert _body(db, ident, root.id) == "Make it Sunday"
    finally:
        ctx.close()


def test_a_change_given_up_leaves_the_comment_as_it_was(browser, served, db):
    """Escape shuts a box nothing was typed in; with words in it, only Cancel does."""
    origin, ident = served
    root = _say(db, ident, "Make it Friday")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        box = _edit_box(li)
        box.press("Escape")
        assert not box.is_visible() and pg.locator("#cfind").is_visible()
        box = _edit_box(li)
        box.fill("Make it Sat")
        box.press("Escape")
        assert _body(db, ident, root.id) == "Make it Friday"
        if not pg.locator("#cfind").is_visible():
            pg.locator(".cbtn").click()
        assert box.is_visible() and box.input_value() == "Make it Sat"
        press(li.locator(".cedform").get_by_role("button", name="Cancel"))
        assert not box.is_visible()
        assert _edit_box(li).input_value() == "Make it Friday"
        assert not errors, errors
    finally:
        ctx.close()


def test_with_scripts_off_a_comment_can_still_be_changed(browser, served, db):
    origin, ident = served
    root = _say(db, ident, "Make it Friday")
    ctx, pg, _errors = _open_page(
        browser, origin, ident, 1280, js=False, hash_="#comments"
    )
    try:
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        li.locator(".cedit > summary").click()
        assert not li.get_by_role("button", name="Cancel").is_visible()
        li.locator(".cedform textarea").fill("Make it Saturday")
        with pg.expect_navigation():
            press(li.locator(".cedform").get_by_role("button", name="Send"))
        assert _body(db, ident, root.id) == "Make it Saturday"
    finally:
        ctx.close()


@pytest.mark.parametrize("what", ("edited", "Edit"))
def test_what_is_pressed_as_the_list_is_drawn_anew_opens(browser, served, db, what):
    """An update that arrives during a press is drawn right after the release: before the browser
    says that the press opened something. It is open in the new list all the same."""
    origin, ident = served
    root = _say(db, ident, "Make it Friday")
    comments.edit(db, root.id, "Make it Saturday", author_kind="human", author="jeremy")
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _panel(pg)
        li = pg.locator(f"#thread-{root.id}")
        li.locator(".crow").click()
        word = li.locator("summary", has_text=re.compile(f"^{what}$"))
        # The page's own timers, held here: the order is this one every time.
        word.evaluate("""s => { const real = window.setTimeout; window.due = [];
          window.setTimeout = (f, ms, ...a) => ms === 1000 ? (window.waits = true, 1)
            : ms === 0 ? (window.due.push(f), 1) : real(f, ms, ...a);
          s.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, button: 0})) }""")
        _say(db, ident, "ANOTHER ONE")
        pg.wait_for_function("() => window.waits", timeout=10000)
        word.evaluate("""s => { s.dispatchEvent(new PointerEvent('pointerup', {bubbles: true}));
          s.click(); window.due.forEach(f => f()) }""")
        assert pg.get_by_text("ANOTHER ONE").count(), "the list was drawn anew"
        if what == "edited":
            expect(li.locator(".cedited ins")).to_have_text("Saturday")
            expect(li.locator(".cedited ins")).to_be_visible(timeout=3000)
        else:
            expect(li.locator(".cedform textarea")).to_be_focused(timeout=3000)
        assert not errors, errors
    finally:
        ctx.close()


def test_the_card_over_ones_own_comment_closes_when_the_pointer_goes(
    browser, served, db
):
    """The words in its Edit box are the comment's own, not a reply begun: the card does not wait
    for them. While the box is open it stays."""
    origin, ident = served
    _say(db, ident, "Make it Friday", at=3)
    ctx, pg, errors = _open_page(browser, origin, ident, 1280)
    try:
        _marks_painted(pg.frames[-1], 1)
        _rest_on(pg, 3)
        card = pg.locator(".hovercard")
        box = _edit_box(card)
        pg.mouse.move(5, 5)
        pg.wait_for_timeout(600)
        assert box.is_visible()
        press(card.locator(".cedform").get_by_role("button", name="Cancel"))
        pg.mouse.move(5, 5)
        card.wait_for(state="detached", timeout=3000)
        assert not errors, errors
    finally:
        ctx.close()
