"""A question asked in the chat hub that names a page stands on that page: which page and place,
for whom, what an answer or a remark there sends, and what the card says of it afterwards."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_gallery_sign_in import ORIGIN, SAME, signed_in, web  # noqa: F401 -- fixtures
from test_oidc import provider  # noqa: F401 -- fixture
from test_partner_inbound import (  # noqa: F401 -- fixtures and senders
    _outbox,
    asked_body,
    bridge,
    client,
    inbound,
    make,
    partner_key,
    post,
)
from test_partner_inbound import app as hub_app  # noqa: F401 -- fixture
from test_plugin_read_side import copy, plugin, world  # noqa: F401 -- fixtures

from ream import decisions, gallery, hubpage, keys, partner, readside, settings, store

BODY = (
    "<!doctype html><title>Backups</title><h1>Off-site backups</h1><p id=key>The key</p>"
    "<h2>What is <em>left</em>\n to  decide</h2><p>Two things.</p>"
)


@pytest.fixture(autouse=True)
def _offices(bridge, monkeypatch):
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", ORIGIN)
    with settings.override(partner_offices="seat=warpgate, other=cove"):
        yield


@pytest.fixture()
def app(hub_app):
    return hub_app


@pytest.fixture()
def paper(db):
    return store.publish(db, "seat", "Backups", BODY)


@pytest.fixture()
def hub(client, partner_key):
    """Send one event as the hub; the version counts up by itself."""
    seen = {}

    def send(kind, qid="q1", **body):
        seen[qid] = seen.get(qid, 0) + 1
        full = asked_body(**body) if kind == "asked" else body
        got = post(client, partner_key, make(kind, f"qd:{qid}", seen[qid], full))
        assert got.status_code == 200, got.text
        return got.json()

    return send


def at(paper, place=None):
    return {"id": paper.id, "place": place}


def _sent(db, kind):
    return [r[3] for r in _outbox(db) if r[0] == "qd:q1" and r[2] == kind]


def _view(web, paper):
    got = web.get(f"/a/{paper.id}")
    assert got.status_code == 200
    return got.text


def _card(text, qid="q1"):
    """The card's own markup; exactly one of it."""
    assert text.count(f'id="q-qd-{qid}"') == 1, text.count(f'id="q-qd-{qid}"')
    start = text.index(f'id="q-qd-{qid}"')
    return text[
        start : text.index("</form></div>", start)
        if "</form></div>" in text[start:]
        else start + 600
    ]


@pytest.mark.parametrize(
    ("place", "said"),
    [
        ("key", "place"),
        ("What is left to decide", "place"),
        (" What is  left\tto decide ", "place"),
        ("what is left to decide", "top"),
        ("Two things.", "top"),
        ("gone", "top"),
        (None, "top"),
        ("", "top"),
    ],
)
def test_the_hub_hears_where_its_question_stands(hub, paper, place, said):
    assert hub("asked", page=at(paper, place)) == {"result": "applied", "page": said}


def test_only_a_page_of_the_asking_office_takes_the_question(
    db, hub, web, provider, paper
):
    theirs = store.publish(db, "other", "Theirs", BODY)
    nobodys = store.publish(db, "third", "Nobody's", BODY)
    binned = store.publish(db, "seat", "Binned", BODY)
    store.set_deleted(db, binned.id, True, agent="seat")
    kept = store.publish(db, "seat", "Archived", BODY)
    store.set_archived(db, kept.id, True, agent="seat")
    missing = replace(paper, id="a" * 26)
    signed_in(web, provider)
    for n, page in enumerate((theirs, nobodys, binned, kept, missing)):
        said = hub("asked", f"n{n}", page=at(page, "key"))
        assert said == {"result": "applied", "page": "none"}, page.title
        got = web.get(f"/a/{page.id}")
        assert "Open the port?" not in got.text
    # it waits in the inbox like any other
    assert web.get("/inbox").text.count("Open the port?") >= 5


