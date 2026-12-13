"""A page's History: one row for each version, newest first, with when, who, the note and the
parts it changed; and a link to see that version with its changes marked
(runcove-5t3oj.56, slice 7)."""

import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from ream import (
    frame_pass,
    pagediff,
    partchanges,
    partdiff,
    people,
    ratelimit,
    settings,
    store,
)
from ream.app import create_gallery_app
from ream.content import create_content_app

FRAMED = {"sec-fetch-dest": "iframe"}
ANN = people.Person(id="ann", name="Ann", is_owner=False)


def page(*sections: str) -> str:
    return (
        "<!doctype html><html><head><title>Board</title></head><body>"
        + "".join(sections)
        + "</body></html>"
    )


def sec(id_: str, label: str, text: str) -> str:
    return f'<section id="{id_}"><h2>{label}</h2><p>{text}</p></section>'


V1 = page(sec("running", "Running now", "a"), sec("results", "Results", "r"))
V2 = page(sec("running", "Running now", "b"), sec("results", "Results", "r"))
V3 = page(
    sec("running", "Running now", "b"),
    sec("results", "Results", "r"),
    sec("risks", "Risks", "new"),
)


@pytest.fixture(autouse=True)
def _quiet():
    pagediff._CACHE.clear()
    partdiff._CACHE.clear()


