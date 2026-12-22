"""The one-pass HTML reading with its three-mode classifier (`scan._detag_html`).

It reads a page by HTML rules and says whether the tree builder can change how the page is
tokenized (`needs_exact`) or provably cannot. Held here:
  - where it says the tree does not matter, its text equals the text of html5lib's character
    tokens (5,000 seeded adversarial pages, no `&`);
  - a unit row for every rule that takes an island of foreign content, or a select, out of
    what it can prove (and a control for each that leaves it in);
  - for every context that changes tokenizing, a page that splits a fake key across it is found
    or the page is refused (`scan.ScanBusy`), never passed."""

import random
import re

import pytest

from ream import scan
from ream.scanslots import ScanBusy

AWS = "AKIA" + "IOSFODNN7EXAMPLE"
H1, H2 = "-----BEGIN RSA ", "PRIVATE KEY-----"
_K = "AKIA<!-- c -->" + "IOSFODNN7EXAMPLE"
# something after the page's first part that only a real parse could place: a style whose content
# holds a `<` that is not its end tag. Read as HTML it is a raw-text element holding `<b x="`;
# if the page is in foreign content or a select, it is a tag.
HAZARD = '<style>a<b x="</style>'


def _read(page: str, scripting: bool = True) -> tuple[str, bool]:
    views, needs_exact = scan._detag_html(page, page, None, None, scripting=scripting)
    return views[0], needs_exact


def _needs_exact(page: str, scripting: bool = True) -> bool:
    return _read(page, scripting)[1]


# ---- the generator and the oracle ------------------------------------------------------------

_TOKENS = [
    "<svg>", "</svg>", "<math>", "</math>", "<g>", "</g>", "<style>", "</style>",
    "<title>", "</title>", "<textarea>", "</textarea>", "<script>", "</script>",
    "<!--", "-->", "<![CDATA[", "]]>", "<select>", "</select>", "<noscript>",
    "</noscript>", "<xmp>", "</xmp>", "<plaintext>", "<iframe>", "</iframe>",
    "<noembed>", "<noframes>", "</noframes>", "<frameset>", "<p>", "</p>", "<br>",
    "</br>", "<font>", "<desc>", "</desc>", "<foreignObject>", "</foreignObject>",
    "<template>", "</template>", "<div>", "</div>", "<span a='x'>", "<b ", "<", "</",
    ">", "abc", "KEY", "\n", " ", '"', "'", "<!-->", "<?x>", "<table>", "<tr>",
    "<td>", "<a/>", "<svg/>", "<style/>", "<mi>", "<annotation-xml>", "<a b=", "<!x>",
    "<script ", "--", "-", "</ ", "=", "/", "<option>", "</option>", "<optgroup>", "<input>",
]  # fmt: skip


def _page(rng: random.Random) -> str:
    return "".join(rng.choice(_TOKENS) for _ in range(rng.randint(2, 14)))


@pytest.fixture
def html5lib_text(monkeypatch):
    """A function from a page and the scripting flag to the text of html5lib's character
    tokens, newlines removed (the view keeps those of what it deletes), or None where html5lib
    gives up on the page (an AssertionError of its own)."""
    html5lib = pytest.importorskip("html5lib")
    from html5lib import _tokenizer
    from html5lib.constants import tokenTypes

    seen: list[str] = []
    original = _tokenizer.HTMLTokenizer.__iter__

    def recording(self):
        for token in original(self):
            if token["type"] in (
                tokenTypes["Characters"],
                tokenTypes["SpaceCharacters"],
            ):
                seen.append(token["data"])
            yield token

    monkeypatch.setattr(_tokenizer.HTMLTokenizer, "__iter__", recording)

    def text_of(page: str, scripting: bool) -> str | None:
        seen.clear()
        try:
            html5lib.HTMLParser().parse(page, scripting=scripting)
        except AssertionError:
            return None
        return "".join("".join(seen).split("\n"))

    return text_of


def test_independent_reading_equals_html5lib_tokens(html5lib_text):
    rng = random.Random(2754)
    classified = 0
    for _ in range(5000):
        page = _page(rng)
        assert "&" not in page
        for scripting in (True, False):
            view, needs_exact = _read(page, scripting)
            if needs_exact:
                assert view == ""
                continue
            want = html5lib_text(page, scripting)
            if want is None:
                continue
            classified += 1
            assert "".join(view.split("\n")) == want, (page, scripting)
    # not vacuous: most of what the generator makes is classified, not sent to the exact path
    assert classified > 5000


# ---- the island-breaking rules ---------------------------------------------------------------