def test_a_question_that_names_no_page_is_as_it_was(db, hub, web, provider, paper):
    assert hub("asked") == {"result": "applied"}
    assert hub("asked", "q2", page=None) == {"result": "applied"}
    signed_in(web, provider)
    assert "Open the port?" not in _view(web, paper)


@pytest.mark.parametrize(
    "bad",
    ["x", [], {}, {"id": "short"}, {"id": "A" * 26}, {"id": "a" * 26, "place": 3},
     {"id": "a" * 26, "place": "x" * 201}],
)  # fmt: skip
def test_a_malformed_page_is_refused_by_name(client, partner_key, bad):
    got = post(client, partner_key, make("asked", "qd:q1", 1, asked_body(page=bad)))
    assert (got.status_code, got.json()) == (422, {"error": "malformed"})


def test_a_repeat_says_the_same_and_a_new_version_moves_it(
    db, client, partner_key, paper
):
    event = make("asked", "qd:q1", 1, asked_body(page=at(paper, "key")))
    assert post(client, partner_key, event).json()["page"] == "place"
    assert post(client, partner_key, event).json() == {
        "result": "duplicate",
        "page": "place",
    }
    store.patch(db, "seat", paper.id, "<h1>New</h1>", paper.revision)
    assert post(client, partner_key, event).json() == {
        "result": "duplicate",
        "page": "top",
    }


def test_a_failure_to_place_never_refuses_the_event(hub, paper, monkeypatch):
    monkeypatch.setattr(hubpage, "has_place", lambda *_: 1 / 0)
    assert hub("asked", page=at(paper, "key")) == {"result": "applied"}


def test_the_card_stands_on_the_page_for_the_owner_who_is_signed_in(
    hub, web, provider, paper
):
    hub("asked", page=at(paper, 'key"><script>'), title="Open <b>it</b>?")
    signed_in(web, provider)
    text = _view(web, paper)
    card = _card(text)
    assert 'data-decision-id="qd:q1"' in card
    assert 'data-place="key&#34;&gt;&lt;script&gt;"' in card and "<b>it" not in card
    assert (
        'action="/pq/q1/answer?viewer=jeremy"' in card
        and f'name="page" value="{paper.id}"' in card
    )
    assert "It is also in " in card and "in the thread about Network" in card
    assert "Answer in either place." in card
    assert text.index('id="open-asks"') < text.index('id="q-qd-q1"')
    # once on the page, and named in the list of what stands further down
    assert 'data-for="qd:q1"><a href="#q-qd-q1">' in text


def test_nobody_else_sees_it(hub, db, client, paper):
    hub("asked", page=at(paper, "key"))
    # no session (sign-in off): the gallery serves the page, without the question
    bare = TestClient(client.app, base_url=ORIGIN, follow_redirects=False)
    with settings.override(gallery_sign_in=""):
        got = bare.get(f"/a/{paper.id}")
        live = bare.get(f"/a/{paper.id}/live", params={"since": 1, "qsig": ""})
    assert got.status_code == 200 and "Open the port?" not in got.text
    assert "data-qsig" not in got.text and "asks" not in live.json()


def test_an_answer_with_a_remark_goes_out_with_the_id_and_the_card_says_so(
    db, hub, web, provider, paper
):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)
    got = web.post(
        "/pq/q1/answer",
        data={"letter": "b", "note": "Print <a> copy", "page": paper.id},
        headers=SAME,
    )
    assert (got.status_code, got.headers["location"]) == (303, f"/a/{paper.id}#q-qd-q1")
    (body,) = _sent(db, "answered")
    assert (body["answer"], body["note"]) == ("b", "Print <a> copy")
    assert body["answered_by"]["id"] == "jeremy"
    card = _card(_view(web, paper))
    assert "closes in a moment" in card and "data-done" in card
    assert "Print &lt;a&gt; copy" in card and "disabled checked" in card
    # the hub confirms, and its `note` is empty: the remark stays
    hub(
        "answered",
        answer="b",
        note="",
        answer_source="page",
        answered_by={"name": "Jeremy"},
    )
    card = _card(_view(web, paper))
    assert "is closed too." in card and "Print &lt;a&gt; copy" in card


