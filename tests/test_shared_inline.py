"""A render of a page that links the shared stylesheet gets the sheet pasted in
(`ream.sharedinline`), and only the copy handed to the renderer does.

Pure unit tests: no browser and no database. The renderer is stubbed where `thumbs.render_report`
and `shots.take` hand a page over, and what it was handed is read back."""

import types

import pytest

from ream import (
    rendercore,
    renderwire,
    sharedcss,
    shots,
    store,
    templates,
    theme,
    thumbs,
)
from ream.sharedinline import inline_shared_for_render

LATEST = '<link rel="stylesheet" href="/_shared.css">'
PINNED = f'<link rel="stylesheet" href="{sharedcss.href()}">'
_THEME = b'schema = 1\nname = "acme"\n[light]\naccent = "#0a5cc2"\n[dark]\naccent = "#7fb2f5"\n'


def _page(head: str) -> str:
    return f"<!doctype html><html><head><title>T</title>{head}</head><body><p>hi</p></body></html>"


def _style(css: str) -> str:
    return f"<style>{css}</style>"


# --- the two addresses --------------------------------------------------------------


def test_the_latest_address_is_inlined_with_the_sheet_the_content_origin_serves():
    with theme.override(None):
        out = inline_shared_for_render(_page(LATEST))
        assert out == _page(_style(templates.shared_css()[0]))


def test_a_pinned_address_is_inlined_with_that_versions_sheet():
    with theme.override(None):
        out = inline_shared_for_render(_page(PINNED))
        found = templates.shared_css_version(sharedcss.current())
        assert found is not None
        assert out == _page(_style(found[0]))


def test_the_theme_follows_the_sheet_as_the_origin_serves_it():
    with theme.override(theme.parse(_THEME)):
        out = inline_shared_for_render(_page(LATEST))
        css = templates.shared_css()[0]
    assert "#0a5cc2" in css
    assert out == _page(_style(css))


def test_two_links_are_both_inlined_and_the_rest_of_the_page_is_kept():
    page = f"<!doctype html><head>{LATEST}<meta charset=utf-8>{PINNED}</head><body>x</body>"
    out = inline_shared_for_render(page)
    assert "<link" not in out
    assert out.count("<style>") == 2
    assert "<meta charset=utf-8>" in out
    assert out.endswith("</head><body>x</body>")


# --- the attribute spellings ----------------------------------------------------------


@pytest.mark.parametrize(
    "tag",
    [
        '<link rel="stylesheet" href="/_shared.css">',
        "<link rel='stylesheet' href='/_shared.css'>",
        "<link rel=stylesheet href=/_shared.css>",
        '<link href="/_shared.css" rel="stylesheet">',
        '<LINK HREF="/_shared.css" REL="Stylesheet" />',
        '<link rel="  STYLESHEET  " type="text/css" href="/_shared.css" crossorigin>',
        '<link\n  rel="stylesheet"\n  href="/_shared.css"\n>',
    ],
)
def test_attribute_quoting_order_case_and_spacing_do_not_matter(tag):
    out = inline_shared_for_render(_page(tag))
    assert "<link" not in out.lower()
    assert out == _page(_style(templates.shared_css()[0]))


def test_a_media_condition_is_kept_on_the_style():
    out = inline_shared_for_render(
        _page('<link rel="stylesheet" href="/_shared.css" media="print & (x>1)">')
    )
    assert out.startswith(
        '<!doctype html><html><head><title>T</title><style media="print &amp; (x&gt;1)">'
    )


# --- what is left alone ---------------------------------------------------------------

_UNTOUCHED = {
    "an unknown digest": '<link rel="stylesheet" href="/_shared.0123456789abcdef.css">',
    "an upper-case digest": '<link rel="stylesheet" href="/_shared.0123456789ABCDEF.css">',
    "a short digest": '<link rel="stylesheet" href="/_shared.0123.css">',
    "an absolute address": '<link rel="stylesheet" href="https://example.org/_shared.css">',
    "a same-site absolute address": '<link rel="stylesheet" href="//host/_shared.css">',
    "a relative address": '<link rel="stylesheet" href="_shared.css">',
    "a dot-relative address": '<link rel="stylesheet" href="./_shared.css">',
    "another path": '<link rel="stylesheet" href="/other.css">',
    "a query on the address": '<link rel="stylesheet" href="/_shared.css?v=2">',
    "a preload": '<link rel="preload" href="/_shared.css" as="style">',
    "an alternate sheet": '<link rel="alternate stylesheet" href="/_shared.css">',
    "no rel": '<link href="/_shared.css">',
    "no href": '<link rel="stylesheet">',
    "an icon": '<link rel="icon" href="/_shared.css">',
    "a comment": f"<!-- {LATEST} -->",
    "a script's text": f"<script>var s = '{LATEST}';</script>",
    "a style's text": f"<style>/* {LATEST} */</style>",
    "an attribute's text": f"<div data-x='{LATEST}' title=\"{PINNED}\"></div>",
    "a template attribute": f'<template data-html="{LATEST.replace(chr(34), "&quot;")}"></template>',
    "visible text": "<p>write &lt;link rel=stylesheet href=/_shared.css&gt;</p>",
}


