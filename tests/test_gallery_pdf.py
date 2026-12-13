"""`GET /a/{id}/pdf`: a person downloads a PDF of a page from the gallery, and the page
menu's "Download PDF" row (runcove-5t3oj.159.3, slice 6). Runs on both databases.

The browser is a fake, as in `tests/test_pdf_api.py`: `rendercore.print_pdf` is replaced and
answers `browser.answer`. The route and its API twin send the headers `pdfs.response_headers`
builds; what a real browser makes is `tests/test_pdf_browser.py`.
"""

from typing import ClassVar
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from test_renderwire_pdf import make_pdf

from ream import (
    image_store,
    pagetheme,
    pdfs,
    people,
    rendercore,
    renderwire,
    settings,
    shots,
    store,
)
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>B</title></head><body>one</body></html>"
OWNER_TURN = "person:" + settings.owner_id()


def a_pdf(pages=2) -> renderwire.Pdf:
    return renderwire.Pdf("pdf", make_pdf(pages), pages=pages)


@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return create_gallery_app(db)


@pytest.fixture()
def gallery(app):
    return TestClient(app)


@pytest.fixture()
def page(db):
    first = store.publish(db, "seat", "Board", PAGE)
    store.patch(db, "seat", first.id, PAGE.replace("one", "two"), first.revision)
    return first.id


@pytest.fixture()
def browser(monkeypatch, tmp_path):
    """A browser here (a file at REAM_BROWSER), and `rendercore.print_pdf` faked: it
    records what it was asked, and which turns were held while it ran."""
    binary = tmp_path / "chromium"
    binary.write_text("")

    class Fake:
        answer = a_pdf()
        calls: ClassVar[list] = []
        held: ClassVar[list] = []

    Fake.calls = []
    Fake.held = []

    def fake(path, html, request, **kw):
        Fake.calls.append((path, html, request))
        Fake.held.append(set(shots._in_flight))
        return Fake.answer

    monkeypatch.setattr(rendercore, "print_pdf", fake)
    with settings.override(browser=str(binary), renderer_url=""):
        yield Fake


def _no_browser(monkeypatch):
    monkeypatch.setenv("REAM_BROWSER", "/nonexistent/browser")
    monkeypatch.delenv("REAM_RENDERER_URL", raising=False)
    monkeypatch.delenv("ARTIFACTS_RENDERER_URL", raising=False)
    monkeypatch.delenv("ARTIFACTS_BROWSER", raising=False)


def _as_other(app, db):
    """The gallery's requests are for a second person, who reads what `access.py` says."""
    with db.connect() as conn:
        conn.execute(
            "insert into person (id, issuer, subject) values ('other', 'i', 's')"
        )
    app.dependency_overrides[people.current] = lambda: people.Person(
        "other", "Other", False
    )


# --- the download ------------------------------------------------------------------


def test_the_owner_downloads_the_live_version_with_its_headers_and_name(
    gallery, page, browser
):
    browser.answer = a_pdf(3)
    got = gallery.get(f"/a/{page}/pdf")
    assert got.status_code == 200
    assert got.content == make_pdf(3)
    assert got.headers["content-type"] == "application/pdf"
    for name, value in image_store.SERVE_HEADERS.items():
        assert got.headers[name] == value
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"Board.pdf\"; filename*=UTF-8''Board.pdf"
    )
    assert unquote(got.headers["content-disposition"]).endswith("Board.pdf")
    assert got.headers["cache-control"] == "private, no-store"
    for prefix in ("x-ream-pdf-", "x-artifacts-pdf-"):
        assert got.headers[prefix + "version"] == "2"
        assert got.headers[prefix + "pages"] == "3"
        assert got.headers[prefix + "paper"] == "a4"
        assert got.headers[prefix + "bytes"] == str(len(make_pdf(3)))
    _, html, request = browser.calls[-1]
    assert "two" in html
    assert request == renderwire.pdf_request("a4", "portrait", "light")


def test_the_headers_are_the_api_routes_headers(gallery, db, page, browser):
    """One helper builds both, so a header cannot be on one door and not the other."""
    from ream import keys

    token, _ = keys.mint(db, agent="seat")
    api = gallery.get(
        f"/api/v1/pages/{page}/pdf", headers={"Authorization": f"Bearer {token}"}
    )
    ours = gallery.get(f"/a/{page}/pdf")
    assert api.status_code == ours.status_code == 200

    # what each door adds of its own (the client-level headers the API route's middleware
    # sends) is not the download's
    def download(headers):
        return {
            k: v
            for k, v in headers.items()
            if k not in {"date", "content-length"} and "-client-" not in k
        }

    assert download(api.headers) == download(ours.headers)


