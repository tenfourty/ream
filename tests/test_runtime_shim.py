"""Live pages slice 2, step 5: the runtime in the page (`content.runtime_shim`) and the mint in `_serve`."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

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
    assert (
        len(content_mod.runtime_shim({"g": "https://g.example"}).encode())
        <= content_mod.RUNTIME_MAX_BYTES + 300
    )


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
    assert cfg["t"]
    assert cfg["user"] == {"id": "jeremy", "owner": True, "write": True}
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


def test_the_size_cap_is_the_slice_3_one():
    assert content_mod.RUNTIME_MAX_BYTES == 12000
    assert len(content_mod.RUNTIME_JS.encode()) <= 12000


def _reader_of(db, person="ana"):
    with db.connect() as conn:
        conn.execute(
            "insert into agent_person (agent, person, set_at, set_by)"
            " values ('seat', %s, %s, 'jeremy')",
            (person, datetime(2026, 12, 21, tzinfo=UTC)),
        )


def _config_for(db, rules, person, monkeypatch):
    page = make(db, rules)
    if person != "jeremy":
        _reader_of(db, person)
    c = client_for(db, page, monkeypatch)
    html = c.get(
        f"/p/{frame_pass.mint(db, page.id, person=person)}/", headers=FRAMED
    ).text
    return config_of(html)


def test_write_is_in_the_config_only_for_a_person_a_rule_lets_write(db, monkeypatch):
    # the owner writes at admin: a rule needing admin is met; another person at interact is not
    assert _config_for(db, RULES, "jeremy", monkeypatch)["user"]["write"] is True
    assert _config_for(db, RULES, "ana", monkeypatch)["user"]["write"] is False


def test_write_follows_the_rules_level_for_another_person(db, monkeypatch):
    rules = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
    assert _config_for(db, rules, "ana", monkeypatch)["user"]["write"] is True


def test_write_for_a_self_rule_needs_only_a_person(db, monkeypatch):
    rules = {
        "rules": [
            {"path": "", "read": "view", "write": "owner"},
            {"path": "users/{self}", "read": "self", "write": "self"},
        ]
    }
    assert _config_for(db, rules, "ana", monkeypatch)["user"]["write"] is True


def test_no_write_when_every_rule_needs_the_owner(db, monkeypatch):
    rules = {"rules": [{"path": "", "read": "view", "write": "owner"}]}
    assert _config_for(db, rules, "jeremy", monkeypatch)["user"]["write"] is False


def test_the_token_answer_carries_write(db, monkeypatch):
    page = make(db, RULES)
    c = client_for(db, page, monkeypatch)
    c.headers.update({"origin": "https://x"})
    got = c.post(
        "/_db/token", json={"pass": frame_pass.mint(db, page.id, person="jeremy")}
    )
    assert got.status_code == 200
    assert got.json()["write"] is True


def test_a_self_read_rule_is_met_by_the_persons_token(db, monkeypatch):
    """`self_id` is the person on the view token's reads too: `/_db/doc`, `/_db/query`."""
    from ream import pagedb, viewtoken

    rules = {
        "rules": [
            {"path": "users/{self}", "read": "self", "write": "admin"},
        ]
    }
    page = make(db, rules)
    ops = pagedb.check_ops(
        [
            {"op": "set", "path": "users/ana", "data": {"n": 1}},
            {"op": "set", "path": "users/bob", "data": {"n": 2}},
        ]
    )
    pagedb.apply(db, None, "seat", page.id, ops, None)
    _reader_of(db, "ana")
    c = client_for(db, page, monkeypatch)
    spent = frame_pass.spend(db, frame_pass.mint(db, page.id, person="ana"), page.id)
    token = viewtoken.mint_from_pass(db, spent).token
    auth = {"authorization": f"Bearer {token}"}
    mine = c.get("/_db/doc?path=users/ana", headers=auth).json()
    theirs = c.get("/_db/doc?path=users/bob", headers=auth).json()
    assert mine["exists"] is True and mine["data"] == {"n": 1}
    assert theirs["exists"] is False
    listed = c.get("/_db/query?c=users", headers=auth).json()
    assert [i["path"] for i in listed["items"]] == ["users/ana"]
