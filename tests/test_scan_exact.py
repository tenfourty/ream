"""The exact path of the scan (`scan._exact_views`): a page the one-pass reading cannot decide is
read as a bounded html5lib parse reads it, or refused. Held here: the pages earlier rounds found
hidden (p3-p6, round 3's mix, combo, combo2, vals and oldinv), a page for each html5lib patch,
every bound (one row each: a refusal, never a pass, never the simple views alone), the slot a small
page takes, and no `Retry-After` for what retrying cannot help."""

import time

import pytest

from ream import htmltree, scan, scanslots

html5lib = pytest.importorskip("html5lib")

AWS = "AKIA" + "IOSFODNN7EXAMPLE"
H1, H2 = "-----BEGIN RSA ", "PRIVATE KEY-----"
HEADER = {"private_key_header", "rsa_private_key_header"}
CORE_H = f'<![CDATA[>{H1}<i x=">"><style><i x="]]></style>{H2}">'
CORE_A = '<![CDATA[>AKIA<i x=">"><style><i x="]]></style>IOSFODNN7EXAMPLE">'
VALUE = "AKIA&#73;OSFODNN7EXAMPLE"
# the exact path is for a page the tree decides: an island broken by a `desc`, then a style
# holding a `<`
UNDECIDED = '<svg><desc></svg><style>a<b x="</style>' + AWS


def _shapes(page: str) -> set[str]:
    return {f.shape for f in scan._scan(page, None)}


def _found(page: str) -> None:
    assert "aws_access_key_id" in _shapes(page), page


def _found_header(page: str) -> None:
    assert HEADER <= _shapes(page), page


# ---- the pages of rounds 3 and 4 --------------------------------------------------------------

P3 = [  # an HTML element inside an HTML integration point, then CDATA
    "<svg><title><body>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<svg><title><td>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<math><style><mi><body>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></mi></style></math>",
    "<svg><foreignObject><body>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></foreignObject></svg>",
]
P4 = [  # the html stack outside foreign content (p, h1, dd, a opened and closed in it)
    "<svg><title><p><div></div>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<svg><title><h1><h2></h2>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<svg><title><dd><dt></dt>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<svg><title><a><a></a>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>",
    "<svg><foreignObject><p><div></div>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></foreignObject></svg>",
]
P5 = [  # an end tag that matches no open island element
    "<div><svg></div>" + CORE_A,
    "<b><svg></b>" + CORE_A,
    "<span><math></span>" + CORE_A,
    "<p><svg><g></p>" + CORE_A,
]
P6 = [  # `<!-->` in a script's double-escaped state
    "<script><!--<script><!--></script>" + CORE_A,
    "<script><!--<script>-->x</script>" + CORE_A,
]
MIX = [  # CDATA read as a bogus comment, and a raw-text element
    f'<![CDATA[>AKIA<i x=">"><{e}><i x="]]></{e}>IOSFODNN7EXAMPLE">'
    for e in ("style", "title", "textarea")
]
COMBO = [  # CDATA a section in svg, and a name that is not raw text there
    f'<svg><text><![CDATA[{H1}]]><{e}><g x="</{e}>">{H2}</g></{e}></text></svg>'
    for e in ("xmp", "style")
]
VALS = [  # attribute values the tokenizer decodes
    f'<svg><style><a title="{VALUE}">x</a>',
    f'<select><xmp></select><a title="{VALUE}">x</a>',
    f'<![CDATA[><a title="{VALUE}">x</a>]]>',
]


@pytest.mark.parametrize("page", P3 + P4[:5] + P5 + P6 + MIX + VALS)
def test_what_earlier_rounds_found_hidden_is_found(page):
    _found(page)


@pytest.mark.parametrize("page", COMBO)
def test_cdata_in_svg_then_a_non_raw_element(page):
    _found_header(page)


def test_a_header_in_an_attribute_inside_svg_style():
    _found_header('<svg><style><a title="-----BEGIN RSA PRIVATE&#32;KEY-----">x</a>')
    _found_header(CORE_H)


def test_a_character_the_old_rule_did_not_know_is_still_removed():
    _found('<![CDATA[>AKIA<style><i x="]]></style>⁢IOSFODNN7EXAMPLE">')


def test_a_key_in_an_unmatched_end_tag_with_the_wrong_element_is_not_invented():
    # `<span>` then `</b>` in an svg title: CDATA there is a comment in html, so no key
    page = "<svg><title><span></b>AKIA<![CDATA[IOSFODNN7EXAMPLE]]></title></svg>"
    assert "aws_access_key_id" not in _shapes(page)


def test_a_reference_is_decoded_once():
    # `&amp;#73;` is the text `&#73;`, not `I`
    assert "aws_access_key_id" not in _shapes(
        '<svg><desc></svg><style>a<b x="</style><p>AKIA&amp;#73;OSFODNN7EXAMPLE</p>'
    )


def test_the_line_of_a_finding_is_the_line_it_is_on():
    page = "\n\n" + UNDECIDED.replace(AWS, "\n\n" + AWS)
    lines = {f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"}
    assert lines == {5}


# ---- a page for each patch of html5lib (`htmltree`) --------------------------------------------


def test_a_special_element_stops_an_end_tag_so_the_svg_stays_open_and_cdata_is_a_section():
    # `</svg>` cannot close the svg through `details` (special in the spec, not in html5lib 1.1)
    page = "<div><svg><desc><details></svg><svg><![CDATA[AKIA]]>IOSFODNN7EXAMPLE</svg>"
    _found(page)


def test_a_search_closes_a_p_so_a_foreign_end_tag_is_read_in_the_right_place():
    _found("<p><search>AKIA<svg><desc></svg><![CDATA[IOS]]>FODNN7EXAMPLE")


def test_a_template_scope_and_end_tag():
    _found("<div><template><svg><desc></template>AKIA<![CDATA[IOS]]>FODNN7EXAMPLE")


def test_an_end_br_in_svg_leaves_it_before_cdata():
    _found("<svg></br>AKIA<![CDATA[IOS]]>FODNN7EXAMPLE")


def test_a_select_read_as_html5lib_and_as_the_current_spec_are_both_read():
    # in the legacy select the `<style>` is ignored (its text is text), in the current one it is
    # an element: the key is whole in one reading and in the other
    _found("<select>AKIA<style>IOS</style>FODNN7EXAMPLE")
    _found("<select><option>AKIA<style>x</style>IOSFODNN7EXAMPLE</select>")


def test_scripts_on_and_off_are_both_read():
    _found("<svg><desc></svg><noscript>AKIA<b>IOSFODNN7EXAMPLE</b></noscript>")
    _found('<svg><desc></svg><noscript><b x="a">AKIA</b>IOS</noscript>FODNN7EXAMPLE')


# ---- the bounds: a refusal, one row each --------------------------------------------------------


def test_over_the_input_cap_the_page_is_refused(monkeypatch):
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", len(UNDECIDED) - 1)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(UNDECIDED, None)


def test_the_input_cap_counts_every_parse(monkeypatch):
    page = "<noscript><select>" + UNDECIDED  # four parses of the page
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", len(page) * 3)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", len(page) * 4)
    scan._scan(page, None)


def test_the_node_cap_is_a_refusal(monkeypatch):
    from ream import htmltree

    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 3)
    with pytest.raises(scanslots.ScanBusy):
        scan._scan(UNDECIDED, None)


def test_a_cap_refusal_is_too_complex_not_a_timeout(monkeypatch):
    """The node and attribute caps end a parse that no retry will fit: `ScanTooComplex` (no
    `Retry-After`, code `page_too_complex`), never `ScanTimeout`. A clock that has run out
    BEFORE the exact reading stays a timeout (so does the wall backstop inside it); the CPU clock
    firing inside the exact parse is too complex too (see the tests of that clock below)."""
    from ream import htmltree

    page = "<select><input></select><script>a<b</script>" + "<i>" * 40
    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 20)
    with pytest.raises(scan.ScanTooComplex) as nodes:
        scan._scan(page, None)
    assert not isinstance(nodes.value, scan.ScanTimeout)
    assert nodes.value.retry_after is None
    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 150_000)
    monkeypatch.setattr(htmltree, "MAX_TREE_ATTRS", 1)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page.replace("<i>", "<i a=1 b=2>"), None)
    monkeypatch.setattr(htmltree, "MAX_TREE_ATTRS", 300_000)
    scan._scan(page, None)  # the same page under the real caps is read
    with pytest.raises(scan.ScanTimeout):  # a clock out before the exact reading
        scan._scan(page, scan._Deadline(-1.0, -1.0))


def test_the_attribute_cap_is_a_refusal(monkeypatch):
    from ream import htmltree

    monkeypatch.setattr(htmltree, "MAX_TREE_ATTRS", 1)
    page = '<svg><desc></svg><style>a<b x="</style><p a=1 b=2 c=3>' + AWS
    with pytest.raises(scanslots.ScanBusy):
        scan._scan(page, None)


def test_the_clock_is_a_refusal():
    with pytest.raises(scan.ScanTimeout):
        scan._scan(UNDECIDED, scan._Deadline(-1.0, -1.0))


# an svg holding a title breaks its island, so the rest of the page is read by the tree: a later
# script with a `<` then needs the exact reading and its 1 MiB cap
_SVG_TITLE = "<svg><title>icon</title></svg>"
_LATER_SCRIPT = "<script>if(a<b){}</script>"


