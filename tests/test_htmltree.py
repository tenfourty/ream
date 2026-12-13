"""The bounded html5lib parse (`ream.htmltree`) and its patches of html5lib 1.1. Each patch is
listed in the module's docstring with the spec section it follows; each has a row here that
fails without it (the tree html5lib alone makes is named in the comment)."""

import pytest

from ream import htmltree, scan

pytest.importorskip("html5lib")


def _plain(page: str, **kwargs) -> str:
    """The body as tags and text, namespaces left out."""
    import re
    import xml.etree.ElementTree as ET

    tree = htmltree.parse(page, scan._Deadline(10.0, 30.0), patched=True, **kwargs)
    out = ET.tostring(tree.find("body"), encoding="unicode", method="html")
    return re.sub(r' xmlns:\w+="[^"]*"|ns0:', "", out)


# 1. special elements (13.2.4.2): html5lib stops an unmatched end tag at the elements it knows
#    as special; `details` is not one of them to html5lib, so `</svg>` there closed the svg.
def test_details_is_special_so_an_end_svg_does_not_reach_past_it():
    assert "<details>y</details>" in _plain("<div><svg><desc><details></svg>y")


def test_command_and_isindex_are_ordinary_elements():  # 4: html5lib: void, and a form
    assert _plain("<command>x") == "<body><command>x</command></body>"
    out = _plain("<isindex>x")
    assert "<isindex>" in out and "<form" not in out and "<input" not in out


# 2. dialog and search close a p (html5lib: `dialog` and `search` did not)
@pytest.mark.parametrize("name", ["dialog", "search"])
def test_dialog_and_search_close_a_paragraph(name):
    assert _plain(f"<p>a<{name}>b") == f"<body><p>a</p><{name}>b</{name}></body>"


def test_an_end_search_closes_what_is_open_in_it():
    assert (
        _plain("<search><span>a</search>c")
        == "<body><search><span>a</span></search>c</body>"
    )


# 3. rb and rtc (html5lib: ordinary, nesting inside each other)
def test_rb_and_rtc_end_the_one_before():
    assert _plain("<ruby>a<rb>b<rb>c<rtc>d<rt>e<rt>f</ruby>") == (
        "<body><ruby>a<rb>b</rb><rb>c</rb><rtc>d<rt>e</rt><rt>f</rt></rtc></ruby></body>"
    )


# 5. template (html5lib: an ordinary element)
def test_a_template_closes_with_its_end_tag_whatever_is_open_in_it():
    # html5lib: `</template>` stops at the special `div` and is ignored
    assert (
        _plain("<div><template><span>a</template>b")
        == "<body><div><template><span>a</span></template>b</div></body>"
    )


def test_a_template_reads_table_rows_without_a_table():
    assert "<tr><td>a</td></tr>" in _plain(
        "<div><template><tr><td>a</td></tr></template>"
    )  # html5lib: dropped


def test_a_template_is_a_scope_boundary():
    # the `</p>` cannot reach the p outside the template: it makes an empty one in it
    # (html5lib closed the outer p)
    assert _plain("<p>a<template><i></p>b</template>c") == (
        "<body><p>a<template><i><p></p>b</i></template>c</p></body>"
    )


def test_a_template_ignores_an_end_tag_it_has_no_start_for():
    assert _plain("<p>a<template></p>b</template>c") == (
        "<body><p>a<template>b</template>c</p></body>"
    )


# 6. foreign content: `</br>` and `</p>` leave it before they are read
def test_an_end_br_in_foreign_content_makes_a_br_in_html():
    out = _plain("<svg><desc></br>x</desc></svg>")
    assert "<desc><br>x</desc>" in out


def test_an_end_p_in_foreign_content_makes_an_empty_p():
    out = _plain("<svg><g></p>x</g></svg>")
    assert "<p></p>" in out


# 7. select
def test_the_legacy_select_ignores_every_tag_in_it():
    assert _plain("<select><div>a</div><b>c") == "<body><select>ac</select></body>"


def test_the_relaxed_select_is_an_ordinary_element():
    out = _plain("<select><div>a</div><b>c", relaxed_select=True)
    assert "<div>a</div>" in out and "<b>c</b>" in out


def test_a_select_start_tag_in_a_relaxed_select_closes_it():
    out = _plain("<select>a<select>b", relaxed_select=True)
    assert out.count("relaxed select>") == 2 and "a</relaxed select>b" in out


