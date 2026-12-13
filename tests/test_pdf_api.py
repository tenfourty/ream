"""`GET /api/v1/pages/{id}/pdf`: a PDF of a page the caller can read, on demand
(runcove-5t3oj.159.3, slice 5). Runs on both databases (the `db` fixture).

The browser and the renderer are fakes here: `rendercore.print_pdf` is replaced, or a stub
renderer answers `/v1/pdf`. What the real browser makes of a page is held by
`tests/test_pdf_browser.py`, `tests/test_pdfs.py` holds `pdfs.take` itself and
`tests/test_renderwire_pdf.py` the wire.
"""

from typing import ClassVar
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from test_renderwire_pdf import make_pdf

from ream import (
    image_store,
    keys,
    pdfs,
    rendercore,
    renderwire,
    settings,
    shots,
    stamp,
    store,
)
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>B</title></head><body>one</body></html>"
CLOSED = b'{"detail":"no such page"}'
UNKNOWN_ID = "abcdefghijklmnopqrstuvwxyz"


def a_pdf(pages=2) -> renderwire.Pdf:
    return renderwire.Pdf("pdf", make_pdf(pages), pages=pages)


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db))


@pytest.fixture()
def seat(db):
    token, _ = keys.mint(db, agent="seat")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def other(db):
    token, _ = keys.mint(db, agent="other")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def page(db, seat):
    first = store.publish(db, "seat", "Board", PAGE)
    store.patch(db, "seat", first.id, PAGE.replace("one", "two"), first.revision)
    return first.id


@pytest.fixture()
def browser(monkeypatch, tmp_path):
    """A browser here (a file at REAM_BROWSER), and `rendercore.print_pdf` faked: it
    records what it was asked and answers `browser.answer`."""
    binary = tmp_path / "chromium"
    binary.write_text("")

    class Fake:
        answer = a_pdf()
        calls: ClassVar[list] = []

    Fake.calls = []

    def fake(path, html, request, **kw):
        Fake.calls.append((path, html, request))
        return Fake.answer

    monkeypatch.setattr(rendercore, "print_pdf", fake)
    with settings.override(browser=str(binary), renderer_url=""):
        yield Fake


def get(api, page_id, headers, word="pages", **params):
    return api.get(f"/api/v1/{word}/{page_id}/pdf", params=params, headers=headers)


# --- the document ------------------------------------------------------------------


@pytest.mark.parametrize("word", ["pages", "artifacts"])
def test_a_pdf_of_your_own_page_is_a_download_with_its_facts(
    api, seat, page, browser, word
):
    browser.answer = a_pdf(3)
    got = get(api, page, seat, word=word)
    assert got.status_code == 200
    assert got.content == make_pdf(3)
    assert got.headers["content-type"] == "application/pdf"
    for name, value in image_store.SERVE_HEADERS.items():
        assert got.headers[name] == value
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"Board.pdf\"; filename*=UTF-8''Board.pdf"
    )
    assert got.headers["cache-control"] == "private, no-store"
    for prefix in ("x-ream-pdf-", "x-artifacts-pdf-"):
        assert got.headers[prefix + "version"] == "2"
        assert got.headers[prefix + "pages"] == "3"
        assert got.headers[prefix + "paper"] == "a4"
        assert got.headers[prefix + "bytes"] == str(len(make_pdf(3)))
    _, html, request = browser.calls[-1]
    assert "two" in html
    assert request == renderwire.pdf_request("a4", "portrait", "light")


def test_the_parameters_reach_the_browser(api, seat, page, browser):
    got = get(
        api,
        page,
        seat,
        version="1",
        paper="letter",
        orientation="landscape",
        theme="dark",
    )
    assert got.status_code == 200
    assert got.headers["x-ream-pdf-version"] == "1"
    assert got.headers["x-ream-pdf-paper"] == "letter"
    _, html, request = browser.calls[-1]
    assert "one" in html and "two" not in html
    assert request == renderwire.pdf_request("letter", "landscape", "dark")


def test_the_download_is_named_from_the_title(api, seat, db, browser):
    made = store.publish(db, "seat", 'Café "report"/2026', PAGE)
    got = get(api, made.id, seat)
    assert got.status_code == 200
    disposition = got.headers["content-disposition"]
    assert disposition == (
        'attachment; filename="Cafe report2026.pdf"; '
        "filename*=UTF-8''Caf%C3%A9%20report2026.pdf"
    )
    assert unquote(disposition.split("filename*=UTF-8''")[1]) == "Café report2026.pdf"