def test_an_svg_with_a_title_puts_a_later_script_with_a_lt_on_the_exact_path(
    monkeypatch,
):
    filler = "<p>x</p>" * 20
    page = _SVG_TITLE + filler + _LATER_SCRIPT
    plain = "<svg></svg>" + filler + _LATER_SCRIPT
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", len(plain) - 1)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)
    scan._scan(plain, None)  # no title: the one-pass reading decides it, no cap applies


# What the refusal text names as breaking an svg's or math's island, one row each: placed
# before a script with a `<` the page needs the exact reading, placed after it, it does not.
_BREAKERS = {
    "svg title": "<svg><title>t</title></svg>",
    "svg desc": "<svg><desc>t</desc></svg>",
    "svg foreignObject": "<svg><foreignObject></foreignObject></svg>",
    "svg style": "<svg><style>.a{fill:red}</style></svg>",
    "svg script": "<svg><script></script></svg>",
    "svg textarea": "<svg><textarea></textarea></svg>",
    "svg iframe": "<svg><iframe></iframe></svg>",
    "math mi": "<math><mi>x</mi></math>",
    "math mo": "<math><mo>+</mo></math>",
    "math mn": "<math><mn>1</mn></math>",
    "math ms": "<math><ms>s</ms></math>",
    "math mtext": "<math><mtext>t</mtext></math>",
    "math annotation-xml": "<math><annotation-xml></annotation-xml></math>",
    "svg div": "<svg><div></div></svg>",
    "svg p": "<svg><p></p></svg>",
    "svg span": "<svg><span></span></svg>",
    "svg b": "<svg><b></b></svg>",
    "svg i": "<svg><i></i></svg>",
    "svg br": "<svg><br></svg>",
    "an end tag not open inside it": "<svg></p></svg>",
}


@pytest.mark.parametrize("breaker", sorted(_BREAKERS))
def test_each_named_island_breaker_before_a_script_needs_the_exact_reading(
    monkeypatch, breaker
):
    markup = _BREAKERS[breaker]
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", 10)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(markup + _LATER_SCRIPT, None)
    scan._scan(
        _LATER_SCRIPT + markup, None
    )  # after the script: the one-pass reading decides


# One row for EVERY name `scan._ISLAND_BREAKS` holds, taken from the set itself: a break added to
# the code is a row here at once, and fails if it does not send a later script with a `<` to the
# exact reading. No end tag after the name (`</br>` or `</p>` is a break of its own, and a raw-text
# name's content would run on); the island is closed straight after.
@pytest.mark.parametrize("name", sorted(scan._ISLAND_BREAKS))
def test_every_island_break_before_a_script_needs_the_exact_reading(monkeypatch, name):
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", 10)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(f"<svg><{name}></svg>" + _LATER_SCRIPT, None)


def test_the_set_of_island_breaks_is_not_empty():
    # the rows above come from it: an emptied set must not turn them into no rows and a pass
    assert len(scan._ISLAND_BREAKS) > 50
    assert {"title", "desc", "div", "font", "select", "frameset", "plaintext"} <= (
        scan._ISLAND_BREAKS
    )


@pytest.mark.parametrize("quiet", ["<svg><a></a></svg>", "<svg><g><path/></g></svg>"])
def test_an_svg_without_a_breaker_does_not_need_the_exact_reading(monkeypatch, quiet):
    """Pins that the text does not say "any HTML element": an `<a>` in an svg breaks nothing."""
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", 10)
    scan._scan(quiet + _LATER_SCRIPT, None)


def test_the_refusal_text_names_the_island_breakers():
    text = str(scan.ScanTooComplex())
    for name in (
        "<title>",
        "<desc>",
        "<foreignObject>",
        "<style>",
        "<script>",
        "<mi>",
        "<annotation-xml>",
        "<div>",
        "<br>",
        "end tag of an element not open",
    ):
        assert name in text
    assert "any HTML element" not in text


@pytest.mark.parametrize("name", sorted(scan._ISLAND_BREAKS))
def test_the_refusal_text_names_every_island_break(name):
    """Each name `_ISLAND_BREAKS` holds is in the text, by its own tag or, for the HTML elements
    that break out of foreign content (`_BREAKOUT`), under "an HTML element such as"."""
    text = str(scan.ScanTooComplex()).lower()
    if name in scan._BREAKOUT:
        assert "an html element such as" in text
    else:
        assert f"<{name}>" in text


@pytest.mark.parametrize(
    "error",
    [
        AssertionError("x"),
        ValueError("x"),
        RecursionError(),
        KeyError("x"),
        MemoryError(),
    ],
)
def test_any_html5lib_exception_is_a_refusal_never_the_simple_views(monkeypatch, error):
    from ream import htmltree

    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(htmltree, "parse", broken)
    # the key is plain in the page: the simple views would find it, and are not the answer
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(UNDECIDED, None)


def test_a_page_html5lib_asserts_on_is_a_refusal():
    # a foreign `select` under an HTML integration point, then a table (`sections`' own case)
    page = "<svg><foreignObject><svg><select><table>" + "<style>a<b x='</style>" + AWS
    try:
        scan._scan(page, None)
    except scanslots.ScanBusy:
        return
    # not every html5lib raises on it: the page is then found
    assert "aws_access_key_id" in _shapes(page)


def test_the_refusal_is_not_retryable_but_the_clock_is():
    assert scan.ScanTooComplex.retry_after is None
    assert scan.ScanTimeout.retry_after == scanslots.RETRY_AFTER_SECONDS


# ---- the slot -------------------------------------------------------------------------------


def test_the_exact_path_takes_a_slot_even_for_a_small_page(monkeypatch):
    sizes = []
    real = scanslots.slot

    def recording(size):
        sizes.append(size)
        return real(size)

    monkeypatch.setattr(scanslots, "slot", recording)
    assert len(UNDECIDED) < scanslots.SMALL_PAGE
    scan.scan(UNDECIDED)
    assert any(size > scanslots.SMALL_PAGE for size in sizes)


def test_a_page_the_one_pass_decides_takes_no_second_slot(monkeypatch):
    sizes = []
    real = scanslots.slot

    def recording(size):
        sizes.append(size)
        return real(size)

    monkeypatch.setattr(scanslots, "slot", recording)
    scan.scan("<p>" + AWS)
    assert all(size <= scanslots.SMALL_PAGE for size in sizes)


def test_a_busy_server_refuses_the_exact_path(monkeypatch):
    import contextlib

    @contextlib.contextmanager
    def busy(size):
        if size > scanslots.SMALL_PAGE:
            raise scanslots.ScanBusy
        yield

    monkeypatch.setattr(scanslots, "slot", busy)
    with pytest.raises(scanslots.ScanBusy):
        scan.scan(UNDECIDED)


# ---- no Retry-After for a page that retrying cannot help --------------------------------------


def _answer(exc):
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    from ream import app as app_module

    app = FastAPI()
    app_module._refuse_busy_scans(app)

    @app.get("/")
    def route():
        raise exc

    return TestClient(app).get("/")


def test_too_complex_answers_503_without_retry_after():
    answer = _answer(scan.ScanTooComplex())
    assert answer.status_code == 503
    assert "retry-after" not in answer.headers
    assert "retrying will not help" in answer.json()["detail"]


@pytest.mark.parametrize("exc", [scan.ScanTimeout(), scanslots.ScanBusy()])
def test_busy_and_timeout_keep_retry_after(exc):
    answer = _answer(exc)
    assert answer.status_code == 503
    assert answer.headers["retry-after"] == str(scanslots.RETRY_AFTER_SECONDS)


# ---- every patch of `htmltree` changes what the scan finds ------------------------------------
# One page for each numbered patch (the docstring of `htmltree`): the key is found in one of the
# two readings only, with every patch and with that one patch left out (`htmltree._SKIP`), so
# no patch is carried by a tree-level test alone. (Where the patch keeps an element open the
# CDATA is a section, and the key in `_CA` is split by markup there.)
_CA = '<![CDATA[>AKIA<i x=">"><style><i x="]]></style>IOSFODNN7EXAMPLE">'
# patch 8: the textarea is ignored (a template is current in a column group), so the style
# split key below reads as one (13.2.6.4.12)
_KS = "<style><!--</style>-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----<style>--></style>"
PATCH_PAGES = {
    1: "<span><main><svg></span>" + _CA,
    2: "<search><div><math><svg></svg></search>" + _CA,
    3: "<ruby><rb><rt><svg></rb>" + _CA,
    4: "<svg></p><noscript><command>" + _CA,
    5: "<search><template><frameset><div><head><br><body>" + _CA,
    6: "</select><summary></svg><desc><math></p>" + _CA,
    7: "<select><source></template><frameset><a>"
    + _CA
    + "<frameset><template><command>",
    8: "<svg><![CDATA[x]]></svg><p>x<template><col><textarea></template>" + _KS,
    9: f"<div><template><tr>{AWS[4:]}<td>AKIA</td></tr></template></div><p>q</p>",
    10: f"<table><tr><math><template><mtext>AKIA<tr><td>x</td></tr>{AWS[4:]}",
    # a table start tag at the desc closes the HTML cell, not the svg one; the textarea after it
    # is a real one (and the key in it a decoded reference), not part of a CDATA section
    12: "<table><tr><td><svg><td><desc><tr>"
    "<textarea><![CDATA[ &#x41;KIAQWERTZUIOPASDF2H ]]></textarea>",
    # `</br>` makes a later `<frameset>` ignored, so the key is in the body, not dropped
    13: "</br><frameset><textarea><![CDATA[ &#x41;KIAQWERTZUIOPASDF2H ]]></textarea>",
    # an end tag naming the desc it is inside pops nothing, so the textarea is a real one
    14: "<svg><desc><b></desc>z"
    "<textarea><![CDATA[ &#x41;KIAQWERTZUIOPASDF2H ]]></textarea>",
}
_PATCH_SHAPE = {8: "rsa_private_key_header"}