def test_the_parameters_and_an_older_version_reach_the_browser(gallery, page, browser):
    got = gallery.get(
        f"/a/{page}/pdf",
        params={
            "version": "1",
            "paper": "letter",
            "orientation": "landscape",
            "theme": "dark",
        },
    )
    assert got.status_code == 200
    _, html, request = browser.calls[-1]
    assert "one" in html and "two" not in html
    assert request == renderwire.pdf_request("letter", "landscape", "dark")
    assert got.headers["x-ream-pdf-version"] == "1"
    assert got.headers["x-ream-pdf-paper"] == "letter"


def test_a_pdf_is_no_view_and_no_read_mark(gallery, db, page, browser):
    with db.connect() as conn:
        before = conn.execute("select count(*) from page_read").fetchone()[0]
    assert gallery.get(f"/a/{page}/pdf").status_code == 200
    with db.connect() as conn:
        assert conn.execute("select count(*) from page_read").fetchone()[0] == before


# --- the theme ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "asked", "printed"),
    [
        ("dark", None, "dark"),
        ("light", None, "light"),
        ("auto", None, "light"),
        ("dark", "light", "light"),
        ("light", "dark", "dark"),
    ],
)
def test_the_theme_is_the_persons_page_theme_unless_asked(
    gallery, db, page, browser, chosen, asked, printed
):
    with db.connect() as conn:
        pagetheme.put(conn, settings.owner_id(), chosen)
    params = {} if asked is None else {"theme": asked}
    assert gallery.get(f"/a/{page}/pdf", params=params).status_code == 200
    assert browser.calls[-1][2].theme == printed


# --- refusals ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "field_text"),
    [
        ({"paper": "a5"}, "paper"),
        ({"orientation": "sideways"}, "orientation"),
        ({"theme": "blue"}, "theme"),
        ({"version": "0"}, "version"),
        ({"version": "x"}, "version"),
    ],
)
def test_a_bad_query_is_refused_before_any_read(
    gallery, page, browser, monkeypatch, params, field_text
):
    def boom(*a, **kw):
        raise AssertionError("the page was read for a request that was refused")

    monkeypatch.setattr(pdfs, "read_as_person", boom)
    got = gallery.get(f"/a/{page}/pdf", params=params)
    assert got.status_code == 422
    assert got.headers["content-type"].startswith("text/html")
    assert field_text in got.text
    assert browser.calls == []


def test_a_bad_query_answers_the_same_for_a_page_that_is_not_there(
    gallery, page, browser
):
    ours = gallery.get(f"/a/{page}/pdf", params={"paper": "a5"})
    gone = gallery.get("/a/abcdefghijklmnopqrstuvwxyz/pdf", params={"paper": "a5"})
    assert ours.status_code == gone.status_code == 422
    assert "paper is not a4 or letter" in ours.text
    assert "paper is not a4 or letter" in gone.text


def test_a_page_that_does_not_exist_is_the_page_views_404(gallery, page, browser):
    missing = gallery.get("/a/abcdefghijklmnopqrstuvwxyz/pdf")
    view = gallery.get("/a/abcdefghijklmnopqrstuvwxyz")
    assert missing.status_code == view.status_code == 404
    assert missing.json() == view.json() == {"detail": "no such page"}
    assert gallery.get(f"/a/{page}/pdf", params={"version": "9"}).status_code == 404
    assert browser.calls == []


def test_a_page_in_the_bin_is_a_404(gallery, db, page, browser):
    store.set_deleted(db, page, True, agent="seat")
    assert gallery.get(f"/a/{page}/pdf").status_code == 404


def test_another_person_reads_what_the_page_view_lets_them(
    app, gallery, db, page, browser
):
    """A closed page is "no such page" to a person it is not open to, as in History (the
    same `access.person_may_read`); a page open to agents is theirs to print."""
    closed = store.publish(db, "seat", "Closed", PAGE, agents_can_read=False).id
    _as_other(app, db)
    assert gallery.get(f"/a/{closed}/history").status_code == 404
    got = gallery.get(f"/a/{closed}/pdf")
    assert got.status_code == 404
    assert got.json() == {"detail": "no such page"}
    assert gallery.get(f"/a/{closed}/pdf", params={"version": "1"}).status_code == 404
    assert browser.calls == []
    assert gallery.get(f"/a/{page}/pdf").status_code == 200


