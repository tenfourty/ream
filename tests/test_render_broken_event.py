"""`page_render_broken`: the background render stored `broken`, so the page's agent is told
(13 Dec 2026). Once per broken version; again only after a version in between rendered `ok`;
`unchecked` neither writes nor resets. Driven through `store.save_render_errors`, the function
the background render calls."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ream import events, keys, settings, store
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
HOST = "artifacts.tenfourty.site"
LEGACY = {"MCP-Protocol-Version": "2025-11-25"}
BROKEN = [
    {"kind": "script_error", "detail": "ReferenceError: SECRET-DETAIL"},
    {"kind": "script_error", "detail": "again"},
    {"kind": "missing_file", "detail": "logo.png"},
]


def _version(db, page_id, body):
    """Publish `body` as the page's next version; returns its number."""
    current = store.get_body(db, "seat", page_id).revision
    return store.patch(db, "seat", page_id, body, current).version


def _kinds(db, agent="seat"):
    return [e.kind for e in events.list_for_agent(db, agent)]


def _render(db, page_id, n, verdict, findings=None):
    store.save_render_errors(db, page_id, n, [], verdict, findings)


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "Board", PAGE.format("v1")).id


def test_a_broken_render_tells_the_page_agent_once(db, page):
    _render(db, page, 1, "broken", BROKEN)
    (e,) = events.list_for_agent(db, "seat")
    assert e.kind == "page_render_broken" and e.artifact_id == page
    assert e.ref_id == "1" and e.actor == "artifacts"
    assert e.summary == "version 1 rendered broken: script_error x2, missing_file x1"
    assert "SECRET-DETAIL" not in e.summary
    # the same version stored again says nothing more
    _render(db, page, 1, "broken", BROKEN)
    assert _kinds(db) == ["page_render_broken"]


def test_a_broken_render_without_findings_still_tells(db, page):
    _render(db, page, 1, "broken")
    (e,) = events.list_for_agent(db, "seat")
    assert e.summary == "version 1 rendered broken"


def test_ok_and_unchecked_alone_write_nothing(db, page):
    _render(db, page, 1, "ok", [])
    _render(db, page, 1, "unchecked", [{"kind": "unchecked", "detail": "x"}])
    _render(db, page, 1, None)
    assert _kinds(db) == []


def test_consecutive_broken_versions_tell_once(db, page):
    _render(db, page, 1, "broken", BROKEN)
    n2 = _version(db, page, PAGE.format("v2"))
    _render(db, page, n2, "broken", BROKEN)
    n3 = _version(db, page, PAGE.format("v3"))
    _render(db, page, n3, "broken", BROKEN)
    assert _kinds(db) == ["page_render_broken"]


def test_ok_between_broken_versions_tells_again(db, page):
    _render(db, page, 1, "broken", BROKEN)
    n2 = _version(db, page, PAGE.format("v2"))
    _render(db, page, n2, "ok", [])
    n3 = _version(db, page, PAGE.format("v3"))
    _render(db, page, n3, "broken", [{"kind": "blank", "detail": ""}])
    got = events.list_for_agent(db, "seat")
    assert [(e.kind, e.ref_id) for e in got] == [
        ("page_render_broken", "1"),
        ("page_render_broken", str(n3)),
    ]
    assert got[1].summary == f"version {n3} rendered broken: blank x1"


def test_unchecked_neither_writes_nor_resets(db, page):
    _render(db, page, 1, "broken", BROKEN)
    n2 = _version(db, page, PAGE.format("v2"))
    _render(db, page, n2, "unchecked", [{"kind": "unchecked", "detail": "x"}])
    n3 = _version(db, page, PAGE.format("v3"))
    _render(db, page, n3, "broken", BROKEN)
    assert _kinds(db) == ["page_render_broken"]
    # and an unchecked version first does not make a later broken one silent
    other = store.publish(db, "seat", "Other", PAGE.format("o")).id
    _render(db, other, 1, "unchecked", [{"kind": "unchecked", "detail": "x"}])
    m2 = _version(db, other, PAGE.format("o2"))
    _render(db, other, m2, "broken", BROKEN)
    assert [e.artifact_id for e in events.list_for_agent(db, "seat")][-1] == other


def test_the_kind_is_registered_and_in_a_plain_feed():
    assert "page_render_broken" in events.KINDS
    assert "page_render_broken" not in events.WATCHED_KINDS


def test_a_failed_write_leaves_no_event(db, page, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(events, "emit", boom)
    with pytest.raises(RuntimeError):
        _render(db, page, 1, "broken", BROKEN)
    monkeypatch.undo()
    assert store.render_report(db, page)["rendered"] is False
    assert _kinds(db) == []


def test_it_reaches_the_owner_through_events_and_not_another_key(db, page):
    mine, _ = keys.mint(db, agent="seat")
    theirs, _ = keys.mint(db, agent="other")
    _render(db, page, 1, "broken", BROKEN)
    api = TestClient(create_gallery_app(db), base_url="https://testserver")
    got = api.get("/api/v1/events", headers={"Authorization": f"Bearer {mine}"}).json()
    assert [(e["kind"], e["artifact_id"], e["ref_id"]) for e in got] == [
        ("page_render_broken", page, "1")
    ]
    for q in ("", "?include=watched"):
        none = api.get(
            f"/api/v1/events{q}", headers={"Authorization": f"Bearer {theirs}"}
        ).json()
        assert none == []


def _whats_new(db, token):
    client = TestClient(create_app(db), follow_redirects=False)
    with settings.override(mcp_public_url=f"https://{HOST}"):
        out = client.post(
            "/mcp",
            headers={
                "host": HOST,
                "content-type": "application/json",
                "authorization": f"Bearer {token}",
                **LEGACY,
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "whats_new", "arguments": {"since": 0}},
            },
        ).json()["result"]
    assert out["isError"] is False
    return out["structuredContent"]["events"]


def test_it_reaches_whats_new_for_the_owner_and_not_another_key(db, page):
    mine, _ = keys.mint(db, agent="seat")
    theirs, _ = keys.mint(db, agent="other")
    _render(db, page, 1, "broken", BROKEN)
    got = _whats_new(db, mine)
    assert [e["kind"] for e in got] == ["page_render_broken"]
    assert "script_error x2" in got[0]["summary"]
    assert _whats_new(db, theirs) == []


def test_it_wakes_a_waiter(db, page):
    _render(db, page, 1, "broken", BROKEN)
    rows = events.wait_for_agent(
        db, "seat", since=0, limit=10, seconds=0.2, exclude_actor="seat"
    )
    assert [r.kind for r in rows] == ["page_render_broken"]
