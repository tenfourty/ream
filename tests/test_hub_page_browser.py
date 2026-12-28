"""A question of the chat hub's at its place in the page, in a real browser: under the element or
heading it names, with room made for it and nothing of the page changed, and following what
happens to it elsewhere while the page is open."""

import json
from datetime import UTC, datetime

import pytest
from test_hub_page import app, at, hub, hub_app  # noqa: F401 -- fixture
from test_panel_browser import (  # noqa: F401  (fixtures)
    _forward,
    _frame_height_settled,
    browser,
    press,
    pytestmark,
    served,
)
from test_partner_inbound import (  # noqa: F401 -- fixtures
    _outbox,
    bridge,
    client,
    inbound,
    partner_key,
)

from ream import owner, settings, signin, store

BODY = (
    "<!doctype html><title>Backups</title><style>body{max-width:34rem;margin:2rem auto}"
    "h2{margin:1rem 0 .5rem}</style><h1>Off-site backups</h1>"
    "<p id=intro>It runs every night, <span id=word>since Monday</span>.</p>"
    "<h2>What is left to decide</h2><p id=after>The rest of the page.</p>"
    "<table id=t><tr><td>now</td></tr><tr id=row><td>Friday</td></tr></table>"
    "<p id=last>The end.</p>"
)
PLACE = "What is left to decide"
GONE = "Your mark is gone, your words are still here."


@pytest.fixture()
def gallery(client, served, db):
    """The live gallery with sign-in on, and the cookie of a session of the owner's."""
    with db.connect() as conn:
        owner.seed_person(conn, "jeremy")
    with settings.override(gallery_sign_in="on", partner_offices="seat=warpgate"):
        yield served[0], signin.open_session(db, "jeremy", datetime.now(UTC))


@pytest.fixture()
def paper(db):
    return store.publish(db, "seat", "Backups", BODY)


@pytest.fixture()
def tab(gallery, browser, paper):
    """Open the page in a tab of its own; every one is closed at the end."""
    origin, token = gallery
    made = []

    def go(width=1280, touch=False):
        ctx = browser.new_context(
            viewport={"width": width, "height": 800}, has_touch=touch, is_mobile=touch
        )
        made.append(ctx)
        ctx.add_cookies(
            [
                {
                    "name": signin.SESSION_COOKIE,
                    "value": token,
                    "domain": "127.0.0.1",
                    "path": "/",
                    "secure": True,
                }
            ]
        )
        ctx.route("https://*.tenfourty.com/**", _forward(origin))
        pg = ctx.new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(f"{origin}/a/{paper.id}")
        _frame_height_settled(pg)
        return pg

    yield go
    for ctx in made:
        ctx.close()


def _card(pg, qid="q1"):
    return pg.locator(f"[id='q-qd-{qid}']")


def _lifted(pg, qid="q1"):
    pg.wait_for_function(
        "id => document.getElementById(id)?.parentNode?.id === 'artifact-sheet'",
        arg=f"q-qd-{qid}",
        timeout=8000,
    )
    pg.wait_for_timeout(250)  # the room, and what it moved


def _y(pg, sel):
    """Top and bottom of an element of the page, in the window."""
    f = pg.locator("#artifact-frame").bounding_box()
    top, bottom = pg.frames[1].evaluate(
        "s => {const r=document.querySelector(s).getBoundingClientRect();"
        "return [r.top, r.bottom]}",
        sel,
    )
    return f["y"] + top, f["y"] + bottom


def _between(pg, qid, above, below):
    box = _card(pg, qid).bounding_box()
    top, bottom = box["y"], box["y"] + box["height"]
    assert _y(pg, above)[1] <= top, (qid, above, top)
    assert bottom <= _y(pg, below)[0], (qid, below, bottom)