@pytest.mark.parametrize("patch", sorted(PATCH_PAGES))
def test_each_patch_changes_what_the_scan_finds(monkeypatch, patch):
    from ream import htmltree

    page = PATCH_PAGES[patch]
    monkeypatch.setattr(htmltree, "_private", None)
    try:
        shape = _PATCH_SHAPE.get(patch, "aws_access_key_id")
        with_all = shape in _shapes(page)
        monkeypatch.setattr(htmltree, "_SKIP", frozenset([patch]))
        htmltree._private = None
        without = shape in _shapes(page)
    finally:
        htmltree._private = None  # the next parse builds the full set again
    assert with_all != without, f"patch {patch} changes nothing the scan finds"


# ---- what the owner of a refused page reads ---------------------------------------------------


def test_the_refusal_says_what_to_do_and_names_the_commonest_cause_first():
    text = str(scan.ScanTooComplex())
    assert "NOT saved" in text and "nothing was stored" in text
    assert "retrying will not help" in text
    # the commonest cause, before any other
    first = text.index("<script>")
    assert first < text.index("<svg>") and "after a <frameset>" in text
    assert "anything but <option> and <optgroup> or is never closed" in text
    assert "anywhere earlier" not in text
    # the other kinds of markup, and each way out
    for kind in ("<noscript>", "<template>", "CDATA", "srcdoc", "1 MiB"):
        assert kind in text
    for fix in (
        "move inline scripts above the first <select>",
        "split the page",
        "SVGs",
    ):
        assert fix in text
    assert _answer(scan.ScanTooComplex()).json()["code"] == "page_too_complex"
    assert "code" not in _answer(scan.ScanTimeout()).json()


# ---- the CPU clock inside the exact reading: too complex; the wall backstop: a timeout --------


def _clock_fires_in_the_parse(monkeypatch, which):
    """Make `which` ("cpu_until" or "wall_until") run out at the first check INSIDE the exact
    parse (the simple views have passed by then); returns what the parse did, to prove it."""
    from ream import htmltree

    real = htmltree.parse
    seen = {"called": 0, "raised": None}

    def parse(body, deadline, **kwargs):
        seen["called"] += 1
        setattr(deadline, which, float("-inf"))
        try:
            return real(body, deadline, **kwargs)
        except scan.ScanTimeout as exc:
            seen["raised"] = type(exc)
            raise

    monkeypatch.setattr(htmltree, "parse", parse)
    return seen


def test_the_cpu_clock_inside_the_exact_parse_is_too_complex(monkeypatch):
    seen = _clock_fires_in_the_parse(monkeypatch, "cpu_until")
    with pytest.raises(scan.ScanTooComplex) as refused:
        scan._scan(UNDECIDED, scan._Deadline(60.0, 600.0))
    assert seen["called"] == 1 and seen["raised"] is scan.ScanCpuTimeout
    assert refused.value.retry_after is None
    assert not isinstance(refused.value, scan.ScanTimeout)


def test_the_wall_backstop_inside_the_exact_parse_is_still_a_timeout(monkeypatch):
    seen = _clock_fires_in_the_parse(monkeypatch, "wall_until")
    with pytest.raises(scan.ScanTimeout) as refused:
        scan._scan(UNDECIDED, scan._Deadline(60.0, 600.0))
    assert seen["called"] == 1 and seen["raised"] is scan.ScanTimeout
    assert not isinstance(refused.value, scan.ScanCpuTimeout)
    assert refused.value.retry_after == scanslots.RETRY_AFTER_SECONDS


def test_the_cpu_clock_before_the_exact_reading_stays_a_timeout():
    """In the simple views, the exact reading has not begun: the old answer, with Retry-After."""
    with pytest.raises(scan.ScanTimeout) as refused:
        scan._scan(UNDECIDED, scan._Deadline(-1.0, 600.0))
    assert type(refused.value) is scan.ScanCpuTimeout
    assert refused.value.retry_after == scanslots.RETRY_AFTER_SECONDS


def test_the_slot_is_given_back_after_a_cpu_refusal(monkeypatch):
    _clock_fires_in_the_parse(monkeypatch, "cpu_until")
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(UNDECIDED, scan._Deadline(60.0, 600.0))
    assert scanslots.in_use() == 0  # the slot went back with the refusal
    monkeypatch.undo()
    scan._scan(UNDECIDED, None)  # a following scan takes a slot and finishes


def test_the_repro_shape_is_too_complex_whatever_stops_it(monkeypatch):
    """A select, a script with a `<`, then very many `<i>` (the shape that made 160,000 of them
    a retried timeout), through the public `scan.scan`: stopped by the node cap, here lowered so
    it runs fast, or by the CPU clock; either way too complex, never a timeout to retry."""
    from ream import htmltree

    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 1_000)
    page = "<select><input></select><script>a<b</script>" + "<i>" * 5_000
    with pytest.raises(scan.ScanTooComplex) as refused:
        scan.scan(page)
    assert refused.value.retry_after is None


# ---- foster parenting (runcove-0cn27.285) ----------------------------------------------------
#
# A table moves the text it cannot hold to before the table, so the DOM joins pieces the source
# separates. The tokenizer meets the text in source order, so only the tree (`_dom_texts`) joins
# them. Each row is a page whose DOM shows the key whole and whose source never has it whole.

BEARER = "Bearer abcdefghijklmnopqrstu"
FOSTER_AWS = {
    "directly in the table": f"<table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table>",
    "in a row, between cells": f"<table><tr>AKIA<td>x</td>{AWS[4:]}</tr></table>",
    "in a tbody": f"<table><tbody>AKIA<tr><td>x</td></tr>{AWS[4:]}</tbody></table>",
    "in a thead": f"<table><thead>AKIA<tr><th>x</th></tr>{AWS[4:]}</thead></table>",
    "in a nested table": f"<table><tr><td><table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table></td></tr></table>",
    "with the formatting open outside": f"<b><table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table></b>",
    "in formatting inside the table": f"<table><b>AKIA</b><tr><td>x</td></tr><i>{AWS[4:]}</i></table>",
    "with the formatting left open": f"<table><b>AKIA<tr><td>x</td></tr>{AWS[4:]}</table>",
    "after a select in a cell": f"<table>AKIA<tr><td><select><option>q</select></td></tr>{AWS[4:]}</table>",
    "after a comment and an ignored end tag": f"<table><!-- c --></div>AKIA<tr><td>x</td></tr><!-- d -->{AWS[4:]}</table>",
    "after a comment holding a tag": f"<table><!-- <td> -->AKIA<tr><td>x</td></tr>{AWS[4:]}</table>",
    "in a template, with no table": f"<template><tr>AKIA<td>x</td>{AWS[4:]}</tr></template>",
    "after a comment the cache must not answer for": f'<p title="<tr><!--">AKIA<table><tr><td>x</td></tr><!--!><td>-->{AWS[4:]}</table>',
    "after a tag that began in a comment and runs over the real ones": f'<table><tr><td>x</td><!-- <tr title=" --></tr>AKIA<tr><td>y</td></tr>{AWS[4:]}<tr><td class="a"></td></tr></table>',
    "with an uppercase tag": f"<TABLE>AKIA<TR><TD>x</TD></TR>{AWS[4:]}</TABLE>",
    "in a template, the text first": f"<div><template><tr>{AWS[4:]}<td>AKIA</td></tr></template></div><p>q</p>",
    "in a template inside a cell": f"<table><tr><td><template><tr>{AWS[4:]}<td>AKIA</td></tr></template></td></tr></table>",
    "in a template, the text last": f"<div><template><tr>AKIA<td>x</td></tr>{AWS[4:]}</template></div>",
    "in a declarative shadow root (a template), the text first": f"<div><template shadowrootmode=open><tr>{AWS[4:]}<td>AKIA</td></tr></template></div><p>q</p>",
    "in a declarative shadow root (a template) in a cell": f"<table><tr><td><template shadowrootmode=open><tr>{AWS[4:]}<td>AKIA</td></tr></template></td></tr></table>",
    "in a declarative shadow root (a template), the text last": f"<div><template shadowrootmode=open><tr>AKIA<td>x</td></tr>{AWS[4:]}</template></div>",
    "after a fake row tag and an end tag whose value spans the real table, in a value": f'<p title="<tr></x a="> <table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table><i title="y">',
    "after a fake row tag and an end tag whose value spans the real table, in a comment": f'<!-- <tr></x a=" --> <table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table><i title="y">',
    "after a fake row tag and an end tag whose value spans the real table, single quotes": f"<p title=\"<tr></x a='\"> <table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table><i title='y'>",
    "after a fake row tag and an end tag whose value spans the real table, in two values": f'<p title="<tr><!--">x</p><b title="--></x a="> <table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table><i title="y">',
    "after an end tag whose quoted value holds a less-than sign": f'<p>AKIA<table><tr><td>x</td></tr></x a="<">{AWS[4:]}</table>',
    "after an end tag of a non-table element with a less-than sign in a value": f'<p>AKIA<table><tr><td>x</td></tr></p title="a<b">{AWS[4:]}</table>',
    "after an end tag whose value holds a row and a second end tag's quote": f"<p>AKIA<table><tr><td>x</td></tr></x a='<tr></y b=\"'>{AWS[4:]}\"</table>",
    "after end tags, one with a carriage return before its quote": f'AKIA<table></x a=\r"></p></y b="\'>{AWS[4:]}<textarea>-->',
    "after an end tag whose unquoted value holds a less-than sign": f"AKIA<table><tr><td>x</td></tr></x a=b<c>{AWS[4:]}</table>",
    "after an end tag whose unquoted value is a start tag": f"AKIA<table><tr><td>x</td></tr></p a=<tr>{AWS[4:]}</table>",
    "in a colgroup": f"<table><colgroup><col>AKIA<col></colgroup><tr><td>x</td></tr>{AWS[4:]}</table>",
}
FOSTER_HEADER = {
    "a header in the table": f"<table>{H1}<tr><td>x</td></tr>{H2}</table>",
    "a header in a tbody": f"<table><tbody>{H1}<tr><td>x</td></tr>{H2}</tbody></table>",
    "a header in a template": f"<div><template><tr>{H2}<td>{H1}</td></tr></template></div><p>q</p>",
    "a header in a template inside a cell": f"<table><tr><td><template><tr>{H2}<td>{H1}</td></tr></template></td></tr></table>",
    "a header in a declarative shadow root (a template)": f"<table><tr><td><template shadowrootmode=open><tr>{H2}<td>{H1}</td></tr></template></td></tr></table>",
    "a header in a nested table": f"<table><tr><td><table>{H1}<tr><td>x</td></tr>{H2}</table></td></tr></table>",
}
FOSTER_FIELD = {  # a WireGuard `PrivateKey = ...` line, the name apart from its equals sign
    "PrivateKey": "<table>PrivateKey<tr><td>x</td></tr>= FAKEBASE64KEYDATA</table>",
    "PrivateKey in a tbody": "<table><tbody>PrivateKey<tr><td>x</td></tr>=FAKEBASE64KEYDATA</tbody></table>",
    "PresharedKey": "<table>PresharedKey <tr><td>x</td></tr>= FAKEBASE64KEYDATA</table>",
}
FOSTER_BEARER = {  # a header-shaped secret: the scheme apart from its token
    "bearer in the table": f"<table>Bearer<tr><td>x</td></tr> {BEARER[7:]}</table>",
    "bearer in a tbody": f"<table><tbody>Bearer<tr><td>x</td></tr> {BEARER[7:]}</tbody></table>",
    "bearer in a nested table": f"<table><tr><td><table>Bearer<tr><td>x</td></tr> {BEARER[7:]}</table></td></tr></table>",
}
FOSTER_PAGES = {
    **{k: (p, {"aws_access_key_id"}) for k, p in FOSTER_AWS.items()},
    **{k: (p, HEADER) for k, p in FOSTER_HEADER.items()},
    **{
        k: (p, {"preshared_key_field" if "Preshared" in k else "private_key_field"})
        for k, p in FOSTER_FIELD.items()
    },
    **{k: (p, {"bearer_token"}) for k, p in FOSTER_BEARER.items()},
}