# the parse itself
def test_on_token_sees_every_token_and_the_tokenizer():
    seen = []
    htmltree.parse(
        "<p a=1>x</p>",
        scan._Deadline(10.0, 30.0),
        on_token=lambda token, tokenizer: seen.append(token["type"]),
    )
    assert 3 in seen and 1 in seen and 4 in seen


def test_scripting_makes_noscript_raw_text():
    assert "<b>" not in _plain("<noscript><b>x</b></noscript>", scripting=True)
    assert "<b>x</b>" in _plain("<noscript><b>x</b></noscript>", scripting=False)


def test_the_node_cap_ends_the_parse_as_a_timeout(monkeypatch):
    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 20)
    with pytest.raises(scan.ScanTimeout):
        htmltree.parse("<p>" * 100, scan._Deadline(10.0, 30.0))


def test_stock_html5lib_is_unchanged_after_our_parse():
    """The patches are our own copy: after a patched parse (every patch exercised), an
    unpatched `html5lib.HTMLParser`, a stock `htmltree.parse` and html5lib's module names
    read pages as html5lib 1.1 does."""
    import html5lib
    import html5lib.html5parser as hp
    import html5lib.treebuilders.base as tb

    pages = [
        "<template><p>a</template>b",  # 5
        "<dialog>x<p>y",  # 2
        "<svg></br>q",  # 6
        "<select><b>x</b></select>y",  # 7
        "<command>z<isindex>",  # 4
        "<details><svg></details>k",  # 1
        "<ruby><rb>a<rtc>b",  # 3
    ]

    def serial(parser):
        import xml.etree.ElementTree as ET

        return [
            ET.tostring(parser.parse(p), encoding="unicode", method="html")
            for p in pages
        ]

    stock_before = serial(
        hp.HTMLParser(
            tree=html5lib.getTreeBuilder("etree"), namespaceHTMLElements=False
        )
    )
    names_before = (hp.specialElements, dict(tb.listElementsMap))
    methods = (
        hp.HTMLParser.reset,
        hp.HTMLParser.resetInsertionMode,
        tb.TreeBuilder.generateImpliedEndTags,
        tb.TreeBuilder.elementInScope,
    )
    for p in pages:
        _plain(p)
        _plain(p, relaxed_select=True)
    assert (hp.specialElements, dict(tb.listElementsMap)) == names_before
    assert (
        hp.HTMLParser.reset,
        hp.HTMLParser.resetInsertionMode,
        tb.TreeBuilder.generateImpliedEndTags,
        tb.TreeBuilder.elementInScope,
    ) == methods
    assert ("http://www.w3.org/1999/xhtml", "template") not in hp.specialElements
    assert not hasattr(hp.HTMLParser(), "_templateModes")
    after = serial(
        hp.HTMLParser(
            tree=html5lib.getTreeBuilder("etree"), namespaceHTMLElements=False
        )
    )
    assert after == stock_before
    # the stock parse of htmltree itself (the section readings') is unpatched too
    stock = htmltree.parse("<p>a<dialog>b", scan._Deadline(10.0, 30.0))
    assert (
        stock.find("body/p/dialog") is not None
    )  # html5lib: nested; patched: a sibling
    patched = htmltree.parse("<p>a<dialog>b", scan._Deadline(10.0, 30.0), patched=True)
    assert patched.find("body/p/dialog") is None


def test_a_column_group_with_a_template_current_ignores_a_raw_text_start_tag():
    # 13.2.6.4.12: `<textarea>` is ignored, so what follows is markup, not RCDATA.
    # html5lib alone popped the template and read the textarea in the table.
    got = _plain("<p>x<template><col><textarea></template><b>y</b>")
    assert "<textarea" not in got and "<b>y</b>" in got, got


def test_a_column_group_passes_template_tags_to_the_head_rules():
    assert _plain(
        "<p>x<template><col><template><i>a</i></template><col></template>b"
    ) == (
        "<body><p>x<template><col><template><i>a</i></template><col></template>b</p></body>"
    )


def test_a_column_group_with_a_colgroup_current_still_reads_the_token_in_the_table():
    got = _plain("<table><colgroup><col><td>a</td></table>")
    assert "<td>a</td>" in got, got