def test_an_answer_that_is_not_confirmed_says_so_after_a_while(
    db, hub, web, provider, paper
):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)
    web.post("/pq/q1/answer", data={"letter": "b", "page": paper.id}, headers=SAME)
    with db.connect() as conn:
        conn.execute(
            "update partner_question set pending_at = '2026-01-01T00:00:00+00:00'"
        )
    text = _view(web, paper)
    assert "has not confirmed it yet" in _card(text)
    assert ' late">' in _card(text)  # so a tab that was open hears of it too


def test_answered_in_slack_first(db, hub, web, provider, paper):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)
    hub("answered", answer="a", answer_source="slack", answered_by={"name": "Jeremy"},
        answered_at="2026-12-25T09:12:00+00:00")  # fmt: skip
    card = _card(_view(web, paper))
    assert "You answered in " in card and "25 Dec, 09:12" in card
    assert 'class="choose"' not in card and "disabled checked" in card
    # the press that lost the race sends nothing, and comes back to the card
    got = web.post(
        "/pq/q1/answer", data={"letter": "b", "page": paper.id}, headers=SAME
    )
    assert got.status_code == 303 and got.headers["location"].startswith(
        f"/a/{paper.id}#"
    )
    assert _sent(db, "answered") == []
    # somebody else's press is not called his
    hub("asked", "q2", page=at(paper, "key"))
    hub(
        "answered", "q2", answer="a", answer_source="slack", answered_by={"name": "Ada"}
    )
    card = _card(_view(web, paper), "q2")
    assert "Ada answered in " in card and "your answer" not in card


def test_a_remark_alone_is_a_message_and_never_an_answer(db, hub, web, provider, paper):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)
    say = {"note": "Which key?", "page": paper.id}
    assert web.post("/pq/q1/answer", data=say, headers=SAME).status_code == 303
    assert _sent(db, "answered") == []
    (body,) = _sent(db, "message_added")
    assert body["text"] == "Which key?" and body["at"]
    assert body["by"] == {"id": "jeremy", "name": "Jeremy", "verified_by": "artifacts"}
    card = _card(_view(web, paper))
    assert "The question is still open." in card and "Which key?" in card
    assert 'class="choose"' in card
    # after the answer too, each on its own version of ours
    web.post("/pq/q1/answer", data={"letter": "a", "page": paper.id}, headers=SAME)
    web.post(
        "/pq/q1/answer",
        data={"note": "On second thought", "page": paper.id},
        headers=SAME,
    )
    assert [(r[1], r[2]) for r in _outbox(db) if r[0] == "qd:q1"] == [
        (1, "message_added"),
        (2, "answered"),
        (3, "message_added"),
    ]


def test_a_remark_needs_a_session_words_and_a_question_that_stands(
    db, hub, client, web, provider, paper
):
    hub("asked", page=at(paper, "key"))
    bare = TestClient(client.app, base_url=ORIGIN, follow_redirects=False)
    with settings.override(gallery_sign_in=""):
        assert (
            bare.post("/pq/q1/answer", data={"note": "x"}, headers=SAME).status_code
            == 403
        )
    signed_in(web, provider)
    assert (
        web.post("/pq/q1/answer", data={"note": " "}, headers=SAME).status_code == 422
    )
    assert (
        web.post("/pq/zz/answer", data={"note": "x"}, headers=SAME).status_code == 404
    )
    hub("withdrawn")
    assert (
        web.post("/pq/q1/answer", data={"note": "x"}, headers=SAME).status_code == 404
    )
    assert _sent(db, "message_added") == []
    # `page` only ever leads to a page of this gallery
    away = {"note": "x", "page": "//evil.example"}
    assert web.post("/pq/q1/answer", data=away, headers=SAME).status_code == 404


