"""`ream.pdfs`: a PDF of a page the caller can read, on demand (runcove-5t3oj.159.3, slice 4).

The browser and the renderer are fakes here: `rendercore.print_pdf` is replaced, or
`renderwire.call_pdf` is, or a stub renderer answers `/v1/pdf`. What the real browser makes of a
page is held by `tests/test_pdf_browser.py`; the wire by `tests/test_renderwire_pdf.py`.
Runs on both databases (the `db` fixture).
"""

import threading
from typing import ClassVar
from urllib.parse import unquote

import pytest
from test_renderwire_pdf import make_pdf

from ream import (
    pdfs,
    rendercore,
    renderwire,
    settings,
    sharedcss,
    shots,
    stamp,
    store,
    templates,
    theme,
)

PAGE = (
    "<!doctype html><html><head><title>B</title></head>"
    "<body>one <!--artifacts:updated--></body></html>"
)
SHARED = '<link rel="stylesheet" href="/_shared.css">'
PINNED = f'<link rel="stylesheet" href="{sharedcss.href()}">'


def a_pdf(pages=2) -> renderwire.Pdf:
    return renderwire.Pdf("pdf", make_pdf(pages), pages=pages)


@pytest.fixture()
def page(db):
    first = store.publish(db, "seat", "Board", PAGE)
    store.patch(db, "seat", first.id, PAGE.replace("one", "two"), first.revision)
    return first.id


@pytest.fixture()
def request_():
    return renderwire.pdf_request()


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


@pytest.fixture()
def remote(monkeypatch):
    """A renderer set, `renderwire.call_pdf` faked, and a browser here that must never
    start."""
    started = []
    monkeypatch.setattr(rendercore, "print_pdf", lambda *a, **kw: started.append(a))

    class Fake:
        answer = a_pdf()
        calls: ClassVar[list] = []

    Fake.calls = []

    def fake(url, html, request):
        Fake.calls.append((url, html, request))
        if isinstance(Fake.answer, Exception):
            raise Fake.answer
        return Fake.answer

    monkeypatch.setattr(renderwire, "call_pdf", fake)
    with settings.override(renderer_url="http://127.0.0.1:9", browser="/bin/true"):
        yield Fake
    assert started == [], "a browser started in this process"


def refused(*args) -> pdfs.PdfRefused:
    with pytest.raises(pdfs.PdfRefused) as caught:
        pdfs.take(*args)
    return caught.value


# --- the request: checked before any read ------------------------------------------


def test_a_request_defaults_to_a4_portrait_light():
    assert pdfs.request_from("abc", None, None, None, None) == (
        None,
        renderwire.pdf_request("a4", "portrait", "light"),
    )
    n, request = pdfs.request_from("abc", "3", "letter", "landscape", "dark")
    assert n == 3
    assert request == ("letter", "landscape", "dark")


@pytest.mark.parametrize(
    ("args", "field"),
    [
        (("has space", None, None, None, None), "id"),
        (("", None, None, None, None), "id"),
        (("abc", "0", None, None, None), "version"),
        (("abc", "x", None, None, None), "version"),
        (("abc", "1234567890", None, None, None), "version"),
        (("abc", None, "a3", None, None), "paper"),
        (("abc", None, None, "sideways", None), "orientation"),
        (("abc", None, None, None, "sepia"), "theme"),
    ],
)
def test_a_bad_request_is_a_422_naming_its_field(args, field):
    with pytest.raises(pdfs.PdfRefused) as caught:
        pdfs.request_from(*args)
    assert caught.value.status == 422
    assert caught.value.detail["field"] == field


def test_a_bad_request_answers_the_same_for_every_page(monkeypatch):
    """It is refused with no database at all: nothing is read for it."""
    monkeypatch.setattr(
        store, "get_body", lambda *a, **k: pytest.fail("a page was read")
    )
    for page_id in ("abcdefghijklmnopqrstuvwxyz", "x"):
        with pytest.raises(pdfs.PdfRefused) as caught:
            pdfs.request_from(page_id, None, "a3", None, None)
        assert caught.value.status == 422
        assert caught.value.detail["field"] == "paper"


