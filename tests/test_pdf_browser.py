"""`rendercore.print_pdf` with a real headless browser: the PDFs it makes, what it
keeps out of them, and the page limit. Skipped without a browser (CI sets
REAM_REQUIRE_BROWSER=1, so a missing one fails there)."""

import re
import zlib

import pytest
from test_shots import needs_browser
from test_shots_offline import _Listener

from ream import rendercore, renderwire

pytestmark = needs_browser


def pdf_of(html, paper="a4", orientation="portrait", theme="light"):
    return rendercore.print_pdf(
        rendercore.browser_path(),
        html,
        renderwire.pdf_request(paper, orientation, theme),
    )


def pages_html(n):
    return "<body>" + "".join(
        f"<p style='break-after:page'>page {i}</p>" for i in range(n)
    )


def streams(data):
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        try:
            yield zlib.decompress(m.group(1))
        except zlib.error:
            continue


def test_a_page_prints_as_one_valid_pdf():
    pdf = pdf_of("<h1>Hello</h1><p>One page.</p>")
    assert pdf.outcome == "pdf", pdf
    assert pdf.pages == 1
    assert renderwire.validate_pdf(pdf.pdf) == 1
    renderwire.check_pdf(pdf)


def test_a_long_page_prints_on_several_pages():
    pdf = pdf_of("<div style='height:2500px'>tall</div><p>end</p>")
    assert pdf.outcome == "pdf", pdf
    assert pdf.pages == 3


@pytest.mark.parametrize(
    ("paper", "orientation", "size"),
    [
        ("a4", "portrait", (595, 842)),
        ("a4", "landscape", (842, 595)),
        ("letter", "portrait", (612, 792)),
        ("letter", "landscape", (792, 612)),
    ],
)
def test_the_paper_and_orientation_are_the_page_size(paper, orientation, size):
    pdf = pdf_of("<p>x</p>", paper, orientation)
    assert pdf.outcome == "pdf", pdf
    box = re.search(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", pdf.pdf)
    assert box
    assert abs(float(box[1]) - size[0]) <= 1.5
    assert abs(float(box[2]) - size[1]) <= 1.5


def test_one_hundred_pages_pass_and_a_hundred_and_one_are_refused():
    ok = pdf_of(pages_html(renderwire.PDF_MAX_PAGES))
    assert ok.outcome == "pdf", ok
    assert ok.pages == renderwire.PDF_MAX_PAGES
    over = pdf_of(pages_html(renderwire.PDF_MAX_PAGES + 1))
    assert over.outcome == "too_many_pages", over
    assert over.pdf is None


def test_a_page_reaches_nothing_over_the_network():
    listener = _Listener()
    try:
        base = f"http://127.0.0.1:{listener.port}"
        pdf = pdf_of(
            f"<img src='{base}/img'><script>fetch('{base}/fetch')</script>"
            f"<link rel=stylesheet href='{base}/css'><p>x</p>"
        )
        assert pdf.outcome == "pdf", pdf
        assert listener.seen == []
    finally:
        listener.close()


def test_dark_is_emulated_in_the_print():
    html = (
        "<style>body{background:#fff}@media(prefers-color-scheme:dark)"
        "{body{background:#123456}}</style><p>x</p>"
    )
    dark = b"\n".join(streams(pdf_of(html, theme="dark").pdf))
    light = b"\n".join(streams(pdf_of(html, theme="light").pdf))
    assert b".0706 .2039 .3373 rg" in dark
    assert b".0706 .2039 .3373 rg" not in light


def test_only_http_https_and_mailto_links_survive():
    pdf = pdf_of(
        "<a href='http://example.com/a'>a</a> <a href='https://example.com/b'>b</a>"
        " <a href='mailto:x@example.com'>m</a> <a href='javascript:alert(1)'>j</a>"
        " <a href='  JavaScript:alert(2)'>j2</a> <a href='file:///etc/passwd'>f</a>"
        " <a href='rel.html'>r</a> <a href='data:text/html,x'>d</a>"
        " <a href='#top'>t</a><h1 id=top>x</h1>"
    )
    assert pdf.outcome == "pdf", pdf
    uris = sorted(re.findall(rb"/URI \(([^)]*)\)", pdf.pdf))
    assert uris == [
        b"http://example.com/a",
        b"https://example.com/b",
        b"mailto:x@example.com",
    ]
    assert b"javascript" not in pdf.pdf.lower()
    assert b"file:" not in pdf.pdf


def test_a_page_script_cannot_put_a_link_back():
    pdf = pdf_of(
        "<a id=l href='javascript:1'>j</a>"
        "<script>setTimeout(()=>document.getElementById('l')"
        ".setAttribute('href','javascript:2'),1)</script>"
    )
    assert pdf.outcome == "pdf", pdf
    assert b"javascript" not in pdf.pdf.lower()


def test_no_browser_and_a_page_too_big_never_start_one():
    assert rendercore.print_pdf(None, "<p>x</p>", renderwire.pdf_request()).outcome == (
        "no_browser"
    )
    big = "x" * (rendercore.RENDER_MAX_BYTES + 1)
    assert pdf_of(big).outcome == "page_too_big"
