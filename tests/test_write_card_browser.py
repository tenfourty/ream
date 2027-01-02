"""The writing card: selected words open it beside them, and what is typed is sent from there.

Driven in the real gallery (a browser, the page in its own origin), on a laptop and as a touch
phone."""

import zlib

import pytest
from playwright.sync_api import expect
from test_comment_images import png
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    _marks_painted,
    _open_page,
    _rest_on,
    browser,
    press,
    press_enter,
    pytestmark,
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


def _press_page(pg):
    """A press on an empty spot of the page, which gives the page the keyboard as it does for a
    person. Until the browser has drawn the frame for the first time a press on it lands in the
    gallery around it, and so do the keys after it; a loaded and sized frame may not be drawn
    yet. So this presses until the page itself has had one."""
    frame = pg.frames[1]
    frame.evaluate(
        "() => addEventListener('pointerdown', () => {window.pressed = true}, true)"
    )
    for _ in range(100):
        pg.locator("#artifact-frame").click(position={"x": 5, "y": 5})
        if frame.evaluate("() => window.pressed === true && document.hasFocus()"):
            return
        pg.wait_for_timeout(50)
    raise AssertionError("no press reached the page")


def _mine(db, ident):
    return [
        c
        for c in comments.list_for_artifact(db, ident, unsent_of="jeremy")
        if c.author_kind == "human"
    ]


def _wait_for(pg, fn, n=1):
    for _ in range(200):  # up to 20 s: a loaded machine sends slowly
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
        _press_page(pg)
        _select(frame, "#p2")
        _card(pg).wait_for(state="visible")
        box, word = _card(pg).bounding_box(), frame.locator("#p2").bounding_box()
        assert box["x"] >= word["x"] + word["width"], (box, word)  # beside, not over
        assert abs(box["y"] - word["y"]) < 40, (box, word)
        assert _card(pg).locator(".send, button[type=submit]").is_disabled()
        pg.keyboard.type("why this one?", delay=40)
        i = _card(pg).locator("[name=body]")
        assert i.input_value() == "why this one?"
        assert _mine(db, plan.id) == []
        press_enter(pg)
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


def test_an_empty_comment_is_never_sent_and_send_and_picture_are_all_there_is(
    browser, served, db, plan
):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    try:
        _frame_height_settled(pg)
        _select(pg.frames[1], "#p1")
        _card(pg).wait_for(state="visible")
        _card(pg).locator("[name=body]").press("Enter")
        pg.wait_for_timeout(300)
        assert _mine(db, plan.id) == [] and _card(pg).is_visible()
        add, send = _card(pg).get_by_role("button").all()
        assert add.get_attribute("aria-label") == "Add a picture"
        assert send.inner_text() == "Send"
        box = _card(pg).locator("[name=body]").bounding_box()
        for b in (add, send):  # all in the box's own line
            at = b.bounding_box()
            assert abs(at["y"] + at["height"] / 2 - box["y"] - box["height"] / 2) < 6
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
        _card(pg).locator("[name=body]").fill("half a th")
        frame.locator("#p0").click()
        _card(pg).wait_for(state="hidden")
        pg.reload()
        _frame_height_settled(pg)
        pg.click(".cbtn")
        kept = pg.locator(".cdrafts button")
        assert kept.count() == 1 and "half a th" in kept.inner_text()
        assert "Paragraph 1" in kept.inner_text()
        kept.click()
        i = _card(pg).locator("[name=body]")
        assert i.input_value() == "half a th" and pg.locator(".cdrafts").is_hidden()
        i.press("Escape")
        assert _card(pg).is_hidden() and pg.locator(".cdrafts button").count() == 1
        assert _mine(db, plan.id) == []
        pg.locator(".cdrafts button").click()
        i.fill("a whole thought")
        press_enter(i)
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
        for b in _card(pg).get_by_role("button").all():
            assert b.bounding_box()["height"] >= 44
        assert not pg.evaluate(
            "() => document.activeElement === document.querySelector('.wcard input')"
        )  # no keyboard over the words before it is asked for
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        body = _card(pg).locator("[name=body]")
        body.tap()
        expect(body).to_be_focused(timeout=20_000)  # typed words go where the focus is
        pg.keyboard.type("from the train")
        expect(body).to_have_value("from the train", timeout=20_000)
        press(_card(pg).get_by_role("button", name="Send"), touch=True)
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
        i = _card(pg).locator("[name=body]")
        assert len(i.input_value()) <= 4
        i.fill("my own words")
        pg.wait_for_timeout(300)
        assert i.input_value() == "my own words"
        assert _mine(db, page.id) == []
        assert not errors, errors
    finally:
        ctx.close()