_CLOSED = [
    "<svg></svg>",
    "<svg><g><path d='1'></path><g/></g></svg>",
    "<math><mrow><mfrac></mfrac></mrow></math>",
    "<svg><svg><g></g></svg></svg>",
    "<svg/>",
    "<svg><G></g></SVG>",
]


@pytest.mark.parametrize("island", _CLOSED)
def test_an_island_that_breaks_no_rule_closes_and_leaves_html_state(island):
    # after it the page is HTML again: the hazard is a raw-text element, read exactly
    assert not _needs_exact(island + HAZARD)
    view = _read(island + "x" + HAZARD)[0]
    assert view == 'xa<b x="'


_BREAKERS = {
    "raw text: script": "<svg><script>",
    "raw text: style": "<svg><style>",
    "raw text: textarea": "<math><textarea>",
    "raw text: title": "<svg><title>",
    "raw text: xmp": "<svg><xmp>",
    "raw text: iframe": "<svg><iframe>",
    "raw text: noembed": "<svg><noembed>",
    "raw text: noframes": "<svg><noframes>",
    "raw text: noscript": "<svg><noscript>",
    "raw text: plaintext": "<svg><plaintext>",
    "integration point: foreignObject": "<svg><foreignObject>",
    "integration point: desc": "<svg><desc>",
    "integration point: annotation-xml": "<math><annotation-xml>",
    "integration point: mi": "<math><mi>",
    "integration point: mo": "<math><mo>",
    "integration point: mn": "<math><mn>",
    "integration point: ms": "<math><ms>",
    "integration point: mtext": "<math><mtext>",
    "breakout: p": "<svg><p>",
    "breakout: div": "<svg><div>",
    "breakout: span": "<svg><span>",
    "breakout: table": "<svg><table>",
    "breakout: h1": "<svg><h1>",
    "breakout: br": "<svg><br>",
    "breakout: img": "<svg><img>",
    "breakout: head": "<svg><head>",
    "any font": "<svg><font>",
    "select": "<svg><select>",
    "frameset": "<svg><frameset>",
    "an end tag matching no open element": "<svg><g></p></g>",
    "</br>": "<svg></br>",
    "</p>": "<svg></p>",
    "an end tag for an element already closed": "<svg><g></g></g>",
    "an HTML end tag": "<svg></div>",
}


@pytest.mark.parametrize("opening", _BREAKERS.values(), ids=list(_BREAKERS))
def test_each_island_breaking_rule_sends_what_follows_to_the_exact_path(opening):
    # the island is closed straight after, so only the rule (not an open island) is why
    closer = "</svg>" if "<svg>" in opening else "</math>"
    assert _needs_exact(opening + closer + HAZARD)


def test_cdata_in_an_island_is_never_benign():
    assert _needs_exact("<svg><![CDATA[x]]></svg>")
    assert _needs_exact("<svg><g><![CDATA[x]]></g></svg>")


def test_cdata_in_html_is_a_bogus_comment_and_needs_nothing():
    view, needs_exact = _read("a<![CDATA[x>b<c>]]>d")
    assert not needs_exact
    assert view == "ab]]>d"


# ---- the dependent mode, benign and not ------------------------------------------------------

_RAW_TEXT_NAMES = [
    "script", "style", "textarea", "title", "xmp", "iframe", "noembed", "noframes",
    "noscript", "plaintext",
]  # fmt: skip


@pytest.mark.parametrize("name", _RAW_TEXT_NAMES)
def test_a_raw_text_start_tag_after_the_island_broke_is_benign_only_without_a_lt(name):
    closing = "" if name == "plaintext" else f"</{name}>"
    base = "<svg><desc></svg>"
    assert not _needs_exact(f"{base}<{name}>abc{closing}tail")
    assert _needs_exact(f"{base}<{name}>a<b>c{closing}")
    assert _needs_exact(f"{base}<{name}>abc<!--{closing}")
    assert _needs_exact(f"{base}<{name}>abc<![CDATA[{closing}")


def test_benign_end_tag_must_be_this_elements_own():
    base = "<select>"
    assert _needs_exact(f"{base}<style>a</title>b</style>")
    assert not _needs_exact(f"{base}<style>a</STYLE >b")
    assert not _needs_exact(f"{base}<style>a</style/>b")
    assert _needs_exact(f"{base}<style>a</styles>b</style>")


def test_noscript_is_a_decision_only_when_scripts_run():
    page = "<select><noscript>a<b>c</noscript>"
    assert _needs_exact(page, scripting=True)
    assert not _needs_exact(page, scripting=False)


# ---- the select region (and the frameset the tree ignores raw text in) ----------------------


