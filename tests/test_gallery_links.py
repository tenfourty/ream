"""The owner's part of a live page's Share sheet (live pages slice 4, step 5): the share link's
row, the contributor links, "New contributor link" (the address shown once, on the answer),
"Withdraw", and the part hidden when there is no link host or no database."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import links, settings, store
from ream.app import create_gallery_app

SAME = {"sec-fetch-site": "same-origin"}
LINK = "live.tenfourty.com"
PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
EVIL = "<script>alert(1)</script>"


@pytest.fixture()
def page(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return store.publish(
        db, "seat", "Board", PAGE, db_rules=RULES, agents_can_read=False
    )


@pytest.fixture()
def gallery(db):
    with settings.override(link_host=LINK):
        yield TestClient(create_gallery_app(db), follow_redirects=False)


def _make(gallery, page, label="Tuesday"):
    done = gallery.post(
        f"/a/{page.id}/share/links", headers=SAME, data={"label": label}
    )
    assert done.status_code == 200, done.text
    return done


def _address(done) -> str:
    return re.search(r'<pre class="prompt">(https://[^<]+)</pre>', done.text).group(1)


def test_a_new_link_shows_its_address_once_and_stores_only_a_hash(db, gallery, page):
    done = _make(gallery, page)
    address = _address(done)
    token = address.split("#", 1)[1]
    assert address == f"https://{LINK}/l/{page.id}#{token}"
    assert "shown once" in done.text
    again = gallery.get(f"/a/{page.id}/share")
    assert token not in again.text and "/l/" not in again.text
    assert "Tuesday" in again.text and "interact" in again.text
    with db.connect() as conn:
        rows = conn.execute("select token_sha256 from page_link").fetchall()
    assert len(rows) == 1 and rows[0][0] == links.token_hash(token) != token


def test_the_sheet_lists_the_share_link_and_each_links_counts(db, gallery, page):
    assert "not live" in gallery.get(f"/a/{page.id}/share").text
    gallery.post(f"/a/{page.id}/share", headers=SAME)
    body = gallery.get(f"/a/{page.id}/share").text
    assert re.search(r"Share link: <b>view</b>, live", body)
    _make(gallery, page)
    link = links.listing(db, page.id)[0]
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "update page_link set writes = 7, docs_written = 3, last_write_at = %s"
            " where id = %s",
            (datetime.now(UTC) - timedelta(hours=2), link["id"]),
        )
    body = gallery.get(f"/a/{page.id}/share").text
    assert "7 writes" in body and "3 documents written" in body
    assert (
        "last write 2 hours ago" in body
        or "last write" in body
        and "last write never" not in body
    )
    assert "made by" in body


def test_a_label_is_escaped_everywhere(gallery, page):
    done = _make(gallery, page, EVIL)
    assert EVIL not in done.text and "&lt;script&gt;" in done.text
    listed = gallery.get(f"/a/{page.id}/share")
    assert EVIL not in listed.text and "&lt;script&gt;" in listed.text


def test_withdraw_is_a_303_and_the_sheet_says_when(db, gallery, page):
    _make(gallery, page)
    link_id = links.listing(db, page.id)[0]["id"]
    done = gallery.post(f"/a/{page.id}/share/links/{link_id}/withdraw", headers=SAME)
    assert done.status_code == 303 and done.headers["location"] == f"/a/{page.id}/share"
    body = gallery.get(done.headers["location"]).text
    assert "withdrawn" in body and "Withdraw</button>" not in body
    with db.connect() as conn:
        assert links.level_now(conn, page.id, f"link:{link_id}") is None


def test_the_cap_of_four_is_a_plain_message(db, gallery, page):
    for n in range(links.MAX_LIVE_LINKS):
        _make(gallery, page, f"l{n}")
    over = _make(gallery, page, "fifth")
    assert f"at most {links.MAX_LIVE_LINKS} live links" in over.text
    assert "shown once" not in over.text
    assert len(links.listing(db, page.id)) == links.MAX_LIVE_LINKS


def test_the_part_is_hidden_with_no_link_host(db, page):
    with settings.override(link_host=""):
        gallery = TestClient(create_gallery_app(db), follow_redirects=False)
        body = gallery.get(f"/a/{page.id}/share").text
        assert "no link host is set" in body and "New contributor link" not in body
        done = gallery.post(
            f"/a/{page.id}/share/links", headers=SAME, data={"label": "x"}
        )
        assert done.status_code == 200 and "No link host" in done.text
    assert links.listing(db, page.id) == []


def test_the_part_is_hidden_for_a_page_with_no_database(db, gallery, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    plain = store.publish(db, "seat", "Plain", PAGE)
    body = gallery.get(f"/a/{plain.id}/share").text
    assert "declares no database" in body and "New contributor link" not in body
    done = gallery.post(f"/a/{plain.id}/share/links", headers=SAME, data={"label": "x"})
    assert "declares no database" in done.text and links.listing(db, plain.id) == []


def test_writes_need_the_same_origin(db, gallery, page):
    assert (
        gallery.post(f"/a/{page.id}/share/links", data={"label": "x"}).status_code
        >= 400
    )
    assert links.listing(db, page.id) == []


def test_a_missing_page_is_a_404(gallery):
    gone = "abcdefghijklmnopqrstuvwxyz"
    assert (
        gallery.post(
            f"/a/{gone}/share/links", headers=SAME, data={"label": "x"}
        ).status_code
        == 404
    )


def test_stopping_the_share_revokes_its_view_tokens(db, gallery, page):
    gallery.post(f"/a/{page.id}/share", headers=SAME)
    ref = links.share_ref(store.share_token(db, page.id))
    now = datetime.now(UTC)
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "insert into view_token (token_sha256, artifact_id, person, level, expires_at,"
            " created_at, link_ref) values (%s, %s, %s, %s, %s, %s, %s)",
            (
                "a" * 64,
                page.id,
                links.principal(ref),
                "view",
                now + timedelta(hours=1),
                now,
                ref,
            ),
        )
    gallery.post(f"/a/{page.id}/share/stop", headers=SAME)
    with db.connect() as conn:
        revoked = conn.execute(
            "select revoked_at from view_token where token_sha256 = %s", ("a" * 64,)
        ).fetchone()[0]
    assert revoked is not None
