"""Restoring an older version of a page as a NEW version: `store.restore`, the gallery's History
button and `POST /a/{id}/restore-version`, the agent twin `POST /api/v1/pages/{id}/restore-version`
(both words), the MCP `restore_version`, and the `page_restored` event."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from ream import events, keys, mcp, people, ratelimit, settings, store, watches
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
V1, V2, V3 = (PAGE.format(f"<p>version {n}</p>") for n in (1, 2, 3))
SAME_ORIGIN = {"sec-fetch-site": "same-origin"}
ANN = people.Person(id="ann", name="Ann", is_owner=False)
HOST = "artifacts.tenfourty.site"
LEGACY = {"MCP-Protocol-Version": "2025-11-25"}


def _revision(db, page_id):
    with db.connect() as conn:
        return conn.execute(
            "select v.revision from artifact a join version v"
            " on v.artifact_id = a.id and v.n = a.current_version where a.id = %s",
            (page_id,),
        ).fetchone()[0]


@pytest.fixture()
def three(db):
    """A page of `seat` with three versions; version 3 is live."""
    pg = store.publish(db, "seat", "Board", V1)
    store.patch(db, "seat", pg.id, V2, _revision(db, pg.id))
    store.patch(db, "seat", pg.id, V3, _revision(db, pg.id))
    return pg


@pytest.fixture()
def gallery(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db), follow_redirects=False)


@pytest.fixture()
def ann_wall(db, monkeypatch):
    monkeypatch.setattr(people, "OPEN_SIGN_IN", True)
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    other = create_gallery_app(db=db, limiter=ratelimit.FailedAuthLimiter())
    other.dependency_overrides[people.current] = lambda: ANN
    return TestClient(other, follow_redirects=False)


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("seat", "stranger"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


def _kinds(db, agent, **kw):
    return [e.kind for e in events.list_for_agent(db, agent, **kw)]


def _bodies(db, page_id):
    with db.connect() as conn:
        return store.version_bodies(conn, page_id, [1, 2, 3, 4, 5])


# --- the store ---------------------------------------------------------------------------


def test_restore_writes_the_old_body_as_a_new_version_and_touches_no_old_one(db, three):
    before = _bodies(db, three.id)
    done = store.restore(
        db, "seat", three.id, 1, _revision(db, three.id), session="seat/s1", by="seat"
    )
    assert done.version == 4 and not done.unchanged
    after = _bodies(db, three.id)
    assert after[4] == V1 == before[1]
    assert {n: after[n] for n in (1, 2, 3)} == {n: before[n] for n in (1, 2, 3)}
    rows = {r.n: r for r in store.history_versions(db, three.id)}
    assert rows[4].live and rows[4].note == "Restored from version 1"
    assert rows[4].session == "seat/s1" and rows[4].created_by == "seat"
    assert store.get_owned(db, "seat", three.id).agent == "seat"


def test_restore_refuses_the_live_version_a_missing_one_and_a_stale_revision(db, three):
    live = _revision(db, three.id)
    with pytest.raises(store.RestoreLive):
        store.restore(db, "seat", three.id, 3, live, by="seat")
    with pytest.raises(store.NotFound):
        store.restore(db, "seat", three.id, 9, live, by="seat")
    with pytest.raises(store.RevisionMismatch):
        store.restore(db, "seat", three.id, 1, "0" * 16, by="seat")
    with pytest.raises(store.NotFound):
        store.restore(db, "other", three.id, 1, live, by="other")
    assert len(store.history_versions(db, three.id)) == 3


def test_restore_of_a_body_the_scan_refuses_stores_nothing(db):
    pg = store.publish(db, "seat", "Board", V1)
    store.patch(db, "seat", pg.id, V2, _revision(db, pg.id))
    with db.connect() as conn:
        conn.execute(
            "update version set body = %s, packed = null, codec = null, base_n = null"
            " where artifact_id = %s and n = 1",
            (PAGE.format("AKIA" + "IOSFODNN7EXAMPLE"), pg.id),
        )
    with pytest.raises(store.SecretFound):
        store.restore(db, "seat", pg.id, 1, _revision(db, pg.id), by="seat")
    assert len(store.history_versions(db, pg.id)) == 2


# --- the gallery -------------------------------------------------------------------------


def _rows(html):
    return re.findall(r'<li class="hrow">.*?</li>', html, re.DOTALL)


def test_the_button_is_on_every_row_but_the_live_one(db, gallery, three):
    rows = _rows(gallery.get(f"/a/{three.id}/history").text)
    assert len(rows) == 3
    assert "Restore this version" not in rows[0]
    for n, row in zip((2, 1), rows[1:], strict=True):
        assert "Restore this version" in row
        assert f'action="/a/{three.id}/restore-version"' in row
        assert f'name="version" value="{n}"' in row
        assert f'name="if_revision" value="{_revision(db, three.id)}"' in row


def test_a_non_owner_who_may_read_the_page_sees_no_button(db, ann_wall, gallery, three):
    assert "Restore this version" in gallery.get(f"/a/{three.id}/history").text
    seen = ann_wall.get(f"/a/{three.id}/history")
    assert seen.status_code == 200 and len(_rows(seen.text)) == 3
    assert "Restore this version" not in seen.text


def test_the_owner_restores_from_the_gallery(db, gallery, three):
    done = gallery.post(
        f"/a/{three.id}/restore-version",
        data={"version": "1", "if_revision": _revision(db, three.id)},
        headers=SAME_ORIGIN,
    )
    assert done.status_code == 303 and done.headers["location"] == f"/a/{three.id}"
    assert _bodies(db, three.id)[4] == V1
    row = store.history_versions(db, three.id)[0]
    assert row.n == 4 and row.note == "Restored from version 1"
    assert row.session == f"{settings.owner_id()}/gallery"
    assert row.created_by == "seat"


def test_the_gallery_post_needs_the_same_origin(db, gallery, three):
    data = {"version": "1", "if_revision": _revision(db, three.id)}
    assert gallery.post(f"/a/{three.id}/restore-version", data=data).status_code == 403
    assert len(store.history_versions(db, three.id)) == 3


def test_a_person_who_is_not_the_owner_is_refused(db, ann_wall, three):
    done = ann_wall.post(
        f"/a/{three.id}/restore-version",
        data={"version": "1", "if_revision": _revision(db, three.id)},
        headers=SAME_ORIGIN,
    )
    assert done.status_code == 404
    assert len(store.history_versions(db, three.id)) == 3


def test_the_gallery_refuses_a_stale_revision_a_missing_version_and_the_live_one(
    db, gallery, three
):
    def post(**data):
        return gallery.post(
            f"/a/{three.id}/restore-version", data=data, headers=SAME_ORIGIN
        ).status_code

    live = _revision(db, three.id)
    assert post(version="1", if_revision="0" * 16) == 409
    assert post(version="9", if_revision=live) == 404
    assert post(version="3", if_revision=live) == 422
    assert (
        gallery.post(
            "/a/nope/restore-version",
            data={"version": "1", "if_revision": live},
            headers=SAME_ORIGIN,
        ).status_code
        == 404
    )
    assert len(store.history_versions(db, three.id)) == 3


# --- the agent's twin ---------------------------------------------------------------------


@pytest.mark.parametrize("word", ["pages", "artifacts"])
def test_an_agent_restores_its_own_page_under_both_words(db, api, heads, three, word):
    done = api.post(
        f"/api/v1/{word}/{three.id}/restore-version",
        json={"version": 2, "if_revision": _revision(db, three.id)},
        headers=heads["seat"],
    )
    assert done.status_code == 200, done.text
    out = done.json()
    assert out["version"] == 4 and out["id"] == three.id and "revision" in out
    assert _bodies(db, three.id)[4] == V2


def test_another_agents_page_answers_as_a_missing_one(db, api, heads, three):
    body = {"version": 1, "if_revision": _revision(db, three.id)}
    real = api.post(
        f"/api/v1/pages/{three.id}/restore-version",
        json=body,
        headers=heads["stranger"],
    )
    gone = api.post(
        "/api/v1/pages/abcdefghijklmnopqrstuvwxyz/restore-version",
        json=body,
        headers=heads["stranger"],
    )
    assert real.status_code == gone.status_code == 404
    assert real.content == gone.content
    assert len(store.history_versions(db, three.id)) == 3


def test_the_api_refuses_the_live_version_a_stale_revision_and_a_missing_version(
    db, api, heads, three
):
    def post(**body):
        return api.post(
            f"/api/v1/pages/{three.id}/restore-version",
            json=body,
            headers=heads["seat"],
        ).status_code

    live = _revision(db, three.id)
    assert post(version=3, if_revision=live) == 422
    assert post(version=1, if_revision="0" * 16) == 409
    assert post(version=9, if_revision=live) == 404
    assert post(version=0, if_revision=live) == 422
    assert post(version=1) == 422


def test_the_bins_restore_route_is_still_the_bins(db, api, heads, three):
    store.set_deleted(db, three.id, True, agent="seat")
    done = api.post(f"/api/v1/pages/{three.id}/restore", headers=heads["seat"])
    assert done.status_code == 200


# --- MCP -----------------------------------------------------------------------------------


def _tool(db, token, name, **arguments):
    client = TestClient(create_app(db), follow_redirects=False)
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
            "params": {"name": name, "arguments": arguments},
        },
    ).json()["result"]
    return out["isError"], out.get("structuredContent") or out["content"][0]["text"]


def test_the_mcp_tool_restores_and_is_a_write_tool(db, three):
    assert mcp.TOOLS["restore_version"].permission == mcp.WRITE
    token, _ = keys.mint(db, agent="seat")
    stranger, _ = keys.mint(db, agent="stranger")
    with settings.override(mcp_public_url=f"https://{HOST}"):
        args = {"page_id": three.id, "version": 1}
        err, _ = _tool(
            db,
            stranger,
            "restore_version",
            expected_revision=_revision(db, three.id),
            **args,
        )
        assert err is True
        err, out = _tool(
            db,
            token,
            "restore_version",
            expected_revision=_revision(db, three.id),
            **args,
        )
        assert err is False, out
        assert out["version"] == 4
        err, _ = _tool(db, token, "restore_version", expected_revision="0" * 16, **args)
        assert err is True
        err, _ = _tool(
            db,
            token,
            "restore_version",
            page_id=three.id,
            version=4,
            expected_revision=_revision(db, three.id),
        )
        assert err is True  # the live version
    assert _bodies(db, three.id)[4] == V1
    assert len(store.history_versions(db, three.id)) == 4


# --- events ---------------------------------------------------------------------------------


def test_page_restored_is_in_the_default_feed():
    assert (
        "page_restored" in events.KINDS and "page_restored" not in events.WATCHED_KINDS
    )


def test_a_gallery_restore_tells_the_page_agent(db, gallery, three):
    gallery.post(
        f"/a/{three.id}/restore-version",
        data={"version": "1", "if_revision": _revision(db, three.id)},
        headers=SAME_ORIGIN,
    )
    got = events.list_for_agent(db, "seat")  # in the plain feed, no include needed
    assert [e.kind for e in got] == ["page_restored"]
    assert got[0].actor == settings.owner_id() and got[0].ref_id == "4"
    assert "version 1" in got[0].summary and "version 4" in got[0].summary


def test_an_agents_own_restore_tells_it_nothing(db, three):
    store.restore(db, "seat", three.id, 1, _revision(db, three.id), by="seat")
    assert _kinds(db, "seat", include_watched=True) == []


def test_watchers_get_watched_page_changed_as_for_any_version(db, gallery, three):
    keys.mint(db, agent="watcher")
    assert watches.watch(db, "watcher", three.id) is True
    gallery.post(
        f"/a/{three.id}/restore-version",
        data={"version": "1", "if_revision": _revision(db, three.id)},
        headers=SAME_ORIGIN,
    )
    got = events.list_for_agent(db, "watcher", include_watched=True)
    assert [e.kind for e in got] == ["watched_page_changed"]
    assert got[0].ref_id == "4"


# --- the command ----------------------------------------------------------------------------


def test_the_command_reads_the_revision_then_restores(monkeypatch, capsys):
    from ream import client

    calls = []

    def fake_request(method, url, _key, payload):
        calls.append((method, url.rsplit("/api/v1", 1)[1], payload))
        if method == "GET":
            return {"revision": "r1"}
        return {"id": "pg", "revision": "r2", "version": 4, "title": "T", "bytes": 5}

    monkeypatch.setattr(client, "_request", fake_request)
    assert client._restore_version("pg", 2, "key") == 0
    assert calls == [
        ("GET", "/pages/pg", None),
        ("POST", "/pages/pg/restore-version", {"version": 2, "if_revision": "r1"}),
    ]
    assert "restored version 2 as version 4" in capsys.readouterr().err


def test_restore_with_at_version_is_the_versions_and_without_it_the_bins(
    monkeypatch, tmp_path
):
    from ream import client

    key = tmp_path / "key"
    key.write_text("art_" + "z" * 40)
    key.chmod(0o600)
    seen = []
    monkeypatch.setattr(client, "_request", lambda m, u, k, p: seen.append(u) or {})
    monkeypatch.setattr(client, "_print_shelf", lambda r: None)
    monkeypatch.setattr(
        client, "_restore_version", lambda *a: seen.append("version") or 0
    )
    base = ["--key-file", str(key)]
    assert client.main([*base, "--restore", "pg", "--at-version", "2"]) == 0
    assert client.main([*base, "--restore", "pg"]) == 0
    assert seen[0] == "version" and seen[1].endswith("/pages/pg/restore")


def test_a_version_that_reads_exactly_as_the_live_one_is_refused(db):
    page = "<!doctype html><html><head><title>T</title></head><body><p>{}</p></body></html>"
    art = store.publish(db, "seat", "T", page.format("a"))
    two = store.patch(db, "seat", art.id, page.format("b"), art.revision)
    store.patch(db, "seat", art.id, page.format("a"), two.revision)
    with pytest.raises(store.RestoreLive):
        store.restore(db, "seat", art.id, 1, _revision(db, art.id), by="seat")