def test_on_a_phone_the_cross_on_a_picture_leaves_the_picture_to_be_seen(
    browser, served, db, plan
):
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
        card = _card(pg)
        card.wait_for(state="visible")
        _with_picture(card, "see this")
        pic, x = card.locator(".cpic"), card.locator(".cpicx")
        at, box = x.bounding_box(), pic.bounding_box()
        assert at["width"] <= 26 and at["height"] <= 26, at
        assert at["x"] + at["width"] / 2 > box["x"] + box["width"] * 0.75
        # Small to look at, and still a finger wide to press. A person looks first: what has
        # just come up takes no press (`press`).
        pg.wait_for_timeout(600)
        pg.touchscreen.tap(
            at["x"] + at["width"] / 2 - 18, at["y"] + at["height"] / 2 + 18
        )
        _until(pg, lambda: pic.count() == 0)
        assert card.locator("[name=body]").input_value() == "see this"
    finally:
        ctx.close()


# Every point of the card that presses a cross, though it lies on another picture or the box.
_REACHES_OVER = """()=>{const c=document.querySelector(".wcard"),b=c.getBoundingClientRect(),out={};
  const on=(e,x,y)=>{const r=e.getBoundingClientRect();return x>=r.left&&x<r.right&&y>=r.top&&y<r.bottom};
  const others=[...c.querySelectorAll(".cpic"),c.querySelector("[name=body]")];
  for(let y=b.top;y<b.bottom;y+=1)for(let x=b.left;x<b.right;x+=1){
    const t=document.elementFromPoint(x,y),k=t&&t.closest(".cpicx"); if(!k||on(k,x,y))continue;
    const own=k.closest(".cpic"),o=others.findIndex(e=>e!==own&&on(e,x,y));
    if(o>=0){const n="cross "+others.indexOf(own)+" over "+o; out[n]=(out[n]||0)+1}}
  return Object.keys(out).length?out:null}"""


# Which crosses were pressed; none of the presses does anything.
_NOTE_CLICKS = """()=>{window.__crosses=[];document.addEventListener("click",e=>{
  const k=e.target.closest(".cpicx"); e.stopImmediatePropagation(); e.preventDefault();
  if(k)__crosses.push([...document.querySelectorAll(".wcard .cpicx")].indexOf(k))},true)}"""


def test_on_a_phone_a_cross_reaches_over_no_neighbour(browser, served, db, plan):
    """What a finger can press of a cross lies on its own picture or beside it, never on
    another picture or on the box above."""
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
        card = _card(pg)
        card.wait_for(state="visible")
        for n in range(1, 5):
            _with_picture(card, "see this", n)
        wrong = pg.evaluate(_REACHES_OVER)
        assert not wrong, wrong
        # The browser moves a press that lands beside a button onto it, so press for real too.
        pg.evaluate(_NOTE_CLICKS)
        second, cross = card.locator(".cpic").nth(1), card.locator(".cpicx").first
        at, x, box = (
            e.bounding_box() for e in (second, cross, card.locator("[name=body]"))
        )
        for dx, dy in ((1, 6), (1, 14), (3, 14), (3, 30)):
            pg.touchscreen.tap(at["x"] + dx, at["y"] + dy)
        for up in (1, 4, 8):
            pg.touchscreen.tap(x["x"] + 12, box["y"] + box["height"] - up)
        pg.wait_for_timeout(200)
        assert pg.evaluate("__crosses") == []
        pg.touchscreen.tap(x["x"] - 12, x["y"] + 14)
        _until(pg, lambda: pg.evaluate("__crosses") == [0])
    finally:
        ctx.close()


