"""`POST /v1/pdf` on the renderer: the same request rules as `/v1/shot`, the slot,
what is left after, and the answer the app parses. The browser is stubbed as in
`test_renderd.py`, whose app and process fixtures are used here; one case drives a
real browser and is skipped without one (CI sets REAM_REQUIRE_BROWSER=1)."""

import os
from pathlib import Path

import pytest
from test_renderd import (  # noqa: F401 -- fixtures
    HEADERS,
    PAGE,
    app,
    call,
    client,
    exits,
    needs_browser,
    no_cors,
    served,
    work,
)
from test_renderwire_pdf import make_pdf

from ream import rendercore, renderd, renderwire

QUERY = "paper=a4&orientation=portrait&theme=light"


@pytest.fixture()
def pdfs(monkeypatch):
    """A fake `rendercore.print_pdf` that answers a two-page PDF; records each call."""
    calls = []

    def fake_print(binary, html, request, *, work_root=None, slot_held=False):
        calls.append(
            {
                "binary": binary,
                "html": html,
                "request": request,
                "work_root": work_root,
                "slot_held": slot_held,
                "slot_free": rendercore._RENDER_SLOT.acquire(blocking=False),
            }
        )
        if calls[-1]["slot_free"]:
            rendercore._RENDER_SLOT.release()
        Path(work_root, "left-by-the-browser").write_text("x")
        return renderwire.Pdf("pdf", make_pdf(2), pages=2)

    monkeypatch.setattr(rendercore, "print_pdf", fake_print)
    return calls


def _with_a_stray(monkeypatch):
    me, uid = os.getpid(), os.getuid()
    listed = [(1, 0, "S", 0), (me, 1, "S", uid), (424243, me, "S", uid)]
    monkeypatch.setattr(renderd, "_read_procs", lambda: listed)


def test_a_pdf_answers_what_the_app_accepts(client, pdfs, work):
    r = client.post(
        "/v1/pdf?paper=letter&orientation=landscape&theme=dark",
        content=PAGE,
        headers=HEADERS,
    )
    assert r.status_code == 200, r.content
    assert r.headers["content-type"] == "application/json"
    assert no_cors(r.headers)
    pdf = renderwire.parse_pdf_answer(r.content)
    assert (pdf.outcome, pdf.pages, pdf.pdf) == ("pdf", 2, make_pdf(2))
    call_ = pdfs[0]
    assert call_["request"] == renderwire.pdf_request("letter", "landscape", "dark")
    assert call_["html"] == PAGE, "the body as sent: the renderer stamps nothing"
    assert call_["slot_held"] is True and call_["slot_free"] is False
    assert call_["work_root"] == work
    assert list(work.iterdir()) == [], "the work directory is emptied after"


def test_a_pdf_needs_the_header_and_answers_options_with_403(client, pdfs):
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE)
    assert r.status_code == 403 and r.content == b""
    assert client.options("/v1/pdf").status_code == 403
    assert client.get("/v1/pdf").status_code == 405
    assert pdfs == []


@pytest.mark.parametrize(
    "content_type", ["application/json", "text/plain", "text/html; charset=latin-1"]
)
def test_only_html_is_taken(client, pdfs, content_type):
    headers = {**HEADERS, "Content-Type": content_type}
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=headers)
    assert r.status_code == 415
    assert pdfs == []


def test_a_pdf_of_too_big_a_page_is_a_413_before_it_is_read(app, pdfs):
    status, _, _, reads = call(
        app,
        "POST",
        "/v1/pdf",
        query=QUERY.encode(),
        headers=[
            *HEADERS.items(),
            ("Content-Length", str(rendercore.RENDER_MAX_BYTES + 1)),
        ],
    )
    assert (status, reads) == (413, 0)
    assert pdfs == []


def test_a_missing_length_is_a_413(app, pdfs):
    status, _, _, reads = call(
        app, "POST", "/v1/pdf", query=QUERY.encode(), headers=HEADERS.items()
    )
    assert (status, reads) == (413, 0)
    assert pdfs == []


def test_a_body_that_is_not_utf_8_is_a_400(client, pdfs):
    r = client.post(f"/v1/pdf?{QUERY}", content=b"<p>\xff\xfe</p>", headers=HEADERS)
    assert r.status_code == 400
    assert pdfs == []


@pytest.mark.parametrize(
    "query",
    [
        "",
        "paper=a4",
        "paper=a4&orientation=portrait",
        "paper=a3&orientation=portrait&theme=light",
        "paper=a4&orientation=sideways&theme=light",
        "paper=a4&orientation=portrait&theme=sepia",
        "paper=a4&paper=a4&orientation=portrait&theme=light",
        QUERY + "&scale=2",
        QUERY + "&w=1280",
        QUERY + "&w=1280&element=a",
        "paper=a4&orientation=portrait&theme=light&h=640",
    ],
)
def test_a_bad_pdf_query_is_a_400(client, pdfs, query):
    r = client.post(f"/v1/pdf?{query}", content=PAGE, headers=HEADERS)
    assert r.status_code == 400
    assert pdfs == []


