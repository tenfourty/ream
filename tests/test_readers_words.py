"""Every update of a page with named readers keeps them, and says who can read the page.

A page closed to agents that named three readers was updated, and the tool answered "only he and
you can read this page": its publisher could not tell whether the update had dropped the readers.
It had not. The words now name them, on every route that says who can read a page."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ream import client, keys, mcp, mcp_apps, settings, store, textvars
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
BODY = PAGE.format('<section id="ideas"><p>first words</p></section>')
CLOSED = "only Jeremy and you can read this page"  # the suite's owner is Jeremy
NAMED = "only Jeremy, you and its readers (ch, security) can read this page"
WRITER = "only Jeremy, its agent and any readers it names can read this page"
HOST = "artifacts.tenfourty.site"


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("owner", "security", "ch", "other"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def made(api, heads):
    answer = api.post(
        "/api/v1/pages",
        headers=heads["owner"],
        json={
            "title": "Board",
            "body": BODY,
            "comments": "off",
            "readers": ["security", "ch"],
        },
    )
    assert answer.status_code == 201, answer.text
    return answer.json()


def _still_named(db, api, heads, page_id):
    assert store.list_readers(db, page_id, agent="owner") == ["ch", "security"]
    for name, status in (("security", 200), ("ch", 200), ("other", 404)):
        got = api.get(f"/api/v1/pages/{page_id}/body", headers=heads[name])
        assert got.status_code == status, name


def test_a_publish_that_names_readers_says_so(made):
    assert made["agents_can_read"] is False
    assert made["agent_read"] == NAMED


UPDATES = {
    "whole page": ("patch", "", {"body": PAGE.format("<p>second</p>")}),
    "nothing changed": ("patch", "", {"body": BODY}),
    "title": ("patch", "", {"body": BODY, "title": "New name"}),
    "edits": ("patch", "", {"edits": [{"old_str": "first", "new_str": "other"}]}),
    "section": ("patch", "/sections/ideas", {"op": "replace", "html": "<p>new</p>"}),
}


@pytest.mark.parametrize("what", sorted(UPDATES))
def test_an_update_keeps_the_readers_and_names_them(db, api, heads, made, what):
    method, path, payload = UPDATES[what]
    if "body" in payload:
        payload = payload | {"expected_revision": made["revision"]}
    done = getattr(api, method)(
        f"/api/v1/pages/{made['id']}{path}", json=payload, headers=heads["owner"]
    )
    assert done.status_code == 200, done.text
    assert done.json()["readers"] == ["ch", "security"]
    assert done.json()["agent_read"] == NAMED
    _still_named(db, api, heads, made["id"])


def test_restoring_a_version_keeps_the_readers_and_names_them(db, api, heads, made):
    second = api.patch(
        f"/api/v1/pages/{made['id']}",
        json={
            "body": PAGE.format("<p>second</p>"),
            "expected_revision": made["revision"],
        },
        headers=heads["owner"],
    ).json()
    done = api.post(
        f"/api/v1/pages/{made['id']}/restore-version",
        json={"version": 1, "if_revision": second["revision"]},
        headers=heads["owner"],
    )
    assert done.status_code == 200, done.text
    assert done.json()["agent_read"] == NAMED
    _still_named(db, api, heads, made["id"])


def test_a_copy_starts_with_no_readers_and_says_so(db, api, heads, made):
    copy = api.post(
        f"/api/v1/pages/{made['id']}/duplicate", headers=heads["owner"]
    ).json()
    assert store.list_readers(db, copy["id"], agent="owner") == []
    assert copy["agent_read"] == CLOSED and "readers" not in copy


def test_a_closed_page_with_no_readers_says_what_it_always_said(api, heads, made):
    api.put(
        f"/api/v1/pages/{made['id']}/readers",
        json={"readers": []},
        headers=heads["owner"],
    )
    done = api.patch(
        f"/api/v1/pages/{made['id']}",
        json={
            "body": PAGE.format("<p>second</p>"),
            "expected_revision": made["revision"],
        },
        headers=heads["owner"],
    ).json()
    assert done["agent_read"] == CLOSED and "readers" not in done


def test_over_mcp_the_words_come_back_unfenced(db, heads, made):
    token = heads["owner"]["Authorization"].removeprefix("Bearer ")
    with settings.override(mcp_public_url=f"https://{HOST}"):
        out = (
            TestClient(create_app(db), follow_redirects=False)
            .post(
                "/mcp",
                headers={
                    "host": HOST,
                    "content-type": "application/json",
                    "MCP-Protocol-Version": "2025-11-25",
                    "authorization": f"Bearer {token}",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "update_page",
                        "arguments": {
                            "page_id": made["id"],
                            "body": PAGE.format("<p>second</p>"),
                            "expected_revision": made["revision"],
                        },
                    },
                },
            )
            .json()["result"]
        )
    assert out["isError"] is False, out
    assert out["structuredContent"]["agent_read"] == NAMED


def test_a_signed_in_app_is_not_told_the_names(db):
    """An app may change its person's other pages, and who may read one is its publisher's to see:
    the app is told only what is true of any closed page."""

    def app(client_id):
        agent = mcp_apps.agent_for(db, settings.owner_id(), client_id, "claude.ai")
        return mcp_apps.create_app(
            db,
            person=settings.owner_id(),
            client_id=client_id,
            agent=agent.agent,
            permissions=["read", "write"],
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
        )

    first, second = app("https://a.example/1"), app("https://b.example/2")
    keys.mint(db, agent="security")
    page = store.publish(db, first.agent, "Board", BODY, agents_can_read=False)
    store.set_readers(db, page.id, ["security"], agent=first.agent)
    from starlette.requests import Request

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "query_string": b"",
            "headers": [(b"host", HOST.encode())],
        }
    )
    call = mcp.app_call(db, request, second, "test/words", mcp.LATEST_LEGACY)
    _status, body = mcp._dispatch(
        call,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "update_page",
                "arguments": {
                    "page_id": page.id,
                    "body": PAGE.format("<p>second</p>"),
                    "expected_revision": page.revision,
                },
            },
        },
    )
    out = body["result"]
    assert out["isError"] is False, out
    assert out["structuredContent"]["agent_read"] == WRITER
    assert "security" not in str(out)
    assert store.list_readers(db, page.id, agent=first.agent) == ["security"]


def test_the_command_names_the_readers_after_an_update(capsys):
    client._say_who_reads(
        {"id": "p", "agents_can_read": False, "readers": ["ch", "security"]}
    )
    assert capsys.readouterr().err.strip() == NAMED


@pytest.mark.parametrize("readers", [None, [], "ch", [1, None], {"a": 1}])
def test_the_command_reads_no_names_from_an_answer_without_them(capsys, readers):
    client._say_who_reads({"id": "p", "agents_can_read": False, "readers": readers})
    assert capsys.readouterr().err.strip() == CLOSED


def test_a_name_from_the_server_cannot_break_the_line(capsys):
    client._say_who_reads(
        {"id": "p", "agents_can_read": False, "readers": ["a\nb\x1b[31m"]}
    )
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "\x1b" not in err


def test_an_open_page_names_nobody():
    assert "ch" not in textvars.agent_read_words(True, readers=["ch"]).split()