def test_a_colgroup_stays_open_across_an_inner_template_without_an_assertion():
    # 13.2.4.1: the reset after `</template>` finds the colgroup and is "in column group";
    # html5lib asserts a fragment parse there
    got = _plain("<table><colgroup><template></template></colgroup></table>")
    assert "<colgroup>" in got and "<template>" in got, got
    got = _plain(
        "<noscript>x</noscript><table><colgroup><template></template><col></colgroup>"
        "<tr><td>1</td></tr></table>"
    )
    assert "<td>1</td>" in got, got


# 9. foster parenting in a template: the spec puts the text at the end of the template's contents
def test_text_fostered_in_a_template_goes_to_the_end_of_its_contents():
    tree = htmltree.parse(
        "<div><template><tr>B<td>A</td></tr></template></div><p>q</p>",
        scan._Deadline(10.0, 30.0),
        patched=True,
    )
    texts = scan._dom_texts(tree, None)[0]
    # Chromium's order (checked in Chromium 1217); html5lib put the `B` after the `q`
    assert texts == "ABq"


def _whole(page: str) -> str:
    """The whole document as tags and text (the head too: a template before the body is in it)."""
    import re
    import xml.etree.ElementTree as ET

    tree = htmltree.parse(page, scan._Deadline(10.0, 30.0), patched=True)
    out = ET.tostring(tree, encoding="unicode", method="html")
    return re.sub(r' xmlns:\w+="[^"]*"|ns0:', "", out)


def test_an_element_fostered_in_a_template_goes_to_its_end():
    # the `<b>` is fostered (a tag in a row's place); it ends inside the template, after the
    # row (stock html5lib, and the patch without the template as foster parent, put it after `</body>`)
    out = _whole("<template><tr><b>x</b><td>A</td></tr></template>")
    assert out.index("<b>") < out.index("</template>"), out
    assert out.index("</tr>") < out.index("<b>"), out


def test_the_adoption_agency_with_a_template_foster_parent_appends():
    # `insertBefore(node, None)` on the template (html5lib's etree node could not take None and
    # the parse died with an AttributeError, a refusal of the scan)
    for page in (
        "<table><tr><td><template><tr><a>x<p>y</a><td>z</td></tr></template></td></tr></table>",
        "<template><tr><a>x<p>y</a>",
    ):
        out = _whole(page)
        assert out.index("<p><a>y</a></p>") < out.index("</template>"), out


def test_a_page_the_adoption_agency_fosters_into_a_template_scans_clean():
    page = "<table><tr><td><template><tr><a>x<p>y</a><td>z</td></tr></template></td></tr></table>"
    assert scan.scan(page) == []


# 10. "clear the stack back to a table row context" stops at an HTML element only (13.2.6.4.14).
#     html5lib stopped at a MathML `template` and held the next row's tags inside the math, where
#     Chromium pops it (checked in Chromium 1217: the key below reads whole there)
def test_a_foreign_template_does_not_stop_the_clearing_of_the_stack_to_a_row():
    tree = htmltree.parse(
        "<table><tr><math><template><mtext>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE",
        scan._Deadline(10.0, 30.0),
        patched=True,
    )
    assert "AKIAIOSFODNN7EXAMPLE" in scan._dom_texts(tree, None)[0]


def test_an_html_template_still_stops_the_clearing_of_the_stack_to_a_row():
    out = _whole("<template><tr><td>a</td></tr><tr><td>b</td></tr></template>")
    assert out.count("<tr>") == 2 and out.index("</template>") > out.rindex("</tr>"), (
        out
    )


# 10 (continued). clearing the stack back to a table, table body or table row context stops at an HTML
#    element of those names, not at a foreign one: an svg `thead` left open in a table body made
#    `</table>` clear nothing, find no HTML `thead` in scope and reprocess the token without end
_FOREIGN_TBODY = (
    "<table><tbody> <svg>B</th><tbody><thead></table>--></table><colgroup><input>"
)


@pytest.mark.parametrize("tail", ["", "<noscript></noscript>"])
def test_a_foreign_table_part_in_a_table_body_lets_an_end_table_close_the_table(tail):
    import time

    start = time.perf_counter()
    out = _plain(_FOREIGN_TBODY + tail)
    assert time.perf_counter() - start < 1.0
    # the svg is foster-parented before the table, whose own tbody is closed by `</table>`
    assert out.startswith(
        "<body><svg>B<tbody><thead></thead></tbody></svg><table><tbody> </tbody></table>"
    )
    assert "--&gt;<input>" in out


