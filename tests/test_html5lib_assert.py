"""A page html5lib asserts on is a refusal, not a 500 (runcove-5t3oj.161.7).

html5lib 1.1 raises `AssertionError` from `resetInsertionMode` for a foreign `select`,
`colgroup` or `html` element under an HTML integration point (`<foreignObject>`, `<mi>`),
once a table has been read there. `sections._parse` and `_render` answer it as
`TooComplexError` (422, a fixed message, nothing stored, the scan slot given back).
`htmlbound.BoundedParser` does the same for an assertion inside `_markupbase`, which
older 3.12 patch builds raise for a marked section they cannot name.
"""

import _markupbase
import contextlib
import logging
from html import parser as html_parser

import html5lib
import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401 -- fixtures

from ream import htmlbound, keys, scanslots, sections, store
from ream.app import create_gallery_app

# The shapes that really fire on html5lib 1.1 (each one checked against plain html5lib
# below, so a changed html5lib that stops asserting fails there first).
SHAPES = {
    "svg select": "<svg><select><foreignObject><table></table>",
    "math select": "<math><select><mi><table></table>",
    "svg html": "<svg><html><foreignObject><table></table>",
    "svg colgroup": "<svg><colgroup><foreignObject><table></table>",
}
# The same shapes, closed, as a fragment an agent would append: balanced to the walker.
BALANCED = "<svg><select><foreignObject><table></table></foreignObject></select></svg>"
# Inert padding that takes the page past `scanslots.SMALL_PAGE`, under which
# `scanslots.slot(len(page))` takes no slot at all, so "no slot left held" would hold
# even if the refusal path never gave one back.
PAD = "<!--" + "x" * (scanslots.SMALL_PAGE + 1) + "-->"
PAGE = (
    "<!doctype html><html><head><title>CI</title></head><body>"
    f'{PAD}<div id="log">first</div></body></html>'
)
BAD_PAGE = PAGE.replace("first", "first" + BALANCED)
FIXED = (
    "the markup is built in a way the browser-faithful reader cannot read, so where "
    "its elements end cannot be told -- nothing was changed."
)


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_DISPLAY_TZ", "Europe/Paris")
    return TestClient(create_gallery_app(db=db))


@pytest.fixture()
def slots_taken(monkeypatch):
    """What `scanslots.in_use()` read inside each `scanslots.slot` block entered: a
    slot really was taken (1) before the refusal, so `in_use() == 0` afterwards means
    it was given back, not that none was ever held."""
    seen: list[int] = []
    real = scanslots.slot

    @contextlib.contextmanager
    def watching(size=None, wait=None):
        with real(size, wait):
            seen.append(scanslots.in_use())
            yield

    monkeypatch.setattr(scanslots, "slot", watching)
    return seen


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_plain_html5lib_asserts_on_each_shape(shape):
    """The trigger is html5lib's own, not something `sections` does to it."""
    parser = html5lib.HTMLParser(
        tree=html5lib.getTreeBuilder("etree"), namespaceHTMLElements=False
    )
    with pytest.raises(AssertionError):
        parser.parse(SHAPES[shape])


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_parse_refuses_each_shape_with_a_fixed_message(shape, caplog):
    with (
        caplog.at_level(logging.WARNING, logger="ream.sections"),
        pytest.raises(sections.TooComplexError) as caught,
    ):
        sections._parse(f"<p>secret-page-text</p>{SHAPES[shape]}", sections._deadline())
    assert str(caught.value) == FIXED
    assert caught.value.__cause__ is None
    [record] = caplog.records
    assert "resetInsertionMode" in record.getMessage()
    assert "secret-page-text" not in record.getMessage()
    assert record.exc_info is None


@pytest.mark.parametrize("call", ["check_target", "slots", "verify"])
def test_each_reading_refuses_and_gives_its_slot_back(call, slots_taken):
    assert len(PAGE) > scanslots.SMALL_PAGE
    assert scanslots.in_use() == 0
    with pytest.raises(sections.TooComplexError, match="cannot read"):
        if call == "check_target":
            sections.check_target(BAD_PAGE, "log")
        elif call == "slots":
            sections.slots(BAD_PAGE)
        else:
            sections.verify(PAGE, BAD_PAGE, "log", "append")
    assert slots_taken == [1]
    assert scanslots.in_use() == 0


def test_a_live_page_that_holds_the_shape_is_refused_on_the_old_side_too():
    with pytest.raises(sections.TooComplexError):
        sections.verify(BAD_PAGE, PAGE, "log", "replace")
    assert scanslots.in_use() == 0


