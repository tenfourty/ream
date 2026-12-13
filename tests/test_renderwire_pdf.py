"""The PDF section of `renderwire`: the query, the answer, `validate_pdf` and the
app's call. Stdlib only on the code side; the PDFs here are built by hand."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from ream import renderwire
from ream.renderwire import Pdf, RenderAnswerInvalid


def make_pdf(pages=1, extra="", count=None, header=b"%PDF-1.4\n", tail=b"%%EOF\n"):
    """A small valid PDF of `pages` blank pages, with a real xref. `extra` is put in
    the catalog's dictionary; `count` overrides the page tree's /Count."""
    count = pages if count is None else count
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R {extra} >>",
        "<< /Type /Pages /Kids ["
        + " ".join(f"{3 + i} 0 R" for i in range(pages))
        + f"] /Count {count} >>",
    ] + [
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>" for _ in range(pages)
    ]
    out = bytearray(header)
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n".encode()
    return bytes(out) + tail


def a_pdf(pages=2, **kw):
    return Pdf("pdf", make_pdf(pages), pages=pages, **kw)


# --- the parameters ------------------------------------------------------------------


def test_the_defaults_are_a4_portrait_light():
    assert tuple(renderwire.pdf_request()) == ("a4", "portrait", "light")


@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"paper": "a3"}, "paper"),
        ({"paper": None}, "paper"),
        ({"orientation": "sideways"}, "orientation"),
        ({"theme": "sepia"}, "theme"),
    ],
)
def test_a_bad_request_names_its_field(kw, field):
    with pytest.raises(renderwire.PdfRequestInvalid) as caught:
        renderwire.pdf_request(**kw)
    assert caught.value.field == field


def test_the_query_goes_there_and_back():
    for paper in renderwire.PDF_PAPERS:
        for orientation in renderwire.PDF_ORIENTATIONS:
            for theme in renderwire.PDF_THEMES:
                request = renderwire.pdf_request(paper, orientation, theme)
                query = renderwire.pdf_query(request)
                assert renderwire.parse_pdf_query(query) == request
                assert renderwire.parse_pdf_query(query.encode()) == request
    assert (
        renderwire.pdf_query(renderwire.pdf_request("letter", "landscape", "dark"))
        == "paper=letter&orientation=landscape&theme=dark"
    )


@pytest.mark.parametrize(
    "query",
    [
        "",
        "paper=a4&orientation=portrait",
        "paper=a4&orientation=portrait&theme=light&scale=2",
        "paper=a4&paper=letter&orientation=portrait&theme=light",
        "paper=a4&orientation=portrait&theme",
        "paper=a5&orientation=portrait&theme=light",
        "paper=a4&orientation=portrait&theme=%6Cight",
        "w=1280&theme=light",
        "paper=a4&orientation=portrait&theme=light&x=" + "a" * 300,
        b"paper=a4&orientation=portrait&theme=l\xffght",
    ],
)
def test_a_bad_query_is_refused(query):
    with pytest.raises(renderwire.PdfRequestInvalid):
        renderwire.parse_pdf_query(query)


@pytest.mark.parametrize("key", ["paper=a4", "orientation=portrait"])
def test_a_pdf_key_sent_to_the_render_route_is_refused(key):
    """So a renderer that knows only renders fails loudly on a PDF."""
    with pytest.raises(renderwire.RenderRequestInvalid):
        renderwire.parse_request_query(f"w=900&h=640&check=1&{key}")


# --- validate_pdf ---------------------------------------------------------------------


@pytest.mark.parametrize("pages", [1, 2, renderwire.PDF_MAX_PAGES])
def test_a_good_pdf_gives_its_page_count(pages):
    assert renderwire.validate_pdf(make_pdf(pages)) == pages


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"hello",
        b"%PDF-2.0\n" + make_pdf()[9:],
        b" " + make_pdf(),
        make_pdf(header=b"%PDF-1.\n"),
        make_pdf(tail=b""),
        make_pdf(tail=b"%%EO"),
        make_pdf(tail=b"%%EOF\n" + b"\n" * 2000),  # the marker is not near the end
        make_pdf()[:-200],
        bytearray(make_pdf()),
        "%PDF-1.4",
    ],
)
def test_a_malformed_pdf_is_refused(data):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_trailing_bytes_within_the_last_kib_are_allowed():
    assert renderwire.validate_pdf(make_pdf(tail=b"%%EOF\n" + b"\n" * 500)) == 1


def test_pages_is_counted_from_page_objects_not_the_tree():
    # /Pages objects must not count: one /Pages and one /Page is one page.
    assert renderwire.validate_pdf(make_pdf(1)) == 1


def test_a_pdf_with_no_page_object_is_refused():
    data = make_pdf(1).replace(b"/Type /Page ", b"/Type /Pagf ")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_too_many_pages_is_its_own_refusal():
    with pytest.raises(renderwire.PdfTooManyPages):
        renderwire.validate_pdf(make_pdf(renderwire.PDF_MAX_PAGES + 1))
    # still a RenderAnswerInvalid for every caller that only asks that
    assert issubclass(renderwire.PdfTooManyPages, RenderAnswerInvalid)
    with pytest.raises(RenderAnswerInvalid) as other:
        renderwire.validate_pdf(make_pdf(1, count=5))
    assert not isinstance(other.value, renderwire.PdfTooManyPages)


def test_too_many_pages_is_refused():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(renderwire.PDF_MAX_PAGES + 1))


@pytest.mark.parametrize("count", [0, 1, 3, 99999])
def test_a_count_that_disagrees_is_refused(count):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(2, count=count))


def test_a_pdf_with_no_count_is_refused():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1).replace(b"/Count", b"/Cxunt"))


def test_a_hex_escaped_page_type_is_counted_as_a_page():
    data = make_pdf(2).replace(b"/Type /Page /Parent", b"/Type /P#61ge /Parent")
    assert renderwire.validate_pdf(data) == 2


def test_the_size_cap(monkeypatch):
    assert renderwire.validate_pdf(make_pdf(1) + b"") == 1
    monkeypatch.setattr(renderwire, "PDF_MAX_BYTES", len(make_pdf(1)) - 1)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1))


def test_a_pdf_at_the_real_size_cap_passes_and_one_byte_over_does_not():
    base = make_pdf(1, tail=b"")
    pad = renderwire.PDF_MAX_BYTES - len(base) - len(b"%%EOF\n")
    big = base + b"\x00" * pad + b"%%EOF\n"
    assert len(big) == renderwire.PDF_MAX_BYTES
    assert renderwire.validate_pdf(big) == 1
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(b"\x00" + big)


@pytest.mark.parametrize("name", sorted(n.decode() for n in renderwire._PDF_FORBIDDEN))
def test_each_forbidden_name_is_refused(name):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra=f"/{name} 4 0 R"))


def test_a_forbidden_name_is_refused_with_a_hex_escape_too():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra="/J#53 (x)"))
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra="/#4Aava#53cript (x)"))


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("name", "pages"), [("chromium-two-pages.pdf", 2), ("chromium-links.pdf", 1)]
)
def test_a_pdf_chromium_wrote_is_accepted(name, pages):
    # Real output of `rendercore.print_pdf` (Chromium 147, Skia/PDF m147): a classic
    # xref table, Flate streams, no object or cross-reference streams.
    data = (FIXTURES / name).read_bytes()
    assert b"/ObjStm" not in data and b"/XRef" not in data
    assert renderwire.validate_pdf(data) == pages


def with_stream(body: bytes, length=None, dict_extra=b""):
    """A valid PDF with one stream of `body` added to the catalog's objects."""
    pdf = make_pdf(1)
    stream = b"<< " + dict_extra
    if length is not None:
        stream += b"/Length " + length + b" "
    stream += b">> stream\n" + body + b"\nendstream"
    return pdf.replace(b"endobj\n", b"endobj\n9 0 obj\n" + stream + b"\nendobj\n", 1)