def test_available_is_a_renderer_or_a_browser(monkeypatch):
    monkeypatch.setattr(rendercore, "browser_path", lambda: None)
    with settings.override(renderer_url="", browser=""):
        assert pdfs.available() is False
    with settings.override(renderer_url="http://127.0.0.1:9", browser=""):
        assert pdfs.available() is True
    monkeypatch.setattr(rendercore, "browser_path", lambda: "/bin/true")
    with settings.override(renderer_url=""):
        assert pdfs.available() is True


# --- the PDF -----------------------------------------------------------------------


def test_a_pdf_of_your_own_page_comes_with_its_facts(db, page, browser):
    browser.answer = a_pdf(3)
    request = renderwire.pdf_request("letter", "landscape", "dark")
    made = pdfs.take(db, "seat", page, None, request)
    assert made.pdf == make_pdf(3)
    assert (made.pages, made.version, made.paper) == (3, 2, "letter")
    assert (made.orientation, made.theme) == ("landscape", "dark")
    assert made.bytes == len(make_pdf(3))
    assert made.filename == "Board.pdf" and made.filename_star == "Board.pdf"
    assert made.content_disposition == (
        "attachment; filename=\"Board.pdf\"; filename*=UTF-8''Board.pdf"
    )
    assert "pdf=" not in repr(made) and "%PDF" not in repr(made)
    _, html, got = browser.calls[-1]
    assert "two" in html and got == request


def test_an_older_version_is_that_version_stamped_with_its_own_time(
    db, page, browser, request_
):
    with db.connect() as conn:
        conn.execute(
            "update version set created_at = %s where artifact_id = %s and n = 1",
            ("2026-01-02T03:04:05+00:00", page),
        )
    made = pdfs.take(db, "seat", page, 1, request_)
    assert made.version == 1
    _, html, _ = browser.calls[-1]
    assert "one" in html and "two" not in html
    assert stamp.MARKER not in html
    when = store.version_facts(db, "seat", page, 1)[1]
    assert stamp.format_for_display(when) in html
    assert "2026" in html


def test_a_version_that_is_not_there_is_404(db, page, browser, request_):
    got = refused(db, "seat", page, 9, request_)
    assert (got.status, got.detail) == (404, "no such page or version")
    assert browser.calls == []


def test_another_agents_open_page_is_printed_as_the_reader_it_is(
    db, page, browser, request_
):
    assert pdfs.take(db, "other", page, None, request_).version == 2
    assert pdfs.take(db, "other", page, 1, request_).version == 1


def test_not_yours_and_no_such_page_answer_identically(db, page, browser, request_):
    store.set_agents_can_read(db, page, False, agent="seat")
    theirs = refused(db, "other", page, None, request_)
    missing = refused(db, "other", "abcdefghijklmnopqrstuvwxyz", None, request_)
    assert (theirs.status, theirs.detail) == (missing.status, missing.detail)
    assert theirs.status == 404 and theirs.detail == "no such page"
    assert theirs.headers == missing.headers
    versioned = refused(db, "other", page, 1, request_)
    missing_versioned = refused(db, "other", "abcdefghijklmnopqrstuvwxyz", 1, request_)
    assert (versioned.status, versioned.detail) == (
        missing_versioned.status,
        missing_versioned.detail,
    )
    # Its own agent still prints it: closed means closed to OTHER agents.
    assert pdfs.take(db, "seat", page, None, request_).version == 2
    assert len(browser.calls) == 1


def test_a_page_over_the_render_limit_is_413_and_starts_nothing(
    db, page, browser, request_, monkeypatch
):
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", 10)
    got = refused(db, "seat", page, None, request_)
    assert got.status == 413
    assert got.detail["field"] == "page" and got.detail["limit"] == 10
    assert browser.calls == []


# --- no renderer, no browser: 501; busy; the outcomes ------------------------------


def test_no_browser_and_no_renderer_is_a_clean_501(db, page, request_, monkeypatch):
    monkeypatch.setattr(rendercore, "browser_path", lambda: None)
    monkeypatch.setattr(
        rendercore, "print_pdf", lambda *a, **k: pytest.fail("nothing to run")
    )
    with settings.override(renderer_url="", browser="/nonexistent/browser"):
        got = refused(db, "seat", page, None, request_)
    assert got.status == 501
    assert got.detail == {"renderer": False, "detail": pdfs.NO_BROWSER}