@pytest.mark.parametrize("part", ["tbody", "thead", "tfoot"])
@pytest.mark.parametrize(
    "closer", ["</table>", "</tbody>", "</thead>", "</tfoot>", "</tr>"]
)
@pytest.mark.parametrize("opener", ["<tbody>", "<tr>", "<table><tbody><tr>"])
def test_a_foreign_table_part_is_never_a_stop_for_any_end_tag(part, closer, opener):
    import time

    page = f"<table>{opener} <svg>B</th><{part}><thead><tr><td>{closer}--></table>x{closer}y"
    start = time.perf_counter()
    htmltree.parse(page, scan._Deadline(10.0, 30.0), patched=True)
    assert time.perf_counter() - start < 1.0
    # and the tree has no HTML table part inside a foreign one (a name-only stop put them there)
    assert _misplaced(page) == []


# 11. `<![CDATA[` in an integration point: a section to the specification, a bogus comment to
#     Chromium (`parse(cdata_comment=True)`)
@pytest.mark.parametrize(
    "page",
    [
        "<math><mtext>AKIA<![CDATA[x]]>IOS",
        "<math><mi>AKIA<![CDATA[x]]>IOS",
        "<svg><desc>AKIA<![CDATA[x]]>IOS",
        "<svg><title>AKIA<![CDATA[x]]>IOS",
        "<svg><foreignObject>AKIA<![CDATA[x]]>IOS",
        "<math><annotation-xml encoding=text/html>AKIA<![CDATA[x]]>IOS",
    ],
)
def test_cdata_in_an_integration_point_is_a_section_or_a_comment_as_asked(page):
    def text(**kwargs):
        tree = htmltree.parse(page, scan._Deadline(10.0, 30.0), patched=True, **kwargs)
        return scan._dom_texts(tree, None)[0]

    assert text() == "AKIAxIOS"
    assert text(cdata_comment=True) == "AKIAIOS"


@pytest.mark.parametrize(
    "page", ["<svg>AKIA<![CDATA[x]]>IOS", "<math><mrow>AKIA<![CDATA[x]]>IOS"]
)
def test_cdata_elsewhere_in_foreign_content_is_a_section_either_way(page):
    tree = htmltree.parse(
        page, scan._Deadline(10.0, 30.0), patched=True, cdata_comment=True
    )
    assert scan._dom_texts(tree, None)[0] == "AKIAxIOS"


def test_the_bogus_comment_of_a_cdata_section_ends_at_its_first_greater_than():
    # `]]>` is not where it ends: the `>` inside is, and what follows is markup
    tree = htmltree.parse(
        "<math><mtext>A<![CDATA[>B<b>C</b>]]>D",
        scan._Deadline(10.0, 30.0),
        patched=True,
        cdata_comment=True,
    )
    assert scan._dom_texts(tree, None)[0] == "ABC]]>D"


def test_the_cdata_probe_notes_only_a_cdata_opener_in_an_integration_point():
    # item 11: the scan makes the second parse (`cdata_comment`) only where this says it can differ
    def noted(page):
        probe = []
        htmltree.parse(
            page, scan._Deadline(10.0, 30.0), patched=True, cdata_probe=probe
        )
        return bool(probe)

    assert noted("<math><mtext>a<![CDATA[x]]>b")
    assert noted("<svg><foreignObject>a<![CDATA[x]]>b")
    assert not noted("<svg>a<![CDATA[x]]>b")  # a section in both readings
    assert not noted("<div>a<![CDATA[x]]>b")
    assert not noted("<math><mtext>a<!-- c -->b")


# 12. `</td>`, `</th>` (in a cell) and `</caption>` (in a caption) pop to an HTML element of that
#    name. html5lib popped to the first node of that NAME: an svg `td` or `caption` left open
#    ended the pop with the real cell open, in foreign content, where a browser is in HTML.
_KEY = "<textarea><![CDATA[ &#x41;KIAQWERTZUIOPASDF2H ]]></textarea>"
_CELL = "<table><tr><td><svg><td><desc><tr>"
_CAPTION = "<table><caption><svg><caption><desc><td>"


