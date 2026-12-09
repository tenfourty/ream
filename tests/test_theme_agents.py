"""Theming, slice 4 (docs/agent/specs/2026-12-08-theming-design.md, "Agent equivalence"): the
agents' twin of the gallery's look. `GET /api/v1/theme` answers the effective tokens, with an
ETag and a 304; it is read-only; and the onboarding text names the route with no values."""

import json

import pytest
from fastapi.testclient import TestClient

from ream import design, keys, onboarding, theme
from ream.app import create_gallery_app

_THEME = (
    b'schema = 1\nname = "acme"\n[light]\naccent = "#0a5cc2"\n'
    b'[dark]\naccent = "#8ab8ff"\n[fonts]\nsans = "Inter, sans-serif"\n'
)
_SENTENCE = "link `/_shared.css` to take this deployment's look; `GET /api/v1/theme` says what it is."


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def head(db):
    token, _ = keys.mint(db, agent="ops-seat")
    return {"Authorization": f"Bearer {token}"}


def test_with_no_theme_it_is_the_standard_look_and_no_name(api, head):
    with theme.override(None):
        got = api.get("/api/v1/theme", headers=head)
    assert got.status_code == 200
    body = got.json()
    assert body["schema"] == 1 and body["name"] is None
    assert body["stylesheet"] == "/_shared.css"
    assert body["light"]["accent"] == design.light("accent")
    assert body["dark"]["accent"] == design.dark("accent")
    assert body["light"]["bar"] == theme.standard("bar", 0)
    assert set(body["fonts"]) == {"sans", "display", "mono"}
    assert body["fonts"]["display"] == design.light("display")
    assert set(body["light"]) == set(body["dark"]) == set(theme.COLOUR_KEYS)
    assert got.headers["cache-control"] == "private, max-age=300"
    assert got.headers["etag"] == f'"{body["etag"]}"'


def test_a_theme_is_laid_over_the_standard_look(api, head):
    with theme.override(theme.parse(_THEME)):
        body = api.get("/api/v1/theme", headers=head).json()
    assert body["name"] == "acme"
    assert body["light"]["accent"] == "#0a5cc2" and body["dark"]["accent"] == "#8ab8ff"
    assert body["light"]["paper"] == design.light("paper")  # untouched: standard
    assert body["fonts"]["sans"] == '"Inter",sans-serif'
    assert body["fonts"]["mono"] == design.light("mono")


def test_the_etag_changes_with_the_theme_and_answers_304(api, head):
    with theme.override(None):
        first = api.get("/api/v1/theme", headers=head)
        tag = first.headers["etag"]
        again = api.get("/api/v1/theme", headers={**head, "If-None-Match": tag})
        assert again.status_code == 304 and again.content == b""
        assert again.headers["etag"] == tag
        assert again.headers["cache-control"] == "private, max-age=300"
        weak = api.get("/api/v1/theme", headers={**head, "If-None-Match": f"W/{tag}"})
        assert weak.status_code == 304
        star = api.get("/api/v1/theme", headers={**head, "If-None-Match": "*"})
        assert star.status_code == 304
        stale = api.get("/api/v1/theme", headers={**head, "If-None-Match": '"nope"'})
        assert stale.status_code == 200
    with theme.override(theme.parse(_THEME)):
        themed = api.get("/api/v1/theme", headers={**head, "If-None-Match": tag})
    assert themed.status_code == 200 and themed.headers["etag"] != tag


def test_a_key_is_needed_and_it_is_read_only(api, head):
    assert api.get("/api/v1/theme").status_code == 401
    assert (
        api.get("/api/v1/theme", headers={"Authorization": "Bearer nope"}).status_code
        == 401
    )
    for method in ("put", "post", "delete", "patch"):
        got = getattr(api, method)("/api/v1/theme", headers=head)
        assert got.status_code == 405


def test_the_body_carries_no_text_of_the_file(api, head):
    with theme.override(theme.parse(_THEME)):
        text = api.get("/api/v1/theme", headers=head).text
    assert json.loads(text)["name"] == "acme"
    assert "<" not in text and "url(" not in text


def test_agents_txt_and_skill_md_say_where_the_look_is_and_hold_no_values():
    with theme.override(theme.parse(_THEME)):
        for text in (
            onboarding.agents_txt("https://r.example"),
            onboarding.skill_md("https://r.example"),
        ):
            assert text.lower().count(_SENTENCE.lower()) == 1
            assert "#0a5cc2" not in text and "acme" not in text