@pytest.mark.parametrize(
    ("answer", "status", "detail"),
    [
        (
            renderwire.Pdf("pdf_too_big"),
            413,
            {"field": "pdf", "limit": renderwire.PDF_MAX_BYTES},
        ),
        (
            renderwire.Pdf("too_many_pages"),
            413,
            {"field": "pages", "limit": renderwire.PDF_MAX_PAGES},
        ),
        (renderwire.Pdf("page_too_big"), 413, {"field": "page"}),
        (renderwire.Pdf("timeout"), 422, {"field": "page", "reason": "timeout"}),
        (renderwire.Pdf("memory"), 422, {"field": "page", "reason": "memory"}),
        (renderwire.Pdf("no_browser"), 501, {"renderer": False}),
        (renderwire.Pdf("failed"), 500, None),
    ],
)
def test_each_outcome_is_its_refusal(
    db, page, browser, request_, answer, status, detail
):
    browser.answer = answer
    got = refused(db, "seat", page, None, request_)
    assert got.status == status
    for key, value in (detail or {}).items():
        assert got.detail[key] == value
    if detail is None:
        assert got.detail == pdfs.FAILED


def test_busy_is_a_scan_busy_with_retry_after(db, page, browser, request_):
    from ream import scanslots

    browser.answer = renderwire.Pdf("busy")
    with pytest.raises(pdfs.PdfBusy) as caught:
        pdfs.take(db, "seat", page, None, request_)
    assert isinstance(caught.value, scanslots.ScanBusy)
    assert caught.value.retry_after == rendercore.SHOT_SLOT_WAIT_SECONDS


def test_the_refusals_are_the_shots_refusals_where_the_cause_is_the_same(
    db, page, browser, request_
):
    """Parity with `shots.take`: the same cause answers the same status and detail."""
    for outcome in ("timeout", "memory", "page_too_big"):
        browser.answer = renderwire.Pdf(outcome)
        got = refused(db, "seat", page, None, request_)
        with pytest.raises(shots.ShotRefused) as shot:
            shots._taken(renderwire.Shot(outcome), renderwire.shot_request(), PAGE)
        assert (got.status, got.detail) == (shot.value.status, shot.value.detail)


# --- the turn: shared with screenshots ---------------------------------------------


def test_a_screenshot_in_flight_blocks_a_pdf_and_the_turn_comes_back(
    db, page, browser, request_
):
    with shots.one_per_agent("seat"):
        got = refused(db, "seat", page, None, request_)
        assert got.status == 429
        assert got.detail == pdfs.IN_FLIGHT
        assert got.headers == {"retry-after": str(shots.IN_FLIGHT_RETRY_AFTER_SECONDS)}
        # Another agent is not held.
        assert pdfs.take(db, "other", page, None, request_).version == 2
    assert browser.calls and len(browser.calls) == 1
    assert pdfs.take(db, "seat", page, None, request_).version == 2


def test_a_pdf_in_flight_blocks_a_screenshot(db, page, browser, request_, monkeypatch):
    inside, release = threading.Event(), threading.Event()

    def slow(path, html, request, **kw):
        inside.set()
        assert release.wait(10)
        return a_pdf()

    monkeypatch.setattr(rendercore, "print_pdf", slow)
    result = []
    worker = threading.Thread(
        target=lambda: result.append(pdfs.take(db, "seat", page, None, request_))
    )
    worker.start()
    try:
        assert inside.wait(10)
        with pytest.raises(shots.ShotRefused) as caught, shots.one_per_agent("seat"):
            pass
        assert caught.value.status == 429
    finally:
        release.set()
        worker.join(10)
    assert result and result[0].pages == 2
    with shots.one_per_agent("seat"):
        pass


@pytest.mark.parametrize("how", ["refusal", "error"])
def test_the_turn_is_given_back_when_the_pdf_fails(
    db, page, browser, request_, monkeypatch, how
):
    if how == "refusal":
        browser.answer = renderwire.Pdf("timeout")
        assert refused(db, "seat", page, None, request_).status == 422
    else:

        def broken(*a, **k):
            raise RuntimeError("the render broke")

        monkeypatch.setattr(rendercore, "print_pdf", broken)
        with pytest.raises(RuntimeError):
            pdfs.take(db, "seat", page, None, request_)
    monkeypatch.undo()
    with shots.one_per_agent("seat"):
        pass