def test_an_svg_cell_does_not_end_the_pop_of_an_end_cell():
    # the `<tr>` at the desc closes the HTML cell (13.2.6.4.14): the real td and its svg go,
    # a second row opens, and the textarea is foster-parented before the table
    assert _plain(_CELL + _KEY) == (
        "<body><textarea>&lt;![CDATA[ AKIAQWERTZUIOPASDF2H ]]&gt;</textarea>"
        "<table><tbody><tr><td><svg><td><desc></desc></td></svg></td></tr><tr></tr>"
        "</tbody></table></body>"
    )


def test_an_svg_caption_does_not_end_the_pop_of_an_end_caption():
    # the `<td>` at the desc closes the HTML caption and opens an implied tbody and tr
    assert _plain(_CAPTION + _KEY) == (
        "<body><table><caption><svg><caption><desc></desc></caption></svg></caption>"
        "<tbody><tr><td><textarea>&lt;![CDATA[ AKIAQWERTZUIOPASDF2H ]]&gt;</textarea>"
        "</td></tr></tbody></table></body>"
    )


@pytest.mark.parametrize("page", [_CELL + _KEY, _CAPTION + _KEY])
def test_the_scan_finds_a_key_in_a_textarea_after_an_svg_cell_or_caption(page):
    assert [f.shape for f in scan.scan(page)] == ["aws_access_key_id"]


# the row and table clears of "clearing" (the item-5 block) stop at HTML elements: the svg
# `tr`/`html` below stay on the stack until the HTML part is reached, the tree of the spec
def test_an_svg_row_is_not_the_stop_of_the_row_clear():
    assert _plain("<table><tr><svg><tr><desc><td>x") == (
        "<body><svg><tr><desc></desc></tr></svg>"
        "<table><tbody><tr><td>x</td></tr></tbody></table></body>"
    )


def test_an_svg_html_element_is_not_the_stop_of_the_table_clear():
    assert _plain("<table><svg><html><desc><tr>x") == (
        "<body><svg><html><desc></desc></html></svg>x"
        "<table><tbody><tr></tr></tbody></table></body>"
    )


def _misplaced(page: str) -> list[str]:
    """Every HTML table part whose parent is not the one the spec inserts it under (a
    foreign parent shows as a name with a namespace)."""
    tree = htmltree.parse(page, scan._Deadline(10.0, 30.0), patched=True)
    parent = {child: node for node in tree.iter() for child in node}
    allowed = {
        "td": {"tr", "template"},
        "th": {"tr", "template"},
        "tr": {"tbody", "thead", "tfoot", "template"},
        "tbody": {"table", "template"},
        "thead": {"table", "template"},
        "tfoot": {"table", "template"},
        "caption": {"table", "template"},
    }
    return [
        f"{node.tag} in {parent[node].tag}"
        for node in tree.iter()
        if node.tag in allowed and parent[node].tag not in allowed[node.tag]
    ]


# (an END tag inside the svg is read as foreign content, which pops to the svg cell: only a start
# tag at the integration point reaches the HTML cell's close)
@pytest.mark.parametrize("cell", ["td", "th"])
def test_a_start_tag_at_an_integration_point_closes_the_html_cell(cell):
    other = "td" if cell == "th" else "th"
    assert _plain(f"<table><tr><{cell}><svg><{cell}><desc><{other}>x") == (
        f"<body><table><tbody><tr><{cell}><svg><{cell}><desc></desc></{cell}></svg></{cell}>"
        f"<{other}>x</{other}></tr></tbody></table></body>"
    )


def test_a_start_tag_at_an_integration_point_closes_the_html_caption():
    assert _plain("<table><caption><svg><caption><desc><tr>x") == (
        "<body>x<table><caption><svg><caption><desc></desc></caption></svg></caption>"
        "<tbody><tr></tr></tbody></table></body>"
    )


# 13. `</br>` sets frameset-ok to "not ok" like the `br` start tag it acts as (html5lib did not,
#     so the `<frameset>` after it replaced the body and the rest of the page left the tree)
@pytest.mark.parametrize("before", ["", "<p>", "<div>", "<svg><desc>"])
def test_an_end_br_makes_a_later_frameset_ignored(before):
    out = _plain(f"{before}</br><frameset>{_KEY}")
    assert out.startswith("<body>") and "<frameset" not in out
    assert "<br>" in out
    assert "<textarea>&lt;![CDATA[ AKIAQWERTZUIOPASDF2H ]]&gt;</textarea>" in out


