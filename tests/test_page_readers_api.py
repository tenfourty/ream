"""Named readers, slice 3: the agent surfaces (design docs/agent/specs/2026-11-30-page-readers-design.md).
`GET`/`PUT /api/v1/pages/{id}/readers` (both words), a `readers` field on publish, the MCP
`set_page_readers` tool and `readers` on `publish_page`, and the `page_shared` event. The store and
the predicate are tested in test_page_readers.py; the CLI in test_client.py. Both databases."""

from __future__ import annotations

import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from ream import agents, events, keys, mcp, owner, reach, settings, store
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
MISSING = "abcdefghijklmnopqrstuvwxyz"


def _tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


# The body of a route that takes a picture upload, not JSON.
UPLOAD = "upload"
HOST = "artifacts.tenfourty.site"
LEGACY = {"MCP-Protocol-Version": "2025-11-25"}


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("owner", "reader", "other", "second"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def page(db, heads):
    """A page of `owner`, closed to agents, naming `reader`."""
    made = store.publish(
        db, "owner", "Board", PAGE.format('<p id="s1">one</p>'), agents_can_read=False
    )
    store.set_readers(db, made.id, ["reader"], agent="owner")
    return made.id


def _kinds(db, agent, **kw):
    return [e.kind for e in events.list_for_agent(db, agent, **kw)]


# --- the same answer as a missing page --------------------------------------------------

# (method, path after /api/v1/<word>/{id}, json body). Every route of api.py under
# `/artifacts/{artifact_id}`; `test_the_table_lists_every_api_route_under_a_page_id` keeps it so.
ROUTES = [
    ("GET", "", None),
    ("GET", "/sections/s1", None),
    ("GET", "/render", None),
    ("GET", "/forms", None),
    ("POST", "/comments-setting", {"comments": "off"}),
    ("POST", "/icon", {"icon": "\U0001f331"}),
    ("POST", "/touch", {}),
    ("POST", "/destroy", {"confirm": "destroy"}),
    ("POST", "/comment-images", UPLOAD),
    ("POST", "/reviews", {}),
    ("GET", "/body", None),
    ("GET", "/versions", None),
    ("GET", "/versions/1", None),
    ("GET", "/changes?from=1", None),
    ("GET", "/comments", None),
    ("POST", "/comments", {"body": "hello"}),
    ("GET", "/screenshot", None),
    ("GET", "/pdf", None),
    ("GET", "/stats", None),
    ("PUT", "/watch", None),
    ("DELETE", "/watch", None),
    ("GET", "/readers", None),
    ("GET", "/db", None),
    ("GET", "/db-changes?since=0", None),
    ("GET", "/db/notes/n1", None),
    ("POST", "/db/batch", {"ops": [{"op": "set", "path": "notes/n1", "data": {}}]}),
    ("GET", "/datasets/board", None),
    ("PUT", "/datasets/board", {"rows": [{"a": 1}]}),
    ("GET", "/links", None),
    ("POST", "/links/l1/withdraw", None),
    ("PUT", "/readers", {"readers": ["second"]}),
    ("GET", "/decisions", None),
    (
        "PATCH",
        "",
        {"body": PAGE.format("two"), "expected_revision": "0123456789abcdef"},
    ),
    ("DELETE", "", None),
    ("POST", "/agents", {"can_read": True}),
    ("POST", "/transfer", {"to": "second"}),
    ("POST", "/rename", {"title": "renamed"}),
    ("POST", "/pin", {"pinned": True}),
    ("POST", "/archive", {"archived": True}),
    ("POST", "/restore", None),
    ("POST", "/restore-version", {"version": 1, "if_revision": "0123456789abcdef"}),
    ("POST", "/duplicate", None),
    ("PATCH", "/sections/s1", {"op": "remove"}),
    (
        "POST",
        "/decisions",
        {
            "question": "q?",
            "options": [
                {"letter": "a", "label": "A"},
                {"letter": "b", "label": "B"},
            ],
        },
    ),
]
# The ungranted key must not tell a closed page from a missing one on any of them; the named
# reader must (on the routes it may use) get through.
READER_OK = {
    "",
    "/sections/s1",
    "/render",
    "/comment-images",
    "/body",
    "/versions",
    "/versions/1",
    "/changes?from=1",
    "/comments",
    "/screenshot",
    "/pdf",
    "/watch",
    "/decisions",
}


def test_the_table_lists_every_api_route_under_a_page_id(db):
    """A route added under `/artifacts/{artifact_id}` must join ROUTES, so the closed page cannot
    be told from a missing one on it (`/pages` is the same handler, so one word is walked)."""
    from fastapi.routing import APIRoute

    from ream.api import agent_router

    prefix = "/api/v1/artifacts/{artifact_id}"
    walked = {
        (method, route.path.removeprefix(prefix))
        for route in agent_router(db).routes
        if isinstance(route, APIRoute)
        and route.path.startswith(prefix)
        and not route.path.endswith("{unknown:path}")  # the 404 catch-all, no page read
        for method in route.methods
    }
    assert len(walked) > 25, "the walk is broken"
    listed = {(method, tail.split("?")[0]) for method, tail, _ in ROUTES}
    # `/sections/s1` stands for `/sections/{element_id}`, `/versions/1` for `/versions/{n}`
    listed = {
        (
            m,
            t.replace("/sections/s1", "/sections/{element_id}")
            .replace("/versions/1", "/versions/{n}")
            .replace("/db/notes/n1", "/db/{doc_path:path}")
            .replace("/datasets/board", "/datasets/{name}")
            .replace("/links/l1/withdraw", "/links/{link_id}/withdraw"),
        )
        for m, t in listed
    }
    assert walked - listed == set(), "a route under a page id is not in ROUTES"


def _headers(response):
    """Every response header but the clock: a closed page must differ from a missing one in none."""
    return {k: v for k, v in response.headers.items() if k not in ("date",)}


def _call(api, method, path, headers, body):
    if body == UPLOAD:
        return api.request(
            method,
            path,
            headers=headers,
            files={"file": ("a.png", _tiny_png(), "image/png")},
        )
    return api.request(method, path, headers=headers, json=body)


@pytest.mark.parametrize("word", ["pages", "artifacts"])
@pytest.mark.parametrize(("method", "tail", "body"), ROUTES)
def test_an_ungranted_key_gets_the_answer_of_a_missing_page(
    api, heads, page, word, method, tail, body
):
    base = f"/api/v1/{word}"
    real = _call(api, method, f"{base}/{page}{tail}", heads["other"], body)
    gone = _call(api, method, f"{base}/{MISSING}{tail}", heads["other"], body)
    assert real.status_code == gone.status_code
    assert real.content == gone.content
    assert page.encode() not in real.content
    assert _headers(real) == _headers(gone)


@pytest.mark.parametrize("word", ["pages", "artifacts"])
@pytest.mark.parametrize(("method", "tail", "body"), ROUTES)
def test_a_named_reader_gets_through_only_where_a_reader_may(
    api, heads, page, word, method, tail, body
):
    base = f"/api/v1/{word}"
    if method == "DELETE" and tail == "":
        pytest.skip("covered by the 404 below, and the page is needed afterwards")
    real = _call(api, method, f"{base}/{page}{tail}", heads["reader"], body)
    gone = _call(api, method, f"{base}/{MISSING}{tail}", heads["reader"], body)
    # (a reader may list a page's questions, never ask one: that is the publisher's)
    if (
        tail in READER_OK
        and method != "PATCH"
        and (method, tail) != ("POST", "/decisions")
    ):
        # (a screenshot or a PDF needs a renderer: 501 here, never the missing page's 404)
        assert real.status_code < 400 or (
            tail in ("/screenshot", "/pdf") and real.status_code == 501
        ), (
            method,
            tail,
            real.text,
        )
    else:
        # patch, delete, stats, the readers list, transfer, who may read: the publisher's
        assert real.status_code == gone.status_code == 404
        assert real.content == gone.content


def _mcp(db):
    client = TestClient(create_app(db), follow_redirects=False)
    headers = {"host": HOST, "content-type": "application/json", **LEGACY}

    def tool(token, name, **arguments):
        out = client.post(
            "/mcp",
            headers={**headers, "authorization": f"Bearer {token}"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        ).json()["result"]
        return out["isError"], out.get("structuredContent") or out["content"][0]["text"]

    return tool


MCP_TOOLS = [
    ("read_page", {}),
    ("comments", {}),
    ("screenshot_page", {}),
    ("export_pdf", {}),
    ("page_stats", {}),
    ("watch_page", {}),
    ("update_page", {"body": PAGE.format("x"), "expected_revision": "0" * 16}),
    ("restore_version", {"version": 1, "expected_revision": "0" * 16}),
    ("organise_page", {"action": "open_to_agents"}),
    ("organise_page", {"action": "rename", "title": "x"}),
    ("delete_page", {}),
    ("transfer_page", {"to": "second"}),
    ("set_page_readers", {"readers": ["second"]}),
    ("set_page_readers", {}),
    ("comment", {"body": "hello"}),
]


@pytest.fixture()
def mcp_on():
    with settings.override(mcp_public_url=f"https://{HOST}"):
        yield


@pytest.mark.parametrize(("name", "extra"), MCP_TOOLS)
def test_mcp_tools_answer_an_ungranted_key_as_for_a_missing_page(
    db, page, mcp_on, name, extra
):
    token, _ = keys.mint(db, agent="stranger")
    call = _mcp(db)
    real = call(token, name, page_id=page, **extra)
    gone = call(token, name, page_id=MISSING, **extra)
    assert real[0] is True and real == gone
    assert page not in str(real)


def test_mcp_readers_get_through_to_a_read_and_a_comment_and_no_further(
    db, page, mcp_on
):
    token, _ = keys.mint(db, agent="mcp-reader")
    store.set_readers(db, page, ["mcp-reader"], agent="owner")
    call = _mcp(db)
    assert call(token, "read_page", page_id=page)[0] is False
    assert call(token, "comment", page_id=page, body="a remark")[0] is False
    for name, extra in (
        ("page_stats", {}),
        ("set_page_readers", {}),
        ("set_page_readers", {"readers": []}),
        ("delete_page", {}),
    ):
        assert call(token, name, page_id=page, **extra) == call(
            token, name, page_id=MISSING, **extra
        )
    assert store.list_readers(db, page, agent="owner") == ["mcp-reader"]


# --- the routes -------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["pages", "artifacts"])
def test_the_publisher_lists_and_replaces_the_readers(api, db, heads, word):
    mine = store.publish(db, "owner", "Mine", PAGE.format("a")).id
    url = f"/api/v1/{word}/{mine}/readers"
    assert api.get(url, headers=heads["owner"]).json() == {"id": mine, "readers": []}
    put = api.put(url, headers=heads["owner"], json={"readers": ["reader", "other"]})
    assert put.status_code == 200
    assert put.json() == {
        "id": mine,
        "readers": ["other", "reader"],
        "agents_can_read": False,
    }
    assert api.get(url, headers=heads["owner"]).json()["readers"] == ["other", "reader"]
    # the page was open: naming readers closed it
    assert store.get_owned(db, "owner", mine).agents_can_read is False
    cleared = api.put(url, headers=heads["owner"], json={"readers": []})
    assert cleared.json()["readers"] == []
    assert api.get(url, headers=heads["reader"]).status_code == 404


def test_a_refused_name_is_a_422_that_names_it_and_stores_nothing(api, db, heads, page):
    for bad, why in (
        (["nobody-here"], "nobody-here"),
        (["owner"], "publishes this page"),
        (["jeremy"], "not an agent"),
    ):
        got = api.put(
            f"/api/v1/pages/{page}/readers",
            headers=heads["owner"],
            json={"readers": bad},
        )
        assert got.status_code == 422
        assert why in got.json()["detail"]["detail"]
        assert page not in got.text
    assert store.list_readers(db, page, agent="owner") == ["reader"]
    nine = [f"agent-{i}" for i in range(9)]
    for name in nine:
        keys.mint(db, agent=name)
    got = api.put(
        f"/api/v1/pages/{page}/readers", headers=heads["owner"], json={"readers": nine}
    )
    assert got.status_code == 422 and "at most 8" in got.json()["detail"]["detail"]


def test_the_readers_field_is_the_publishers_to_see(api, heads, page):
    mine = api.get(f"/api/v1/pages/{page}", headers=heads["owner"]).json()
    assert mine["readers"] == ["reader"]
    theirs = api.get(f"/api/v1/pages/{page}", headers=heads["reader"])
    assert theirs.status_code == 200 and "readers" not in theirs.json()
    assert "reader" not in theirs.text.replace("readers", "")


# --- publish with readers ---------------------------------------------------------------


def _publish(api, headers, **extra):
    return api.post(
        "/api/v1/pages",
        headers=headers,
        json={"title": "T", "body": PAGE.format("x"), "comments": "off", **extra},
    )


@pytest.mark.parametrize("word", ["pages", "artifacts"])
def test_publish_with_readers_closes_the_page_and_echoes_them(api, db, heads, word):
    got = api.post(
        f"/api/v1/{word}",
        headers=heads["owner"],
        json={
            "title": "T",
            "body": PAGE.format("x"),
            "comments": "off",
            "readers": ["reader", "other"],
        },
    )
    assert got.status_code == 201, got.text
    out = got.json()
    assert out["readers"] == ["other", "reader"] and out["agents_can_read"] is False
    assert store.list_readers(db, out["id"], agent="owner") == ["other", "reader"]
    assert (
        api.get(f"/api/v1/pages/{out['id']}", headers=heads["reader"]).status_code
        == 200
    )
    assert (
        api.get(f"/api/v1/pages/{out['id']}", headers=heads["second"]).status_code
        == 404
    )


def test_publish_without_the_field_says_nothing_of_readers(api, heads):
    assert "readers" not in _publish(api, heads["owner"]).json()


def test_readers_with_agents_can_read_true_is_refused(api, db, heads):
    got = _publish(api, heads["owner"], readers=["reader"], agents_can_read=True)
    assert got.status_code == 422 and got.json()["detail"]["field"] == "readers"
    assert store.list_readers(db, MISSING, agent="owner") is None
    with db.connect() as conn:
        assert conn.execute("select count(*) from artifact").fetchone()[0] == 0
    # false, and none at all, are not a conflict
    assert (
        _publish(
            api, heads["owner"], readers=["reader"], agents_can_read=False
        ).status_code
        == 201
    )
    assert (
        _publish(api, heads["owner"], readers=[], agents_can_read=True).status_code
        == 201
    )


def test_a_refused_reader_stores_no_page_and_no_event(api, db, heads):
    got = _publish(api, heads["owner"], readers=["reader", "no-such-agent"])
    assert got.status_code == 422 and "no-such-agent" in got.json()["detail"]["detail"]
    with db.connect() as conn:
        assert conn.execute("select count(*) from artifact").fetchone()[0] == 0
        assert conn.execute("select count(*) from page_reader").fetchone()[0] == 0
    assert _kinds(db, "reader", include_watched=True) == []


# --- the page_shared event --------------------------------------------------------------


def test_page_shared_goes_once_to_each_new_reader_and_only_to_one_who_asks(
    api, db, heads
):
    mine = store.publish(db, "owner", "Plan", PAGE.format("a")).id
    url = f"/api/v1/pages/{mine}/readers"
    api.put(url, headers=heads["owner"], json={"readers": ["reader"]})
    assert _kinds(db, "reader") == []  # a plain feed leaves it out
    (shared,) = events.list_for_agent(db, "reader", include_watched=True)
    assert shared.kind == "page_shared" and shared.artifact_id == mine
    assert (
        shared.actor == "owner"
        and "Plan" in shared.summary
        and "owner" in shared.summary
    )
    assert "<body>" not in shared.summary
    # a repeat, and a list that keeps it, tell it nothing more; the new name hears once
    api.put(url, headers=heads["owner"], json={"readers": ["reader"]})
    api.put(url, headers=heads["owner"], json={"readers": ["reader", "other"]})
    assert _kinds(db, "reader", include_watched=True) == ["page_shared"]
    assert _kinds(db, "other", include_watched=True) == ["page_shared"]
    # a removal tells nobody, and naming again after it is a new grant
    api.put(url, headers=heads["owner"], json={"readers": ["other"]})
    assert _kinds(db, "reader", include_watched=True) == ["page_shared"]
    api.put(url, headers=heads["owner"], json={"readers": ["reader", "other"]})
    assert _kinds(db, "reader", include_watched=True) == ["page_shared"] * 2
    # the publisher is told nothing of its own grants
    assert _kinds(db, "owner", include_watched=True) == []


def test_page_shared_over_the_events_route_needs_include_watched(api, heads):
    made = _publish(api, heads["owner"], readers=["reader"]).json()["id"]
    plain = api.get("/api/v1/events", headers=heads["reader"]).json()
    assert plain == []
    asked = api.get("/api/v1/events?include=watched", headers=heads["reader"]).json()
    assert [(e["kind"], e["artifact_id"]) for e in asked] == [("page_shared", made)]


def test_page_shared_reaches_whats_new(db, heads, mcp_on):
    token, _ = keys.mint(db, agent="mcp-reader")
    made = store.publish(db, "owner", "Plan", PAGE.format("a"), agents_can_read=False)
    store.set_readers(db, made.id, ["mcp-reader"], agent="owner")
    failed, out = _mcp(db)(token, "whats_new", since=0)
    assert failed is False
    assert [e["kind"] for e in out["events"]] == ["page_shared"]


def test_a_waiter_does_not_wake_on_page_shared(db, heads):
    made = store.publish(db, "owner", "Plan", PAGE.format("a"), agents_can_read=False)
    store.set_readers(db, made.id, ["reader"], agent="owner")
    assert events.wait_for_agent(db, "reader", since=0, limit=10, seconds=0.2) == []


def test_the_owner_changing_the_list_tells_the_page_agent(db, heads):
    made = store.publish(db, "owner", "Plan", PAGE.format("a"), agents_can_read=False)
    store.set_readers(db, made.id, ["reader"], agent=None)  # the gallery
    got = [e for e in events.list_for_agent(db, "owner", include_watched=True)]
    assert [e.kind for e in got] == ["page_readers_changed"]
    assert got[0].actor == settings.owner_id() and "reader" in got[0].summary
    assert _kinds(db, "owner") == []
    # unchanged: nothing more; the publisher's own change tells itself nothing
    store.set_readers(db, made.id, ["reader"], agent=None)
    store.set_readers(db, made.id, ["reader", "other"], agent="owner")
    assert _kinds(db, "owner", include_watched=True) == ["page_readers_changed"]


# --- the nits the slice-3 review left ---------------------------------------------------


def test_a_personal_key_is_no_reader_of_the_readers_routes(db, api, heads, page):
    """A personal key READS as its person (the owner's reads every page), but the readers routes
    are the publisher's alone: it answers as a missing page, and changes nothing."""
    owner.check(db, settings.owner_id())
    agents.set_person(db, "other", settings.owner_id(), "admin")
    assert api.get(f"/api/v1/pages/{page}", headers=heads["other"]).status_code == 200
    for method, body in (("GET", None), ("PUT", {"readers": ["second"]})):
        real = _call(api, method, f"/api/v1/pages/{page}/readers", heads["other"], body)
        gone = _call(
            api, method, f"/api/v1/pages/{MISSING}/readers", heads["other"], body
        )
        assert real.status_code == gone.status_code == 404
        assert real.content == gone.content and _headers(real) == _headers(gone)
    assert store.list_readers(db, page, agent="owner") == ["reader"]


def test_a_reader_is_not_shown_the_readers_list(db, api, heads, page, mcp_on):
    """Not on GET /pages/{id}, not on MCP read_page: the publisher's field, None to a reader."""
    store.set_readers(db, page, ["reader", "second"], agent="owner")
    got = api.get(f"/api/v1/pages/{page}", headers=heads["reader"]).json()
    assert not got.get("readers") and "second" not in str(got)
    assert api.get(f"/api/v1/pages/{page}", headers=heads["owner"]).json()[
        "readers"
    ] == ["reader", "second"]
    token, _ = keys.mint(db, agent="reader")
    failed, out = _mcp(db)(token, "read_page", page_id=page)
    assert failed is False and "second" not in str(out)
    assert not (isinstance(out, dict) and out.get("readers"))


def test_listing_readers_over_mcp_needs_the_write_permission(db, page):
    """Current behaviour, flagged: MCP has one tool, `set_page_readers`, and it is a write tool,
    so a read-only connection cannot LIST the readers although `GET /pages/{id}/readers` needs
    no scope (a key holds every permission; only a signed-in app can be read-only)."""
    assert mcp.TOOLS["set_page_readers"].permission == reach.WRITE

    def attempt(permissions):
        call = mcp.Call(
            db=db,
            request=None,
            key=None,
            agent="owner",
            session=None,
            version="",
            permissions=frozenset(permissions),
            reach=reach.Reach(agent="owner", permissions=frozenset(permissions)),
        )
        return mcp._call_tool(call, {"name": "set_page_readers", "arguments": {}}, 1)

    refused = attempt({reach.READ})
    assert refused["isError"] and "ream:write" in refused["content"][0]["text"]
