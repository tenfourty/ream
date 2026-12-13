"""A NUL character or a lone surrogate in a request is a 422 naming it (`code:
unstorable_text`), never a 500 an agent would read as an outage and retry; and an MCP tool
answers the same words as a tool error. The text itself is never echoed."""

import json

import pytest
from fastapi.testclient import TestClient

from ream import db as dbmod
from ream import keys, settings
from ream.app import create_api_app, create_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>Board</title></head><body>hi</body></html>"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]
HOST = "artifacts.tenfourty.site"


@pytest.fixture()
def token(db) -> str:
    made, _ = keys.mint(db, agent="ops-seat")
    return made


@pytest.fixture(params=["gallery", "api"])
def client(request, db, monkeypatch):
    """Every app that serves /api/v1 refuses the same way."""
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    make = create_gallery_app if request.param == "gallery" else create_api_app
    return TestClient(make(db=db))


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def raw(client, method, url, payload, token):
    """The body as a real client sends it: ASCII JSON, so a lone surrogate travels as
    `\\ud800` and only becomes one inside the server's own `json.loads` (httpx's `json=`
    cannot transmit it)."""
    return client.request(
        method,
        url,
        content=json.dumps(payload, ensure_ascii=True).encode("ascii"),
        headers={**auth(token), "content-type": "application/json"},
    )


def publish(client, token) -> dict:
    response = client.post(
        "/api/v1/pages",
        json={"title": "Board", "body": PAGE, "comments": "on"},
        headers=auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def refused(response, kind: str) -> None:
    assert response.status_code == 422, response.text
    assert response.json() == {
        "detail": dbmod.unstorable_detail(kind),
        "code": "unstorable_text",
    }
    assert "\x00" not in response.text
    assert "\\u0000" not in response.text
    assert "ud800" not in response.text.lower()


def test_the_detail_names_the_kind_and_the_way_out():
    nul = dbmod.unstorable_detail("nul")
    assert nul == (
        "the request holds a NUL character, which cannot be stored; "
        "remove it and send again"
    )
    assert "a lone surrogate (half of a UTF-16 pair)" in dbmod.unstorable_detail(
        "surrogate"
    )


def test_the_error_carries_its_kind_and_never_the_value():
    with pytest.raises(dbmod.DataError) as nul:
        dbmod.refuse_unstorable("a\x00b")
    assert nul.value.kind == "nul"
    with pytest.raises(dbmod.DataError) as half:
        dbmod.refuse_unstorable("a\ud800b")
    assert half.value.kind == "surrogate"
    assert "\x00" not in str(nul.value) and "\ud800" not in str(half.value)


def test_a_publish_with_a_nul_in_the_body_is_422(client, token, db):
    with db.connect() as conn:
        before = conn.execute("select count(*) from artifact").fetchone()[0]
    response = client.post(
        "/api/v1/pages",
        json={"title": "x", "body": PAGE + "\x00"},
        headers=auth(token),
    )
    refused(response, "nul")
    with db.connect() as conn:
        assert conn.execute("select count(*) from artifact").fetchone()[0] == before


def test_the_older_word_answers_the_same(client, token):
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "x", "body": PAGE + "\x00"},
        headers=auth(token),
    )
    refused(response, "nul")


def test_an_update_with_a_nul_is_422(client, token):
    page = publish(client, token)
    response = client.patch(
        f"/api/v1/pages/{page['id']}",
        json={
            "body": PAGE.replace("hi", "h\x00i"),
            "expected_revision": page["revision"],
        },
        headers=auth(token),
    )
    refused(response, "nul")


def test_a_lone_surrogate_in_a_title_is_still_a_422(client, token):
    """The title's own UTF-8 check answers first, naming the field."""
    response = raw(
        client,
        "POST",
        "/api/v1/pages",
        {"title": "a\ud800b", "body": PAGE, "comments": "on"},
        token,
    )
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "title"


def test_a_lone_surrogate_no_field_checks_is_422_naming_it(client, token):
    """`thread_root` has no check of its own, so the database layer's refusal is what
    answers (JSON's `\\ud800` becomes a real surrogate inside the server's `json.loads`)."""
    page = publish(client, token)
    response = raw(
        client,
        "POST",
        f"/api/v1/pages/{page['id']}/comments",
        {"body": "x", "thread_root": "a\ud800b"},
        token,
    )
    refused(response, "surrogate")


def test_a_nul_in_a_comment_is_422(client, token):
    page = publish(client, token)
    response = client.post(
        f"/api/v1/pages/{page['id']}/comments",
        json={"body": "look\x00here"},
        headers=auth(token),
    )
    refused(response, "nul")


def test_a_nul_in_a_question_is_422(client, token):
    page = publish(client, token)
    response = client.post(
        f"/api/v1/pages/{page['id']}/decisions",
        json={"question": "ship\x00it?", "options": OPTIONS},
        headers=auth(token),
    )
    refused(response, "nul")


# --- MCP -----------------------------------------------------------------------------

LEGACY = {"mcp-protocol-version": "2025-03-26"}


def call_tool(db, token, name, **arguments):
    mcp = TestClient(create_app(db), follow_redirects=False)
    with settings.override(mcp_public_url=f"https://{HOST}"):
        result = mcp.post(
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
    return result


def test_the_publish_tool_answers_a_tool_error_naming_the_nul(db, token):
    result = call_tool(
        db,
        token,
        "publish_page",
        title="x",
        body=PAGE.replace("hi", "h\x00i"),
        comments="on",
    )
    assert result["isError"] is True
    assert result["content"][0]["text"] == dbmod.unstorable_detail("nul")


def test_a_comment_tool_answers_the_same(db, token):
    made = call_tool(db, token, "publish_page", title="x", body=PAGE, comments="on")
    assert made["isError"] is False, made
    result = call_tool(
        db,
        token,
        "comment",
        page_id=made["structuredContent"]["id"],
        body="a\x00b",
    )
    assert result["isError"] is True
    assert result["content"][0]["text"] == dbmod.unstorable_detail("nul")