def _slow_picture(ctx, outcomes):
    """The next picture uploads wait until the test calls what this returns; each then gets
    the next of `outcomes`: a status, None for the real server, or "gone": no connection."""
    held = []
    ctx.route("**/c/*/image", lambda route: held.append(route))

    def go():
        route, status = held.pop(0), outcomes.pop(0)
        if status is None:
            route.continue_()
        elif status == "gone":
            route.abort()
        else:
            route.fulfill(status=status, json={"detail": "The picture was refused."})

    go.held = held
    return go


def _with_picture(card, words, n=1):
    # Not the box to change a comment that is already there.
    card.locator('[name=body]:not([aria-label="Your comment"])').fill(words)
    red = zlib.compress(
        (b"\x00" + b"\xff\x00\x00" * 20) * 20
    )  # one the browser can read
    card.locator("input.cfile").set_input_files(
        {"name": "a.png", "mimeType": "image/png", "buffer": png(20, 20, idat=red)}
    )
    # Drawn first by its name and anew once it is read: only then does it keep its place.
    card.locator(".cpic").nth(n - 1).locator("canvas").wait_for()


def _until(pg, fn):
    for _ in range(50):
        if fn():
            return
        pg.wait_for_timeout(100)
    raise AssertionError("not in five seconds")


def test_a_picture_refused_after_the_card_closed_loses_nothing(
    browser, served, db, plan
):
    """Slow upload, a press beside the card, and then a no: words and picture are kept as
    unfinished, it is said, and neither goes out with the next comment."""
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    go = _slow_picture(ctx, [422, None])
    try:
        _frame_height_settled(pg)
        frame, card = pg.frames[1], _card(pg)
        _select(frame, "#p1")
        card.wait_for(state="visible")
        _with_picture(card, "my first words")
        press(card.get_by_role("button", name="Send"))
        _until(pg, lambda: go.held)
        # On its way: nothing typed or attached now could be told from what is being sent.
        assert not card.locator("[name=body]").is_editable()
        frame.locator("#p0").click()
        card.wait_for(state="hidden")
        # Other words meanwhile: no second card in the same form, and it says why.
        _select(frame, "#p2")
        pg.locator(".cchordhint", has_text="still being sent").wait_for()
        assert card.is_hidden()
        frame.locator("#p0").click()
        go()
        pg.locator(".cchordhint", has_text="The picture was refused.").wait_for()
        _select(frame, "#p2")
        card.wait_for(state="visible")
        assert card.locator(".cpic").count() == 0
        i = card.locator("[name=body]")
        assert i.input_value() == "" and i.is_editable()
        i.fill("my second words")
        press_enter(i)
        (row,) = _wait_for(pg, lambda: _mine(db, plan.id))
        assert (row.body, row.quote, len(row.images)) == (
            "my second words",
            "Paragraph 2",
            0,
        )
        pg.click(".cbtn")
        kept = pg.locator(".cdrafts button")
        assert kept.count() == 1 and "my first words" in kept.inner_text()
        kept.click()
        assert i.input_value() == "my first words"
        assert card.locator(".cpic").count() == 1
        press(card.get_by_role("button", name="Send"))
        _until(pg, lambda: go.held)
        go()
        row = _wait_for(pg, lambda: _mine(db, plan.id), 2)[1]
        assert (row.body, row.quote, len(row.images)) == (
            "my first words",
            "Paragraph 1",
            1,
        )
        assert not errors, errors
    finally:
        ctx.close()


