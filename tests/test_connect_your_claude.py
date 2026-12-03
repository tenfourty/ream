"""The "Connect your Claude" section of the Machines page (runcove-5t3oj.92, piece 3): the
address to paste into Claude.ai and three steps, shown only while sign-in is on and `/mcp` is
served, with the address read from settings and never from the request."""

import pytest
from fastapi.testclient import TestClient

from ream import keys, oauth, settings
from ream.app import create_gallery_app

PUBLIC = "https://artifacts.tenfourty.site"
HEADING = "Connect your Claude"


@pytest.fixture()
def gallery(db):
    return TestClient(create_gallery_app(db))


def _section(page: str) -> str:
    start = page.index('<div class="cx mx-connect">')
    return page[start : page.index("</section></div>", start)]


def test_with_sign_in_on_the_section_has_the_address_and_three_steps(gallery):
    with settings.override(mcp_public_url=PUBLIC, mcp_sign_in="on"):
        page = gallery.get("/machines").text
    section = _section(page)
    assert HEADING in section
    assert f"<pre>{PUBLIC}/mcp</pre>" in section
    assert section.count("<li>") == 3
    assert "custom connector" in section
    assert "consent screen" in section
    assert "what is waiting on me" in section


def test_the_section_shows_after_an_action_on_the_page_too(db, gallery):
    _t, key_id = keys.mint(db, agent="laptop")
    with settings.override(mcp_public_url=PUBLIC, mcp_sign_in="on"):
        page = gallery.post(
            f"/machines/{key_id}/revoke", headers={"sec-fetch-site": "same-origin"}
        ).text
    assert f"<pre>{PUBLIC}/mcp</pre>" in page


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"mcp_public_url": PUBLIC},
        {"mcp_public_url": PUBLIC, "mcp_sign_in": "off"},
        {"mcp_sign_in": "on"},
    ],
)
def test_the_section_is_absent_unless_sign_in_is_on_and_the_url_is_set(
    gallery, overrides
):
    with settings.override(**overrides):
        page = gallery.get("/machines").text
    assert HEADING not in page
    assert "mx-connect" not in page
    assert "/mcp" not in page


def test_with_sign_in_off_the_page_is_what_it_was(db, gallery):
    keys.mint(db, agent="laptop")
    with settings.override(mcp_public_url=PUBLIC, mcp_sign_in="off"):
        off = gallery.get("/machines").text
    with settings.override():
        plain = gallery.get("/machines").text
    assert off == plain


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example"},
        {"host": "evil.example", "x-forwarded-host": "evil.example"},
        {"x-forwarded-host": "evil.example", "x-forwarded-proto": "http"},
        {"origin": "https://evil.example", "forwarded": "host=evil.example"},
    ],
)
def test_the_address_comes_from_settings_never_from_the_request(gallery, headers):
    with settings.override(mcp_public_url=PUBLIC, mcp_sign_in="on"):
        page = gallery.get("/machines", headers=headers).text
    assert f"<pre>{PUBLIC}/mcp</pre>" in page
    assert "evil.example" not in page


def test_no_token_key_client_secret_or_cookie_is_in_the_section(db, gallery, tmp_path):
    token, _ = keys.mint(db, agent="laptop")
    secret_file = tmp_path / "client-secret"
    secret_file.write_text("canary-client-secret-value\n")
    with settings.override(
        mcp_public_url=PUBLIC,
        mcp_sign_in="on",
        oidc_issuer="https://id.tenfourty.site",
        oidc_client_id="canary-client-id",
        oidc_client_secret_file=str(secret_file),
    ):
        response = gallery.get(
            "/machines",
            headers={
                "authorization": f"Bearer {token}",
                "cookie": "__Host-ream_session=canary-cookie-value",
            },
        )
    section = _section(response.text)
    for needle in (
        token,
        "art_",
        "canary-client-secret-value",
        "canary-client-id",
        "canary-cookie-value",
        "set-cookie",
        str(secret_file),
    ):
        assert needle not in section
    # The address is the one thing in it that comes from settings.
    assert section.count("https://") == 1


def test_the_shown_address_is_html_escaped(gallery, monkeypatch):
    # The address is read from settings, but it is printed as text in a page: a character
    # that means something in HTML is shown, never obeyed.
    hostile = 'https://a.example/mcp?x=<b onclick="y">&z=1'
    monkeypatch.setattr(oauth, "resource", lambda: hostile)
    with settings.override(mcp_public_url=PUBLIC, mcp_sign_in="on"):
        page = gallery.get("/machines").text
    section = _section(page)
    assert "<pre>https://a.example/mcp?x=&lt;b onclick=" in section
    assert "&gt;&amp;z=1</pre>" in section
    assert "<b onclick" not in page
    assert 'onclick="y"' not in page