def test_it_stands_under_its_heading_and_the_page_is_not_changed(tab, hub, paper, db):
    pg = tab()
    before = pg.frames[1].evaluate(
        "document.body.textContent + document.body.innerHTML"
    )
    # asked while the page is open: it comes by itself
    hub("asked", page=at(paper, PLACE))
    _lifted(pg)
    _between(pg, "q1", "h2", "#after")
    # a second one at the same place goes under the first, and one in a table under the table
    hub("asked", "q2", page=at(paper, PLACE), title="And who?")
    _lifted(pg, "q2")
    hub("asked", "q3", page=at(paper, "row"), title="On Friday?")
    _lifted(pg, "q3")
    hub("asked", "q4", page=at(paper, "word"), title="Which Monday?")
    _lifted(pg, "q4")
    _between(pg, "q1", "h2", "#after")
    _between(pg, "q2", "h2", "#after")
    one, two = _card(pg).bounding_box(), _card(pg, "q2").bounding_box()
    assert one["y"] + one["height"] <= two["y"]
    _between(pg, "q3", "#t", "#last")
    _between(pg, "q4", "#intro", "h2")
    now = pg.frames[1].evaluate(
        "() => {const c=document.body.cloneNode(true);"
        "c.querySelectorAll('[style]').forEach(e => e.removeAttribute('style'));"
        "return c.textContent + c.innerHTML}"
    )
    assert now == before
    # a place that is not there: above the page
    hub("asked", "q5", page=at(paper, "nowhere"), title="Anything else?")
    _card(pg, "q5").wait_for(state="visible")
    assert _card(pg, "q5").evaluate("e => e.parentNode.id") == "open-asks"
    assert not pg.errors, pg.errors


def test_it_follows_what_happens_elsewhere_and_keeps_what_was_typed(
    tab, hub, paper, db
):
    hub("asked", page=at(paper, PLACE))
    pg = tab()
    _lifted(pg)
    card = _card(pg)
    press(card.get_by_text("(b) No"))
    card.locator("[name=note]").fill("Half a remark")
    assert "are not sent yet" in card.inner_text()
    # changed: the new one is there instead, the old one gone
    hub("asked", "q2", page=at(paper, PLACE), replaces="q1", title="Open port 80?")
    hub("replaced", "q1", replaced_by="q2", replaced_by_source="qd:q2")
    _lifted(pg, "q2")
    pg.wait_for_function("() => !document.getElementById('q-qd-q1')")
    card = _card(pg, "q2")
    assert "The agent changed the question" in card.inner_text()
    card.get_by_text(GONE).wait_for()
    assert card.locator("[name=note]").input_value() == "Half a remark"
    assert card.locator("input:checked").count() == 0
    # answered in Slack: it says so where it stands, with the words still in the box
    hub("answered", "q2", answer="a", answer_source="slack", answered_by={"name": "Jeremy"})  # fmt: skip
    card.get_by_text("You answered in").wait_for()
    assert card.locator("[name=note]").input_value() == "Half a remark"
    assert card.locator(".choose").count() == 0
    _between(pg, "q2", "h2", "#after")
    press(card.locator("button", has_text="Send"))
    pg.wait_for_url("**#q-qd-q2")
    _lifted(pg, "q2")
    assert "Half a remark" in _card(pg, "q2").inner_text()
    assert [r[2] for r in _outbox(db)] == ["message_added"]
    # withdrawn: the page closes up again
    hub("asked", "q6", page=at(paper, "intro"), title="Still so?")
    _lifted(pg, "q6")
    # Measured in the page: after Send the view goes along with the answered question.
    top = "document.querySelector('h2').getBoundingClientRect().top"
    was = pg.frames[1].evaluate(top)
    hub("withdrawn", "q6")
    _card(pg, "q6").get_by_text("Withdrawn by the agent").wait_for()
    pg.wait_for_timeout(300)
    assert pg.frames[1].evaluate(top) < was - 60
    _between(pg, "q6", "#intro", "h2")
    assert not pg.errors, pg.errors