@pytest.mark.parametrize("page, shapes", FOSTER_PAGES.values(), ids=list(FOSTER_PAGES))
def test_a_key_or_header_a_table_foster_parents_together_is_found(page, shapes):
    assert shapes <= _shapes(page), page


def test_the_foster_rows_with_a_declarative_shadow_root_are_found_too():
    # Chromium shows `AKIA` first: the text goes to the end of the template's content
    # (checked in Chromium 1217; test_scan_chromium.py reads the plain-template rows)
    for body in (
        f"<tr style=display:inline>{AWS[4:]}<td style=display:inline>AKIA</td></tr>",
        f"<tr>{AWS[4:]}<td>AKIA</td></tr>",
    ):
        page = f"<div><template shadowrootmode=open>{body}</template></div><p>q</p>"
        assert "aws_access_key_id" in _shapes(page), page
    page = (
        "<table><tr><td><template shadowrootmode=open>"
        f"<tr>{H2}<td>{H1}</td></tr></template></td></tr></table>"
    )
    assert HEADER <= _shapes(page), page


# a row whose end tag holds a line end is found by the view that leaves a tag's line feeds out
# (runcove-0cn27.306, `TAG_LINE_PAGES`) with no foster reading at all
_FOUND_WITHOUT_FOSTER = {
    "after end tags, one with a carriage return before its quote",
}


@pytest.mark.parametrize(
    "page, shapes",
    [v for k, v in FOSTER_PAGES.items() if k not in _FOUND_WITHOUT_FOSTER],
    ids=[k for k in FOSTER_PAGES if k not in _FOUND_WITHOUT_FOSTER],
)
def test_each_foster_row_is_missed_without_the_foster_reading(
    monkeypatch, page, shapes
):
    # the rows test the fix: with the page not taken for one that may foster, they are missed
    monkeypatch.setattr(scan, "_may_foster", lambda markup, deadline: False)
    assert not shapes <= _shapes(page), page


@pytest.mark.parametrize(
    "page",
    [
        "<table><tr><td>hello</td><td>AKIA</td></tr><tr><td>world</td></tr></table>",
        "<table>hello<tr><td>x</td></tr>world</table>",
        "<table><caption>Report</caption><tr><th>a</th></tr><tr><td>b</td></tr></table>text after",
        "<table><tr><td>a</td></tr></table><table>fostered words<tr><td>b</td></tr></table>",
        "<p>Bearer</p><table><tr><td>x</td></tr></table><p> token words</p>",
        "<table><b>bold</b><tr><td>x</td></tr><i>italic</i></table>",
        "<table><!-- note --><tr><td>x</td></tr>\n</table>",
    ],
)
def test_an_innocent_table_with_text_is_still_allowed(page):
    assert _shapes(page) == set(), page


@pytest.mark.parametrize(
    "page, fosters",
    [
        ("<p>no table</p>", False),
        ("<table><tr><td>a</td><td>b</td></tr></table>", False),
        ("<table>\n  <tr>\n <td>a</td>\n</tr>\n</table>\n<p>after</p>", False),
        ("<table><!-- c --><tr><td>a</td></tr><!----></table><div>x</div>", False),
        ("<table><tr><td>a</td></tr></table>text", False),  # after `</table>`: not its
        ("<table><tr><td>a</td></tr><!-- never closed", False),
        (
            "<table><tr><td>a</td></tr><script>1</script></table>",
            True,
        ),  # ends back in it
        ("<table><tr><td>a</td></tr><style>a{}</style></table>", True),
        ("<table><tr><td>a</td></tr><template></template>A</table>", True),
        ("<table><tr><td>a</td></tr><!-- a <tr>A -->", True),  # over-read, never under
        ('<table><tr title="<td>">A</tr></table>', True),
        ("<table><tr><td>a</td></tr><!-->A</table>", True),
        ("<table><tr><td>a</td></tr><!--->A</table>", True),
        ("<table><tr><td>a</td></tr><!-- c --!>A</table>", True),
        ("<table><tr><td>a</td></tr></>A</table>", True),
        ("<table><tr><td>a</td></tr></3 x>A</table>", True),
        ("<template><tr>A<td>x</td></tr></template>", True),
        (
            "<table>\n<caption>Quarterly report</caption><tr><td>1</td></tr></table>",
            False,
        ),
        ("<table><caption>A</caption><tr><td>1</td></tr></table>", False),
        ("<table><tr><td>a</td></tr><!--x--><!--y-->\n</table><p>after</p>", False),
        ("<table><tr><td>a</td></tr></tr></tr></table>", False),
        ("<table><tr><td>a</td></tr><td>x</td>&nbsp;<td>y</td></table>", True),
        ("<table>A<tr><td>a</td></tr></table>", True),
        ("<table><tr><td>a</td>A</tr></table>", True),
        ("<table><tr><td>a</td></td>\nA</tr></table>", True),
        ("<table><tr></td> </p>A<td>a</td></tr></table>", True),
        ("<table><tr><td>a</td></tr><b>x</b></table>", True),
        ("<table><tr><td>a</td></tr><p>x</p></table>", True),
        ("<table><tr><td>a</td></tr><select></select></table>", True),
        ("<table><caption>a</caption>A</table>", True),
        ("<table><tr><td>a</td></tr><!-- c -->A</table>", True),
        ("<table><tr><td>a</td></tr><!-- c --><!-- d -->A</table>", True),
        ("<table><tr><td>a</td></tr>&amp;</table>", True),
        ("<table><tr><td>a</td></tr><3</table>", True),
        ("<TABLE><TR><TD>a</TD></TR>A</TABLE>", True),
        # an end tag after a table, not the table's own: an unquoted value with a `<` is not
        # skipped (the HTML reading decides), one without is
        ("<table><tr><td>x</td></tr></x a=b<c></table>", True),
        ("<table><tr><td>x</td></tr></p a=<tr></table>", True),
        ("<table><tr><td>x</td></tr></x a=b<c>A</table>", True),
        ("<table><tr><td>x</td></tr></x a=b></table>", False),
        ("<table><tr><td>x</td></tr></p a=b c=d></table>", False),
    ],
)
def test_which_pages_may_foster(page, fosters):
    assert scan._may_foster(page, None) is fosters


def test_a_page_that_cannot_foster_never_takes_the_exact_path(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the exact path was taken")

    monkeypatch.setattr(scan, "_exact_views", refuse)
    rows = "".join(f"<tr><td>cell {i}</td><td>{i}</td></tr>" for i in range(2000))
    assert scan._scan(f"<table>{rows}</table><p>after</p>", None) == []


def test_many_unclosed_comments_after_table_tags_are_read_in_linear_time():
    page = "<table>" + "<tr><!--" * 30_000
    started = time.thread_time()
    assert scan._may_foster(page, None) is False
    assert time.thread_time() - started < 2


def test_the_dom_walk_reads_the_clock():
    root = html5lib.HTMLParser(namespaceHTMLElements=False).parse("<p>x</p>" * 10_000)
    late = scan._Deadline(0.0, 100.0)
    with pytest.raises(scan.ScanCpuTimeout):
        scan._dom_texts(root, late)


def test_a_page_that_may_foster_past_the_input_cap_is_refused(monkeypatch):
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", 100)
    page = "<table>A<tr><td>x</td></tr></table>" + "<p>filler</p>" * 20
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)