def test_a_select_is_dependent_to_the_end_of_the_page():
    assert _needs_exact("<select>" + HAZARD)
    assert _needs_exact("<SELECT>" + HAZARD)
    assert _needs_exact("<select><option>a</option>" + HAZARD)
    assert not _needs_exact("<select><option>a</option></select><style>ab</style>")


# ---- the select reading: HTML state again at a provable `</select>` ---------------------------


@pytest.mark.parametrize(
    "page",
    [
        "<select></select>" + HAZARD,
        "<p><select><option>a</option></select><i>" + HAZARD,
        "<SELECT A='1'><OPTGROUP label=x><Option value=1>a</option></optgroup></SELECT >"
        + HAZARD,
        "<select><!-- c --><option>a</select>" + HAZARD,
        "<select></select><x><select><option></select>" + HAZARD,
        "<table><tr><td><select><option>a</select></td></tr></table>" + HAZARD,
    ],
)
def test_a_provably_closed_select_leaves_html_state(page):
    assert not _needs_exact(page)


@pytest.mark.parametrize(
    "page",
    [
        "<select><option>a</option>" + HAZARD,  # never closed
        "<select><!--</select>-->" + HAZARD,  # the close is in a comment
        '<select><option title="</select>">' + HAZARD,  # in an attribute
        "<select><script></select></script>" + HAZARD,  # in a script
        "<select><textarea></select></textarea>" + HAZARD,  # a textarea: not a child
        "<select><select></select>" + HAZARD,  # nested
        "<select><input></select>" + HAZARD,  # closes the select in a legacy parse
        "<select><keygen></select>" + HAZARD,
        "<select><div></div></select>" + HAZARD,  # customizable content
        "<select><option><b>a</b></option></select>" + HAZARD,
        "<select><button></button></select>" + HAZARD,
        "<select><hr></select>" + HAZARD,
        "<select><template></template></select>" + HAZARD,
        "<select><svg></svg></select>" + HAZARD,
        "<select><frameset></select>" + HAZARD,
        "<select></div></select>" + HAZARD,  # a stray end tag of another name
        "<select><![CDATA[x]]></select>" + HAZARD,
        "<template><select></select></template>" + HAZARD,  # a template before it
        "<template></template><p><select></select>" + HAZARD,
        "<svg><select></select></svg>" + HAZARD,  # in foreign content
        "<math><select></select></math>" + HAZARD,
        "<frameset><select></select>" + HAZARD,
        "<select></select><frameset>" + HAZARD,
        "<select><option>a</optionx></select>" + HAZARD,
    ],
)
def test_a_select_whose_close_is_not_provable_stays_dependent(page):
    assert _needs_exact(page)


def test_a_template_after_the_closed_select_changes_nothing():
    assert not _needs_exact("<select></select><template></template>" + HAZARD)


def test_a_key_after_a_closed_select_is_in_every_view_the_text_has():
    page = "<select><option>a</option></select>" + HAZARD + AWS
    views, needs_exact = scan._detag_html(page, page, None, None, scripting=True)
    assert not needs_exact
    assert all(AWS in v for v in views)


def test_a_dashboard_of_selects_and_a_big_inline_script_is_read_not_refused():
    """The shape of the pages that were refused: dropdowns, then one large script with `<`."""
    script = "<script>" + "for(var i=0;i<n;i++){a[i]=i<2?1:0}\n" * 40_000 + "</script>"
    page = (
        "<select><option>a</option></select><p>x</p>"
        "<select><optgroup><option>b</option></optgroup></select>" + script
    )
    assert len(page) > scan.EXACT_INPUT_MAX // 2
    assert not _needs_exact(page)
    assert scan._scan(page, None) == []
    keyed = page + "<p>" + AWS + "</p>"
    assert "aws_access_key_id" in {f.shape for f in scan._scan(keyed, None)}


def test_a_frameset_is_dependent_to_the_end_of_the_page():
    assert _needs_exact("<frameset>" + HAZARD)
    assert not _needs_exact("<frameset><style>ab</style>")


def test_cdata_after_a_select_is_never_benign():
    assert _needs_exact("<select><![CDATA[x]]>")


def test_a_page_with_nothing_foreign_has_exact_html_reading():
    assert not _needs_exact(HAZARD)
    assert not _needs_exact("<p>a</p><script>b<!--c<script>d</script>e-->f</script>g")


# ---- the view -------------------------------------------------------------------------------


def test_the_view_deletes_tags_and_comments_and_keeps_newlines_and_raw_text():
    page = 'a<b\nx="1\n2">b<!-- c\n -->d<title>e<f</title>g<script>if (a<b)</script>'
    view, needs_exact = _read(page)
    assert not needs_exact
    assert view == "a\n\n" + "b\nd" + "e<f" + "g" + "if (a<b)"