@pytest.fixture()
def gallery(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


@pytest.fixture()
def ann_wall(db, monkeypatch):
    monkeypatch.setattr(people, "OPEN_SIGN_IN", True)
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    # A limiter of its own makes the factory build a fresh app: the plain call may hand out the
    # worker's reused one, and an override left on that is every later test's owner wall
    # (tests/conftest.py `_ReusedApps`).
    other = create_gallery_app(db=db, limiter=ratelimit.FailedAuthLimiter())
    other.dependency_overrides[people.current] = lambda: ANN
    return TestClient(other)


def _republish(db, pg, body, **kept):
    with db.connect() as conn:
        revision = conn.execute(
            "select v.revision from artifact a join version v"
            " on v.artifact_id = a.id and v.n = a.current_version where a.id = %s",
            (pg.id,),
        ).fetchone()[0]
    return store.patch(db, "seat", pg.id, body, revision, **kept)


@pytest.fixture()
def three(db):
    """Three versions, the rounds of the last two worked out, none for the first."""
    pg = store.publish(db, "seat", "Board", V1, session="seat/abc123")
    _republish(db, pg, V2, session="seat/def456", note="five jobs now")
    _republish(db, pg, V3, session="seat/ghi789")
    partchanges.record(db, pg.id, 2)
    partchanges.record(db, pg.id, 3)
    return pg


def _rows(html):
    return re.findall(r'<li class="hrow">.*?</li>', html, re.DOTALL)


def test_the_page_menu_has_a_history_entry_whatever_his_switches_say(
    db, gallery, three
):
    for state in ("hide", "show"):
        gallery.post(
            f"/a/{three.id}/changes-strip",
            data={"state": state},
            headers={"sec-fetch-site": "same-origin"},
        )
        gallery.post(
            "/changes-strip",
            data={"state": "off", "page": three.id},
            headers={"sec-fetch-site": "same-origin"},
        )
        html = gallery.get(f"/a/{three.id}").text
        assert f'<a class="mrow" href="/a/{three.id}/history">' in html
        assert "History</a>" in html


def test_history_lists_each_version_newest_first(db, gallery, three):
    html = gallery.get(f"/a/{three.id}/history").text
    rows = _rows(html)
    assert [int(re.search(r"Version (\d+)", r).group(1)) for r in rows] == [3, 2, 1]
    assert "the live version" in rows[0] and "the live version" not in rows[1]


def test_a_row_says_who_which_session_and_the_note(db, gallery, three):
    rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    assert "By seat" in rows[1] and "via session seat/def456" in rows[1]
    assert '<p class="hnote">five jobs now</p>' in rows[1]
    assert "hnote" not in rows[0] and "hnote" not in rows[2]
    assert "via session seat/abc123" in rows[2]


def test_a_row_names_the_parts_its_round_changed(db, gallery, three):
    rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    assert "<b>Changed:</b> Running now" in rows[1]
    assert "<b>Added:</b> Risks" in rows[0] and "Changed:" not in rows[0]


def test_the_first_version_and_one_not_worked_out_say_so_plainly(db, gallery):
    pg = store.publish(db, "seat", "Board", V1)
    _republish(db, pg, V2)  # no round stored for v2
    rows = _rows(gallery.get(f"/a/{pg.id}/history").text)
    assert "Which parts changed was not worked out for this version." in rows[0]
    assert "The first version" in rows[1]
    # Never an empty list that reads as "nothing changed".
    assert "No part with visible text" not in rows[0]


def test_a_round_that_could_not_be_read_gives_its_reason(db, gallery, three):
    store.save_part_changes(
        db,
        three.id,
        3,
        {
            "from": 2,
            "parts": [],
            "more": 0,
            "unknown_reason": "this page draws itself with script",
        },
    )
    rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    assert (
        "Could not tell which parts changed (this page draws itself with script)."
        in rows[0]
    )


def test_a_round_with_no_visible_change_says_so(db, gallery, three):
    store.save_part_changes(
        db, three.id, 3, {"from": 2, "parts": [], "more": 0, "unknown_reason": None}
    )
    assert (
        "No part with visible text changed."
        in _rows(gallery.get(f"/a/{three.id}/history").text)[0]
    )


def test_when_is_the_time_in_the_display_zone(db, gallery, three):
    # 13:05 UTC on 13 December is 14:05 in Paris.
    with db.connect() as conn:
        conn.execute(
            "update version set created_at = %s where artifact_id = %s and n = 3",
            (datetime(2026, 12, 13, 13, 5, tzinfo=UTC), three.id),
        )
    with settings.override(display_tz="Europe/Paris"):
        rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    assert "13 December 2026, 14:05 CET" in rows[0]


def test_each_row_links_to_its_version_marked(db, gallery, three):
    rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    for n, row in zip((3, 2), rows, strict=False):
        assert f'<a class="hsee" href="/a/{three.id}?version={n}">' in row
        assert "See this version with its changes marked" in row
    # The first version has nothing before it to be marked against.
    assert f'href="/a/{three.id}?version=1">See this version</a>' in rows[2]


def test_agent_written_text_is_escaped(db, gallery):
    evil = "<img src=x onerror=alert(1)>"
    pg = store.publish(
        db,
        "seat",
        "<b>T</b>",
        page(sec("a-b", evil.replace("<", "&lt;"), "one")),
        session="<s>/x",
    )
    _republish(
        db,
        pg,
        page(sec("a-b", evil.replace("<", "&lt;"), "two")),
        note="<script>alert(2)</script>",
        session="<s>/y",
    )
    partchanges.record(db, pg.id, 2)
    html = gallery.get(f"/a/{pg.id}/history").text
    body = html[html.index('<ol class="hlist">') :]
    assert "<img" not in body and "<script>" not in body and "<s>" not in body
    assert "&lt;img src=x onerror=alert(1)&gt;" in body
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in body
    assert "via session &lt;s&gt;/y" in body


def test_many_names_are_counted_not_all_listed(db, gallery):
    first = page(*(sec(f"s{i}", f"Part {i}", "a") for i in range(20)))
    pg = store.publish(db, "seat", "Board", first)
    _republish(db, pg, first.replace("<p>a</p>", "<p>b</p>"))
    partchanges.record(db, pg.id, 2)
    row = _rows(gallery.get(f"/a/{pg.id}/history").text)[0]
    assert "and 8 more" in row and "Part 11" in row and "Part 12" not in row


# ---- the page view of one version ----


def _last_pass(db):
    with db.connect() as conn:
        return conn.execute(
            "select version, changes_from from frame_pass order by created_at desc limit 1"
        ).fetchone()


def test_an_older_version_is_framed_pinned_and_marked_against_the_one_before(
    db, gallery, three
):
    html = gallery.get(f"/a/{three.id}?version=2").text
    assert _last_pass(db) == (2, 1)
    assert "Version 2, changes marked against version 1" in html
    assert "the live version is v3" in html
    assert "<b>Changed:</b> Running now" in html
    assert f'href="/a/{three.id}/history"' in html and "Back to the live page" in html


def test_the_live_version_is_the_live_page_marked_against_the_one_before(
    db, gallery, three
):
    html = gallery.get(f"/a/{three.id}?version=3").text
    assert _last_pass(db) == (None, 2)
    assert "Version 3, changes marked against version 2 (the live version)" in html
    assert "<b>Added:</b> Risks" in html


def test_the_first_version_is_framed_pinned_with_nothing_to_mark(db, gallery, three):
    html = gallery.get(f"/a/{three.id}?version=1").text
    assert _last_pass(db) == (1, None)
    assert "Version 1, the first version of this page" in html


@pytest.mark.parametrize("bad", ["4", "99"])
def test_a_version_the_page_does_not_have_is_a_404(db, gallery, three, bad):
    assert gallery.get(f"/a/{three.id}?version={bad}").status_code == 404


@pytest.mark.parametrize("bad", ["0", "-1", "x"])
def test_a_version_that_is_not_a_number_from_one_is_refused(db, gallery, three, bad):
    assert gallery.get(f"/a/{three.id}?version={bad}").status_code == 422


def test_looking_at_an_older_version_is_not_reading_the_page_as_it_is(
    db, gallery, three
):
    with db.connect() as conn:
        conn.execute("delete from page_read where artifact_id = %s", (three.id,))
    gallery.get(f"/a/{three.id}?version=2")
    with db.connect() as conn:
        assert (
            conn.execute(
                "select 1 from page_read where artifact_id = %s", (three.id,)
            ).fetchone()
            is None
        )
    gallery.get(f"/a/{three.id}")
    with db.connect() as conn:
        assert (
            conn.execute(
                "select read_version from page_read where artifact_id = %s",
                (three.id,),
            ).fetchone()[0]
            == 3
        )


def test_the_frame_renewal_keeps_the_version(db, gallery, three):
    got = gallery.get(f"/a/{three.id}/frame?version=2")
    assert got.status_code == 200 and _last_pass(db) == (2, 1)
    assert gallery.get(f"/a/{three.id}/frame?version=9").status_code == 404
    gallery.get(f"/a/{three.id}/frame")
    assert _last_pass(db) == (None, None)


def test_the_content_origin_serves_that_version_marked_and_inert(
    db, three, monkeypatch
):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    content = TestClient(create_content_app(db))
    content.headers.update({"host": f"{three.id}.tenfourty.com"})
    token = frame_pass.mint(db, three.id, version=2, changes_from=1)
    got = content.get(f"/p/{token}/", headers=FRAMED)
    assert got.status_code == 200
    html = got.text
    # Version 2's text, marked against version 1's, with the marks' styles and the inert runtime.
    assert '<ins class="ar-diff-ins">b</ins>' in html
    assert '<del class="ar-diff-del">a</del>' in html
    assert "ar-diff-style" in html
    assert "window.storage=null" in html
    assert "Risks" not in html  # version 3's section is not in version 2
    assert "connect-src 'none'" in got.headers["content-security-policy"]


def test_a_pinned_pass_without_marks_is_unchanged(db, three, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    content = TestClient(create_content_app(db))
    content.headers.update({"host": f"{three.id}.tenfourty.com"})
    html = content.get(
        f"/p/{frame_pass.mint(db, three.id, version=2)}/", headers=FRAMED
    ).text
    assert "ar-diff" not in html and "window.storage=null" in html


# ---- access ----


def test_a_page_closed_to_agents_is_a_404_to_another_person_like_a_missing_one(
    db, ann_wall, gallery
):
    pg = store.publish(db, "seat", "Board", V1, agents_can_read=False)
    assert gallery.get(f"/a/{pg.id}/history").status_code == 200
    closed = ann_wall.get(f"/a/{pg.id}/history")
    missing = ann_wall.get("/a/nope/history")
    assert closed.status_code == missing.status_code == 404
    assert closed.json() == missing.json()
    assert ann_wall.get(f"/a/{pg.id}?version=1").status_code == 404


def test_the_frame_renewal_gives_no_pass_for_a_page_the_person_may_not_read(
    db, ann_wall, gallery
):
    # `/frame` asks the same read predicate as the page view, for the live page and for a version
    pg = store.publish(db, "seat", "Board", V1, agents_can_read=False)
    assert gallery.get(f"/a/{pg.id}/frame").status_code == 200
    missing = ann_wall.get("/a/nope/frame")
    for path in (f"/a/{pg.id}/frame", f"/a/{pg.id}/frame?version=1"):
        closed = ann_wall.get(path)
        assert closed.status_code == missing.status_code == 404
        assert closed.json() == missing.json()


def test_a_page_open_to_agents_is_readable_to_another_person(db, ann_wall):
    pg = store.publish(db, "seat", "Board", V1)
    assert ann_wall.get(f"/a/{pg.id}/history").status_code == 200


def test_a_binned_page_has_no_history(db, gallery):
    pg = store.publish(db, "seat", "Board", V1)
    assert store.set_deleted(db, pg.id, True, agent="seat")
    assert gallery.get(f"/a/{pg.id}/history").status_code == 404
    assert gallery.get(f"/a/{pg.id}?version=1").status_code == 404


def test_a_missing_page_is_a_404(gallery):
    assert gallery.get("/a/nope/history").status_code == 404
