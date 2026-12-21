"""`GET /pages/{id}/links` and `POST /pages/{id}/links/{link_id}/withdraw` (live pages slice 4,
step 5), under both words: the agent's own pages only ("not yours" is a missing page), never a
token or a hash, withdrawal idempotent, and no route for an agent to make a link."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ream import keys, links, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "interact"}]}
MISSING = "abcdefghijklmnopqrstuvwxyz"
WORDS = ["pages", "artifacts"]
KEYS = {"id", "label", "level", "live", "withdrawn_at", "writes", "docs_written",
        "last_write_at", "created_by", "created_at"}  # fmt: skip


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def heads(db):
    out = {}
    for name in ("owner", "other"):
        token, _ = keys.mint(db, agent=name)
        out[name] = {"Authorization": f"Bearer {token}"}
    return out


@pytest.fixture()
def page(db, heads):
    return store.publish(
        db, "owner", "Board", PAGE, db_rules=RULES, agents_can_read=True
    ).id


@pytest.fixture()
def made(db, page):
    link_id, token = links.mint(db, page, "Tuesday", "jeremy")
    return link_id, token


@pytest.mark.parametrize("word", WORDS)
def test_the_listing_has_the_share_state_and_each_link(
    api, heads, db, page, made, word
):
    link_id, _token = made
    got = api.get(f"/api/v1/{word}/{page}/links", headers=heads["owner"])
    assert got.status_code == 200
    body = got.json()
    assert body["share"] == {"live": False, "level": "view"}
    (row,) = body["links"]
    assert set(row) == KEYS
    assert (
        row["id"] == link_id
        and row["label"] == "Tuesday"
        and row["level"] == "interact"
    )
    assert (
        row["live"] is True
        and row["withdrawn_at"] is None
        and row["created_by"] == "jeremy"
    )
    assert (row["writes"], row["docs_written"], row["last_write_at"]) == (0, 0, None)
    store.start_sharing(db, page)
    assert api.get(f"/api/v1/{word}/{page}/links", headers=heads["owner"]).json()[
        "share"
    ]["live"]


def test_no_token_or_hash_is_ever_in_an_answer(api, heads, db, page, made):
    link_id, token = made
    store.start_sharing(db, page)
    share = store.share_token(db, page)
    answers = [
        api.get(f"/api/v1/pages/{page}/links", headers=heads["owner"]).text,
        api.post(
            f"/api/v1/pages/{page}/links/{link_id}/withdraw", headers=heads["owner"]
        ).text,
    ]
    for text in answers:
        for secret in (token, share, links.token_hash(token), links.token_hash(share)):
            assert secret not in text


@pytest.mark.parametrize("word", WORDS)
def test_not_yours_is_exactly_a_missing_page(api, heads, db, page, made, word):
    link_id, _ = made
    for path, method in (
        ("links", "get"),
        (f"links/{link_id}/withdraw", "post"),
    ):
        theirs = getattr(api, method)(
            f"/api/v1/{word}/{page}/{path}", headers=heads["other"]
        )
        missing = getattr(api, method)(
            f"/api/v1/{word}/{MISSING}/{path}", headers=heads["other"]
        )
        assert theirs.status_code == missing.status_code == 404
        assert theirs.json() == missing.json()
    assert links.listing(db, page)[0]["withdrawn_at"] is None


@pytest.mark.parametrize("word", WORDS)
def test_withdraw_works_and_is_idempotent(api, heads, db, page, made, word):
    link_id, _ = made
    first = api.post(
        f"/api/v1/{word}/{page}/links/{link_id}/withdraw", headers=heads["owner"]
    )
    assert first.status_code == 200 and first.json()["link"]["live"] is False
    when = first.json()["link"]["withdrawn_at"]
    assert when
    again = api.post(
        f"/api/v1/{word}/{page}/links/{link_id}/withdraw", headers=heads["owner"]
    )
    assert again.status_code == 200 and again.json()["link"]["withdrawn_at"] == when
    with db.connect() as conn:
        assert links.level_now(conn, page, f"link:{link_id}") is None


def test_an_unknown_link_id_is_no_such_link(api, heads, page):
    got = api.post(
        f"/api/v1/pages/{page}/links/aaaaaaaaaaaa/withdraw", headers=heads["owner"]
    )
    assert got.status_code == 404 and got.json()["detail"] == "no such link"


def test_a_key_is_required(api, page, made):
    assert api.get(f"/api/v1/pages/{page}/links").status_code == 401
    assert api.post(f"/api/v1/pages/{page}/links/{made[0]}/withdraw").status_code == 401


def test_an_agent_cannot_make_a_link(api, heads, page):
    for word in WORDS:
        got = api.post(
            f"/api/v1/{word}/{page}/links", headers=heads["owner"], json={"label": "x"}
        )
        assert got.status_code in (404, 405)
