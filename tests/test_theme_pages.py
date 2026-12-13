"""Theming, slice 3 (docs/agent/specs/2026-12-08-theming-design.md): pages.

One standard set (docs/decisions.md, "Theming: one standard colour set"): the token names
`templates/_shared.css` shares with the gallery are written into it from `design.py`. The
active theme's block follows the standard sheet in `/_shared.css` and in a template as
served; a markdown page takes the theme when it is published and keeps it.
"""

import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ream import design, keys, markdown, store, templates, textvars, theme
from ream.app import create_gallery_app
from ream.content import create_content_app

SHARED = Path(templates.DIR) / "_shared.css"
_THEME = b'schema = 1\nname = "acme"\n[light]\naccent = "#0a5cc2"\n[dark]\naccent = "#7fb2f5"\n'
_OTHER = b'schema = 1\nname = "other"\n[light]\naccent = "#8a2be2"\n'
_DOC = "# Weekly status\n\nSome words.\n"


def _themed(data: bytes = _THEME) -> theme.Theme:
    return theme.parse(data)


def _on_disk() -> str:
    return SHARED.read_text(encoding="utf-8")


# --- one standard set: _shared.css and design.py agree ------------------------------


def test_the_shared_names_are_the_gallerys_values():
    text = _on_disk()
    assert design.sync_shared_css(text) == text, (
        "_shared.css has drifted from design.py: run scripts/sync-templates.py"
    )


def test_the_drift_check_can_fail():
    stale = _on_disk().replace(design.light("muted"), "#6c6d64", 1)
    assert stale != _on_disk()
    assert design.sync_shared_css(stale) != stale


def test_a_file_that_lost_a_token_span_is_refused_not_passed():
    text = _on_disk()
    with pytest.raises(ValueError):
        design.sync_shared_css(text.replace("design tokens (dark)", "gone", 1))
    with pytest.raises(ValueError):
        design.sync_shared_css("")


def test_every_shared_name_is_in_the_sheet_once_per_scheme_it_has():
    text = _on_disk()
    light, dark = design.page_tokens("light"), design.page_tokens("dark", " " * 6)
    for name in design.PAGE_SHARED:
        value = design.BY_NAME[name]
        assert f"--{name}:{value.light};" in light
        assert (f"--{name}:{value.dark};" in dark) == (value.dark is not None)
    assert light in text and dark in text


def test_the_page_only_names_stay_the_pages_own():
    text = _on_disk()
    for name in ("wait", "bar", "bar-soft"):
        assert name not in design.BY_NAME
        assert text.count(f"--{name}:") == 3  # light, dark, and dark by choice


def test_the_page_rule_is_the_ink_in_both_schemes():
    assert _on_disk().count("--rule:var(--ink);") == 3
    assert theme._RULE_STANDARD == (design.light("ink"), design.dark("ink"))


def test_the_three_hard_coded_stacks_are_tokens():
    text = _on_disk()
    assert "--sans:" in text
    assert not re.search(
        r"font(-family)?:[^;}]*ui-(sans-serif|monospace)",
        text.replace(design.page_tokens("light"), ""),
    )
    assert text.count("var(--sans)") == 2 and "font-family:var(--mono)" in text


def test_muted_meets_aa_on_paper_and_card_in_both_schemes():
    rows = [r for r in theme.contrasts(theme.Theme()) if r.fg == "muted"]
    assert len(rows) == 4
    assert all(r.floor == 4.5 and r.ratio >= 4.5 for r in rows), rows


# --- no theme: nothing changes ------------------------------------------------------


@pytest.fixture()
def published(db):
    keys.mint(db, agent="ops-seat")
    return store.publish(
        db, "ops-seat", "Board", "<!doctype html><html><body>hi</body></html>"
    )