@pytest.mark.parametrize(
    "body",
    [
        b"/JS /JavaScript /Launch /Encrypt (x)",
        b"/Type /Page /Count 7 /URI (javascript:alert(1))",
        b"/ObjStm /XRef",
    ],
)
def test_bytes_inside_a_stream_are_not_read(body):
    data = with_stream(body, str(len(body)).encode())
    assert renderwire.validate_pdf(data) == 1


def test_a_body_that_holds_endstream_before_its_end_is_refused():
    # A reader that searches for `endstream` would stop inside the body and read the
    # rest (here /JS) as objects; one that trusts the length would skip it. Refused.
    body = b"/JS endstream /JS more"
    data = with_stream(body, str(len(body)).encode())
    with pytest.raises(RenderAnswerInvalid, match="ends twice"):
        renderwire.validate_pdf(data)


def test_a_value_position_length_cannot_hide_bytes():
    # `/Foo /Length 5` is a value the lexer cannot tell from a key; whatever length it
    # gives, the stream must end at the one `endstream`, so nothing is skipped that a
    # searching reader would read.
    hidden = b"ab endstream\n/JS"
    data = with_stream(
        hidden, dict_extra=b"/Foo /Length " + str(len(hidden)).encode() + b" "
    )
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)
    clean = b"abcde"
    data = with_stream(clean, dict_extra=b"/Foo /Length 5 ")
    assert renderwire.validate_pdf(data) == 1