def test_the_http_append_of_the_balanced_fragment_is_a_422_and_changes_nothing(
    client, db, slots_taken
):
    token, _ = keys.mint(db, agent="ci-seat")
    made = client.post(
        "/api/v1/artifacts", json={"title": "CI", "body": PAGE}, headers=auth(token)
    ).json()
    aid = made["id"]
    before = store.get_body(db, "ci-seat", aid)
    slots_taken.clear()  # the publish's own scan may have taken one
    r = client.patch(
        f"/api/v1/artifacts/{aid}/sections/log",
        json={"op": "append", "html": BALANCED},
        headers=auth(token),
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == {"field": "section", "detail": FIXED}
    after = store.get_body(db, "ci-seat", aid)
    assert after.body == before.body == PAGE
    assert after.version == before.version
    assert 1 in slots_taken
    assert scanslots.in_use() == 0


def test_an_assertion_while_serialising_is_the_same_refusal(monkeypatch, caplog):
    from html5lib import serializer

    def broken(self, *_a, **_k):
        raise AssertionError("not html5lib's")
        yield  # pragma: no cover -- makes this a generator, as `serialize` is

    monkeypatch.setattr(serializer.HTMLSerializer, "serialize", broken)
    with (
        caplog.at_level(logging.WARNING, logger="ream.sections"),
        pytest.raises(sections.TooComplexError) as caught,
    ):
        sections.verify(PAGE, PAGE.replace("first", "second"), "log", "replace")
    assert str(caught.value) == FIXED
    assert scanslots.in_use() == 0
    assert any("broken" in r.getMessage() for r in caplog.records)


def test_only_an_assertion_is_taken(monkeypatch):
    """Any other error from html5lib is a bug to see, as the digit limit's neighbours are."""

    def broken(*_a, **_k):
        raise RuntimeError("something else entirely")

    monkeypatch.setattr(html5lib.html5parser.HTMLParser, "mainLoop", broken)
    with pytest.raises(RuntimeError, match="something else") as caught:
        sections._parse("<p>x</p>", sections._deadline())
    assert not isinstance(caught.value, sections.TooComplexError)


# --- the old-path assertion in the standard library's `_markupbase` --------------


def _as_older_builds(monkeypatch):
    """Older 3.12 patch builds of `html.parser` hand `<![` to `_markupbase`'s own
    `parse_marked_section`, which asserts on a keyword it does not know (`<![foo[x]]>`).
    This build reads it itself, so put the old branch back; the assertion is then the
    real one, raised by `_markupbase`'s code."""
    original = html_parser.HTMLParser.parse_html_declaration

    def older(self, i):
        if self.rawdata[i : i + 3] == "<![":
            return self.parse_marked_section(i)
        return original(self, i)

    monkeypatch.setattr(html_parser.HTMLParser, "parse_html_declaration", older)


def test_the_older_build_really_asserts_inside_markupbase(monkeypatch):
    _as_older_builds(monkeypatch)
    with pytest.raises(AssertionError, match="unknown status keyword") as caught:
        html_parser.HTMLParser().feed("<![foo[x]]>")
    assert caught.traceback[-1].path.samefile(_markupbase.__file__)


def test_an_assertion_raised_in_markupbase_is_too_complex(monkeypatch):
    _as_older_builds(monkeypatch)
    with pytest.raises(htmlbound.TooComplex):
        htmlbound.BoundedParser().feed("<p>x</p><![foo[x]]>")


def test_an_assertion_in_markupbase_is_a_section_refusal_with_no_slot_held(
    monkeypatch, slots_taken
):
    _as_older_builds(monkeypatch)
    page = PAGE.replace("first", "first<![foo[x]]>")
    with pytest.raises(sections.TooComplexError):
        sections.locate(page, "log")
    assert slots_taken == [1]
    assert scanslots.in_use() == 0


def test_with_no_markupbase_the_mapping_is_off(monkeypatch):
    """No `_markupbase` file to name: an assertion is nothing this module takes, so it
    goes up as it is, and `_raised_in` says no rather than failing on a missing file."""
    _as_older_builds(monkeypatch)
    monkeypatch.setattr(htmlbound, "_MARKUPBASE_FILE", None)
    with pytest.raises(AssertionError, match="unknown status keyword") as caught:
        htmlbound.BoundedParser().feed("<p>x</p><![foo[x]]>")
    assert not isinstance(caught.value, htmlbound.TooComplex)
    assert htmlbound._raised_in(caught.value, None) is False


def test_an_assertion_from_a_handler_is_not_taken_for_markupbase(monkeypatch):
    class Reader(htmlbound.BoundedParser):
        def handle_starttag(self, tag, attrs):
            raise AssertionError("a bug of the reader's own")

    with pytest.raises(AssertionError, match="own") as caught:
        Reader().feed("<p>x</p>")
    assert not isinstance(caught.value, htmlbound.TooComplex)