def test_a_foster_page_past_the_node_cap_is_refused(monkeypatch):
    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 20)
    page = "<table>A" + "<tr><td>x</td></tr>" * 50 + "</table>"
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)


@pytest.mark.parametrize(
    "page",
    [
        lambda: "<table>" + "</tr>" * 50_000,
        lambda: "<table>" + "<!--x--></tr>" * 30_000,
        lambda: "<table>" + "<tr><!--" * 30_000,
        lambda: "<table>" + "<!--x-->" * 50_000,
        lambda: "<table>" + "</div>" * 50_000,
        lambda: "<table>" + "<tr></div>" * 30_000,
    ],
    ids=[
        "end tags",
        "comment and end tag",
        "unclosed comments",
        "comments",
        "ignored end tags",
        "rows",
    ],
)
def test_the_foster_check_is_linear(page):
    markup = page()
    started = time.thread_time()
    scan._may_foster(markup, None)
    assert time.thread_time() - started < 2


@pytest.mark.parametrize("size", [64 * 1024, 256 * 1024], ids=["64k", "256k"])
@pytest.mark.parametrize(
    ("unit", "may"),
    [
        ("<tr a ", True),
        ("<td a ", False),  # a cell's start tag opens nothing that fosters
        ("<tbody a ", True),
        ("<th a ", False),
        ("<td a <tbody a <th a <tr a ", True),
        ("</td a ", True),
    ],
    ids=["tr", "td", "tbody", "th", "mixed", "end tag"],
)
def test_the_foster_check_is_linear_on_tags_with_no_end(unit, may, size):
    # a table tag with no `>` is read to the page's end: tried again from each such tag, that was
    # quadratic (15 s of CPU at 64 KiB) and never looked at the clock, so the page came back clean
    markup = "<table>" + unit * (size // len(unit))
    started = time.thread_time()
    result = scan._may_foster(markup, None)
    assert time.thread_time() - started < 2
    assert (
        result is may
    )  # a tag that fosters is never read as "cannot": the exact path decides


def test_a_page_of_unclosed_table_tags_is_refused_not_passed_clean(monkeypatch):
    # what the fix guarantees: the foster check answers the cautious True at once, and the scan
    # never returns clean after taking past its CPU limit (the old check ran for minutes, never
    # looked at the clock, and the page came back clean)
    markup = "<table>" + "<tr a " * (64 * 1024 // 6)
    started = time.thread_time()
    assert scan._may_foster(markup, None) is True
    assert time.thread_time() - started < 2
    limit = 3.0
    monkeypatch.setattr(scan, "SCAN_CPU_SECONDS", limit)
    page = "<table>" + "<tr a " * (256 * 1024 // 6)
    started = time.thread_time()
    try:
        scan.scan(page)
    except (scan.ScanTimeout, scan.ScanTooComplex):
        return  # refused: the bounds held, whichever one stopped it
    assert time.thread_time() - started < limit + 1, "returned clean past the CPU limit"


class _Counting:
    """A compiled pattern that counts its calls and the characters each one covers (a failed
    one counts to the page's end, as the engine may read that far)."""

    def __init__(self, pattern):
        self.pattern, self.calls, self.chars = pattern, 0, 0

    def _count(self, found, markup, pos):
        self.calls += 1
        self.chars += (found.end() if found else len(markup)) - pos
        return found

    def search(self, markup, pos=0, endpos=None):
        stop = len(markup) if endpos is None else endpos
        found = self.pattern.search(markup, pos, stop)
        self.calls += 1
        self.chars += (found.end() if found else stop) - pos
        return found

    def match(self, markup, pos=0):
        return self._count(self.pattern.match(markup, pos), markup, pos)


_FOSTER_ADVERSARIAL = {
    "end tags holding table names": lambda n: "<table>" + "</p <tr>" * (n // 8),
    "end tags with many attributes": lambda n: (
        "<table>" + '</p a="<tr>" b=2 c="</td>" d=4 e=5>' * (n // 38)
    ),
    "end tags with no end": lambda n: "<table>" + "</p <tr " * (n // 8),
    "table end tags after ignored ones": lambda n: (
        "<table><tr>" + "</p <td>" * (n // 8) + "x"
    ),
    "nested tables": lambda n: "<table>" * (n // 16) + "</p <tr>" * (n // 16),
    "end tags and comments": lambda n: "<table>" + "</b <tr><!-- <td> -->" * (n // 21),
    "rows with end tags": lambda n: "<table>" + "<tr></p <td>" * (n // 12),
    # a quoted value with a `<` is not skipped (`_AFTER_TABLE_TAG`): the search resumes in it
    "end tags with a table tag in a quoted value": lambda n: (
        "<table>" + '</x a="<tr>' * (n // 11)
    ),
    "end tags with a table tag in a closed value": lambda n: (
        "<table>" + '</x a="<tr>">' * (n // 13)
    ),
    "end tags with an unquoted value holding a tag": lambda n: (
        "<table>" + "</x a=<tr>" * (n // 10)
    ),
    "quoted values full of tags": lambda n: (
        "<table><tr></x a='" + "<td>" * (n // 4) + "'>"
    ),
    "one long quoted value of less-than signs": lambda n: (
        "<table><tr></x a='" + "<" * n
    ),
    "end tags of other elements after a table, each with a quoted less-than sign": lambda n: (
        "<table>" + '</x a="<">' * (n // 10)
    ),
    "an end tag with a less-than sign after a long run of ignored ones": lambda n: (
        "<table>" + "</p>" * (n // 4) + '</x a="<">'
    ),
    "fake rows and real tables alternating": lambda n: (
        '<p title="<tr></x a="> <table>A<tr><td>x</td></tr>B</table><i title="y">'
        * (n // 72)
    ),
    "end tags with quoted values, fake and real alternating": lambda n: (
        "<tr></x a=\"<td>\"></y b='<tr>'><td>" * (n // 36)
    ),
}


@pytest.mark.parametrize(
    "size", [32 * 1024, 256 * 1024, 1024 * 1024], ids=["32k", "256k", "1m"]
)
@pytest.mark.parametrize("name", list(_FOSTER_ADVERSARIAL))
def test_the_foster_walk_covers_each_character_a_bounded_number_of_times(
    monkeypatch, name, size
):
    # counted, not timed: the searches and matches together read a few times the page, never
    # more, however the end tags are made (it was quadratic in the table names inside them)
    markup = _FOSTER_ADVERSARIAL[name](size)
    counters = [
        _Counting(scan._TABLE_OPEN),
        _Counting(scan._AFTER_TABLE_TAG),
        _Counting(scan._TABLE_TAG_REST),
    ]
    monkeypatch.setattr(scan, "_TABLE_OPEN", counters[0])
    monkeypatch.setattr(scan, "_AFTER_TABLE_TAG", counters[1])
    monkeypatch.setattr(scan, "_TABLE_TAG_REST", counters[2])
    scan._may_foster(markup, None)
    assert sum(c.chars for c in counters) <= 4 * len(markup) + 1000, [
        (c.calls, c.chars) for c in counters
    ]
    assert sum(c.calls for c in counters) <= len(markup) // 3 + 100


def test_the_foster_walk_of_8_mib_of_end_tags_is_fast():
    markup = "<table>" + "</p <tr>" * (8 * 1024 * 1024 // 8)
    started = time.thread_time()
    assert scan._may_foster(markup, None) is False
    assert time.thread_time() - started < 5


@pytest.mark.parametrize("name", list(_FOSTER_ADVERSARIAL)[7:])
def test_the_foster_walk_of_8_mib_of_quoted_values_is_fast(name):
    markup = _FOSTER_ADVERSARIAL[name](8 * 1024 * 1024)
    started = time.thread_time()
    scan._may_foster(markup, None)
    assert time.thread_time() - started < 10


def test_the_foster_check_reads_the_clock_in_one_long_chain():
    late = scan._Deadline(0.0, 100.0)
    with pytest.raises(scan.ScanCpuTimeout):
        scan._may_foster("<table>" + "<!--x-->" * 50_000, late)


_FOSTER_PIECES = [
    "<table>", "</table>", "<tr>", "</tr>", "<td>", "</td>", "<th>", "</th>", "<tbody>", "</tbody>",
    "<thead>", "<tfoot>", "<caption>", "</caption>", "<colgroup>", "<col>", "<template>", "</template>",
    "<!--", "-->", "<!-->", "<!--!>", "--!>", '<p title="<tr>">', '<a title="<!--">', "<b>", "</b>", "<div>",
    "</div>", "<select>", "</select>", "<option>", "<script>", "</script>", "<style>", "</style>",
    "<svg>", "</svg>", "<math>", "<textarea>", "</textarea>", "<tr/>", "<TR>", "<form>", "<input>",
    "</>", "</3>", "<td title='>'>", '<!-- <tr title="', "A", "A", "B", " ", "\n", "&nbsp;", "<", "<!x>", "<noscript>",
]  # fmt: skip


def _foster_pages(seed: int, count: int):
    import random

    rng = random.Random(seed)
    for _ in range(count):
        opener = rng.choice(
            ["<table>", "<template>", "<table><tr>", "", "<table><tbody>"]
        )
        yield opener + "".join(
            rng.choice(_FOSTER_PIECES) for _ in range(rng.randint(2, 14))
        )


def test_whenever_html5lib_fosters_text_the_check_says_so(monkeypatch):
    """The differential test: a spy on html5lib's own foster branch (`insertText` of a tree builder
    whose current node is a table's) over seeded generated pages, each parsed as the scan parses
    (patched and stock): `_may_foster` is True for every page where text was fostered."""
    from html5lib.treebuilders import base

    fostered = []
    original = base.TreeBuilder.insertText

    def spy(self, data, parent=None):
        if parent is None:
            parent = self.openElements[-1]
        if self.insertFromTable and parent.name in base.tableInsertModeElements:
            fostered.append(data)
        return original(self, data, parent)

    monkeypatch.setattr(base.TreeBuilder, "insertText", spy)
    checked = missed = 0
    for page in _foster_pages(285, 2500):
        for patched in (False, True):
            fostered.clear()
            deadline = scan._Deadline(0.3, 100.0)  # a page that loops is refused
            try:
                htmltree.parse(page, deadline, patched=patched)
            except Exception:  # noqa: BLE001, S112  # a refusal of the scan: html5lib's own or a cap
                continue
            if any(piece.strip(" \t\n\f\r") for piece in fostered):
                checked += 1
                if not scan._may_foster(page, None):
                    missed += 1
                    print("missed:", repr(page), patched)
    assert checked > 300, checked
    assert missed == 0


# ---- the walk never passes a `<` it did not classify -----------------------------------------
# A fake table tag (in an attribute value, a comment or a bogus comment) followed by an end tag
# whose quoted value closes only at a much later quote swallowed the real table, its rows and its
# fostered text, when the walk resumed where the skip stopped (the review of 0289478).
_FAMILY_FAKES = [
    "<tr>",
    "<td>",
    "<th>",
    "<tbody>",
    "<caption>",
    "<col>",
    "</td>",
    "</tr>",
]
_FAMILY_TAILS = [
    f"<table>AKIA<tr><td>x</td></tr>{AWS[4:]}</table>",
    f"<table><tr><td>x</td></tr>AKIA{AWS[4:]}</table>",
    f"<table>AKIA{AWS[4:]}<tr><td>x</td></tr></table>",
]


def _fake_tag_family():
    for fake in _FAMILY_FAKES:
        for q in ('"', "'"):
            for qq in ('"', "'"):
                for tail in _FAMILY_TAILS:
                    trail = f"<i title={qq}y{qq}>"
                    yield f"<p title={q}{fake}</x a={qq}{q}> {tail}{trail}"  # in a value
                    yield f"<p title={q}{fake}</x a={qq}> {tail}{trail}"
                    yield f"<!-- {fake}</x a={qq} --> {tail}{trail}"  # in a comment
                    yield f"<!x {fake}</x a={qq}> {tail}{trail}"  # in a bogus comment
                    yield f"<? {fake}</x a={qq}> {tail}{trail}"
                    yield f"<!-- {fake}</x a={qq}--!> {tail}{trail}"
                    yield f'<p title="{fake}<!--">x</p><b title="--></x a={qq}> {tail}{trail}'
                    yield f'<p title="{fake}</x a=<tr>"> {tail}{trail}'  # unquoted, with a tag
                    yield f'<p title="{fake}</x b=1 a={qq}> {tail}{trail}'
                    yield f'<p title="{fake}</x a={qq}\n<td>> {tail}{trail}'
                    yield f'<p title="{fake}</y a=1></x a={qq}> {tail}{trail}'


@pytest.mark.parametrize(
    "page",
    [
        '<p title="<tr></x a="> <table>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE</table><i title="y">',
        '<!-- <tr></x a=" --> <table>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE</table><i title="y">',
        "<p title=\"<tr></x a='\"> <table>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE</table><i title='y'>",
        '<p title="<tr><!--">x</p><b title="--></x a="> <table>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE</table><i title="y">',
    ],
    ids=["value", "comment", "single quotes", "two values"],
)
def test_a_fake_table_tag_before_an_end_tag_with_a_long_value_does_not_hide_the_real_table(
    page,
):
    assert scan._may_foster(page, None) is True
    assert "aws_access_key_id" in _shapes(page)


def test_whenever_html5lib_fosters_a_page_of_the_fake_tag_family_the_check_says_so(
    monkeypatch,
):
    from html5lib.treebuilders import base

    fostered = []
    original = base.TreeBuilder.insertText

    def spy(self, data, parent=None):
        if parent is None:
            parent = self.openElements[-1]
        if self.insertFromTable and parent.name in base.tableInsertModeElements:
            fostered.append(data)
        return original(self, data, parent)

    monkeypatch.setattr(base.TreeBuilder, "insertText", spy)
    checked = missed = 0
    pages = list(_fake_tag_family())
    for page in pages:
        fostered.clear()
        try:
            htmltree.parse(page, scan._Deadline(2.0, 100.0), patched=True)
        except Exception:  # noqa: BLE001, S112  # a refusal of the scan
            continue
        if any(piece.strip(" \t\n\f\r") for piece in fostered):
            checked += 1
            if not scan._may_foster(page, None):
                missed += 1
                print("missed:", repr(page))
    assert len(pages) > 1000
    assert checked > 500, checked
    assert missed == 0


# ---- runcove-0cn27.306: a dropped line feed, a tag's line feeds, CDATA in an integration point
# A key a browser's DOM holds whole and a reading of the page's text in source order does not: the
# line feed a browser drops after `<pre>`, `<listing>` and `<textarea>` (13.2.6.4.7), a line feed
# inside a tag (`_detag` keeps it, for the line numbers), a CDATA section Chromium reads as a
# bogus comment, and a MathML `template` that html5lib's row clearing stopped at.
LF_PAGES = {
    "textarea": f"AKIA<textarea>\n{AWS[4:]}</textarea>",
    "pre": f"AKIA<pre>\n{AWS[4:]}</pre>",
    "listing": f"AKIA<listing>\n{AWS[4:]}</listing>",
    "carriage return and line feed": f"AKIA<pre>\r\n{AWS[4:]}</pre>",
    "carriage return": f"AKIA<pre>\r{AWS[4:]}</pre>",
    "reference": f"AKIA<pre>&#10;{AWS[4:]}</pre>",
    "hex reference": f"AKIA<textarea>&#x0A;{AWS[4:]}</textarea>",
    "named reference": f"AKIA<listing>&NewLine;{AWS[4:]}</listing>",
    "tag with attributes": f'AKIA<pre class="a>b" id=x\n>\n{AWS[4:]}</pre>',
    "textarea in a row": f"<p>AKIA<table><tr><textarea>\n{AWS[4:]}</textarea>",
    "pre in a table": f"AKIA<table><pre>\n{AWS[4:]}</pre></table>",
    "pre in a template": f"AKIA<template><tr><pre>\n{AWS[4:]}</pre></tr></template>",
    "pre after an svg": f"<svg>AKIA<pre>\n{AWS[4:]}</pre>",
    "pre in mtext": f"<math><mtext>AKIA<pre>\n{AWS[4:]}</pre>",
    "textarea after a table": f"AKIA<table><tr></tr></table><textarea>\n{AWS[4:]}",
    "no end tag": f"AKIA<textarea>\n{AWS[4:]}",
}
LF_HEADER = f"{H1}<pre>\n{H2}</pre>"
TAG_LINE_PAGES = {
    "name and attribute": f"AKIA<b\nclass=x>{AWS[4:]}",
    "before the end": f"AKIA<b class=x\n>{AWS[4:]}",
    "in a value": f'AKIA<td title="x\ny">{AWS[4:]}',
    "in a value with tags": f'AKIA<td title="<script>\n<form>"\'>{AWS[4:]}',
    "carriage return": f"AKIA<b\r>{AWS[4:]}",
    "form feed": f"AKIA<b\f>{AWS[4:]}",
    "comment": f"AKIA<!--\n-->{AWS[4:]}",
    "end tag": f"AKIA</p\r>{AWS[4:]}",
    "after a table": f"AKIA<table></table a='<td>'></3 a=\"<\"></p\r>{AWS[4:]}",
    "in a table": f'AKIA<table><tr><td title="<script></template>\f<form></y b="\'>{AWS[4:]}<td><? ',
    "in a noscript page": f"<noscript></noscript>AKIA<b\n>{AWS[4:]}",
    "in a page with an svg": f'<svg><desc></svg><style>a<b x="</style>AKIA<b\n>{AWS[4:]}',
    "in a page with a select": f"<select><option>x</select>AKIA<b\n>{AWS[4:]}",
    "in a page with a table that fosters": f"<table>x</table>AKIA<b\n>{AWS[4:]}",
}
CDATA_PAGES = {
    "mtext": f"<math><mtext>AKIA<![CDATA[x]]>{AWS[4:]}",
    "svg desc": f"<svg><desc>AKIA<![CDATA[x]]>{AWS[4:]}",
    "foreignObject": f"<svg><foreignObject>AKIA<![CDATA[x]]>{AWS[4:]}",
    "annotation-xml": f"<math><annotation-xml encoding=text/html>AKIA<![CDATA[x]]>{AWS[4:]}",
    "mtext in a table": f"<table><tr><math><mtext>AKIA<![CDATA[x]]>{AWS[4:]}",
    "mtext in a table, with a row": f"<table><tr><math><mtext>AKIA<![CDATA[x]]><tr><td>y</td></tr>{AWS[4:]}</mtext></math></table>",
}
TEMPLATE_PAGES = {
    "math template, a row in mtext": "<!-- <tr> --><table><tr><math><svg>--!></x a='<'><template></x a='<'><mtext>AKIA<tr><td>x</td></tr>"
    + AWS[4:]
    + "<tbody>",
    "math template under a table": "<textarea><tr></textarea><table><math><template> <mtext></x a='<'>-->AKIA<tr><td>x</td></tr>"
    + AWS[4:]
    + "</svg>",
    "svg template": f"<table><tr><svg><template><desc>AKIA<tr><td>x</td></tr>{AWS[4:]}",
}
# a tag that html5lib reads and `_detag` reads as raw text (inside an svg's `style`, hidden by an
# earlier `<style><!--`): the tag has a `<` in a value and a line end, so the token views, padded to
# the lines their text began on, put the line end back and only the tree in DOM order joins the key
HIDDEN_TAG_PAGES = {
    f"{prefix}{host}{tag}{end}": f"{prefix}{host}AKIA{tag.replace('{e}', e)}{AWS[4:]}</style></svg>"
    for prefix, host in (
        ("<style><!--</style>", "<svg><style>"),
        ("<title><!--</title>", "<math><style>"),
    )
    for tag in ('<b a="<"{e}>', "<b{e}>", "</p a='<'{e}>")
    for e, end in (("\n", " lf"), ("\r", " cr"), ("\r\n", " crlf"))
}
# a tag whose quoted value holds another such tag and its line feed (`<pre title="<pre>\n">`): the
# browser drops only the line feed after the outer tag's `>`, and the scan's second reading must
# cut that one, whatever order its matches come in (runcove-0cn27.306)
_TAGS = ("pre", "listing", "textarea")
_LFS = {"lf": "\n", "crlf": "\r\n", "ref": "&#10;"}


def _nested(outer, inner, inner_lf, outer_lf, quote='"'):
    return (
        f"AKIA<{outer} title={quote}<{inner}>{_LFS[inner_lf]}{quote}>"
        f"{_LFS[outer_lf]}{AWS[4:]}"
    )


NESTED_PAGES = {
    f"nested {o} in {i} value": _nested(o, i, "lf", "lf") for o in _TAGS for i in _TAGS
}
NESTED_PAGES |= {
    f"nested, inner {il}, outer {ol}": _nested("pre", "pre", il, ol)
    for il, ol in (
        ("crlf", "lf"),
        ("ref", "lf"),
        ("lf", "crlf"),
        ("lf", "ref"),
        ("crlf", "crlf"),
        ("ref", "ref"),
    )
}
NESTED_PAGES |= {
    "nested, single quote": _nested("pre", "pre", "lf", "lf", "'"),
    "nested, single quote, textarea in listing": _nested(
        "textarea", "listing", "ref", "crlf", "'"
    ),
    "nested, single quote, listing in textarea": _nested(
        "listing", "textarea", "crlf", "ref", "'"
    ),
    "nested, textarea in textarea, refs": _nested("textarea", "textarea", "ref", "ref"),
}
# a pre, listing or textarea a table fosters, with cell text between the table and the tag: html5lib
# keeps the line feed after it (it drops it in the body's mode only) and a browser drops it, so
# the key is whole in the DOM (runcove-0cn27.306)
FOSTERED_LF_PAGES = {
    f"fostered {tag}, {name}": (
        f"AKIA<table><tr><td>x</td></tr><{tag}>{lf}{AWS[4:]}</{tag}></table>"
    )
    for tag in _TAGS
    for name, lf in _LFS.items()
}
# regression rows: found before the second reading used the tree for them too
FOSTERED_LF_PAGES |= {
    "fostered pre, no cell text": f"AKIA<table><pre>\n{AWS[4:]}</pre></table>",
    "fostered textarea in a row": f"AKIA<table><tr><textarea>\r\n{AWS[4:]}</textarea></table>",
}
FOSTERED_LF_PAGES["fostered pre, no closing tag"] = (
    f"AKIA<table><tr><td>x</td></tr><pre>\n{AWS[4:]}"
)
# the tag in a cell or a caption, where `_may_foster` is false: html5lib keeps the line feed there
# too. A key a hide only the tree sees cuts (a tag with a `<` in a value and a line end inside a
# hidden `svg` `style`, `HIDDEN_TAG_PAGES`) puts the page on the exact path, and the second reading
# has to use the tree there (runcove-0cn27.306)
_HIDE = '<style><!--</style><svg><style>AKIA<b a="<"\n></style></svg>'
CELL_LF_PAGES = {
    f"{host} {tag}, {name}": f"{open_}{_HIDE}<{tag}>{lf}{AWS[4:]}</{tag}>"
    for open_, host in (
        ("<table><tr><td>", "td"),
        ("<table><tr><th>", "th"),
        ("<table><caption>", "caption"),
    )
    for tag in _TAGS
    for name, lf in _LFS.items()
}
FOSTERED_LF_PAGES |= CELL_LF_PAGES
JOIN_PAGES = {
    **LF_PAGES,
    **FOSTERED_LF_PAGES,
    **NESTED_PAGES,
    **TAG_LINE_PAGES,
    **CDATA_PAGES,
    **TEMPLATE_PAGES,
    **HIDDEN_TAG_PAGES,
}


def test_prose_naming_pre_and_textarea_tags_with_no_closing_bracket_is_not_refused():
    # runcove-0cn27.306: a mention with no `>` after it is no tag, and costs nothing
    prose = "It's said that the <pre tag and the <textarea element keep a first line. "
    page = prose * 60 + "x" * (200000 - len(prose) * 60)
    assert scan._scan(page) == []


@pytest.mark.parametrize("page", JOIN_PAGES.values(), ids=list(JOIN_PAGES))
def test_a_key_the_dom_joins_across_a_dropped_or_a_tag_s_line_feed_is_found(page):
    _found(page)


def test_a_private_key_header_split_by_a_dropped_line_feed_is_found():
    _found_header(LF_HEADER)


@pytest.mark.parametrize(
    "page",
    [
        f"AKIA<pre>\n\n{AWS[4:]}</pre>",  # one line feed only
        f"AKIA<pre><b>\n{AWS[4:]}</b></pre>",  # not the next token
        f"AKIA<pre><!--c-->\n{AWS[4:]}</pre>",
        f"AKIA<pre> \n{AWS[4:]}</pre>",
        f"AKIA<div>\n{AWS[4:]}</div>",  # not one of the three
    ],
)
def test_a_line_feed_a_browser_keeps_still_splits_the_key(page):
    assert "aws_access_key_id" not in _shapes(page)


@pytest.mark.parametrize(
    "page, marked",
    [
        ("<pre>\nx", "<pre>M" + "x"),
        ("<PRE\n>\nx", "<PRE\n>Mx"),
        ("<textarea>\r\nx", "<textarea>Mx"),
        ("<listing>\rx", "<listing>Mx"),
        ("<listing>&#10;x", "<listing>Mx"),
        ("<pre>&#x000a;x", "<pre>Mx"),
        ("<pre>&NewLine;x", "<pre>Mx"),
        (
            '<pre title=">">\nx',
            '<pre title=">">Mx',
        ),  # the `>` in a value is not the tag's end
        ("<pre>\n\nx", "<pre>M\nx"),  # one only
        ("<pre>\nx<pre>\ny", "<pre>Mx<pre>My"),
        ("<pre ", None),  # no `>`: nothing follows if it is a tag
        ("<pre a='x\n", None),
        ("<pre>x\n", None),
        ("<pre><code>\nx", None),
        ("<pre>&#100;x", None),  # `d`
        ("<pre>&lt;x", None),
        ("<prefix>\nx", None),
        ("<p>\nx", None),
        ("", None),
    ],
)
def test_a_line_feed_after_the_start_tag_of_a_pre_a_listing_or_a_textarea_is_marked(
    page, marked
):
    want = marked.replace("M", scan._DROPPED_LF) if marked else None
    assert scan._marked_newlines(page, None) == want


def test_a_page_of_tags_that_run_over_each_other_is_refused_at_once():
    # a quote opened in each tag and closed in the next: every try reads on to the end
    page = "<pre a='" * 40_000 + "'>x"
    start = time.perf_counter()
    with pytest.raises(scan.ScanTooComplex):
        scan._marked_newlines(page, None)
    assert time.perf_counter() - start < 5.0


def test_a_page_of_start_tags_with_no_line_feed_after_them_is_not_read_at_length():
    page = "<pre>x</pre>" * 40_000
    start = time.perf_counter()
    assert scan._marked_newlines(page, None) is None
    assert time.perf_counter() - start < 5.0


def test_a_page_with_a_pre_and_its_line_feed_is_read_a_second_time_without_it():
    views = [view for view, _, _ in scan._views("<p>a</p><pre>\nb</pre>")]
    assert any("a\nb" in view or "ab" in view for view in views)
    assert not any(scan._DROPPED_LF in view for view in views)
    assert any(
        "<pre>\nb</pre>" in view for view in views
    )  # the raw view is the first's
    assert (
        sum("ab" in view for view in views) >= 1
    )  # `a` and `b` joined: the line feed is gone


def test_the_lines_of_a_finding_after_a_dropped_line_feed_are_the_pages():
    page = f"a\n<pre>\nb</pre>\n<pre>\nc</pre>\nAKIA<pre\n>\n{AWS[4:]}</pre>\n{AWS}"
    lines = {f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"}
    assert lines == {6, 9}, lines
    lines = {f.line for f in scan._scan(f"x\n<pre>\nA{AWS}", None)}
    assert lines == {3}


def test_a_dropped_line_feed_and_a_tag_s_line_feed_are_both_left_out_of_a_reading():
    page = f"AKIA<b\n><pre>\n{AWS[4:]}</pre>"
    _found(page)
    assert {f.line for f in scan._scan(page, None)} == {1}


def test_a_key_split_by_cdata_in_an_integration_point_is_found_only_when_it_is_read_both_ways(
    monkeypatch,
):
    page = CDATA_PAGES["mtext in a table, with a row"]
    _found(page)
    # without the reading as a bogus comment the section reads it as text: `AKIAx`, then the key
    monkeypatch.setattr(scan, "_FOREIGN_START", scan.re.compile("(?!)"))
    assert "aws_access_key_id" not in _shapes(page)


def test_the_cdata_readings_are_two_parses_and_count_twice_against_the_input_cap(
    monkeypatch,
):
    page = CDATA_PAGES["mtext"]
    monkeypatch.setattr(scan, "EXACT_INPUT_MAX", len(page) * 2 - 1)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)


def test_the_text_of_a_page_that_keeps_a_tag_s_line_feed_has_the_line_of_the_page():
    # the key is on line 4 of the page; the view that leaves the tags' line feeds out has fewer
    # lines before it, and says 4 all the same: one finding, on one line
    page = f"a\n<b\n>\nAKIA<b\n>{AWS[4:]}"
    lines = {f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"}
    assert lines == {4}
    page = f'x\n<p\n>\n<noscript></noscript>\nAKIA<b title="q\nr">{AWS[4:]}'
    lines = {f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"}
    assert lines == {5}


@pytest.mark.parametrize(
    "full, joined, removed",
    [
        ("ab\ncd", "abcd", [2]),
        ("ab\ncd\nef", "ab\ncdef", [5]),
        ("a\n\nb", "a\nb", [2]),
        ("a\nb\n", "ab", [1, 2]),
        ("\n\nab", "ab", [0, 0]),
        ("ab", "ab", []),
        ("a\nb", "a\nb", []),
    ],
)
def test_the_line_feeds_a_joined_reading_lacks_are_found(full, joined, removed):
    assert scan._removed_line_feeds(full, joined) == removed


@pytest.mark.parametrize(
    "full, joined", [("abc", "abd"), ("ab", "a\nb"), ("a\nb", "ac")]
)
def test_a_reading_that_is_not_the_other_less_line_feeds_has_no_map(full, joined):
    assert scan._removed_line_feeds(full, joined) is None


def test_the_lines_of_a_joined_reading_count_the_line_feeds_taken_out():
    lines = scan._JoinedLines(scan.csp.Lines("abcdef"), [2, 4])
    assert [lines.of(offset) for offset in (0, 1, 2, 3, 4, 5)] == [
        1,
        1,
        2,
        2,
        3,
        3,
    ]


def test_a_large_pretty_printed_page_is_read_well_inside_the_cpu_limit():
    # runcove-0cn27.306: the readings a dropped line feed and a tag's line feeds add must not cost
    # a page of ordinary markup (a tag over two lines, a `<pre>` with its first line feed, a
    # `<title>`) more than about twice what it cost before (the dropped line feed makes a second reading): 8 MiB took 2.8 s
    # then, 6.8 s now, and the limit is 10 s; 4 MiB, half the work, stays under 6 s
    unit = (
        '<div\n  class="row">\n  <p>Some text here about the build, nothing secret.</p>\n</div>\n'
        "<pre>\nmake all\n</pre>\n"
    )
    page = "<!doctype html><title>t</title>\n" + unit * ((4 * 1024 * 1024) // len(unit))
    started = time.thread_time()
    assert scan._scan(page, None) == []
    assert time.thread_time() - started < 6


def test_a_page_of_tag_line_feeds_is_read_or_stopped_at_the_clock():
    # `_removed_line_feeds` searched for the next line feed of each string at every turn: 8 MiB of
    # `<b\n>x` took 54 s past a 10 s limit
    page = "<b\n>x" * (4 * 1024 * 1024 // 5)
    started = time.thread_time()
    try:
        scan._scan(page, scan._Deadline(10.0, 300.0))
    except scan.ScanTooComplex:
        pass
    assert time.thread_time() - started < 12


def test_a_page_of_svg_with_a_cdata_style_is_not_refused_for_its_size():
    # the CDATA reading is made only where the first parse met a CDATA opener in an integration
    # point: a 600 KiB page with a CDATA style in an svg was refused for its two readings
    unit = "<svg><style><![CDATA[a{b:c}]]></style><path d='M0 0'/></svg>\n"
    page = unit * ((600 * 1024) // len(unit))
    assert scan._scan(page, None) == []


@pytest.mark.parametrize("end", ["\f", "\v", "\x1c", "\x1d", "\x1e", "\x85", "\u2028"])
@pytest.mark.parametrize(
    "piece", ["x%sy", "%s", "<i title='q%sr'>z</i>", "<!--%s-->", "<b>x</b>%s &amp; y"]
)
def test_the_exact_path_counts_every_line_end_the_raw_view_has(piece, end):
    page = f"<p>x</p>\n{piece % end}\n{UNDECIDED}"
    line = page[: page.index(AWS)].count("\n") + 2
    lines = {f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"}
    assert lines == {line}


@pytest.mark.parametrize("end", ["\f", "\v", "\u2028"])
def test_a_key_right_after_such_a_line_end_in_one_piece_of_text_is_on_its_own_line(end):
    page = (
        f"<noscript></noscript><table>a{end}b{end}{AWS[:4]}<b\n>{AWS[4:]}</b></table>"
    )
    found = [f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"]
    assert found and set(found) <= {3, 4}, found


@pytest.mark.parametrize("end", ["\f", "\v", "\x85", "\u2028"])
def test_a_key_a_table_joins_after_such_line_ends_is_found_on_too_early_a_line(end):
    """A named limit (`scan`'s NAMED LIMITS): never a miss, only the wrong line. If this fails
    because the line is now right (3), take the limit out."""
    joined = f"<table>{AWS[:4]}<tr><td>x</td></tr>{AWS[4:]}</table>"

    def lines(page):
        found = scan._scan(page, None)
        return [f.line for f in found if f.shape == "aws_access_key_id"]

    assert lines(f"a{end}{end}{joined}") == [1]
    assert lines(f"a\n\n{joined}") == [3]  # line feeds are counted
    # A key the source holds whole has its own line as well.
    whole = f"<table><tr><td>x</td></tr>w</table>a{end}{end}{AWS}"
    assert lines(whole) == [1, 3]


def test_a_form_feed_inside_a_header_is_still_a_space_to_the_exact_path():
    header = "-----BEGIN RSA PRIV" + "ATE KEY-----"
    page = "a\fb\n" + UNDECIDED.replace(AWS, header.replace("BEGIN RSA", "BEGIN\fRSA"))
    views = [v for v, _, _ in scan._exact_views(page, scan._markup_view(page), None)]
    assert any(header in view for view in views)
    assert not any("\x01" in view for view in views)


def test_a_reference_to_the_marker_is_not_taken_for_a_line_end():
    page = f"a\fb\n{UNDECIDED}<p>{AWS[:4]}&#1;{AWS[4:]}</p>"
    views = [v for v, _, _ in scan._exact_views(page, scan._markup_view(page), None)]
    assert all(view.count(AWS) <= 1 for view in views)


def test_the_second_html_reading_uses_a_marker_the_page_does_not_hold():
    # the page's own U+0001 is not a line feed to that reading: it stays where it was
    page = f"<svg><title>a\x01b</title></svg><b\n>c\n{UNDECIDED}"
    pages = [page, page.replace("<svg>", "<noscript></noscript><svg>")]
    for text in pages:
        for view, _, _ in scan._views(text, None):
            assert "a\nb" not in view


@pytest.mark.parametrize(
    "page, line",
    [
        (f"\n{AWS}</td>\x85x<table><tr><td>&#1;", 2),
        (f"x&#10;<b\f>y <i>{AWS}\n{UNDECIDED.replace(AWS, '')}", 2),
    ],
)
def test_a_reference_beside_another_line_end_does_not_move_a_finding(page, line):
    found = [f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"]
    assert found == [line]


@pytest.mark.parametrize(
    "page",
    [
        f"<svg><title><![CDATA[{AWS}\f\f]]></title></svg>",
        f"<table>x</table><svg><text><![CDATA[{AWS} a\u2028b\u2028c]]></text></svg>",
        f"<svg><style><![CDATA[/* {AWS} */\n\f.a{{}}]]></style></svg><noscript></noscript>",
        *(
            f"<table>x</table>{'q' * n}{tag}r {AWS} \f\f\f\f"
            for tag in ("<!DOCx>", "<!-x>", "<![CDAx>")
            for n in range(10212, 10226)
        ),
    ],
)
def test_line_ends_after_a_key_do_not_move_it_where_html5lib_read_past_the_text(page):
    found = [f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"]
    assert found == [1]


def test_a_form_feed_written_as_a_reference_beside_a_real_one_is_not_taken_for_it():
    page = f"a\f&#12;b <i>{AWS}</i>\n{UNDECIDED.replace(AWS, '')}"
    found = [f.line for f in scan._scan(page, None) if f.shape == "aws_access_key_id"]
    assert found == [2]


def test_the_cpu_clock_while_the_line_ends_are_listed_is_too_complex(monkeypatch):
    def late(*_):
        raise scan.ScanCpuTimeout

    monkeypatch.setattr(scan, "_OtherLineEnds", late)
    with pytest.raises(scan.ScanTooComplex):
        scan._scan("a\fb\n" + UNDECIDED, None)
