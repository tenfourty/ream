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

    tree = htmltree.parse(page, scan._Deadline(10.0, 30.0), **kwargs)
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