def test_a_secret_in_a_remark_is_refused_and_not_stored(
    db, hub, web, provider, paper, monkeypatch
):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)

    def found(*_a, **_k):
        raise store.SecretFound("remark", 1)

    monkeypatch.setattr(store, "_check_secrets", found)
    got = web.post("/pq/q1/answer", data={"note": "x", "page": paper.id}, headers=SAME)
    assert got.status_code == 422 and _sent(db, "message_added") == []
    assert "Your remark is with the agent" not in _view(web, paper)


def test_withdrawn_and_changed(db, hub, web, provider, paper):
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)
    hub("asked", "q2", page=at(paper, "key"), replaces="q1",
        options=[{"letter": "a", "text": "Yes"}, {"letter": "b", "text": "Not yet"}])  # fmt: skip
    hub("replaced", "q1", replaced_by="q2", replaced_by_source="qd:q2")
    text = _view(web, paper)
    assert 'id="q-qd-q1"' not in text
    card = _card(text, "q2")
    assert "The agent changed option b on " in card and "It was \u201cNo\u201d." in card
    hub("withdrawn", "q2", reason="No longer <needed>.")
    card = _card(_view(web, paper), "q2")
    assert "Withdrawn by the agent on " in card and "No longer &lt;needed&gt;." in card
    assert "<form" not in card.split("</p></div>")[0]


def test_an_answer_to_other_options_is_not_taken(db, hub, web, provider, paper):
    """The hub asks something else under the same id while his form stands open: (b) was never
    said to that. He is shown what is asked now."""
    hub("asked", page=at(paper, "key"))
    signed_in(web, provider)

    def named(text):
        return re.search(r'name="asked" value="([0-9a-f]{16})"', text)[1]

    old = named(_card(_view(web, paper)))
    hub("asked", page=at(paper, "key"),
        options=[{"letter": "a", "text": "Yes"}, {"letter": "b", "text": "Delete it"}])  # fmt: skip
    new = named(_card(_view(web, paper)))
    assert old != new
    for data, to in (
        ({"page": paper.id}, f"/a/{paper.id}#q-qd-q1"),
        ({"next": "inbox"}, "/inbox"),
    ):
        got = web.post(
            "/pq/q1/answer",
            data={"letter": "b", "note": "why", "asked": old, **data},
            headers=SAME,
        )
        assert (got.status_code, got.headers["location"]) == (303, to)
    assert _sent(db, "answered") == []
    web.post(
        "/pq/q1/answer",
        data={"letter": "b", "asked": new, "page": paper.id},
        headers=SAME,
    )
    assert [b["answer"] for b in _sent(db, "answered")] == ["b"]


def test_one_place_does_not_fill_up_with_old_answers(db, hub, web, provider, paper):
    signed_in(web, provider)
    for q in ("q1", "q2"):
        hub("asked", q, page=at(paper, "key"))
        hub(
            "answered",
            q,
            answer="a",
            answer_source="slack",
            answered_by={"name": "Jeremy"},
        )
    placed = lambda q: "data-place=" in _card(_view(web, paper), q)[:200]
    assert (placed("q1"), placed("q2")) == (False, True)
    hub("asked", "q3", page=at(paper, "key"))
    assert (placed("q2"), placed("q3")) == (False, True)