@pytest.mark.parametrize("length", [b"9999", b"2", b"5", b"0"])
def test_a_wrong_length_is_refused_with_no_search_for_endstream(length):
    data = with_stream(b"/JS", length)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


@pytest.mark.parametrize(
    "dict_extra",
    [
        b"",
        b"/Length 3 /Length 3 ",
        b"/Length 12 0 R ",
        b"/Length -3 ",
        b"/Length 3.0 ",
        b"/Length 3x ",
        b"/Length /Foo ",
        b"/Length 99999999 ",
        b"/Length 1000000000 ",
    ],
)
def test_a_missing_duplicate_or_unusable_length_is_refused(dict_extra):
    data = with_stream(b"abc", dict_extra=dict_extra)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_length_in_a_string_or_comment_is_not_the_length():
    body = b"/JavaScript"
    # the real length is 11; the string and the comment say 3, and would land short
    for extra in (b"/X (/Length 3) ", b"/X [(/Length 3)] ", b"/Y 1 %/Length 3\n"):
        data = with_stream(body, b"11", dict_extra=extra)
        assert renderwire.validate_pdf(data) == 1
    # with no real length, the fake one is not taken: refused
    for extra in (b"/X (/Length 3) ", b"/Y 1 %/Length 3\n"):
        with pytest.raises(RenderAnswerInvalid):
            renderwire.validate_pdf(with_stream(b"abc", dict_extra=extra))


def test_a_fake_length_cannot_hide_a_forbidden_name():
    # A string says /Length 12, which would land on a fake endstream that hides /JS.
    hidden = b"x endstream\n/JS 1 0 R"
    data = with_stream(hidden, b"7", dict_extra=b"/X (/Length 12) ")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_an_indirect_length_is_not_read_as_its_object_number():
    body = b"/JS endstream /JS more"
    data = with_stream(body, b"12 0 R")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_nested_length_is_not_the_streams_length():
    data = with_stream(b"abc", b"3", dict_extra=b"/DecodeParms << /Length 9 >> ")
    assert renderwire.validate_pdf(data) == 1
    data = with_stream(b"abc", dict_extra=b"/DecodeParms << /Length 3 >> ")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_hex_escaped_length_name_is_read():
    data = with_stream(b"abc", dict_extra=b"/Len#67th 3 ")
    assert renderwire.validate_pdf(data) == 1


def test_a_name_after_a_stream_is_still_read():
    data = with_stream(b"abc", b"3").replace(b"/Root 1 0 R", b"/Root 1 0 R /JS 1 0 R")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_stream_that_does_not_end_is_refused():
    data = with_stream(b"abc").replace(b"endstream", b"endstrea")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


@pytest.mark.parametrize("name", ["ObjStm", "XRef"])
def test_an_object_or_xref_stream_is_refused(name):
    data = with_stream(b"abc", dict_extra=f"/Type /{name} ".encode())
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


@pytest.mark.parametrize("name", ["JSON", "AAAAAA+Arial", "AAA", "Launcher", "XFAx"])
def test_a_name_that_only_starts_like_one_is_allowed(name):
    assert renderwire.validate_pdf(make_pdf(1, extra=f"/{name} 1")) == 1


