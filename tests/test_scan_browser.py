"""The per-element reading of a page (`scan._detag_browser`): a header or key hidden from every
whole-page view by markup a browser removes, where the browser's tokenizer state changes with the
element it is in (raw text in HTML but not in svg, CDATA a section only in foreign content,
integration points, breakouts, a script's escaped states, a select, a noscript)."""

import importlib.util
import random
import sys
from pathlib import Path

import pytest

from ream import scan

AWS = "AKIA" + "IOSFODNN7EXAMPLE"
H1, H2 = "-----BEGIN RSA ", "PRIVATE KEY-----"
HEADER = {"private_key_header", "rsa_private_key_header"}


def _shapes(page: str) -> set[str]:
    return {f.shape for f in scan._scan(page, None)}


def _hidden_header(page: str) -> None:
    assert HEADER <= _shapes(page), page


def _hidden_aws(page: str) -> None:
    assert "aws_access_key_id" in _shapes(page), page


# 1. a style in the body, then an xmp inside svg
def test_style_in_the_body_then_xmp_inside_svg():
    _hidden_header(H1 + '<style><i x="</style><svg><xmp><g x="</xmp>">' + H2 + '">')
    _hidden_aws('AKIA<style><i x="</style><svg><xmp><g x="</xmp>">IOSFODNN7EXAMPLE">')


# 2. CDATA read as a bogus comment, plus style / title / textarea
@pytest.mark.parametrize("element", ["style", "title", "textarea"])
def test_cdata_as_a_bogus_comment_then_a_raw_text_element(element):
    _hidden_header(f'<![CDATA[>{H1}<i x=">"><{element}><i x="]]></{element}>{H2}">')
    _hidden_aws(
        f'<![CDATA[>AKIA<i x=">"><{element}><i x="]]></{element}>IOSFODNN7EXAMPLE">'
    )


# 3. CDATA read as a section inside svg, plus xmp / style
@pytest.mark.parametrize("element", ["xmp", "style"])
def test_cdata_section_inside_svg_then_a_non_raw_element(element):
    _hidden_header(
        f'<svg><text><![CDATA[{H1}]]><{element}><g x="</{element}>">{H2}</g></{element}></text></svg>'
    )


# 4. attribute values: inside svg style, select xmp, CDATA in the body
@pytest.mark.parametrize(
    "page",
    [
        '<svg><style><a title="AKIA&#73;OSFODNN7EXAMPLE">x</a>',
        '<select><xmp></select><a title="AKIA&#73;OSFODNN7EXAMPLE">x</a>',
        '<![CDATA[><a title="AKIA&#73;OSFODNN7EXAMPLE">x</a>]]>',
    ],
)
def test_attribute_values_the_browser_reads(page):
    _hidden_aws(page)


def test_a_header_in_an_attribute_inside_svg_style():
    _hidden_header('<svg><style><a title="-----BEGIN RSA PRIVATE&#32;KEY-----">x</a>')


# 5. what only the old rule read, with an invisible character the six did not know
def test_old_rule_with_an_invisible_character_outside_the_six():
    _hidden_aws('<![CDATA[>AKIA<style><i x="]]></style>⁢IOSFODNN7EXAMPLE">')
    _hidden_header(f'<![CDATA[>{H1}<style><i x="]]></style>‎PRIVATE KEY-----">')
    _hidden_aws("</title></AKIA</b>⁢IOSFODNN7EXAMPLE'<!</AKIA</title>")


# 6. integration points
@pytest.mark.parametrize(
    "opener, closer",
    [
        ("<svg><foreignObject>", "</foreignObject></svg>"),
        ("<svg><desc>", "</desc></svg>"),
        ("<math><mi>", "</mi></math>"),
        ('<math><annotation-xml encoding="text/html">', "</annotation-xml></math>"),
    ],
)
def test_html_is_read_inside_an_integration_point(opener, closer):
    # a style is raw text there, so the quote in it hides nothing
    _hidden_header(f'{opener}<style><i x="</style>{H1}{H2}{closer}')
    _hidden_header(f'{opener}<style><i x="</style>{H1}<b>{H2}"></b>{closer}')


def test_math_svg_foreignobject_is_not_an_integration_point():
    # `<math><svg>` is MathML: its foreignObject is not one, so a style in it is not raw text
    page = f'<math><svg><foreignObject><style><g x="</style>">{H1}{H2}'
    _hidden_header(page)


# 7. breakouts
@pytest.mark.parametrize(
    "breakout", ["<p>", "<font color=red>", "</p>", "<div>", "</br>"]
)
def test_a_breakout_leaves_foreign_content(breakout):
    # after it a style is raw text again, and the quote in it hides nothing
    _hidden_header(f'<svg>{breakout}<style><i x="</style>{H1}{H2}')


# 8. CDATA directly inside foreignObject versus in a div within it
def test_cdata_directly_in_foreignobject_and_in_a_div_in_it():
    _hidden_header(f"<svg><foreignObject><![CDATA[{H1}]]>{H2}")
    _hidden_header(f'<svg><foreignObject><div><![CDATA[>{H1}<i x="]]>{H2}">')