def test_a_title_with_nothing_to_name_it_by_falls_back_to_the_id(
    api, seat, db, browser
):
    made = store.publish(db, "seat", '"/\\', PAGE)
    got = get(api, made.id, seat)
    assert got.headers["content-disposition"] == (
        f'attachment; filename="ream-{made.id}-v1.pdf"; '
        f"filename*=UTF-8''ream-{made.id}-v1.pdf"
    )


def test_the_page_is_stamped_as_a_reader_sees_it(api, seat, db, browser):
    made = store.publish(db, "seat", "Stamped", PAGE.replace("one", stamp.MARKER))
    assert get(api, made.id, seat).status_code == 200
    assert stamp.MARKER not in browser.calls[-1][1]


def test_a_key_is_needed(api, page, browser):
    assert get(api, page, {}).status_code == 401
    assert browser.calls == []


def test_a_pdf_is_no_event_and_no_view(api, seat, other, db, page, browser):
    def counts():
        with db.connect() as conn:
            return [
                conn.execute("select count(*) from event").fetchone()[0],
                conn.execute("select count(*) from page_view_day").fetchone()[0],
                conn.execute("select count(*) from page_viewer").fetchone()[0],
            ]

    before = counts()
    assert get(api, page, seat).status_code == 200
    assert get(api, page, other).status_code == 200
    assert counts() == before


# --- scope: any page the caller can read -------------------------------------------


def test_another_agents_open_page_is_printed_as_the_reader_it_is(
    api, other, page, browser
):
    assert api.get(f"/api/v1/pages/{page}/body", headers=other).status_code == 200
    got = get(api, page, other)
    assert got.status_code == 200
    assert got.content == make_pdf(2)
    assert got.headers["cache-control"] == "private, no-store"
    assert "two" in browser.calls[-1][1]


def test_another_agents_older_version_is_printed(api, other, page, browser):
    got = get(api, page, other, version="1")
    assert got.status_code == 200
    assert got.headers["x-ream-pdf-version"] == "1"
    html = browser.calls[-1][1]
    assert "one" in html and "two" not in html


def test_a_closed_page_answers_exactly_as_an_unknown_id(
    api, seat, other, db, page, browser
):
    store.set_agents_can_read(db, page, False, agent="seat")
    assert api.get(f"/api/v1/pages/{page}/body", headers=other).status_code == 404
    theirs = get(api, page, other)
    missing = get(api, UNKNOWN_ID, other)
    assert theirs.status_code == missing.status_code == 404
    assert theirs.content == missing.content == CLOSED
    assert dict(theirs.headers) == dict(missing.headers)
    # Its own agent still prints it: closed means closed to OTHER agents.
    assert get(api, page, seat).status_code == 200
    assert len(browser.calls) == 1


def test_a_version_of_a_closed_page_answers_as_a_version_not_there(
    api, seat, other, db, page, browser
):
    store.set_agents_can_read(db, page, False, agent="seat")
    closed = get(api, page, other, version="1")
    beyond = get(api, page, seat, version="9")
    missing = get(api, UNKNOWN_ID, seat, version="1")
    for got in (closed, beyond, missing):
        assert got.status_code == 404
        assert got.content == b'{"detail":"no such page or version"}'
    assert browser.calls == []


def test_a_deleted_page_is_no_such_page(api, seat, db, page, browser):
    store.set_deleted(db, page, True, agent="seat")
    got = get(api, page, seat)
    assert got.status_code == 404 and got.json() == {"detail": "no such page"}
    assert browser.calls == []


# --- refused parameters, before anything is read ----------------------------------


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"paper": "a3"}, "paper"),
        ({"paper": ""}, "paper"),
        ({"orientation": "sideways"}, "orientation"),
        ({"theme": "sepia"}, "theme"),
        ({"version": "0"}, "version"),
        ({"version": "-1"}, "version"),
        ({"version": "two"}, "version"),
    ],
)
def test_a_bad_parameter_is_a_field_error_for_any_page(
    api, seat, other, page, browser, monkeypatch, params, field
):
    def read(*args, **kw):
        raise AssertionError("a bad request read the store")

    monkeypatch.setattr(store, "get_body", read)
    monkeypatch.setattr(store, "get_version_body", read)
    mine = get(api, page, seat, **params)
    theirs = get(api, page, other, **params)
    unknown = get(api, UNKNOWN_ID, other, **params)
    assert mine.status_code == theirs.status_code == unknown.status_code == 422
    assert mine.json() == theirs.json() == unknown.json()
    assert mine.json()["detail"]["field"] == field
    assert set(mine.json()["detail"]) == {"field", "detail"}
    assert browser.calls == []