@pytest.mark.parametrize("why", sorted(_UNTOUCHED))
def test_it_is_left_alone(why):
    page = _page(_UNTOUCHED[why])
    assert inline_shared_for_render(page) is page


def test_a_real_link_beside_a_fake_one_is_the_only_one_replaced():
    page = _page(f"<!-- {LATEST} -->{LATEST}<div data-x='{LATEST}'></div>")
    out = inline_shared_for_render(page)
    assert out.count(f"<!-- {LATEST} -->") == 1
    assert out.count(f"<div data-x='{LATEST}'></div>") == 1
    assert out.count("<style>") == 1
    assert out.count("<link") == 2  # the two fakes


def test_a_page_with_no_link_comes_back_unchanged():
    page = _page("<style>body{margin:0}</style>")
    assert inline_shared_for_render(page) is page
    assert inline_shared_for_render("") == ""
    assert inline_shared_for_render("just words") == "just words"


# --- the two ways a sheet is not pasted ----------------------------------------------


def test_a_sheet_that_would_close_the_style_is_not_inlined(monkeypatch):
    # No sheet does today; the link is kept if one ever does.
    monkeypatch.setattr(
        templates, "shared_css", lambda: ("a{}\n</STYLE><script>x</script>", '"e"')
    )
    page = _page(LATEST)
    assert inline_shared_for_render(page) is page


def test_a_page_the_sheet_would_push_over_the_render_cap_is_not_inlined(monkeypatch):
    page = _page(LATEST)
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", len(page) + 100)
    assert not rendercore.too_big_to_render(page)
    assert inline_shared_for_render(page) is page
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", len(page) + 10**6)
    assert "<link" not in inline_shared_for_render(page)


def test_a_page_the_parser_cannot_read_is_left_as_it_is():
    # A quote before the tag's end sends it down the one-attribute-at-a-time path, which
    # refuses more than MAX_TAG_ATTRIBUTES: TooComplex, and the page goes on unchanged.
    page = _page(LATEST) + '<a title="q" ' + "x " * 5000 + ">"
    assert inline_shared_for_render(page) is page


# --- the renderer is handed the inlined copy --------------------------------------------


class _Seen(Exception):
    def __init__(self, html):
        self.html = html


PAGE = _page(LATEST)


def _is_inlined(html: str) -> bool:
    return "<link" not in html and templates.shared_css()[0] in html


@pytest.mark.parametrize("remote", [False, True])
def test_a_thumbnail_render_is_handed_the_inlined_page(monkeypatch, remote):
    def grab_html(*args, **kwargs):
        raise _Seen(next(a for a in args if isinstance(a, str) and "<html" in a))

    monkeypatch.setattr(rendercore, "screenshot", grab_html)
    monkeypatch.setattr(renderwire, "call", grab_html)
    if remote:
        from ream import settings

        ctx = settings.override(renderer_url="http://127.0.0.1:9")
    else:
        monkeypatch.setenv("REAM_BROWSER", "/bin/true")
        ctx = None
    with theme.override(None):
        try:
            if ctx is None:
                thumbs.render_report(PAGE)
            else:
                with ctx:
                    thumbs.render_report(PAGE)
        except _Seen as seen:
            assert _is_inlined(seen.html)
        else:
            pytest.fail("the renderer was never reached")


@pytest.mark.parametrize("remote", [False, True])
def test_a_screenshot_is_handed_the_inlined_page_and_the_stored_page_keeps_its_link(
    monkeypatch, remote
):
    stored = types.SimpleNamespace(body=PAGE, version=3)
    monkeypatch.setattr(store, "get_body", lambda *a, **k: stored)

    def grab_html(_where, html, _request):
        raise _Seen(html)

    monkeypatch.setattr(rendercore, "shoot", grab_html)
    monkeypatch.setattr(renderwire, "call_shot", grab_html)
    request = renderwire.ShotRequest(1280, "light", None, None)
    if remote:
        from ream import settings

        ctx = settings.override(renderer_url="http://127.0.0.1:9")
    else:
        monkeypatch.setenv("REAM_BROWSER", "/bin/true")
        ctx = None
    with theme.override(None):
        try:
            if ctx is None:
                shots.take(None, "agent", "pageid", None, request)
            else:
                with ctx:
                    shots.take(None, "agent", "pageid", None, request)
        except _Seen as seen:
            assert _is_inlined(seen.html)
        else:
            pytest.fail("the renderer was never reached")
    assert stored.body == PAGE
    assert LATEST in stored.body