@pytest.mark.parametrize(
    "uri",
    [
        "(http://example.com/a?b=(c))",
        "(https://example.com)",
        "(HTTPS://EXAMPLE.COM)",
        "(mailto:a@example.com)",
        "<68747470733A2F2F6578616D706C652E636F6D>",
        "(h\\164tps://example.com)",
        "(https://exa\\\nmple.com)",
    ],
)
def test_an_allowed_uri_passes(uri):
    assert (
        renderwire.validate_pdf(make_pdf(1, extra=f"/A << /S /URI /URI {uri} >>")) == 1
    )


@pytest.mark.parametrize(
    "uri",
    [
        "(javascript:alert(1))",
        "(file:///etc/passwd)",
        "(data:text/html,x)",
        "(ftp://example.com)",
        "(//example.com)",
        "(example.com)",
        "( https://example.com)",
        "()",
        "(j\\141vascript:alert(1))",
        "<6A6176617363726970743A>",
        "<zz>",
        "<68747470",
        "(https://example.com",
        "4 0 R",
        "<< /Base (https://x) >>",
    ],
)
def test_a_bad_uri_is_refused(uri):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra=f"/A << /S /URI /URI {uri} >>"))


def test_an_action_type_named_uri_is_not_a_link():
    # `/S /URI` names the kind of action; the link is the /URI key's string after it.
    assert renderwire.validate_pdf(make_pdf(1, extra="/A << /S /URI >>")) == 1
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra="/A << /S /URI /URI (ftp://x) >>"))


def test_a_hex_escaped_uri_name_is_read_too():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra="/U#52I (javascript:x)"))


def test_a_refusal_never_quotes_the_pdf():
    target = "javascript:SECRET-TOKEN"
    with pytest.raises(RenderAnswerInvalid) as caught:
        renderwire.validate_pdf(make_pdf(1, extra=f"/URI ({target})"))
    assert "SECRET" not in str(caught.value)


# --- check_pdf and the answer ----------------------------------------------------------


@pytest.mark.parametrize(
    "pdf",
    [
        a_pdf(1),
        a_pdf(2),
        *(Pdf(o) for o in renderwire.PDF_OUTCOMES if o != "pdf"),
    ],
)
def test_an_answer_goes_there_and_back(pdf):
    back = renderwire.parse_pdf_answer(renderwire.encode_pdf_answer(pdf))
    assert (back.outcome, back.pdf, back.pages) == (pdf.outcome, pdf.pdf, pdf.pages)


def test_every_outcome_is_covered():
    assert set(renderwire.PDF_OUTCOMES) == {
        "pdf",
        "page_too_big",
        "pdf_too_big",
        "too_many_pages",
        "timeout",
        "memory",
        "busy",
        "no_browser",
        "failed",
    }


def test_the_answer_has_exactly_these_keys():
    body = json.loads(renderwire.encode_pdf_answer(a_pdf()))
    assert set(body) == {"v", "outcome", "pdf_base64", "pages"}
    assert body["v"] == renderwire.WIRE_VERSION == 1
    body = json.loads(renderwire.encode_pdf_answer(Pdf("timeout")))
    assert body == {"v": 1, "outcome": "timeout", "pdf_base64": None, "pages": 0}


def test_a_pdf_never_shows_its_bytes():
    assert "%PDF" not in repr(a_pdf())


def answer(**changes) -> bytes:
    body = json.loads(renderwire.encode_pdf_answer(a_pdf()))
    body.update(changes)
    return json.dumps(body).encode()


def test_the_message_bound_is_the_pdf_cap_plus_64_kib_of_base64():
    assert renderwire.PDF_BASE64_MAX_CHARS < renderwire.PDF_MESSAGE_MAX_CHARS
    assert renderwire.PDF_MESSAGE_MAX_CHARS >= (
        (renderwire.PDF_MAX_BYTES + 64 * 1024) * 4 // 3
    )
    assert renderwire.PDF_MESSAGE_MAX_CHARS * 3 // 4 <= renderwire.RESPONSE_MAX_BYTES


