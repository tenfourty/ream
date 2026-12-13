"""The strip under a page's bar: "Changed since you last looked" (runcove-5t3oj.56, slice 5).

It names the parts `partdiff` found changed between the version the person had read BEFORE this
visit and the live one, escapes every name, offers Show marks for that same pair of versions, and
has two switches of the person's own: the wall's and a page's (a page's own choice wins)."""

import re

import pytest
from fastapi.testclient import TestClient

from ream import changestrip, folders, frame_pass, pagediff, partdiff, store
from ream.app import create_gallery_app

SAME_ORIGIN = {"sec-fetch-site": "same-origin"}

V1 = (
    "<!doctype html><title>Board</title>"
    '<section id="running-now"><h2>Running now</h2><p>Three jobs.</p></section>'
    '<section id="results"><h2>Results</h2><p>All green.</p></section>'
    "<h2>Old plan</h2><p>Do the old thing.</p>"
)
V2 = (
    "<!doctype html><title>Board</title>"
    '<section id="running-now"><h2>Running now</h2><p>Five jobs.</p></section>'
    '<section id="results"><h2>Results</h2><p>One red.</p></section>'
)
V3 = V2.replace("One red.", "Two red.")
MARKUP_ONLY = V1.replace(
    "<p>Three jobs.</p>", '<p class="x" style="color:red">Three jobs.</p>'
)


@pytest.fixture(autouse=True)
def _quiet():
    pagediff._CACHE.clear()
    partdiff._CACHE.clear()


