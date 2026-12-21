"""Live pages slice 2, step 5: the runtime in the page (`content.runtime_shim`) and the mint in `_serve`."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from ream import content as content_mod
from ream import frame_pass, keys, store, viewlimits
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hi</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
FRAMED = {"sec-fetch-dest": "iframe"}


@pytest.fixture(autouse=True)
def _fresh_limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


def make(db, rules):
    keys.mint(db, agent="seat")
    page = store.publish(db, "seat", "t", PAGE, db_rules=rules, agents_can_read=False)
    store.patch(db, "seat", page.id, PAGE.replace("hi", "hi two"), page.revision)
    return page


def client_for(db, page, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{page.id}.tenfourty.com"})
    return c


def tokens(db):
    with db.connect() as conn:
        return conn.execute("select count(*) from view_token").fetchone()[0]


def config_of(html):
    """The argument the page's runtime was called with."""
    found = re.search(r"\}\)\((\{.*?\})\);</script>", html)
    assert found, "no runtime script"
    return json.loads(found.group(1))


def test_the_runtime_is_within_its_size_budget():
    assert len(content_mod.RUNTIME_JS.encode()) <= content_mod.RUNTIME_MAX_BYTES
    assert len(content_mod.runtime_shim({"g": "https://g.example"}).encode()) <= 6700


def test_window_claude_is_still_the_null_stub():
    assert content_mod.SHIM == "<script>window.claude={use:async(n)=>null};</script>"
    assert "window.claude" not in content_mod.RUNTIME_JS


def test_the_inert_shim_gives_runtime_null():
    assert "window.runtime={use:async()=>null}" in content_mod.INERT_SHIM
    assert "window.claude={use:async(n)=>null}" in content_mod.INERT_SHIM
    assert "window.storage=null" in content_mod.INERT_SHIM


def test_script_json_escapes_a_closing_script_tag():
    shim = content_mod.runtime_shim({"g": "https://g", "user": {"id": "</script><b>&"}})
    assert shim.count("</script>") == 1
    assert shim.endswith("</script>")
    assert "\\u003c/script\\u003e" in shim


def test_the_runtime_never_builds_a_url_from_the_token():
    js = content_mod.RUNTIME_JS
    assert "authorization:" in js
    # `tok` is read in exactly the two Authorization headers, and never joined into a URL
    assert js.count("+tok") == js.count('"Bearer "+tok') == 2
    assert "?token" not in js and "&token" not in js and "access_token" not in js
    assert "location" not in js


def test_a_live_page_with_a_database_gets_a_token_for_its_reader(db, monkeypatch):
    page = make(db, RULES)
    c = client_for(db, page, monkeypatch)
    html = c.get(
        f"/p/{frame_pass.mint(db, page.id, person='jeremy')}/", headers=FRAMED
    ).text
    cfg = config_of(html)
    assert cfg["t"] and cfg["user"] == {"id": "jeremy", "owner": True}
    assert cfg["g"] == content_mod.gallery_origin()
    assert tokens(db) == 1
    # the token is in the script only: not in any URL, link or attribute
    assert html.count(cfg["t"]) == 1


def test_no_token_for_a_page_without_a_database(db, monkeypatch):
    page = make(db, None)
    c = client_for(db, page, monkeypatch)
    html = c.get(
        f"/p/{frame_pass.mint(db, page.id, person='jeremy')}/", headers=FRAMED
    ).text
    assert "t" not in config_of(html)
    assert tokens(db) == 0


def test_no_token_for_an_older_version_or_a_changes_view(db, monkeypatch):
    page = make(db, RULES)
    c = client_for(db, page, monkeypatch)
    older = c.get(
        f"/p/{frame_pass.mint(db, page.id, 1, person='jeremy')}/", headers=FRAMED
    ).text
    assert "window.runtime={use:async()=>null}" in older
    marked = c.get(
        f"/p/{frame_pass.mint(db, page.id, changes_from=1, person='jeremy')}/",
        headers=FRAMED,
    ).text
    assert tokens(db) == 0
    assert "authorization" not in older + marked