def test_words_the_agent_never_got_can_be_written_as_a_comment(tab, hub, paper, db):
    """Somebody answered in Slack first, so the hub refused this answer, words and all."""
    hub("asked", page=at(paper, PLACE), title="Open port 80?")
    hub("answered", answer="a", answer_source="slack", answered_by={"name": "Ada"})
    lost = {"text": "Not <b>now</b>", "at": "2026-12-25T09:00:00+00:00", "answer": "b"}
    with db.connect() as conn:
        conn.execute(
            "update partner_question set remarks = %s",
            (json.dumps([{**lost, "counted": False}]),),
        )
    pg = tab()
    _lifted(pg)
    assert "The agent did not get this." in _card(pg).inner_text()
    press(_card(pg).get_by_text("Write it as a comment."))
    box = pg.locator("#cwhole textarea")
    box.wait_for()
    assert box.input_value() == "On \u201cOpen port 80?\u201d: Not <b>now</b>"
    assert box.evaluate("e => e === document.activeElement")
    with db.connect() as conn:
        assert conn.execute("select count(*) from comment").fetchone()[0] == 0
    press(_card(pg).get_by_text("Write it as a comment."))  # twice is once
    assert box.input_value().count("Not <b>now</b>") == 1
    pg.locator("#cwhole button", has_text="Send").click()
    pg.locator(".cg-sent .thread").wait_for()
    assert not pg.errors, pg.errors


def test_on_a_phone_it_is_answered_at_its_place(tab, hub, paper, db):
    hub("asked", page=at(paper, PLACE))
    pg = tab(390, touch=True)
    _lifted(pg)
    _between(pg, "q1", "h2", "#after")
    card = _card(pg)
    press(card.get_by_text("(b) No"), touch=True)
    assert _outbox(db) == []  # marked, not sent
    card.locator("[name=note]").fill("Not on Friday")
    press(card.locator("button.send"), touch=True)
    pg.wait_for_url("**#q-qd-q1")
    _lifted(pg)
    said = _card(pg).inner_text()
    assert "closes in a moment" in said and "Not on Friday" in said
    ((_, _, kind, body, _),) = _outbox(db)
    assert kind == "answered" and body["answered_by"]["id"] == "jeremy"
    # confirmed while he looks at it
    hub("answered", answer="b", answer_source="page", answered_by={"name": "Jeremy"})
    _card(pg).get_by_text("is closed too").wait_for()
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not pg.errors, pg.errors


def test_after_send_on_a_long_page_the_question_is_in_view(tab, hub, paper, db):
    words = "<p>words</p>" * 120
    store.patch(
        db,
        "seat",
        paper.id,
        BODY.replace("<h2>", f"{words}<h2>").replace(
            "<p id=last>", f"{words}<p id=last>"
        ),
        paper.revision,
    )
    hub("asked", page=at(paper, PLACE))
    pg = tab(390, touch=True)
    _lifted(pg)
    press(_card(pg).get_by_text("(b) No"), touch=True)
    press(_card(pg).locator("button.send"), touch=True)
    pg.wait_for_url("**#q-qd-q1")
    pg.wait_for_function(
        """() => { const e = document.querySelector("[id='q-qd-q1']");
        if (!e || !e.closest(".sheet")) return false;
        const r = e.getBoundingClientRect(); return r.top >= 40 && r.bottom <= innerHeight }""",
        timeout=4000,
    )
    assert not pg.errors, pg.errors


def test_two_answered_questions_each_keep_their_mark(tab, hub, paper):
    hub("asked", page=at(paper, PLACE))
    hub("answered", answer="b", answer_source="slack", answered_by={"name": "Jeremy"})
    hub("asked", qid="q2", page=at(paper, "last"), title="Close port 22?")
    hub(
        "answered",
        qid="q2",
        answer="a",
        answer_source="slack",
        answered_by={"name": "Jeremy"},
    )
    pg = tab()
    _lifted(pg)
    for q, letter in (("q1", "b"), ("q2", "a")):
        on = _card(pg, q).locator("input:checked")
        assert on.get_attribute("value") == letter
    assert not pg.errors, pg.errors