def test_a_busy_browser_is_a_503_page_with_retry_after(gallery, page, browser):
    browser.answer = renderwire.Pdf("busy")
    got = gallery.get(f"/a/{page}/pdf")
    assert got.status_code == 503
    assert got.headers["retry-after"] == str(rendercore.SHOT_SLOT_WAIT_SECONDS)
    assert got.headers["content-type"].startswith("text/html")
    assert pdfs.BUSY in got.text and f'href="/a/{page}"' in got.text


def test_a_page_too_big_to_render_is_a_413_page(gallery, page, browser, monkeypatch):
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", 10)
    got = gallery.get(f"/a/{page}/pdf")
    assert got.status_code == 413
    assert "too large" in got.text
    assert browser.calls == []


def test_no_browser_and_no_renderer_is_a_501_page_not_a_500(gallery, page, monkeypatch):
    _no_browser(monkeypatch)
    got = gallery.get(f"/a/{page}/pdf")
    assert got.status_code == 501
    assert pdfs.NO_BROWSER in got.text


# --- the one turn it shares with screenshots ---------------------------------------


def test_the_turn_is_held_under_the_person_and_given_back(gallery, page, browser):
    assert gallery.get(f"/a/{page}/pdf").status_code == 200
    assert browser.held[-1] == {OWNER_TURN}
    assert shots._in_flight == set()


def test_a_screenshot_in_flight_for_the_person_holds_the_pdf(gallery, page, browser):
    with shots.one_per_agent(OWNER_TURN):
        got = gallery.get(f"/a/{page}/pdf")
        assert got.status_code == 429
        assert got.headers["retry-after"] == str(shots.IN_FLIGHT_RETRY_AFTER_SECONDS)
        assert pdfs.IN_FLIGHT in got.text
    assert gallery.get(f"/a/{page}/pdf").status_code == 200, "the turn is given back"


def test_an_agents_turn_is_not_the_persons(gallery, page, browser):
    with shots.one_per_agent("seat"):
        assert gallery.get(f"/a/{page}/pdf").status_code == 200


def test_the_turn_is_given_back_when_the_pdf_fails(gallery, page, browser):
    browser.answer = renderwire.Pdf("timeout")
    assert gallery.get(f"/a/{page}/pdf").status_code == 422
    browser.answer = a_pdf()
    assert gallery.get(f"/a/{page}/pdf").status_code == 200


# --- the menu item -----------------------------------------------------------------

ROW = "Download PDF</a>"


def test_the_menu_offers_the_download_as_a_plain_link(gallery, page, browser):
    body = gallery.get(f"/a/{page}").text
    assert f'<a class="mrow" href="/a/{page}/pdf">' in body
    assert ROW in body


def test_the_menu_item_is_hidden_when_pdfs_cannot_be_made(gallery, page, monkeypatch):
    _no_browser(monkeypatch)
    assert pdfs.available() is False
    body = gallery.get(f"/a/{page}").text
    assert "Download PDF" not in body and f"/a/{page}/pdf" not in body


def test_the_menu_item_shows_with_a_renderer_named_and_no_browser(
    gallery, page, monkeypatch
):
    _no_browser(monkeypatch)
    with settings.override(renderer_url="http://127.0.0.1:9"):
        assert pdfs.available() is True
        assert ROW in gallery.get(f"/a/{page}").text


def test_an_older_version_links_to_its_own_pdf(gallery, page, browser):
    older = gallery.get(f"/a/{page}", params={"version": "1"}).text
    assert f'href="/a/{page}/pdf?version=1"' in older
    # the live version, asked for by number, is the live page: no version in the link
    live = gallery.get(f"/a/{page}", params={"version": "2"}).text
    assert f'href="/a/{page}/pdf"' in live and "pdf?version" not in live


def test_the_menu_link_works_with_no_script(gallery, page, browser):
    body = gallery.get(f"/a/{page}").text
    row = body.split(f'href="/a/{page}/pdf"')[0].rsplit("<", 1)[1]
    assert row.startswith("a class=")  # an anchor, not a button or a script handler
    assert "onclick" not in row