def test_what_never_closes_is_dropped_to_the_end():
    assert _read("a<b c='d")[0] == "a"
    assert _read("a<!-- b\nc")[0] == "a\n"
    assert _read("a<b>c</>d")[0] == "acd"


def test_a_script_ends_by_the_tokenizers_states():
    assert _read("<script><!--<script></script>x</script>y")[0] == (
        "<!--<script></script>x" + "y"
    )


def test_attribute_values_are_collected():
    values = scan._AttributeValues(100)
    page = '<a href="AKIA&#73;x">'
    scan._detag_html(page, page, values, None, scripting=True)
    assert values.count == 1


def test_the_clocks_are_read_on_a_page_of_many_tags():
    page = "<b>" * 20000
    with pytest.raises(scan.ScanTimeout):
        scan._detag_html(page, page, None, scan._Deadline(-1.0, -1.0), scripting=True)


# ---- the trigger, and the refusal -----------------------------------------------------------


@pytest.mark.parametrize(
    ("page", "needed"),
    [
        ("<p>plain</p><script>a<b</script>", False),
        ("<svg><path/></svg>", False),
        ("<svg><path/></svg><p>x</p>", False),
        ("<svg><title>t</title></svg>", True),
        ("<select><option>a</select><style>x</style>", True),
        ("<frameset><noframes>", True),
        ("<noscript>x</noscript>", True),
        ("<NOSCRIPT>x", True),
        ("<script>a</script><!-- b -->", True),
        ("<!-- b --><p>no script</p>", False),
        ("x<![CDATA[y]]>", True),
        ("<style>a</style><svg></svg>", False),
        ("<template><p>x</template>", False),
        (
            "<p>x<template><col><textarea></template>",
            True,
        ),  # 13.2.6.4.12 ignores the textarea
        ("<COL><TEMPLATE>", False),
    ],
)
def test_the_html_pass_runs_only_where_the_other_readings_cannot_decide(page, needed):
    assert scan._html_pass_needed(page) is needed


def test_a_page_the_classifier_cannot_decide_goes_to_the_exact_path():
    page = "<svg><desc></svg>" + HAZARD + AWS
    assert _needs_exact(page)
    assert "aws_access_key_id" in {f.shape for f in scan._scan(page, None)}


def test_a_page_the_classifier_can_decide_is_scanned():
    page = "<svg><g></g></svg><style>x</style>" + AWS
    assert "aws_access_key_id" in {f.shape for f in scan._scan(page, None)}


# ---- a fake key split across each context that changes tokenizing -------------------------
# (security condition 2). Each page, read by a conforming parser, has the key as text in order;
# it is found or the page is refused. The exact path (`tests/test_scan_exact.py`) finds what the one pass cannot decide.