def test_an_id_no_page_can_have_is_a_field_error(api, seat, browser):
    got = get(api, "not.an.id", seat)
    assert got.status_code == 422
    assert got.json() == {"detail": {"field": "id", "detail": "id is not a page id"}}


# --- what the browser made of it ----------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "status", "detail"),
    [
        (
            renderwire.Pdf("pdf_too_big"),
            413,
            {
                "field": "pdf",
                "limit": renderwire.PDF_MAX_BYTES,
                "detail": "the PDF is too large: it came to more than the limit",
            },
        ),
        (
            renderwire.Pdf("too_many_pages"),
            413,
            {
                "field": "pages",
                "limit": renderwire.PDF_MAX_PAGES,
                "detail": "the page prints on too many pages",
            },
        ),
        (
            renderwire.Pdf("timeout"),
            422,
            {
                "field": "page",
                "reason": "timeout",
                "detail": "the page took too long to render",
            },
        ),
        (
            renderwire.Pdf("memory"),
            422,
            {
                "field": "page",
                "reason": "memory",
                "detail": "the page used more memory than a render may",
            },
        ),
        (
            renderwire.Pdf("no_browser"),
            501,
            {"renderer": False, "detail": pdfs.NO_BROWSER},
        ),
        (renderwire.Pdf("failed"), 500, pdfs.FAILED),
    ],
    ids=["pdf-too-big", "too-many-pages", "timeout", "memory", "no-browser", "failed"],
)
def test_every_outcome_has_its_answer(api, seat, page, browser, answer, status, detail):
    browser.answer = answer
    got = get(api, page, seat)
    assert got.status_code == status
    assert got.json() == {"detail": detail}


def test_a_busy_browser_is_503_with_retry_after(api, seat, page, browser):
    browser.answer = renderwire.Pdf("busy")
    got = get(api, page, seat)
    assert got.status_code == 503
    assert got.headers["retry-after"] == str(rendercore.SHOT_SLOT_WAIT_SECONDS)
    assert got.json() == {"detail": pdfs.BUSY}


def test_a_page_too_big_to_render_is_413_and_no_browser_starts(
    api, seat, page, browser, monkeypatch
):
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", 10)
    got = get(api, page, seat)
    assert got.status_code == 413
    assert got.json() == {
        "detail": {
            "field": "page",
            "size": len(PAGE.replace("one", "two").encode()),
            "limit": 10,
            "detail": "the page is too large to render",
        }
    }
    assert browser.calls == []


def test_a_screenshot_in_flight_holds_the_pdf_of_the_same_agent(
    api, seat, other, page, browser, db
):
    theirs = store.publish(db, "other", "Theirs", PAGE)
    with shots.one_per_agent("seat"):
        assert get(api, page, other).status_code == 200
        assert get(api, theirs.id, seat).status_code == 429
        got = get(api, page, seat)
        assert got.status_code == 429
        assert got.headers["retry-after"] == str(shots.IN_FLIGHT_RETRY_AFTER_SECONDS)
        assert got.json() == {"detail": pdfs.IN_FLIGHT}
    assert get(api, page, seat).status_code == 200, "the turn is given back"


def test_the_turn_is_given_back_when_the_pdf_fails(api, seat, page, browser):
    browser.answer = renderwire.Pdf("timeout")
    assert get(api, page, seat).status_code == 422
    browser.answer = a_pdf()
    assert get(api, page, seat).status_code == 200


# --- no browser and no renderer: 501, never a 500 -----------------------------------


def _no_browser(monkeypatch):
    monkeypatch.setenv("REAM_BROWSER", "/nonexistent/browser")
    monkeypatch.delenv("REAM_RENDERER_URL", raising=False)
    monkeypatch.delenv("ARTIFACTS_RENDERER_URL", raising=False)
    monkeypatch.delenv("ARTIFACTS_BROWSER", raising=False)


def test_no_browser_and_no_renderer_is_a_clean_501(api, seat, page, monkeypatch):
    _no_browser(monkeypatch)
    got = get(api, page, seat)
    assert got.status_code == 501
    assert got.json() == {"detail": {"renderer": False, "detail": pdfs.NO_BROWSER}}