@pytest.mark.parametrize(
    "raw",
    [
        answer(outcome="maybe"),
        answer(outcome="failed"),  # a document with an outcome that has none
        answer(pages=1),  # not the document's pages
        answer(pages=0),
        answer(pages=True),
        answer(pages=101),
        answer(v=2),
        answer(extra=1),
        answer(pdf_base64="!!!"),
        answer(pdf_base64=None),
        answer(pdf_base64=1),
        json.dumps(
            {"v": 1, "outcome": "timeout", "pdf_base64": None, "pages": 1}
        ).encode(),
        json.dumps(
            {"v": 1, "outcome": "timeout", "pdf_base64": "JVBERg==", "pages": 0}
        ).encode(),
        json.dumps(
            {"v": 1, "outcome": "pdf", "pdf_base64": "JVBERg==", "pages": 1}
        ).encode(),
        b'{"v":1,"v":1,"outcome":"busy","pdf_base64":null,"pages":0}',
        b'{"v":1,"outcome":"busy","pdf_base64":null,"pages":NaN}',
        b"[]",
        b"{",
        b"",
    ],
)
def test_a_bad_answer_is_refused(raw):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.parse_pdf_answer(raw)


def test_an_answer_whose_document_is_forbidden_is_refused_at_both_ends():
    bad = Pdf("pdf", make_pdf(1, extra="/OpenAction 4 0 R"), pages=1)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.encode_pdf_answer(bad)

    raw = answer(
        pdf_base64=base64.b64encode(bad.pdf).decode("ascii"),
        pages=1,
    )
    with pytest.raises(RenderAnswerInvalid):
        renderwire.parse_pdf_answer(raw)


def test_a_document_over_the_limit_is_refused(monkeypatch):
    monkeypatch.setattr(renderwire, "PDF_MAX_BYTES", 10)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.check_pdf(a_pdf())


def test_base64_over_the_limit_is_refused(monkeypatch):
    monkeypatch.setattr(renderwire, "PDF_BASE64_MAX_CHARS", 10)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.parse_pdf_answer(answer())


def test_check_pdf_refuses_what_is_not_a_pdf_result():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.check_pdf(("pdf", b"x"))


# --- the app's call ---------------------------------------------------------------------


class _Stub(BaseHTTPRequestHandler):
    status = 200
    body = b""
    seen: ClassVar[list] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        type(self).seen.append((self.path, dict(self.headers), self.rfile.read(length)))
        self.send_response(type(self).status)
        self.send_header("Content-Length", str(len(type(self).body)))
        if type(self).status == 503:
            self.send_header("Retry-After", "1")
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def stub():
    _Stub.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def test_the_call_sends_the_request_and_reads_its_answer(stub):
    pdf = a_pdf(2)
    _Stub.status, _Stub.body = 200, renderwire.encode_pdf_answer(pdf)
    request = renderwire.pdf_request("letter", "landscape", "dark")
    got = renderwire.call_pdf(
        f"http://127.0.0.1:{stub.server_port}", "<p>é</p>", request
    )
    assert (got.outcome, got.pdf, got.pages) == ("pdf", pdf.pdf, 2)
    path, headers, body = _Stub.seen[0]
    assert path == "/v1/pdf?paper=letter&orientation=landscape&theme=dark"
    assert headers["X-Ream-Render"] == "1"
    assert body == "<p>é</p>".encode()


def test_a_busy_renderer_is_the_outcome_busy(stub):
    _Stub.status, _Stub.body = 503, b"busy\n"
    got = renderwire.call_pdf(
        f"http://127.0.0.1:{stub.server_port}", "<p>x</p>", renderwire.pdf_request()
    )
    assert got.outcome == "busy"
    assert len(_Stub.seen) == 1, "not asked again: the caller says busy instead"


@pytest.mark.parametrize(
    ("status", "body"),
    [(404, b""), (400, b"query has an unknown key\n"), (200, b"{}"), (302, b"")],
)
def test_anything_else_is_unavailable(stub, status, body):
    _Stub.status, _Stub.body = status, body
    with pytest.raises(renderwire.RenderUnavailable):
        renderwire.call_pdf(
            f"http://127.0.0.1:{stub.server_port}", "<p>x</p>", renderwire.pdf_request()
        )