_I = '<iframe srcdoc="-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----"></iframe>'
_SPLIT = {
    "textarea": "AKIA<textarea>IOS</textarea>FODNN7EXAMPLE",
    "title": "AKIA<title>IOS</title>FODNN7EXAMPLE",
    "xmp": "AKIA<xmp>IOS</xmp>FODNN7EXAMPLE",
    "plaintext": "<b>AKIA</b><plaintext>IOSFODNN7EXAMPLE",
    "iframe": "AKIA<iframe>IOS</iframe>FODNN7EXAMPLE",
    "noscript": "AKIA<noscript>IOS</noscript>FODNN7EXAMPLE",
    "template": "AKIA<template>IOS</template>FODNN7EXAMPLE",
    "svg style": "AKIA<svg><style>IOS</style></svg>FODNN7EXAMPLE",
    "svg style then html": "AKIA<svg><style>IOS</style></svg><style></style>FODNN7EXAMPLE",
    "math and CDATA": "AKIA<math><![CDATA[IOS]]>FODNN7</math>EXAMPLE",
    "CDATA as a bogus comment": "<![CDATA[>AKIA<i x='>'><textarea>IOS</textarea>FODNN7EXAMPLE",
    "style then xmp in svg": 'AKIA<style><i x="</style><svg><xmp><g x="</xmp>">IOSFODNN7EXAMPLE">',
    "iframe srcdoc split by a quoted-gt tag": "<iframe srcdoc='-----BEGIN RSA "
    '<b title=">"></b>PRIVATE KEY-----\'></iframe>',
    "iframe srcdoc split by an escaped tag": '<iframe srcdoc="-----BEGIN RSA &lt;b title=&quot;'
    '&gt;&quot;&gt;&lt;/b&gt;PRIVATE KEY-----"></iframe>',
    "iframe srcdoc split by a comment": "<iframe srcdoc='-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----'></iframe>",
    # an unquoted value ends only at a space or `>`: a quote inside it belongs to it
    "iframe srcdoc unquoted with a quote": '<iframe srcdoc=x"AKIA&lt;i&gt;&lt;/i&gt;IOSFODNN7EXAMPLE>',
    # a `srcdoc="` that is no attribute (a title's text, a paragraph) must not shadow the real one
    "iframe srcdoc after a fake in a quoted attribute": "<p title='srcdoc=\"'></p><iframe "
    'srcdoc="-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----"></iframe>',
    "iframe srcdoc after a fake in text, double decode": '<p>srcdoc="</p><iframe '
    "srcdoc='&amp;lt;!------BEGIN RSA <!-- a>b -->PRIVATE KEY-----'>",
    "colgroup with a template, then a key": "<noscript>x</noscript><table><colgroup><template>"
    "</template><col></colgroup><tr><td>1</td></tr></table>"
    "-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----",
    # a srcdoc is read from the markup, not from the view that rewrites spaces and dashes: a
    # no-break space, vertical tab, U+2028 or a look-alike dash in it is itself, as in a browser
    "iframe srcdoc with a no-break space": "<iframe srcdoc=\"-----BEGIN RSA <b\u00a0<x='>PRIVATE KEY-----'>\"></iframe>",
    "iframe srcdoc with a vertical tab": "<iframe srcdoc=\"-----BEGIN RSA <b\x0b<x='>PRIVATE KEY-----'>\"></iframe>",
    "iframe srcdoc with U+2028": "<iframe srcdoc=\"-----BEGIN RSA <b\u2028<x='>PRIVATE KEY-----'>\"></iframe>",
    "iframe srcdoc with look-alike dashes": '<iframe srcdoc="-----BEGIN RSA <!\u2010\u2010<a>PRIVATE KEY-----"></iframe>',
    # a real iframe the plain reading swallows in a textarea the browser ignores (13.2.6.4.12)
    "iframe srcdoc after an ignored textarea": "<p>x<template><col><textarea></template>"
    '<iframe srcdoc="-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----"></iframe></textarea>',
    # an iframe only one reading sees: the CDATA and the quote are read differently by each
    # real when scripts are off; the text view reads a noscript as raw text, the HTML-only view as tags
    "iframe srcdoc in a noscript": f"<noscript>{_I}",
    "iframe srcdoc A, in a CDATA the HTML pass reads": f"<![CDATA[x><title><x a='</title>{_I}'> ]]>",
    "iframe srcdoc B, in svg": f"<svg><title><![CDATA[ > <x a=' ]]></svg>{_I}'>",
    "iframe srcdoc C, in math": f"<math><style><![CDATA[ > <x a=' ]]></math>{_I}'>",
    "iframe srcdoc D, after a template and col (exact parse)": f"<template><col></template><![CDATA[x><title><x a='</title>{_I}'> ]]>",
    "iframe srcdoc F, in select": f"<select><![CDATA[x><textarea><x a='</textarea></select>{_I}'> ]]>",
    "iframe srcdoc": '<iframe srcdoc="AKIAIOSF&#79;DNN7EXAMPLE"></iframe>',
    "comment closed between": "AKIA<!-- c -->IOSFODNN7EXAMPLE",
    "comment unclosed after": "AKIAIOSFODNN7EXAMPLE<!--",
    "empty end tag": "AKIA</>IOSFODNN7EXAMPLE",
    "stray end tag": "AKIAIOSFODNN7</ x>EXAMPLE",
    "template col textarea": "<p>x<template><col><textarea></template>"
    "<style><!--</style>-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----<style>--></style>",
    # one row for each context that 51f8d54's scan misses (security condition 2): the context
    # swallows a `<!--` or a quote, and the key is split by a comment or an end tag that holds
    # a `>`, so a reading that gets the context wrong, or the old tag reader, loses it
    **{
        f"adversarial {n}": f"<{n}><!--</{n}>-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----"
        for n in ("textarea", "title", "xmp", "iframe", "noscript")
    },
    "adversarial plaintext": "-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----<plaintext><!-- x",
    "adversarial unclosed comment": "<b>-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----</b><!-- x",
    "adversarial stray end tag": '-----BEGIN </a b=">">RSA PRIVATE KEY-----',
    "adversarial comment closed between": "-----BEGIN <!-- a>b -->RSA PRIVATE KEY-----",
    "select then style": "<select>AKIA<style>IOS</style>FODNN7EXAMPLE",
    # the select reading (mode 3): a key placed after a provable `</select>`, and the closes that
    # are not one (in a comment, an attribute, a textarea; a nested, second or customizable
    # select), each followed by a style holding a `<` and a key split by a comment
    "closed select, then a key": f"<select><option>a</option></select>{_K}",
    "closed select, style, key": f'<select><option>a</option></select><style>a<b x="</style>{_K}',
    "closed select, textarea, key": f"<select><option>a</option></select><textarea><!--</textarea>{_K}",
    "closed select twice, key": f'<select></select><p><select><optgroup><option>a</select><style>a<b x="</style>{_K}',
    "select close in a comment": f'<select><!--</select>--><style>a<b x="</style>{_K}',
    "select close in an attribute": f'<select><option title="</select>"><style>a<b x="</style>{_K}',
    "select close after a textarea": f'<select><textarea></select></textarea><style>a<b x="</style>{_K}',
    "select close in a script": f'<select><script>"</select>"</script><style>a<b x="</style>{_K}',
    "select, nested select": f'<select><select></select><style>a<b x="</style>{_K}',
    "select, input closes it": f'<select><input></select><style>a<b x="</style>{_K}',
    "select, customizable content": f'<select><div><style>a<b x="</style></div></select>{_K}',
    "select in a template": f'<template><select></select></template><style>a<b x="</style>{_K}',
    "select in svg": f'<svg><select></select></svg><style>a<b x="</style>{_K}',
    "unclosed select, style, key": f'<select><option>a</option><style>a<b x="</style>{_K}',
}