def test_an_open_tab_hears_of_it(db, hub, web, provider, paper):
    signed_in(web, provider)
    text = _view(web, paper)
    sig = text.split('data-qsig="', 1)[1].split('"', 1)[0]
    # the section is there to receive the first one, and not to be seen
    assert '<section class="asks" id="open-asks" hidden>' in text
    ask = {"since": 1, "qsig": sig}
    assert "asks" not in web.get(f"/a/{paper.id}/live", params=ask).json()
    hub("asked", page=at(paper, "key"))
    got = web.get(f"/a/{paper.id}/live", params=ask).json()["asks"]
    assert got["sig"] != sig and len(got["cards"]) == 1
    assert 'data-place="key"' in got["cards"][0]
    # a card names whom it is for only to a page that said whom it was drawn for
    said = web.headers.pop("X-Ream-Viewer")
    unsaid = web.get(f"/a/{paper.id}/live", params=ask).json()["asks"]
    web.headers["X-Ream-Viewer"] = said
    assert "viewer=jeremy" in got["cards"][0] and "viewer=" not in unsaid["cards"][0]
    again = web.get(
        f"/a/{paper.id}/live", params={"since": 1, "qsig": got["sig"]}
    ).json()
    assert "asks" not in again
    hub("withdrawn")
    gone = web.get(
        f"/a/{paper.id}/live", params={"since": 1, "qsig": got["sig"]}
    ).json()
    assert "Withdrawn by the agent" in gone["asks"]["cards"][0]


def test_an_agent_with_an_office_asks_in_the_hub(db, client, paper):
    api = TestClient(client.app, base_url="https://api.invalid")
    ask = {"question": "Which?", "options": [{"letter": "a", "label": "A"}, {"letter": "b", "label": "B"}]}  # fmt: skip
    for agent, page in (
        ("seat", paper),
        ("third", store.publish(db, "third", "T", BODY)),
    ):
        token, _ = keys.mint(db, agent=agent)
        got = api.post(
            f"/api/v1/pages/{page.id}/decisions",
            json=ask,
            headers={"authorization": f"Bearer {token}"},
        )
        rows = decisions.list_for_artifact(db, page.id)
        if agent == "third":
            assert got.status_code == 201 and len(rows) == 1
        else:
            assert got.status_code == 409 and rows == []
            assert got.json()["code"] == "ask_in_hub"
            assert page.id in got.json()["detail"]
    with settings.override(partner_offices=""):
        token, _ = keys.mint(db, agent="seat")
        assert api.post(f"/api/v1/pages/{paper.id}/decisions", json=ask,
                        headers={"authorization": f"Bearer {token}"}).status_code == 201  # fmt: skip


def test_the_setting_is_checked_at_start(monkeypatch):
    def said(**over):
        with settings.override(**over):
            return [p for p in settings.current().problems() if "PARTNER_OFFICES" in p]

    ready = {
        "gallery_sign_in": "on",
        "partner_inbound_keys_file": "/x",
        "partner_inbound_host": "hub.invalid",
    }
    assert said(partner_offices="a=b,c=b", **ready) == []
    assert said(partner_offices="") == []
    for bad in ("a", "a=", "=b", "A=b", "a=b c"):
        assert len(said(partner_offices=bad, **ready)) == 1, bad
    assert "twice" in said(partner_offices="a=b,a=c", **ready)[0]
    assert (
        "SIGN_IN" in said(partner_offices="a=b", **{**ready, "gallery_sign_in": ""})[0]
    )
    assert (
        "inbound"
        in said(partner_offices="a=b", **{**ready, "partner_inbound_host": ""})[0]
    )


def test_a_plugin_may_hold_the_questions(world, db, paper):
    held = copy("qd:x1", page_id=paper.id, place="key", asking_office="warpgate")
    said = []

    def remark(db_, qid, *, text, person_id):
        said.append((qid, text, person_id))
        return held

    world(plugin(page_copies=lambda db_, pid: [held, copy("qd:x2")], remark=remark))
    assert [c.source for c in hubpage.questions(db, paper.id, "seat")] == ["qd:x1"]
    assert hubpage.questions(db, paper.id, "other") == []
    readside.remark_here(db, "x1", text="hm", person_id="jeremy")
    assert said == [("x1", "hm", "jeremy")]