# --- with a renderer as its own process --------------------------------------------


def test_a_remote_pdf_is_the_renderers_document(db, page, remote):
    remote.answer = a_pdf(4)
    request = renderwire.pdf_request("letter", "portrait", "dark")
    made = pdfs.take(db, "seat", page, None, request)
    assert made.pdf == make_pdf(4) and made.pages == 4
    url, html, got = remote.calls[0]
    assert url == "http://127.0.0.1:9" and got == request and "two" in html


@pytest.mark.parametrize(
    "answer",
    [
        renderwire.RenderUnavailable(),
        renderwire.Pdf("no_browser"),
    ],
    ids=["no-usable-answer", "renderer-has-no-browser"],
)
def test_a_renderer_that_fails_is_503_never_a_local_pdf(
    db, page, remote, request_, answer
):
    remote.answer = answer
    got = refused(db, "seat", page, None, request_)
    assert got.status == 503
    assert got.headers is None, "no Retry-After: do not hammer a renderer"
    assert got.detail == {
        "renderer": True,
        "reason": renderwire.UNAVAILABLE,
        "detail": pdfs.UNAVAILABLE,
    }
    # (the `remote` fixture fails the test if a browser started here)


def test_a_busy_renderer_is_busy(db, page, remote, request_):
    remote.answer = renderwire.Pdf("busy")
    with pytest.raises(pdfs.PdfBusy):
        pdfs.take(db, "seat", page, None, request_)


def test_a_renderer_is_used_even_with_no_browser_here(db, page, remote, request_):
    with settings.override(browser="/nonexistent/browser"):
        assert pdfs.take(db, "seat", page, None, request_).pages == 2


def test_a_renderers_refusals_are_mapped_as_a_local_ones_are(
    db, page, remote, request_
):
    remote.answer = renderwire.Pdf("too_many_pages")
    got = refused(db, "seat", page, None, request_)
    assert (got.status, got.detail["field"]) == (413, "pages")


def test_an_error_in_the_renderer_call_gives_the_turn_back(db, page, remote, request_):
    remote.answer = RuntimeError("the call broke")
    with pytest.raises(RuntimeError):
        pdfs.take(db, "seat", page, None, request_)
    remote.answer = a_pdf()
    assert pdfs.take(db, "seat", page, None, request_).pages == 2


def test_the_stub_renderer_gets_the_query_and_the_stamped_body(
    db, page, stub_renderer, monkeypatch
):
    monkeypatch.setattr(rendercore, "print_pdf", lambda *a, **k: pytest.fail("local"))

    def answer(handler):
        body = renderwire.encode_pdf_answer(a_pdf(1))
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    stub_renderer.answer = answer
    request = renderwire.pdf_request("letter", "landscape", "dark")
    with settings.override(renderer_url=stub_renderer.url, browser="/bin/true"):
        made = pdfs.take(db, "seat", page, None, request)
    assert made.pages == 1
    path, _headers, body = stub_renderer.requests[0]
    assert path == "/v1/pdf?" + renderwire.pdf_query(request)
    assert b"two" in body and stamp.MARKER.encode() not in body


# --- the shared stylesheet is inlined, and only in what is sent ---------------------


@pytest.mark.parametrize("link", [SHARED, PINNED], ids=["latest", "pinned"])
@pytest.mark.parametrize("path", ["renderer", "browser"])
def test_the_shared_sheet_is_inlined_in_what_is_sent(
    db, request_, remote, browser, link, path
):
    body = (
        f"<!doctype html><html><head><title>S</title>{link}</head><body>x</body></html>"
    )
    made = store.publish(db, "seat", "Styled", body)
    fake = remote if path == "renderer" else browser
    renderer = "http://127.0.0.1:9" if path == "renderer" else ""
    with theme.override(None), settings.override(renderer_url=renderer):
        pdfs.take(db, "seat", made.id, None, request_)
    html = fake.calls[-1][1]
    assert "<link" not in html and templates.shared_css()[0] in html
    # What is stored keeps its link.
    assert link in store.get_body(db, "seat", made.id).body