def test_an_unfinished_one_pressed_while_a_picture_uploads_stays(
    browser, served, db, plan
):
    origin, _ = served
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    go = _slow_picture(ctx, [None])
    try:
        _frame_height_settled(pg)
        frame, card = pg.frames[1], _card(pg)
        _select(frame, "#p1")
        card.wait_for(state="visible")
        card.locator("[name=body]").fill("for later")
        card.locator("[name=body]").press("Escape")
        _select(frame, "#p2")
        card.wait_for(state="visible")
        _with_picture(card, "with a picture")
        press(card.get_by_role("button", name="Send"))
        _until(pg, lambda: go.held)
        pg.click(".cbtn")
        pg.locator(".cdrafts button").click()
        pg.locator(".cchordhint", has_text="still being sent").wait_for()
        assert "for later" in pg.locator(".cdrafts button").inner_text()
        go()
        (row,) = _wait_for(pg, lambda: _mine(db, plan.id))
        assert (row.body, len(row.images)) == ("with a picture", 1)
        pg.locator(".cdrafts button").click()
        assert card.locator("[name=body]").input_value() == "for later"
        assert card.locator(".cpic").count() == 0
        assert not errors, errors
    finally:
        ctx.close()


def test_a_reply_whose_card_is_gone_goes_to_the_panel_when_its_picture_fails(
    browser, served, db, plan
):
    origin, _ = served
    comments.add(
        db,
        artifact_id=plan.id,
        author_kind="human",
        author="jeremy",
        body="why this?",
        quote="Paragraph 1",
        anchor={
            "kind": "range",
            "path": "body>p:nth-of-type(2)",
            "start": 0,
            "end": 11,
        },
    )
    ctx, pg, errors = _open_page(browser, origin, plan.id, 1280)
    go = _slow_picture(ctx, ["gone"])
    try:
        _frame_height_settled(pg)
        _marks_painted(pg.frames[1], 1)
        _rest_on(pg, 1)
        card = pg.locator(".hovercard")
        _with_picture(card, "half an answer")
        press_enter(card.locator(".creply [name=body]"))
        _until(pg, lambda: go.held)
        pg.keyboard.press("Escape")
        assert card.count() == 0
        go()
        hint = pg.locator(".cchordhint", has_text="Not sent.")
        hint.wait_for()
        assert hint.inner_text() == (
            "Not sent. The picture was not sent. Your reply is in the comments."
        )
        pg.click(".cbtn")
        reply = pg.locator("#comments li.thread form.creply")
        assert reply.locator("[name=body]").input_value() == "half an answer"
        assert reply.locator(".cpic").count() == 1
        assert len(_mine(db, plan.id)) == 1
        assert not errors, errors
    finally:
        ctx.close()


_SHORTCUTS = """<p id="at">0</p><script>
var n=0;function step(e){if(e.key!=="j"&&e.key!=="/")return;e.preventDefault();%s
  document.getElementById("at").textContent=++n}
%s.addEventListener("keydown",step)</script>"""


@pytest.mark.parametrize("where", ["window", "document", "document and stopped"])
def test_a_page_s_own_shortcut_stays_the_page_s(browser, served, db, where):
    """With words selected, `j` moves the page and is not typed into the card as well,
    whichever way the page listens; a letter it has no use for still is."""
    origin, _ = served
    stop = "e.stopPropagation();" if "stopped" in where else ""
    page = store.publish(
        db, "seat", "Deck", BODY + _SHORTCUTS % (stop, where.split()[0])
    )
    ctx, pg, errors = _open_page(browser, origin, page.id, 1280)
    try:
        _frame_height_settled(pg)
        frame = pg.frames[1]
        _press_page(pg)
        _select(frame, "#p1")
        _card(pg).wait_for(state="visible")
        pg.keyboard.press("j")
        pg.keyboard.press("/")
        pg.wait_for_timeout(300)
        assert frame.locator("#at").inner_text() == "2"
        i = _card(pg).locator("[name=body]")
        assert i.input_value() == ""
        pg.keyboard.type("why?", delay=40)
        pg.wait_for_timeout(200)
        assert i.input_value() == "why?" and frame.locator("#at").inner_text() == "2"
        assert not errors, errors
    finally:
        ctx.close()