@pytest.mark.parametrize("query", ["w=1280&theme=light", "w=1280&theme=dark&element=a"])
def test_a_shot_key_alone_on_the_pdf_route_is_a_400(client, pdfs, query):
    r = client.post(f"/v1/pdf?{query}", content=PAGE, headers=HEADERS)
    assert r.status_code == 400
    assert pdfs == []


def test_a_pdf_key_on_the_shot_and_render_routes_is_a_400(client, pdfs):
    for route in ("/v1/shot?w=1280&theme=light&", "/v1/render?w=900&h=640&"):
        r = client.post(f"{route}paper=a4", content=PAGE, headers=HEADERS)
        assert r.status_code == 400, route
    assert pdfs == []


def test_a_busy_pdf_is_a_503_with_retry_after(client, pdfs, monkeypatch):
    monkeypatch.setattr(renderd, "SLOT_WAIT_SECONDS", 0.05)
    assert rendercore._RENDER_SLOT.acquire(blocking=False)
    try:
        r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    finally:
        rendercore._RENDER_SLOT.release()
    assert r.status_code == 503
    assert int(r.headers["retry-after"]) > 0
    assert pdfs == []


def test_a_process_left_after_a_pdf_ends_the_renderer(client, monkeypatch, exits, pdfs):
    _with_a_stray(monkeypatch)
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert len(pdfs) == 1
    assert exits == [renderd.EXIT_STRAY]
    assert r.status_code == 500 and r.content == b""
    assert rendercore._RENDER_SLOT.acquire(blocking=False)
    rendercore._RENDER_SLOT.release()


def test_a_pdf_that_raises_is_failed_and_still_checked_after(
    client, monkeypatch, exits, pdfs
):
    def raising(*args, **kwargs):
        raise OverflowError("cannot convert float infinity to integer")

    monkeypatch.setattr(rendercore, "print_pdf", raising)
    _with_a_stray(monkeypatch)
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert exits == [renderd.EXIT_STRAY], "what it left was checked"
    assert r.status_code == 500 and r.content == b""
    assert rendercore._RENDER_SLOT.acquire(blocking=False)
    rendercore._RENDER_SLOT.release()


def test_a_pdf_that_raises_answers_failed(client, monkeypatch, pdfs):
    def raising(*args, **kwargs):
        raise OverflowError("cannot convert float infinity to integer")

    monkeypatch.setattr(rendercore, "print_pdf", raising)
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert r.status_code == 200
    assert renderwire.parse_pdf_answer(r.content).outcome == "failed"


def test_an_outcome_with_no_document_is_answered_as_it_is(client, monkeypatch):
    monkeypatch.setattr(
        rendercore, "print_pdf", lambda *a, **kw: renderwire.Pdf("too_many_pages")
    )
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert r.status_code == 200
    pdf = renderwire.parse_pdf_answer(r.content)
    assert (pdf.outcome, pdf.pdf, pdf.pages) == ("too_many_pages", None, 0)


def test_a_pdf_the_wire_would_refuse_is_answered_failed(client, monkeypatch, pdfs):
    monkeypatch.setattr(
        rendercore,
        "print_pdf",
        lambda *a, **kw: renderwire.Pdf("pdf", make_pdf(2), pages=5),
    )
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert r.status_code == 200
    assert renderwire.parse_pdf_answer(r.content).outcome == "failed"


def test_a_pdf_with_no_browser_answers_no_browser(client, monkeypatch):
    monkeypatch.setenv("REAM_BROWSER", "/nonexistent/browser")
    r = client.post(f"/v1/pdf?{QUERY}", content=PAGE, headers=HEADERS)
    assert r.status_code == 200
    assert renderwire.parse_pdf_answer(r.content).outcome == "no_browser"


@needs_browser
def test_a_real_pdf_through_the_renderer(served):
    port, proc, lines = served
    page = (
        "<!doctype html><html><body><h1>Hello</h1>"
        "<p style='break-after:page'>one</p><p>two</p></body></html>"
    )
    url = f"http://127.0.0.1:{port}"
    pdf = renderwire.call_pdf(url, page, renderwire.pdf_request())
    assert pdf.outcome == "pdf", lines
    assert pdf.pages == 2 and pdf.pdf.startswith(b"%PDF-1.")
    # Still up: the print left nothing running.
    assert proc.poll() is None, lines
    proc.terminate()
    proc.wait(15)
    served_lines = [l for l in lines if " ream.renderd " in l]
    assert not [l for l in served_lines if "left after a render" in l], served_lines
    assert [l for l in served_lines if l.rstrip().endswith("POST /v1/pdf 200")]