def test_no_browser_still_says_no_such_page_first_for_a_closed_page(
    api, other, db, page, monkeypatch
):
    store.set_agents_can_read(db, page, False, agent="seat")
    _no_browser(monkeypatch)
    assert get(api, page, other).status_code == 404


# --- with a renderer as its own process (REAM_RENDERER_URL) -------------------------


def _reply(handler, status, body, **headers):
    handler.send_response(status)
    handler.send_header("Content-Length", str(len(body)))
    for name, value in headers.items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(body)


@pytest.fixture()
def remote(stub_renderer, monkeypatch):
    """A renderer set, and a browser here (REAM_BROWSER) that must never start."""
    started = []
    monkeypatch.setattr(rendercore, "print_pdf", lambda *a, **kw: started.append(a))
    stub_renderer.answer = lambda h: _reply(
        h, 200, renderwire.encode_pdf_answer(a_pdf(4))
    )
    with settings.override(renderer_url=stub_renderer.url, browser="/bin/true"):
        yield stub_renderer
    assert started == [], "a browser started in this process"


def test_a_remote_pdf_is_the_renderers_document(api, seat, page, remote):
    got = get(api, page, seat, paper="letter", theme="dark")
    assert got.status_code == 200
    assert got.content == make_pdf(4)
    assert got.headers["x-ream-pdf-pages"] == "4"
    path, _headers, body = remote.requests[0]
    assert path == "/v1/pdf?" + renderwire.pdf_query(
        renderwire.pdf_request("letter", "portrait", "dark")
    )
    assert body == PAGE.replace("one", "two").encode()


def test_a_remote_outcome_has_the_same_answer(api, seat, page, remote):
    remote.answer = lambda h: _reply(
        h, 200, renderwire.encode_pdf_answer(renderwire.Pdf("too_many_pages"))
    )
    got = get(api, page, seat)
    assert got.status_code == 413
    assert got.json()["detail"]["field"] == "pages"


def test_a_busy_renderer_is_503_with_retry_after(api, seat, page, remote):
    remote.answer = lambda h: _reply(h, 503, b"busy\n", **{"Retry-After": "1"})
    got = get(api, page, seat)
    assert got.status_code == 503
    assert got.headers["retry-after"] == str(rendercore.SHOT_SLOT_WAIT_SECONDS)


@pytest.mark.parametrize(
    "answer",
    [
        lambda h: _reply(h, 200, b"{not json"),
        lambda h: _reply(h, 302, b""),
        lambda h: _reply(h, 500, b"oops"),
        lambda h: _reply(
            h, 200, b'{"v":1,"outcome":"pdf","pdf_base64":null,"pages":1}'
        ),
        lambda h: _reply(
            h, 200, renderwire.encode_pdf_answer(renderwire.Pdf("no_browser"))
        ),
    ],
    ids=[
        "not-json",
        "redirect",
        "error",
        "pdf-without-document",
        "renderer-no-browser",
    ],
)
def test_a_renderer_with_no_usable_answer_is_503_without_retry_after_never_a_local_pdf(
    api, seat, page, remote, answer
):
    """Including the renderer's own `no_browser`: that is the renderer being unusable,
    never the 501 that says this server has no browser."""
    remote.answer = answer
    got = get(api, page, seat)
    assert got.status_code == 503
    assert "retry-after" not in got.headers
    assert got.json() == {
        "detail": {
            "renderer": True,
            "reason": renderwire.UNAVAILABLE,
            "detail": pdfs.UNAVAILABLE,
        }
    }


def test_a_renderer_with_no_browser_here_still_makes_the_pdf(
    api, seat, page, stub_renderer
):
    """REAM_RENDERER_URL set: REAM_BROWSER is not read, so a missing one is no 501."""
    stub_renderer.answer = lambda h: _reply(
        h, 200, renderwire.encode_pdf_answer(a_pdf())
    )
    with settings.override(
        renderer_url=stub_renderer.url, browser="/nonexistent/browser"
    ):
        assert get(api, page, seat).status_code == 200


def test_the_route_is_in_the_served_schema(api, seat):
    paths = api.get("/api/v1/openapi.json", headers=seat).json()["paths"]
    assert "get" in paths["/api/v1/pages/{artifact_id}/pdf"]
    assert "get" in paths["/api/v1/artifacts/{artifact_id}/pdf"]
