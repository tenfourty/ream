"""Three commands that answered a small slip, or a real change, with the wrong words."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401

from ream import client, comments, decide, keys, settings, store
from ream.app import create_app, create_gallery_app

PAGE = "<!doctype html>\n<html><head><title>Board</title></head><body><p>one</p></body></html>\n"
HOST = "artifacts.tenfourty.site"


@pytest.fixture()
def page(db, key_file):
    return store.publish(db, "ops-seat", "Board", PAGE, session="t/0")


@pytest.fixture()
def other(db, key_file):
    return store.publish(db, "ops-seat", "Other", PAGE, session="t/0")


def _comment(db, page, body):
    return comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body=body
    )


# --- ream comments PAGE ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [["ID"], ["--page", "ID"], ["ID", "--no-images"], ["--no-images", "ID"]],
)
def test_comments_takes_the_page_as_its_siblings_do(
    db, live, key_file, page, other, capsys, words
):
    _comment(db, page, "about the board")
    _comment(db, other, "about something else")
    path = str(key_file[0])
    args = [page.id if w == "ID" else w for w in words]
    assert decide.main(["--key-file", path, "--session", "t/1", "comments", *args]) == 0
    out = capsys.readouterr().out
    assert "about the board" in out and "something else" not in out


def test_comments_with_two_different_pages_is_refused(
    db, live, key_file, page, other, capsys
):
    path = str(key_file[0])
    run = ["--key-file", path, "--session", "t/1", "comments", page.id, "--page"]
    assert decide.main([*run, other.id]) == 2
    assert "one page" in capsys.readouterr().err
    assert decide.main([*run, page.id]) == 0


# --- --open-to-agents and the readers it clears ---------------------------------------------------


@pytest.fixture()
def named(db, page):
    for name in ("security", "ch"):
        keys.mint(db, agent=name)
    store.set_readers(db, page.id, ["security", "ch"], agent="ops-seat")
    return page


def test_opening_a_page_says_which_readers_it_cleared(
    db, live, key_file, named, capsys, monkeypatch
):
    monkeypatch.setattr("sys.argv", ["ream publish"])  # as `ream` runs it
    path = str(key_file[0])
    assert client.main(["--key-file", path, "--open-to-agents", named.id]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["agents_can_read"] is True
    assert "cleared its named readers (ch, security)" in err
    assert f": ream readers {named.id} --set ch,security" in err  # the way back
    assert store.list_readers(db, named.id, agent="ops-seat") == []


def test_opening_a_page_that_names_nobody_says_nothing_of_readers(
    db, live, key_file, page, capsys
):
    path = str(key_file[0])
    assert client.main(["--key-file", path, "--close-to-agents", page.id]) == 0
    assert client.main(["--key-file", path, "--open-to-agents", page.id]) == 0
    assert "readers" not in capsys.readouterr().err


def test_closing_a_page_keeps_its_readers_and_claims_nothing_cleared(
    db, live, key_file, named, capsys
):
    path = str(key_file[0])
    assert client.main(["--key-file", path, "--close-to-agents", named.id]) == 0
    assert "cleared" not in capsys.readouterr().err
    assert store.list_readers(db, named.id, agent="ops-seat") == ["ch", "security"]


def test_the_api_lists_the_cleared_readers_to_the_pages_own_agent(db, named, key_file):
    api = TestClient(create_gallery_app(db), base_url="https://testserver")
    url = f"/api/v1/pages/{named.id}/agents"
    stranger, _ = keys.mint(db, agent="stranger")
    refused = api.post(
        url, headers={"Authorization": f"Bearer {stranger}"}, json={"can_read": True}
    )
    assert refused.status_code == 404 and "security" not in refused.text
    head = {"Authorization": f"Bearer {key_file[1]}"}
    done = api.post(url, headers=head, json={"can_read": True}).json()
    assert done["readers_cleared"] == ["ch", "security"]
    again = api.post(url, headers=head, json={"can_read": True}).json()
    assert "readers_cleared" not in again


def test_mcp_says_it_too(db, named, key_file):
    with settings.override(mcp_public_url=f"https://{HOST}"):
        api = TestClient(create_app(db), base_url=f"https://{HOST}")
        answer = api.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {key_file[1]}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "organise_page",
                    "arguments": {"page_id": named.id, "action": "open_to_agents"},
                },
            },
        ).json()["result"]
    assert answer["isError"] is False
    # Fenced as every list of readers is over MCP.
    said = str(answer["structuredContent"]["readers_cleared"])
    assert "ch" in said and "security" in said


# --- --matches ------------------------------------------------------------------------------------


def test_matches_with_its_arguments_swapped_says_so(
    db, live, key_file, page, tmp_path, capsys
):
    file = tmp_path / "page.html"
    file.write_text(PAGE)
    path = str(key_file[0])
    assert client.main(["--key-file", path, "--matches", str(file), page.id]) == 2
    err = capsys.readouterr().err
    assert "the page's id first, then the file" in err
    assert f"--matches {page.id} {file}" in err
    assert "FileNotFoundError" not in err
    # As it says, it works.
    assert client.main(["--key-file", path, "--matches", page.id, str(file)]) == 0


@pytest.mark.parametrize("name", ["gone.html", "gone.md"])
def test_matches_with_no_such_file_names_the_file(
    db, live, key_file, page, tmp_path, capsys, name
):
    gone = str(tmp_path / name)
    path = str(key_file[0])
    assert client.main(["--key-file", path, "--matches", page.id, gone]) == 2
    assert f"no such file: {gone}" in capsys.readouterr().err