# 9. script double-escaping
def test_script_double_escaping():
    _hidden_aws(f"<script><!--<script></script><!--</script>{AWS}<!---->")
    _hidden_aws(f"<script><!--<script></script>-->x</script>{AWS}")


def test_script_end_states():
    assert scan._script_end("a</script>b", 0) == 1
    assert (
        scan._script_end("<!--</script>x", 0) == 4
    )  # the end tag ends an escaped script
    assert scan._script_end("<!--<script></script></script>x", 0) == 21
    assert scan._script_end("<!-->a</script>", 0) == 6  # `<!-->` does not escape
    assert scan._script_end("<!--<script></script>-->a</script>", 0) == 25
    assert scan._script_end("no end", 0) == 6


# 10. noscript with scripting off, and the legacy select
def test_noscript_with_scripting_off():
    # scripting on: raw text; off: markup, so the quote opens a value
    _hidden_aws(f'<noscript><x a="</noscript><!--"></x></noscript>{AWS}<!---->')


def test_legacy_select_ignores_every_tag_in_it():
    _hidden_aws(f'<select><xmp><x a="</xmp><!--"></select>{AWS}<!---->')


# 11. the depth cap
def test_past_the_foreign_depth_cap_the_scan_times_out():
    page = "<svg>" + "<g>" * (scan._MAX_FOREIGN_DEPTH + 10)
    with pytest.raises(scan.ScanTimeout):
        scan._scan(page, None)
    ok = "<svg>" + "<g>" * (scan._MAX_FOREIGN_DEPTH - 10) + AWS
    assert "aws_access_key_id" in _shapes(ok)


# 12. honest pages give what they gave
HONEST = [
    '<svg viewBox="0 0 9 9"><style>.a{fill:red}</style><g class="a"><text>chart</text></g></svg>',
    "<script>if (a<!--b) { x = 1 }</script><p>hello</p>",
    "<script>var s = '<!--'; </script><p>text</p>",
    "<math><mi>x</mi><mo>=</mo><mn>2</mn></math><p>done</p>",
    "<select><option>a</option><option>b</option></select>",
    "<noscript><p>enable scripts</p></noscript><p>body</p>",
]


@pytest.mark.parametrize("page", HONEST)
def test_an_honest_page_has_no_findings(page):
    assert scan._scan(page, None) == []


def test_an_honest_page_with_a_key_has_the_same_findings():
    for page in HONEST:
        with_key = page + f"<p>{AWS}</p>"
        assert [f.shape for f in scan._scan(with_key, None)] == ["aws_access_key_id"]


def test_the_browser_reading_keeps_the_newlines_of_what_it_removes():
    page = f'<svg>\n<style>\n<i x="</style>\n</svg>\nconst k = "{AWS}"'
    (finding,) = [f for f in scan._scan(page, None) if f.shape == "aws_access_key_id"]
    assert finding.line == 5


def test_no_browser_reading_without_a_trigger():
    views = [v for v, _, _ in scan._views("<p>plain</p> <b>x</b>")]
    plain = scan._detag("<p>plain</p> <b>x</b>")
    assert plain.strip() == "plain x"
    assert len(views) <= 4


# the superset property: whatever an earlier commit found on a page, the scanner still finds
_REFERENCE = Path(__file__).parent / "scan_reference"