def test_an_end_br_tree_equals_the_start_br_tree():
    assert _plain("</br><frameset>x") == _plain("<br><frameset>x")
    assert _plain("<p></br><frameset>x") == "<body><p><br>x</p></body>"


@pytest.mark.parametrize("before", ["</br>", "<p></br>"])
def test_the_scan_finds_a_key_after_an_end_br_and_a_frameset(before):
    page = f"{before}<frameset>{_KEY}"
    assert [f.shape for f in scan.scan(page)] == ["aws_access_key_id"]


# the audit of every token the spec says sets frameset-ok to "not ok" (13.2.6.4.7): after each,
# a `<frameset>` is ignored and the textarea after it is in the body
@pytest.mark.parametrize(
    "token",
    [
        "x", "<pre>", "<listing>", "<li>", "<dd>", "<dt>", "<button>", "<applet>",
        "<marquee>", "<object>", "<table>", "<area>", "<br>", "<embed>", "<img>",
        "<image>", "<keygen>", "<wbr>", "<input>", "<input type=text>", "<hr>",
        "<textarea></textarea>", "<xmp></xmp>", "<iframe></iframe>", "<select>",
        "<body>", "<div><template></template>", "</br>", "<svg>x</svg>",
    ],
)  # fmt: skip
def test_every_token_that_sets_frameset_ok_makes_a_later_frameset_ignored(token):
    out = _plain(f"{token}<frameset>{_KEY}", relaxed_select=True)
    assert "<frameset" not in out, out
    assert "AKIAQWERTZUIOPASDF2H" in out


@pytest.mark.parametrize(
    "token",
    ["<input type=hidden>", "<a>", "<b>", "<p>", "<div>", " "],
)
def test_a_token_that_leaves_frameset_ok_lets_a_frameset_replace_the_body(token):
    assert (
        htmltree.parse(
            f"{token}<frameset>", scan._Deadline(10.0, 30.0), patched=True
        ).find("body")
        is None
    )


# 1 (again). the special foreign elements html5lib lacks: an end tag the spec ignores stops at an
#    integration point (`desc`, `title`, `mi`, `annotation-xml`...) instead of popping a foreign
#    element of that name from outside it, so the textarea after it is a real one, in HTML
_TEXTAREA = "<textarea>&lt;![CDATA[ AKIAQWERTZUIOPASDF2H ]]&gt;</textarea>"
_SPECIAL_FOREIGN = {
    "<svg><x><desc><b></x>": "<svg><x><desc><b>{t}</b></desc></x></svg>",
    "<svg><x><title><i></x>": "<svg><x><title><i>{t}</i></title></x></svg>",
    "<math><foo><mi><span></foo>": "<math><foo><mi><span>{t}</span></mi></foo></math>",
    "<math><foo><annotation-xml encoding=text/html><span></foo>": (
        '<math><foo><annotation-xml encoding="text/html"><span>{t}</span>'
        "</annotation-xml></foo></math>"
    ),
    "<a><svg><a><desc><b></a>": "<a><svg><a><desc><b>{t}</b></desc></a></svg></a>",
    "<font><math><font><mi><b></font>": (
        "<font><math><font><mi><b>{t}</b></mi></font></math></font>"
    ),
    "<p>a<svg><x><desc><b></x>": "<p>a<svg><x><desc><b>{t}</b></desc></x></svg></p>",
}


@pytest.mark.parametrize("page", sorted(_SPECIAL_FOREIGN))
def test_an_end_tag_stops_at_an_integration_point_that_is_special(page):
    assert (
        _plain(page + _KEY)
        == "<body>" + _SPECIAL_FOREIGN[page].format(t=_TEXTAREA) + "</body>"
    )


@pytest.mark.parametrize("page", sorted(_SPECIAL_FOREIGN))
def test_the_scan_finds_a_key_after_an_end_tag_at_a_special_integration_point(page):
    assert [f.shape for f in scan.scan(page + _KEY)] == ["aws_access_key_id"]