def test_an_answer_that_did_not_count_is_back_in_the_form(world, paper):
    """The hub said no at once. The page says so and nothing of why; the choice and the words
    are in the form again; and what the hub then says of the question takes its place."""

    def card(**kw):
        c = copy("qd:x1", page_id=paper.id, place="key", asking_office="warpgate", **kw)
        ((_, text),) = gallery._hub_cards([c], paper.id, datetime.now(UTC), "jeremy")
        # What is seen: without the list of what the server holds, for the page's script.
        return c, re.sub(r' data-has="[^"]*"', "", text)

    said = [
        {"text": "first <b>", "at": "2026-12-25T09:00:00+00:00", "answer": None},
        {"text": "why <i>", "at": "2026-12-25T09:01:00+00:00", "answer": "b"},
    ]
    said[1]["counted"] = False
    c, text = card(remarks=tuple(said))
    assert "This answer did not count." in text and "may not" not in text
    assert 'value="b" checked>' in text and text.count(" checked") == 1
    assert ">why &lt;i&gt;</textarea>" in text and text.count("why &lt;i&gt;") == 1
    assert "first &lt;b&gt;" in text, "what was said before stays above"
    assert "your answer" not in text and "data-done" not in text
    assert hubpage.state_of(c).endswith(" back"), "an open tab hears of it"
    inbox_ = gallery._render_slack_question(c, datetime.now(UTC), "jeremy")
    assert (
        "This answer did not count." in inbox_
        and 'value="b" required checked' in inbox_
    )

    # A remark after it, and it is a question like any other with a remark.
    _, text = card(remarks=(*said, {"text": "ok", "at": "", "answer": None}))
    assert "This answer did not count." not in text and " checked" not in text
    assert "with an answer that did not count" in text
    lost = "The agent did not get this."
    assert text.count(lost) == 1, "said of the words that were lost, and of no others"
    # Sent again and taken: the words stand once, and nothing says that they were lost.
    again = {"text": "why <i>", "at": "", "answer": "b"}
    _, text = card(remarks=(*said, again), pending_answer="b", pending_at="")
    assert text.count("why &lt;i&gt;") == 1 and lost not in text
    # The hub tells how it really stands: answered by somebody else, or withdrawn.
    _, text = card(remarks=tuple(said), state="answered", answer="a", answered_by="Ada")
    assert "Ada answered in" in text and "This answer did not count." not in text
    assert "why &lt;i&gt;" in text and text.count(lost) == 1, "the words are not lost"
    _, text = card(remarks=tuple(said), state="withdrawn", reason="Not needed.")
    assert "Withdrawn by the agent" in text and "This answer did not count" not in text
    assert "why &lt;i&gt;" in text and text.count(lost) == 1
    assert "first &lt;b&gt;" not in text, "the agent has that one"


def test_the_columns_travel_with_a_handover(db, hub, paper):
    hub("asked", page=at(paper, "key"))
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "insert into service_meta (key, value) values (%s, 'qd')"
            " on conflict (key) do update set value = excluded.value",
            (partner.INBOUND_OWNER_KEY,),
        )
        moved = partner.hand_over_inbound(conn)
        (row,) = moved.rows["partner_question"]
        assert (row["page_id"], row["place"], row["remarks"]) == (paper.id, "key", [])
        assert set(row) - set(partner.INBOUND_TABLES["partner_question"]) == set(
            partner.INBOUND_LATER["partner_question"]
        )
        # a plug-in that never knew them gives rows without them back
        old = {k: row[k] for k in partner.INBOUND_TABLES["partner_question"]}
        partner.release_inbound(conn, "qd", lambda _c: {"partner_question": [old]})
        back = conn.execute(
            "select page_id, remarks, reason from partner_question"
        ).fetchone()
    assert back[0] is None and json.dumps(list(back[1])) == "[]" and back[2] == ""
