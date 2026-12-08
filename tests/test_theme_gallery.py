"""Theming, slice 2 (docs/agent/specs/2026-12-08-theming-design.md): the gallery's stylesheet
is `design.ROOT_CSS + theme.css() + _RULES`, and with no theme it is what it always was."""

from fastapi.testclient import TestClient

from ream import design, gallery, store, theme
from ream.app import create_gallery_app

_PAGE = "<!doctype html><html><head></head><body>x</body></html>"
_AUTH = {"Remote-User": "jeremy"}
_THEME = b'schema = 1\nname = "acme"\n[light]\naccent = "#0a5cc2"\n'


def _themed() -> theme.Theme:
    return theme.parse(_THEME)


def _sheet(html: str) -> str:
    start = html.index("<style>") + len("<style>")
    return html[start : html.index("</style>", start)]


def test_with_no_theme_the_stylesheet_is_the_standard_one_byte_for_byte():
    with theme.override(None):
        assert gallery._css() == design.ROOT_CSS + gallery._RULES
        assert gallery._css() is gallery._CSS


def test_a_theme_sits_between_the_standard_root_and_the_rules():
    active = _themed()
    block = active.css()
    assert block
    with theme.override(active):
        css = gallery._css()
    assert css == design.ROOT_CSS + block + gallery._RULES


def test_the_themed_stylesheet_is_built_once_for_one_theme():
    active = _themed()
    with theme.override(active):
        assert gallery._css() is gallery._css()
    other = _themed()  # equal values, another object: rebuilt, same text
    with theme.override(other):
        assert gallery._css() == design.ROOT_CSS + other.css() + gallery._RULES


def test_the_wall_and_a_page_view_carry_the_themed_block(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    client = TestClient(create_gallery_app(db))
    with theme.override(_themed()):
        block = theme.css()
        for path in ("/", f"/a/{published.id}"):
            sheet = _sheet(client.get(path, headers=_AUTH).text)
            assert design.ROOT_CSS + block + gallery._RULES in sheet
    with theme.override(None):
        sheet = _sheet(client.get("/", headers=_AUTH).text)
        assert block not in sheet and sheet.startswith(design.ROOT_CSS)


def test_every_shell_page_takes_the_theme_the_sign_in_pages_included():
    with theme.override(_themed()):
        html = gallery._shell("Sign in", "<p>x</p>", home=False, profile=False)
        assert theme.css() in _sheet(html)


def test_the_security_headers_are_the_same_with_and_without_a_theme(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    client = TestClient(create_gallery_app(db))

    def headers(path: str) -> dict[str, str]:
        got = client.get(path, headers=_AUTH).headers
        return {k: v for k, v in got.items() if k not in ("content-length", "etag")}

    for path in ("/", f"/a/{published.id}"):
        with theme.override(None):
            plain = headers(path)
        with theme.override(_themed()):
            themed = headers(path)
        assert plain == themed
        assert "content-security-policy" in plain