@pytest.mark.parametrize(
    "url", ["https://127.0.0.1:1", "http://127.0.0.1", "ftp://x:1", "http://:1"]
)
def test_a_renderer_address_that_is_not_host_and_port_is_unavailable(url):
    with pytest.raises(renderwire.RenderUnavailable):
        renderwire.call_pdf(url, "<p>x</p>", renderwire.pdf_request())


# --- the lexer that finds the streams ------------------------------------------------

FAKE = b">> stream\n/JavaScript (x) endstream"


@pytest.mark.parametrize(
    "hidden",
    [
        b"%" + FAKE + b"\n",
        b"(" + FAKE + b")",
        b"(a (nested (" + FAKE + b") deeper) b)",
        b"(an escaped \\) paren then " + FAKE + b")",
        b"<48656c6c6f " + b"6>",  # a plain hex string is fine
    ],
)
def test_a_fake_stream_in_a_comment_or_string_is_not_skipped(hidden):
    data = make_pdf(1, extra="/X " + hidden.decode("latin-1"))
    if b"JavaScript" in hidden:
        # the name is outside any real stream, so it must be seen
        with pytest.raises(RenderAnswerInvalid):
            renderwire.validate_pdf(data.replace(b"/X ", b"/X\n", 1))
    else:
        assert renderwire.validate_pdf(data) == 1


def test_a_fake_stream_in_a_hex_string_is_refused_not_skipped():
    # `>> stream\n` is not hex, so the string is malformed and nothing is hidden.
    data = make_pdf(1, extra="/X <" + FAKE.decode() + ">")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_name_after_a_fake_stream_in_a_comment_is_read():
    data = make_pdf(1, extra="/X 1 0 R\n%" + FAKE.decode() + "\n/JavaScript 1 0 R")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_name_after_a_fake_stream_in_a_string_is_read():
    data = make_pdf(1, extra="/X (a \\) " + FAKE.decode() + ") /OpenAction 1 0 R")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_uri_after_a_fake_stream_in_a_string_is_checked():
    data = make_pdf(1, extra="/X (>> stream\n) /URI (javascript:alert(1))")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_string_with_a_fake_stream_and_a_real_stream_after_it():
    pdf = with_stream(b"/JS", b"3")
    data = pdf.replace(b"/Root 1 0 R", b"/Root 1 0 R /X (>> stream\n)")
    assert renderwire.validate_pdf(data) == 1


@pytest.mark.parametrize(
    "extra",
    ["/X (never closed", "/X (a (b) c", "/X <4865", "/X <zz>", "/X (a \\"],
)
def test_an_unterminated_string_is_refused(extra):
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra=extra))


def test_a_stream_not_after_a_dictionary_is_refused():
    data = make_pdf(1).replace(
        b"endobj\n", b"endobj\n9 0 obj\nstream\nabc\nendstream\nendobj\n", 1
    )
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_stream_outside_an_object_is_refused():
    data = make_pdf(1).replace(
        b"endobj\n", b"endobj\n<< >> stream\nabc\nendstream\n", 1
    )
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_stream_inside_a_nested_dictionary_is_refused():
    data = make_pdf(1, extra="/D << /A 1 stream\nx\nendstream >>")
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_stream_with_no_line_end_is_refused():
    data = with_stream(b"abc").replace(b"stream\n", b"stream ", 1)
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)


def test_a_name_that_holds_the_word_stream_is_no_stream():
    assert renderwire.validate_pdf(make_pdf(1, extra="/stream /obj (x)")) == 1


def test_a_dictionary_that_closes_twice_is_refused():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra=">> /X 1"))


def test_a_dictionary_left_open_is_refused():
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(make_pdf(1, extra="/X << /A 1"))


@pytest.mark.parametrize(
    "unit", [b"(", b"()", b"<<", b"<< ", b"%(\n", b"\\(", b"<", b"((()"]
)
def test_adversarial_input_is_bounded(unit):
    import time

    size = renderwire.PDF_MAX_BYTES - 2048
    data = b"%PDF-1.4\n" + unit * (size // len(unit)) + b"\n%%EOF\n"
    started = time.process_time()
    with pytest.raises(RenderAnswerInvalid):
        renderwire.validate_pdf(data)
    assert time.process_time() - started < 30