def _reference(sha: str):
    name = f"scan_reference_{sha}"
    if name in sys.modules:
        return sys.modules[name]
    source = (_REFERENCE / f"scan_{sha}.py.txt").read_text(encoding="utf-8")
    spec = importlib.util.spec_from_loader(name, loader=None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    exec(  # noqa: S102 -- frozen, repo-owned reference source
        compile(source, str(_REFERENCE / f"scan_{sha}.py.txt"), "exec"), module.__dict__
    )
    return module


_TOKENS = [
    "<b>", "</b>", "<!--", "-->", "<script>", "</script>", "<style>", "</style>",
    "<xmp>", "</xmp>", "<title>", "</title>", "<svg>", "</svg>", "<math>", "</math>",
    "<select>", "</select>", "<foreignObject>", "</foreignObject>", "<mi>", "</mi>",
    '<annotation-xml encoding="text/html">', "</annotation-xml>", "<noscript>",
    "</noscript>", "<p>", "</p>", "<font color=x>", "<textarea>", "</textarea>",
    "<![CDATA[", "]]>", '<g x="', '<i x="', '"', "'", "=", ">", "<", "</", "<!",
    "&amp;", "&shy;", "⁢", "‎", "-----BEGIN RSA ", "PRIVATE KEY-----",
    "AKIA", "IOSFODNN7EXAMPLE", "x", " ", "\n",
]  # fmt: skip
CORPUS_SIZE = 5000


def test_the_scanner_finds_whatever_an_earlier_commit_found():
    refs = [_reference(sha) for sha in ("51f8d54", "de73fb1", "11bd072")]
    rnd = random.Random(276)
    missed = []
    for _ in range(CORPUS_SIZE):
        page = "".join(rnd.choice(_TOKENS) for _ in range(rnd.randint(1, 14)))
        now = _shapes(page)
        for ref in refs:
            before = {f.shape for f in ref._scan(page, None)}
            if not before <= now:
                missed.append((page, sorted(before - now)))
    assert not missed, missed[:5]


# the differential test: what html5lib shows as text or as an attribute value is found
html5lib = pytest.importorskip("html5lib")
_HIDE = {"script", "style", "title", "textarea", "head", "template", "iframe", "noembed",
         "noframes", "xmp", "select", "noscript"}  # fmt: skip
_PIECES = ["<svg>", "<math>", "<style>", "</style>", "<xmp>", "<![CDATA[", "]]>", "<g x=\"",
           "</xmp>", "<foreignObject>", "<p>", "<title>", "</title>", "<select>", "<textarea>",
           "</textarea>", '">', "<i>", "</i>", "<!--", "-->", H1, H2, "AKIA", "IOSFODNN7EXAMPLE",
           "<a title=\"", "&#73;"]  # fmt: skip


def _dom_strings(page: str) -> str:
    parsed = html5lib.HTMLParser(namespaceHTMLElements=False).parse(page)
    out: list[str] = []

    def walk(node) -> None:
        tag = node.tag.split("}")[-1] if isinstance(node.tag, str) else None
        if tag is None or tag in _HIDE:
            out.append(node.tail or "")
            return
        out.append(node.text or "")
        out.extend(node.attrib.values())
        out.append("\x1f")
        for child in node:
            walk(child)
        out.append(node.tail or "")

    body = parsed.find("body")
    if body is not None:
        walk(body)
    return "".join(out)


def test_what_html5lib_shows_is_found():
    rnd = random.Random(277)
    missed = []
    for _ in range(1500):
        page = "".join(rnd.choice(_PIECES) for _ in range(rnd.randint(2, 12)))
        shown = _dom_strings(page)
        found = _shapes(page)
        if "AKIAIOSFODNN7EXAMPLE" in shown and "aws_access_key_id" not in found:
            missed.append(page)
        if "-----BEGIN RSA PRIVATE KEY-----" in shown and not HEADER <= found:
            missed.append(page)
    assert not missed, missed[:5]


@pytest.mark.parametrize(
    "tag, closing",
    [
        ('<g x="a"/>', True),
        ("<g x='a'/>", True),
        ('<g x=a"/>', False),  # the `/` ends an unquoted value: the element stays open
        ("<g x=a'/>", False),
        ("<g x=a/>", False),
        ('<g x=a "b"/>', True),
        ("<g/>", True),
        ("<g />", True),
        ("<g x>", False),
    ],
)
def test_self_closing_only_when_the_slash_is_not_part_of_a_value(tag, closing):
    assert scan._self_closing(tag) is closing


def test_an_unquoted_value_ending_in_a_quote_and_slash_leaves_the_element_open():
    # `<g x=a"/>` opens a g in svg; the style inside it is still foreign, so not raw text
    page = f'<svg><g x=a"/><style><i x="</style>{H1}{H2}'
    _hidden_header(page)


_VARIANT_TOKENS = [
    "<svg>", "</svg>", "<math>", "</math>", "<g>", "</g>", "<select>", "</select>",
    "<option>", "<noscript>", "</noscript>", "<NoScript>", "<div>", "</div>", "<p>",
    "</p>", "<foreignObject>", "</foreignObject>", "<script>", "</script>", "<style>",
    "</style>", "<!--", "-->", "<![CDATA[", "]]>", '<b a="x">', "text ", "\n",
    "<font color=1>", "<input>", "<textarea>", "</textarea>", "<template>",
    "<plaintext>", "<br>", "</br>", "<mi>", "</mi>", "<title>", "</title>", "&amp;", "<",
    ">", '<annotation-xml encoding="text/html">', "</annotation-xml>", "<desc>",
]  # fmt: skip


def test_a_reading_that_takes_the_main_ones_output_equals_the_full_reading():
    """The readings with the other settings take the first one's output where the two are in
    the state of nothing open at the same tag end (`_GroundMarks`): the same string as reading
    the whole page, for random pages built of the tokens that change the state."""
    rng = random.Random(276)
    for _ in range(1500):
        page = "".join(rng.choice(_VARIANT_TOKENS) for _ in range(rng.randint(1, 60)))
        markup = scan._markup_view(page)

        def read(page=page, markup=markup, **kwargs):
            values = scan._AttributeValues(len(page))
            return scan._detag_browser(page, markup, values, None, **kwargs)

        marks = scan._GroundMarks()
        assert read(marks=marks) == read()
        for scripting, legacy in ((False, False), (False, True), (True, True)):
            full = read(scripting=scripting, legacy_select=legacy)
            taken = read(scripting=scripting, legacy_select=legacy, base=marks)
            assert taken == full, (page, scripting, legacy)