@pytest.mark.parametrize("page", _SPLIT.values(), ids=list(_SPLIT))
def test_a_key_split_across_a_context_is_found_or_the_page_refused(page):
    try:
        shapes = {f.shape for f in scan._scan(page, None)}
    except ScanBusy:
        return
    assert shapes & {"aws_access_key_id", "private_key_header"}, page


def test_a_srcdoc_found_past_the_depth_is_refused_and_a_line_is_the_iframes():
    page = "x"
    for _ in range(scan._SRCDOC_DEPTH + 1):
        escaped = page.replace("&", "&amp;").replace('"', "&quot;")
        page = f'<iframe srcdoc="{escaped}">'
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)
    page = (
        "a\nb\n<iframe srcdoc='-----BEGIN RSA <!-- a>b -->PRIVATE KEY-----'></iframe>"
    )
    assert {f.line for f in scan._scan(page, None)} == {3}


def test_unclosed_srcdoc_quotes_cost_linear_time():
    import time

    t = time.thread_time()
    scan._scan('srcdoc="' * 30_000, scan._Deadline(20.0, 60.0))
    assert time.thread_time() - t < 1.0


def test_srcdoc_documents_past_the_cap_are_refused_and_small_pages_stay_cheap():
    import time

    def many(n, tag="<i srcdoc=N{}>"):
        return "".join(tag.format(i) for i in range(n))

    cap = scan._SRCDOC_MAX
    scan._scan(many(cap), scan._Deadline(20.0, 60.0))
    for page, refused in (
        (many(cap + 1), True),
        (
            many(250 * 1024 // 14),
            True,
        ),  # a page under SMALL_PAGE, many distinct documents
        ("<i srcdoc=N>" * (250 * 1024 // 12), False),  # one document, read once
        ("<b>" + "srcdoc=N " * 30_000, False),  # text: no attribute, no document at all
    ):
        t = time.thread_time()
        if refused:
            with pytest.raises(scan.ScanTooComplex):
                scan._scan(page, scan._Deadline(20.0, 60.0))
        else:
            scan._scan(page, scan._Deadline(20.0, 60.0))
        assert time.thread_time() - t < 1.0
    # the cap is one count for every level of nesting
    page = "".join(
        f'<iframe srcdoc="{many(cap // 2 + 1, f"<i srcdoc=N{k}_{{}}>")}">'
        for k in range(2)
    )
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, None)


_SUPPRESSED = ("text view", "html-only view", "html pass", "exact parse")


class _NeverFirst:
    """An `_AttributeValues` that never says a tag is the first read: it does not mark one read."""

    def __init__(self, values):
        self._values = values

    def first(self, at):
        return True

    def __getattr__(self, name):
        return getattr(self._values, name)


def _suppressing_docs(monkeypatch, reading):
    """One reading made to find no `srcdoc`, in memory: a mutant of the scan. The reading's
    `srcdoc` condition is switched off (the names never match during its call), as if the code
    were not there: the tag is still claimed by the reading as before, so a later reading does
    not take over for free."""
    never = re.compile(r"(?!x)x")

    def without_docs(function, *args, **kwargs):
        monkeypatch.setattr(scan, "_SRCDOC_WORD", never)
        monkeypatch.setattr(scan, "_SRCDOC_ATTR", never)
        try:
            return function(*args, **kwargs)
        finally:
            monkeypatch.setattr(scan, "_SRCDOC_WORD", word)
            monkeypatch.setattr(scan, "_SRCDOC_ATTR", attr)

    word, attr = scan._SRCDOC_WORD, scan._SRCDOC_ATTR
    if reading in ("text view", "html-only view"):
        original = scan._detag

        def detag(
            text, values=None, deadline=None, markup=None, only=False, marker="\n"
        ):
            if bool(only) == (reading == "html-only view"):
                if reading == "html-only view" and values is not None:
                    # a tag holding a `<` is read by the tag reader whatever its names, and the
                    # first reading to reach it marks it read for the others
                    # (`_AttributeValues.first`); this reading, without its `srcdoc` code, adds
                    # no document from it and must not take it from the readings that do
                    values = _NeverFirst(values)
                return without_docs(
                    original, text, values, deadline, markup, only, marker
                )
            return original(text, values, deadline, markup, only, marker)

        monkeypatch.setattr(scan, "_detag", detag)
    elif reading == "html pass":
        original_html = scan._detag_html
        monkeypatch.setattr(
            scan,
            "_detag_html",
            lambda *args, **kwargs: without_docs(original_html, *args, **kwargs),
        )
    else:
        original_exact = scan._exact_views

        def exact(text, markup, deadline, page_values=None, dom_order=False):
            return original_exact(text, markup, deadline, None, dom_order)

        monkeypatch.setattr(scan, "_exact_views", exact)


def _found(page):
    return bool(
        {f.shape for f in scan._scan(page, None)}
        & {"aws_access_key_id", "private_key_header"}
    )


_ONLY_CAUGHT_BY = {
    "text view": "iframe srcdoc split by an escaped tag",
    "html pass": "iframe srcdoc A, in a CDATA the HTML pass reads",
    "exact parse": "iframe srcdoc D, after a template and col (exact parse)",
}


@pytest.mark.parametrize("reading", list(_ONLY_CAUGHT_BY))
def test_each_reading_that_collects_srcdoc_has_a_row_only_it_catches(
    monkeypatch, reading
):
    """Mutants: the `srcdoc` collection of one reading left out, in memory. Its row must be
    found with it and lost without it: a row for each reading that can catch a real iframe the
    others miss. The HTML-only view is not one (below): it is a deliberate over-read."""
    row = _SPLIT[_ONLY_CAUGHT_BY[reading]]
    assert _found(row)
    _suppressing_docs(monkeypatch, reading)
    assert not _found(row)


_IFRAME_ROWS = [name for name in _SPLIT if name.startswith("iframe srcdoc")]


def test_the_html_only_view_is_a_deliberate_over_read_no_real_iframe_needs():
    """What only the HTML-only view reads is an iframe inside raw text a browser never shows
    (a refusal of an honest page at worst, never a miss). Pinned: with its `srcdoc` collection
    off, every row holding a real iframe with a key is still found, a row in the context of each
    other reading among them; and the pin can fail: with the HTML pass's collection off as well,
    row A is lost (the HTML-only view alone does not stand in for it)."""
    import pytest as _pytest

    assert set(_ONLY_CAUGHT_BY.values()) <= set(_IFRAME_ROWS)
    with _pytest.MonkeyPatch.context() as patch:
        _suppressing_docs(patch, "html-only view")
        lost = [name for name in _IFRAME_ROWS if not _found(_SPLIT[name])]
    assert lost == []
    with _pytest.MonkeyPatch.context() as patch:
        _suppressing_docs(patch, "html-only view")
        _suppressing_docs(patch, "html pass")
        assert not _found(_SPLIT[_ONLY_CAUGHT_BY["html pass"]])


def _nested(levels, filler):
    """The review-6 form: each level is `<title><x srcdoc='</title><y srcdoc="INNER'">`, so two
    documents the length of the page hold the next level."""
    inner = "<i>" + filler
    for _ in range(levels):
        inner = (
            "<title><x srcdoc='</title><y srcdoc=\""
            + inner.replace("&", "&amp;").replace('"', "&quot;")
            + "'\">"
        )
    return inner


def test_nested_srcdoc_documents_past_the_length_budget_are_refused(monkeypatch):
    import time

    page = _nested(3, "x" * 20_000)
    t = time.thread_time()
    with pytest.raises(scan.ScanTooComplex):
        scan._scan(page, scan._Deadline(20.0, 60.0))
    assert time.thread_time() - t < 1.0
    # the wiring of `_views`, not only `_srcdocs`: with the factor made huge, the same page
    # is read to its end and not refused
    monkeypatch.setattr(scan, "_SRCDOC_LENGTH_FACTOR", 10**9)
    scan._scan(page, scan._Deadline(20.0, 60.0))


def test_an_honest_page_with_multi_line_iframes_nested_twice_scans_clean():
    """The exact parse and the tag reader record different lines for a tag of several lines:
    a document is one entry, not two, so the length budget does not refuse the page."""

    def esc(text):
        return text.replace("&", "&amp;").replace('"', "&quot;")

    inner = "<p>" + "honest words. " * 4000
    middle = (
        '<template><col></template><iframe\nsrcdoc="'
        + esc(inner)
        + '"\ntitle=x></iframe>'
    )
    page = (
        '<template><col></template><iframe\nsrcdoc="'
        + esc(middle)
        + '"\ntitle=x></iframe>'
    )
    assert scan._scan(page, None) == []


def test_the_length_budget_of_srcdocs_counts_every_document():
    budget = [0, 0, 10]
    values = scan._AttributeValues()
    values.add_doc(1, "x" * 11)
    with pytest.raises(scan.ScanTooComplex):
        list(scan._srcdocs(values, 0, budget))


_MISSED_BY_51F8D54 = [
    name
    for name in _SPLIT
    if name.startswith(("adversarial", "template col", "iframe srcdoc", "math and"))
    or name in ("CDATA as a bogus comment", "style then xmp in svg")
]


@pytest.mark.parametrize("name", _MISSED_BY_51F8D54)
def test_the_adversarial_rows_are_ones_the_scan_of_51f8d54_missed(name):
    """A row that 51f8d54 already found proves nothing about the classifier: each of these fails
    on that commit's scan (kept in `tests/scan_reference`)."""
    import importlib.util
    import pathlib

    source = (
        pathlib.Path(__file__).parent / "scan_reference" / "scan_51f8d54.py.txt"
    ).read_text()
    spec = importlib.util.spec_from_loader("scan_51f8d54", loader=None)
    old = importlib.util.module_from_spec(spec)
    exec(compile(source, "scan_51f8d54", "exec"), old.__dict__)  # noqa: S102
    assert not old._scan(_SPLIT[name], None), name


# ---- a tag whose line end only the raw view shows ---------------------------------------------


def test_a_tag_with_a_form_feed_keeps_its_newline_in_every_view():
    # `_one_line_ending` turns \f (and \v, \x1c-\x1e) into "\n" in the raw view, while the
    # markup view keeps them: the tag's newline is counted in the raw view
    page = "<a b=1\fc=2>x"
    raw = scan._dashes_as_hyphen(
        scan._other_spaces_as_space(scan._one_line_ending(page, None), None), None
    )
    markup = scan._markup_view(page, None)
    assert "\n" in raw and "\n" not in markup
    assert scan._detag(raw, None, None, markup) == "\nx"
    assert scan._detag(raw, None, None, markup, True) == "\nx"
    for scripting in (True, False):
        views, needs_exact = scan._detag_html(
            raw, markup, None, None, scripting=scripting
        )
        assert not needs_exact and views[0] == "\nx"


def test_a_finding_after_tags_with_form_feeds_is_on_the_right_line():
    page = "<i\fa=1>" * 5 + "<b>" + "AKIA" + "</b><b>" + "IOSFODNN7EXAMPLE" + "</b>"
    found = [(f.shape, f.line) for f in scan._scan(page, None)]
    assert found == [("aws_access_key_id", 6)]


@pytest.mark.parametrize("end", ["\f", "\v", "\x1c", "\x85", "\u2028"])
@pytest.mark.parametrize(
    "piece", ["<a%sb>", "</a%sb>", "<!--%s-->", "<!%s>", "<svg><a%sb></a></svg>"]
)
def test_a_tag_with_no_value_or_a_comment_keeps_the_line_end_only_the_raw_view_shows(
    piece, end
):
    page = piece % end + "x"
    raw = scan._dashes_as_hyphen(
        scan._other_spaces_as_space(scan._one_line_ending(page, None), None), None
    )
    markup = scan._markup_view(page, None)
    assert "\n" in raw and "\n" not in markup
    assert scan._detag(raw, None, None, markup) == "\nx"
    assert scan._detag(raw, None, None, markup, True) == "\nx"
    for scripting in (True, False):
        views, needs_exact = scan._detag_html(
            raw, markup, None, None, scripting=scripting
        )
        assert not needs_exact and views[0] == "\nx"


@pytest.mark.parametrize("piece", ["<i\fa>", "</i\fa>", "<!--\f-->", "<!\f>"])
def test_one_split_key_after_such_a_tag_is_one_finding_on_its_own_line(piece):
    page = f"<p>x</p>\n{piece}\n<b>AKIA</b><b>IOSFODNN7EXAMPLE</b>"
    found = [(f.shape, f.line) for f in scan._scan(page, None)]
    assert found == [("aws_access_key_id", 4)]