# 9 (again). math variants, and the end tags that reach the cell through `closeCell`
def test_a_math_cell_does_not_end_the_pop_of_a_cell_close():
    assert _plain("<table><tr><td><math><td><mi><tr>x" + _KEY) == (
        "<body>x" + _TEXTAREA + "<table><tbody><tr><td><math><td><mi></mi></td></math>"
        "</td></tr><tr></tr></tbody></table></body>"
    )
    assert _plain(
        "<table><tr><td><math><td><annotation-xml encoding=text/html><tr>x"
    ) == (
        '<body>x<table><tbody><tr><td><math><td><annotation-xml encoding="text/html">'
        "</annotation-xml></td></math></td></tr><tr></tr></tbody></table></body>"
    )


def test_a_math_caption_does_not_end_the_pop_of_a_caption_close():
    assert _plain("<table><caption><math><caption><mi><tr>x") == (
        "<body>x<table><caption><math><caption><mi></mi></caption></math></caption>"
        "<tbody><tr></tr></tbody></table></body>"
    )


def test_an_end_table_or_tbody_closes_the_html_cell_and_caption():
    cell = "<table>{}<tr><td><svg><td><desc>{}x"
    assert _plain(cell.format("", "</table>")) == (
        "<body><table><tbody><tr><td><svg><td><desc></desc></td></svg></td></tr>"
        "</tbody></table>x</body>"
    )
    assert _plain(cell.format("<tbody>", "</tbody>")) == (
        "<body>x<table><tbody><tr><td><svg><td><desc></desc></td></svg></td></tr>"
        "</tbody></table></body>"
    )
    assert _plain("<table><caption><svg><caption><desc></table>x") == (
        "<body><table><caption><svg><caption><desc></desc></caption></svg></caption>"
        "</table>x</body>"
    )


# 14. an end tag naming the integration point it is inside is an unmatched end tag, ignored: it
#     pops no foreign element (html5lib matched the name first and left the parse in foreign
#     content, so the textarea after it was read as CDATA)
_POINTS = {
    "svg": ["desc", "title"],
    "math": ["mi", "mo", "mn", "ms", "mtext", "annotation-xml encoding=text/html"],
}
_INSIDE = [
    (root, point, inner)
    for root, points in _POINTS.items()
    for point in points
    for inner in ("b", "x")
]


@pytest.mark.parametrize(("root", "point", "inner"), _INSIDE)
def test_an_end_tag_naming_the_integration_point_is_ignored(root, point, inner):
    name = point.split()[0]
    page = f"<{root}><{point}><{inner}></{name}>z" + _KEY
    quoted = point.replace("=text/html", '="text/html"')
    got = _plain(page)
    assert got == (
        f"<body><{root}><{quoted}><{inner}>z{_TEXTAREA}</{inner}></{name}></{root}></body>"
    ), got


@pytest.mark.parametrize(("root", "point", "inner"), _INSIDE)
def test_the_scan_finds_a_key_after_an_end_tag_naming_its_integration_point(
    root, point, inner
):
    name = point.split()[0]
    page = f"<{root}><{point}><{inner}></{name}>z" + _KEY
    assert [f.shape for f in scan.scan(page)] == ["aws_access_key_id"]


# 1 (again). the eight special integration points stop an end tag for an element outside them
_POINT_ROWS = [(root, point) for root, points in _POINTS.items() for point in points]


def _special_row(root, point):
    name = point.split()[0]
    quoted = point.replace("=text/html", '="text/html"')
    page = f"<x><{root}><{point}><b></x>z"
    want = f"<body><x><{root}><{quoted}><b>z</b></{name}></{root}></x></body>"
    return page, want


@pytest.mark.parametrize(("root", "point"), _POINT_ROWS)
def test_an_end_tag_for_an_outer_element_stops_at_each_special_integration_point(
    root, point
):
    page, want = _special_row(root, point)
    assert _plain(page) == want


@pytest.mark.parametrize(("root", "point"), _POINT_ROWS)
def test_each_special_integration_point_is_needed_for_that_row(
    monkeypatch, root, point
):
    # with the added special elements left out the `</x>` walks past the integration point
    page, want = _special_row(root, point)
    monkeypatch.setattr(htmltree, "_SPECIAL_SVG", "")
    monkeypatch.setattr(htmltree, "_SPECIAL_MATHML", "")
    monkeypatch.setattr(htmltree, "_private", None)
    try:
        assert _plain(page) != want
    finally:
        htmltree._private = None  # the next parse builds the full set again