@pytest.fixture()
def client(db, published, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{published.id}.tenfourty.com"})
    return c


def test_with_no_theme_the_sheet_is_the_file_and_nothing_more(client):
    expected = textvars.render(_on_disk())
    with theme.override(None):
        css, etag = templates.shared_css()
        got = client.get("/_shared.css")
    assert css == expected and got.text == expected
    assert etag == f'"{hashlib.sha256(expected.encode()).hexdigest()[:16]}"'
    assert got.headers["etag"] == etag
    # exactly the file's three root blocks: light, the device's dark (not when light is chosen),
    # and the dark a reader's choice sets
    assert css.count(":root{") == 1
    assert css.count(":root:not([data-theme=light]){") == 1
    assert css.count(":root[data-theme=dark]{") == 1


def test_with_no_theme_a_template_is_the_rendered_file():
    with theme.override(None):
        for name in templates.names():
            assert templates.body(name) == textvars.render(templates.raw(name))


# --- a theme: the block follows the standard sheet ----------------------------------


def test_a_theme_block_follows_the_sheet_and_moves_the_etag(client):
    with theme.override(None):
        plain, plain_etag = templates.shared_css()
    active = _themed()
    block = active.css()
    assert block
    with theme.override(active):
        got = client.get("/_shared.css")
    assert got.text == plain + block
    assert got.text.index(design.page_tokens("light")) < got.text.index(block)
    assert got.headers["etag"] != plain_etag


def test_the_themed_etag_is_content_derived_and_a_conditional_get_is_304(client):
    with theme.override(_themed()):
        first = client.get("/_shared.css")
        again = client.get(
            "/_shared.css", headers={"if-none-match": first.headers["etag"]}
        )
        assert again.status_code == 304 and again.content == b""
    with theme.override(_themed(_OTHER)):
        other = client.get("/_shared.css")
        assert other.headers["etag"] != first.headers["etag"]
        # a browser holding the first theme's validator is given the new sheet
        stale = client.get(
            "/_shared.css", headers={"if-none-match": first.headers["etag"]}
        )
        assert stale.status_code == 200 and "#8a2be2" in stale.text
    with theme.override(None):
        # and the plain sheet's validator does not match a themed sheet
        plain = client.get("/_shared.css")
    with theme.override(_themed()):
        assert (
            client.get(
                "/_shared.css", headers={"if-none-match": plain.headers["etag"]}
            ).status_code
            == 200
        )


def test_every_template_carries_the_block_once_after_the_shared_block():
    active = _themed()
    block = active.css().rstrip("\n")
    with theme.override(active):
        for name in templates.names():
            body = templates.body(name)
            assert body.count(block) == 1, name
            assert body.index(templates.SHARED_END) < body.index(block), name
            # the theme follows the floor's tokens, which are what it overrides
            assert body.index("--paper:") < body.index(block), name
            assert body.index(block) < body.index("</style>"), name
    # the files on disk are untouched
    assert all(block not in templates.raw(n) for n in templates.names())


# --- markdown pages take the theme when made, then keep it --------------------------


@pytest.fixture()
def api(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    token, _ = keys.mint(db, agent="md-seat")
    return TestClient(create_gallery_app(db=db)), {"Authorization": f"Bearer {token}"}


def _publish(api) -> str:
    client, auth = api
    r = client.post(
        "/api/v1/pages", json={"body": _DOC, "format": "markdown"}, headers=auth
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_a_markdown_page_is_themed_at_publish_and_never_rewritten(api, db):
    active = _themed()
    block = active.css()
    with theme.override(active):
        themed_id = _publish(api)
    stored = store.get_body(db, "md-seat", themed_id).body
    assert block in stored
    # the theme changes, and then goes: the stored page is as it was made
    with theme.override(_themed(_OTHER)):
        assert store.get_body(db, "md-seat", themed_id).body == stored
    with theme.override(None):
        assert store.get_body(db, "md-seat", themed_id).body == stored
        plain_id = _publish(api)
    assert block not in store.get_body(db, "md-seat", plain_id).body
    # and a page made under no theme does not gain one later
    with theme.override(active):
        assert block not in store.get_body(db, "md-seat", plain_id).body


def test_a_rendered_markdown_page_inlines_the_themed_sheet():
    with theme.override(_themed()):
        page, _ = markdown.render_page(_DOC)
        assert templates.shared_css()[0] in page


def test_a_template_without_the_end_marker_is_an_error_under_a_theme(monkeypatch):
    monkeypatch.setattr(templates, "raw", lambda name: "<style>:root{}</style>")
    with theme.override(None):
        assert templates.body("project-status") == "<style>:root{}</style>"
    with theme.override(_themed()), pytest.raises(ValueError, match="project-status"):
        templates.body("project-status")