def test_a_lost_press_at_a_place_puts_the_question_above_the_page(tab, hub, paper):
    hub("asked", page=at(paper, PLACE))
    pg = tab(390, touch=True)
    _lifted(pg)
    pg.evaluate("document.getElementById('q-qd-q1').style.pointerEvents = 'none'")
    box = _card(pg).bounding_box()
    pg.touchscreen.tap(box["x"] + 40, box["y"] + 40)
    _card(pg).get_by_text("Your press didn").wait_for()
    assert _card(pg).evaluate("e => e.parentNode.id") == "open-asks"
    assert _y(pg, "#after")[0] - _y(pg, "h2")[1] < 40  # and its room is gone
    assert not pg.errors, pg.errors


def test_a_remark_is_kept_when_it_could_not_be_saved(tab, hub, paper, db):
    """In the open question's box, and in the one under its answer, which came while the page
    was open."""
    hub("asked", page=at(paper, PLACE))
    pg = tab()
    here = pg.url
    _lifted(pg)
    note = _card(pg).locator("[name=note]")
    for words in ("Which port?", "And until when?"):
        note.fill(words)
        pg.context.route(
            "**/pq/*/answer?viewer=*",
            lambda route: route.fulfill(
                status=503, content_type="text/html", body="Not saved"
            ),
            times=1,
        )
        with pg.expect_navigation():
            press(_card(pg).get_by_role("button", name="Send"))
        assert "Not saved" in pg.content()
        pg.goto(here)
        _lifted(pg)
        assert note.input_value() == words
        with pg.expect_navigation():
            press(_card(pg).get_by_role("button", name="Send"))
        _lifted(pg)
        assert words in _card(pg).inner_text() and note.input_value() == ""
        hub("answered", answer="a", answer_source="slack", answered_by={"name": "Jeremy"})  # fmt: skip
        _card(pg).get_by_text("You answered in").wait_for()
    assert [r[2] for r in _outbox(db)] == ["message_added"] * 2
    assert not pg.errors, pg.errors


def test_a_mark_belongs_to_one_question(tab, hub, paper, db):
    """The same id with other options, while the page is open and before a press that is too
    late; then withdrawn: the mark is gone, the words are there, and nothing was sent."""
    hub("asked", page=at(paper, PLACE))
    pg = tab()
    _lifted(pg)
    card = _card(pg)
    press(card.get_by_text("(b) No"))
    card.locator("[name=note]").fill("Not on Friday")
    other = [{"letter": "a", "text": "Yes"}, {"letter": "b", "text": "Delete it"}]
    hub("asked", page=at(paper, PLACE), options=other)
    card.get_by_text("(b) Delete it").wait_for()
    card.get_by_text(GONE).wait_for()
    assert card.locator("input:checked").count() == 0
    assert card.locator("[name=note]").input_value() == "Not on Friday"
    # The page has not heard of the next change when he presses Send.
    press(card.get_by_text("(b) Delete it"))
    pg.route("**/live?*", lambda route: route.abort())
    pg.route("**/comments-live?*", lambda route: route.abort())
    pg.evaluate(  # and the question it has out already is dropped, as in a hidden tab
        "() => {Object.defineProperty(document, 'hidden', {value: true});"
        " document.dispatchEvent(new Event('visibilitychange'))}"
    )
    hub("asked", page=at(paper, PLACE), title="Close the port?", options=other)
    press(card.get_by_role("button", name="Send"))
    card.get_by_text("Close the port?").wait_for()
    card.get_by_text(GONE).wait_for()
    assert card.locator("input:checked").count() == 0
    assert card.locator("[name=note]").input_value() == "Not on Friday"
    hub("withdrawn")
    pg.reload()
    left = pg.locator(".ask.off", has_text="The agent may not have got these words:")
    left.wait_for()
    assert "Not on Friday" in left.inner_text()
    press(left.get_by_role("button", name="Remove"))
    assert left.count() == 0
    assert _outbox(db) == []
    assert not pg.errors, pg.errors