@pytest.fixture()
def gallery(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def _republish(db, page, body):
    with db.connect() as conn:
        revision = conn.execute(
            "select v.revision from artifact a join version v"
            " on v.artifact_id = a.id and v.n = a.current_version where a.id = %s",
            (page.id,),
        ).fetchone()[0]
    return store.patch(db, "seat", page.id, body, revision)


def _read_v1_then(db, gallery, *bodies, first=V1):
    """A page he opened at v1 and the agent then republished through `bodies`."""
    page = store.publish(db, "seat", "Board", first)
    assert gallery.get(f"/a/{page.id}").status_code == 200  # he reads v1
    for body in bodies:
        _republish(db, page, body)
    return page


def _strip(html):
    found = re.search(
        r'<div class="chgstrip" id="artifact-changes".*?</div>', html, re.DOTALL
    )
    return found.group(0) if found else None


def test_the_strip_names_changed_parts_and_removed_ones(db, gallery):
    page = _read_v1_then(db, gallery, V2)
    strip = _strip(gallery.get(f"/a/{page.id}").text)
    assert strip is not None
    assert "Changed since you last looked (1 version)" in strip
    assert 'data-part-id="running-now"' in strip and ">Running now</a>" in strip
    assert 'data-part-id="results"' in strip
    # A removed part is plain text, not a link.
    assert '<span class="chgremoved">Removed: Old plan</span>' in strip
    assert ">Old plan</a>" not in strip
    assert f'href="/a/{page.id}?marks=1"' in strip and "Show marks" in strip


def test_several_versions_are_counted_and_the_span_is_one_diff(db, gallery):
    page = _read_v1_then(db, gallery, V2, V3)
    strip = _strip(gallery.get(f"/a/{page.id}").text)
    assert "(2 versions)" in strip
    assert "?marks=1" in strip


def test_the_strip_uses_the_version_he_had_read_before_this_visit(db, gallery):
    page = _read_v1_then(db, gallery, V2)
    assert _strip(gallery.get(f"/a/{page.id}").text) is not None
    # Opening it recorded v2 as read, so the next visit has nothing new to say.
    assert _strip(gallery.get(f"/a/{page.id}").text) is None
    with db.connect() as conn:
        read = conn.execute(
            "select read_version from page_read where artifact_id = %s", (page.id,)
        ).fetchone()
    assert read[0] == 2
    # And a later round is measured from v2, not from v1.
    _republish(db, page, V3)
    strip = _strip(gallery.get(f"/a/{page.id}").text)
    assert "(1 version)" in strip and "?marks=2" in strip
    assert 'data-part-id="results"' in strip and "running-now" not in strip


def test_no_strip_for_a_page_he_has_never_opened(db, gallery):
    page = store.publish(db, "seat", "Board", V1)
    _republish(db, page, V2)
    assert _strip(gallery.get(f"/a/{page.id}").text) is None


def test_no_strip_when_nothing_newer_or_only_markup_changed(db, gallery):
    page = _read_v1_then(db, gallery)
    assert _strip(gallery.get(f"/a/{page.id}").text) is None
    other = _read_v1_then(db, gallery, MARKUP_ONLY)
    assert _strip(gallery.get(f"/a/{other.id}").text) is None


def test_a_page_that_could_not_be_compared_says_so_never_an_empty_list(db, gallery):
    drawn = (
        "<!doctype html><title>S</title><p>x</p><script>" + "a=1;" * 4000 + "</script>"
    )
    changed = drawn.replace("<p>x</p>", "<p>y</p>")
    page = _read_v1_then(db, gallery, changed, first=drawn)
    strip = _strip(gallery.get(f"/a/{page.id}").text)
    assert strip is not None and "could not tell which parts changed" in strip


def test_names_are_escaped_everywhere(db, gallery):
    evil = "<img src=x onerror=alert(1)>\"'"
    first = (
        f'<section id="a-b"><h2>{evil.replace("<", "&lt;")}</h2><p>one</p></section>'
    )
    page = _read_v1_then(
        db, gallery, first.replace("<p>one</p>", "<p>two</p>"), first=first
    )
    html = gallery.get(f"/a/{page.id}").text
    strip = _strip(html)
    assert strip is not None
    assert "<img" not in strip and "onerror=alert(1)>" not in strip
    assert "&lt;img src=x onerror=alert(1)&gt;" in strip


def test_the_pure_renderer_escapes_ids_labels_and_removed_names():
    view = {
        "from": 1,
        "to": 2,
        "more": 0,
        "unknown_reason": None,
        "parts": [
            {"id": 'x"><b>', "label": "<i>L</i>", "change": "changed"},
            {"label": "<u>gone</u>", "change": "removed"},
        ],
    }
    out = changestrip.strip_html("pid", view, marks_on=False)
    assert "<i>" not in out and "<u>" not in out and "<b>" not in out
    assert "&lt;i&gt;L&lt;/i&gt;" in out and "Removed: &lt;u&gt;gone&lt;/u&gt;" in out


def test_top_of_the_page_asks_for_the_top_and_a_heading_for_its_words(db, gallery):
    first = "<!doctype html><title>T</title><p>intro</p><h2>Plan</h2><p>a</p>"
    page = _read_v1_then(
        db,
        gallery,
        first.replace("intro", "hello").replace("<p>a", "<p>b"),
        first=first,
    )
    strip = _strip(gallery.get(f"/a/{page.id}").text)
    assert 'data-part-top="1" data-part-label="Top of the page"' in strip
    assert 'data-part-label="Plan"' in strip and "data-part-id" not in strip


# ---- Show marks ----


def _last_pass(db):
    with db.connect() as conn:
        return conn.execute(
            "select version, changes_from from frame_pass order by created_at desc limit 1"
        ).fetchone()


def test_show_marks_frames_the_marks_view_for_that_pair_on_any_page(db, gallery):
    page = _read_v1_then(db, gallery, V2)
    gallery.get(f"/a/{page.id}")  # the visit that had the strip; it is read now
    html = gallery.get(f"/a/{page.id}?marks=1").text
    assert _last_pass(db) == (None, 1)
    strip = _strip(html)
    assert strip is not None and "Changed since v1 (1 version)" in strip
    assert "Hide marks" in strip and f'href="/a/{page.id}"' in strip


def test_a_plain_visit_frames_the_plain_page(db, gallery):
    page = _read_v1_then(db, gallery, V2)
    gallery.get(f"/a/{page.id}")
    assert _last_pass(db) == (None, None)


@pytest.mark.parametrize("bad", ["0", "2", "9", "-1", "x"])
def test_a_marks_version_that_is_not_older_than_the_live_one_is_ignored(
    db, gallery, bad
):
    page = _read_v1_then(db, gallery, V2)
    gallery.get(f"/a/{page.id}")
    gallery.get(f"/a/{page.id}?marks={bad}")
    assert _last_pass(db)[1] is None


# ---- the two switches ----


def test_the_wall_switch_starts_on_and_keeps_between_visits(db, gallery):
    page = _read_v1_then(db, gallery, V2)
    with db.connect() as conn:
        assert changestrip.wall_on(conn, folders.his()) is True
    done = gallery.post(
        "/changes-strip",
        data={"state": "off", "page": page.id},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    assert done.status_code == 303 and done.headers["location"] == f"/a/{page.id}"
    assert _strip(gallery.get(f"/a/{page.id}").text) is None
    with db.connect() as conn:
        assert changestrip.wall_on(conn, folders.his()) is False
        row = conn.execute(
            "select value from human_pref where key = 'changes_strip'"
        ).fetchone()
    assert row[0] == "off"
    # Another page, another visit: still off. Turn it on again: back.
    second = _read_v1_then(db, gallery, V2)
    assert _strip(gallery.get(f"/a/{second.id}").text) is None
    gallery.post("/changes-strip", data={"state": "on"}, headers=SAME_ORIGIN)
    third = _read_v1_then(db, gallery, V2)
    assert _strip(gallery.get(f"/a/{third.id}").text) is not None


def test_a_page_hide_is_kept_for_that_page_only_and_show_changes_brings_it_back(
    db, gallery
):
    page = _read_v1_then(db, gallery, V2)
    other = _read_v1_then(db, gallery, V2)
    done = gallery.post(
        f"/a/{page.id}/changes-strip",
        data={"state": "hide"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    assert done.status_code == 303
    html = gallery.get(f"/a/{page.id}").text
    assert _strip(html) is None
    assert (
        "Show what changed on this page</button>" in html
    )  # the page menu offers it back
    assert _strip(gallery.get(f"/a/{other.id}").text) is not None
    _republish(db, page, V3)
    assert _strip(gallery.get(f"/a/{page.id}").text) is None  # stays hidden until shown
    gallery.post(
        f"/a/{page.id}/changes-strip", data={"state": "show"}, headers=SAME_ORIGIN
    )
    _republish(db, page, V3.replace("Two red.", "Three red."))
    assert _strip(gallery.get(f"/a/{page.id}").text) is not None


def test_a_pages_own_choice_wins_over_the_wall_switch(db, gallery):
    hidden = _read_v1_then(db, gallery, V2)
    shown = _read_v1_then(db, gallery, V2)
    gallery.post(
        f"/a/{hidden.id}/changes-strip",
        data={"state": "hide"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    gallery.post(
        f"/a/{shown.id}/changes-strip",
        data={"state": "show"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    gallery.post(
        "/changes-strip",
        data={"state": "off"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    assert _strip(gallery.get(f"/a/{shown.id}").text) is not None  # show beats wall off
    gallery.post(
        "/changes-strip",
        data={"state": "on"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    assert _strip(gallery.get(f"/a/{hidden.id}").text) is None  # hide beats wall on


def test_the_switches_are_a_persons_own_and_do_not_touch_agents_or_other_people(
    db, gallery
):
    page = _read_v1_then(db, gallery, V2)
    with db.connect() as conn:
        changestrip.set_wall(conn, "someone-else", False)
        changestrip.set_page(conn, "someone-else", page.id, False)
    assert _strip(gallery.get(f"/a/{page.id}").text) is not None
    gallery.post("/changes-strip", data={"state": "off"}, headers=SAME_ORIGIN)
    with db.connect() as conn:
        assert changestrip.wall_on(conn, "someone-else") is False
        who = {r[0] for r in conn.execute("select person from human_pref")}
    assert who == {folders.his(), "someone-else"}


def test_the_agent_still_reads_what_the_strip_says_through_changes(db, gallery):
    """The agent's twin of the strip is unchanged by either switch: `store.changes_pair`."""
    page = _read_v1_then(db, gallery, V2)
    gallery.post("/changes-strip", data={"state": "off"}, headers=SAME_ORIGIN)
    end, old, new, _stored = store.changes_pair(db, "seat", page.id, 1)
    found = partdiff.changes_safely(old, new)
    assert end == 2
    assert {(p["label"], p["change"]) for p in found["parts"]} == {
        ("Running now", "changed"),
        ("Results", "changed"),
        ("Old plan", "removed"),
    }


def test_the_write_routes_refuse_a_cross_site_post_and_a_bad_state(db, gallery):
    page = store.publish(db, "seat", "Board", V1)
    assert gallery.post("/changes-strip", data={"state": "off"}).status_code in (
        403,
        400,
    )
    assert gallery.post(
        f"/a/{page.id}/changes-strip", data={"state": "hide"}
    ).status_code in (403, 400)
    assert (
        gallery.post(
            "/changes-strip", data={"state": "maybe"}, headers=SAME_ORIGIN
        ).status_code
        == 422
    )
    assert (
        gallery.post(
            "/changes-strip",
            data={"state": "off", "page": "//evil.example"},
            headers=SAME_ORIGIN,
        ).status_code
        == 422
    )
    assert (
        gallery.post(
            "/a/nosuchpage/changes-strip", data={"state": "hide"}, headers=SAME_ORIGIN
        ).status_code
        == 404
    )


# ---- a review round's block ----


def test_the_round_block_carries_the_same_list(db, gallery):
    from ream import decisions

    page = store.publish(db, "seat", "Board", V1)
    review = decisions.ask_review(db, agent="seat", artifact_id=page.id)
    decisions.answer(db, review.id, letter="c", note="redo", by="jeremy")
    _republish(db, page, V2)
    html = gallery.get(f"/a/{page.id}").text
    assert "Round 2" in html
    block = re.search(r'<p class="chgstrip chground">.*?</p>', html, re.DOTALL)
    assert block is not None
    assert "Changed since v1:" in block.group(0)
    assert 'data-part-id="running-now"' in block.group(0)
    assert "Removed: Old plan" in block.group(0)
    # The review's own toggle already frames its marks: no second strip, no marks=.
    assert _strip(html) is None


def test_frame_pass_for_marks_is_the_same_pass_a_round_uses(db):
    page = store.publish(db, "seat", "Board", V1)
    token = frame_pass.mint(db, page.id, changes_from=1)
    assert frame_pass.spend(db, token, page.id).changes_from == 1


# ---- the message channel, without a browser (the browser test drives it for real) ----


def test_the_frame_obeys_only_its_parent_at_the_gallerys_origin(monkeypatch):
    from ream import content

    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    shim = content._viewer_report()
    start = shim.index('d.type!=="artifact-part-show"')
    leg = shim[start - 200 : start + 200]
    assert (
        'if(e.origin!=="https://artifacts.tenfourty.site"||e.source!==parent)return;'
        in leg
    )
    # It answers to its parent at that origin only, with a rectangle and the number it was given.
    assert 'parent.postMessage({type:"artifact-part-at",seq:d.seq,rect:q},' in shim
    assert (
        "document.createElement" in shim
    )  # the outline is its own overlay, removed after 2 s
    assert "},2000)}" in shim


def test_the_gallery_obeys_only_the_frame_and_the_last_ask():
    from ream import gallery

    js = gallery._COMMENTS_JS
    start = js.index('d.type!=="artifact-part-at"')
    leg = js[start - 160 : start + 120]
    assert "e.source!==f.contentWindow||e.origin!==o" in leg
    assert "!ppend||d.seq!==pseq" in leg  # an answer is taken only to an ask, once
    assert "Math.abs(q.top)>1e7" in js
    assert "postMessage(m,o)" in js  # asked of the frame's own origin, never "*"


def test_a_page_in_an_open_round_with_an_unread_newer_version_shows_only_the_round_list(
    db, gallery
):
    from ream import decisions

    page = store.publish(db, "seat", "Board", V1)
    gallery.get(f"/a/{page.id}")  # he reads v1
    review = decisions.ask_review(db, agent="seat", artifact_id=page.id)
    decisions.answer(db, review.id, letter="c", note="redo", by="jeremy")
    _republish(db, page, V2)  # round 2, unread
    html = gallery.get(f"/a/{page.id}").text
    assert "Round 2" in html and "chgstrip chground" in html
    assert _strip(html) is None