# --- the download name --------------------------------------------------------------


def names(title, artifact_id="pid", version=3):
    return pdfs.filename_for(title, artifact_id, version)


def test_an_ordinary_title_is_its_own_name():
    assert names("Quarterly report") == (
        "Quarterly report.pdf",
        "Quarterly%20report.pdf",
    )


@pytest.mark.parametrize(
    "title",
    [
        "",
        "   ",
        "\n\t\x00\x1b",
        "\"'`/\\",
        "\u202e\u2066\u2028\u2029\u200f\u061c",
        "..",
        " . . ",
    ],
)
def test_a_title_with_nothing_left_falls_back(title):
    assert names(title) == ("ream-pid-v3.pdf", "ream-pid-v3.pdf")


def test_none_is_not_a_title():
    assert names(None) == ("ream-pid-v3.pdf", "ream-pid-v3.pdf")


def test_bidi_marks_and_line_separators_are_removed():
    ascii_name, star = names("a\u202eb\u2066c\u2028d\u2029e\u200ff\u061cg")
    assert ascii_name == star == "abcdefg.pdf"


def test_a_newline_cannot_start_a_second_header_line():
    ascii_name, star = names("Report\r\nX-Evil: 1\nmore")
    assert "\n" not in ascii_name + star and "\r" not in ascii_name + star
    assert "%0A" not in star and "%0D" not in star
    assert ascii_name == "ReportX-Evil 1more.pdf"


def test_quotes_slashes_and_backslashes_are_removed():
    ascii_name, star = names("a\"b'c`d/e\\f../g")
    assert ascii_name == star == "abcdef..g.pdf"
    assert not set("\"'`/\\") & set(ascii_name + unquote(star))


def test_a_leading_dot_is_not_kept():
    assert names("..hidden")[0] == "hidden.pdf"
    assert names(".bashrc")[1] == "bashrc.pdf"


def test_the_title_part_is_at_most_eighty_characters():
    ascii_name, star = names("x" * 500)
    assert ascii_name == "x" * 80 + ".pdf"
    assert len(unquote(star)) == 84
    _, star = names("é" * 500)
    assert unquote(star) == "é" * 80 + ".pdf"


def test_a_cut_does_not_leave_a_trailing_space_or_dot():
    assert names("a" * 79 + " tail")[0] == "a" * 79 + ".pdf"


def test_non_ascii_gets_an_ascii_name_and_a_utf8_one():
    ascii_name, star = names("Café Münster – plan")
    assert ascii_name == "Cafe Munster plan.pdf"
    assert star == "Caf%C3%A9%20M%C3%BCnster%20%E2%80%93%20plan.pdf"
    assert unquote(star) == "Café Münster – plan.pdf"


def test_a_title_with_no_ascii_keeps_its_own_utf8_name():
    ascii_name, star = names("日本語の報告")
    assert ascii_name == "ream-pid-v3.pdf"
    assert unquote(star) == "日本語の報告.pdf"
    assert star.isascii()


def test_every_name_is_safe_in_a_header():
    nasty = "A;B=\"C\" %0d%0a ; filename*=UTF-8''x\r\nSet-Cookie: a=b\u202e/../etc"
    ascii_name, star = names(nasty)
    assert ascii_name.isascii() and star.isascii()
    for bad in "\r\n\"\\/;%*='":
        assert bad not in ascii_name
    for bad in "\r\n\"\\/;' ":
        assert bad not in star


def test_the_content_disposition_carries_both_names(db, browser, request_):
    made = store.publish(db, "seat", "Café \u202e\n report", PAGE)
    got = pdfs.take(db, "seat", made.id, None, request_)
    assert got.content_disposition == (
        'attachment; filename="Cafe report.pdf"; '
        "filename*=UTF-8''Caf%C3%A9%20report.pdf"
    )


def test_an_untitled_page_downloads_under_its_id_and_version(db, browser, request_):
    made = store.publish(db, "seat", "x", PAGE)
    store.rename(db, made.id, "\u202e", agent="seat")
    got = pdfs.take(db, "seat", made.id, None, request_)
    assert got.filename == f"ream-{made.id}-v1.pdf"
    assert got.filename_star == got.filename
