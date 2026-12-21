"""Live pages slice 2, step 6: `POST /a/{id}/view-pass`, the bare live pass a frame's runtime
asks for to renew its view token, and sign-out revoking a person's tokens."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ream import frame_pass, people, store, viewlimits, viewtoken
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hi</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
ANN = people.Person(id="ann", name="Ann", is_owner=False)


@pytest.fixture(autouse=True)
def _fresh_limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


def test_the_owner_gets_a_bare_live_pass_that_mints_a_token(db, page):
    web = TestClient(create_gallery_app(db))
    got = web.post(f"/a/{page.id}/view-pass", headers=SAME)
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    spent = frame_pass.spend(db, got.json()["pass"], page.id)
    assert spent is not None and spent.version is None and spent.changes_from is None
    assert spent.person == "jeremy"
    assert viewtoken.mint_from_pass(db, spent).level == "owner"
    again = web.post(f"/a/{page.id}/view-pass", headers=SAME).json()["pass"]
    assert again != got.json()["pass"]


def test_a_cross_site_post_is_refused_and_mints_no_pass(db, page):
    web = TestClient(create_gallery_app(db))
    got = web.post(f"/a/{page.id}/view-pass", headers={"sec-fetch-site": "cross-site"})
    assert got.status_code == 403
    with db.connect() as conn:
        assert conn.execute("select count(*) from frame_pass").fetchone()[0] == 0


def test_a_person_who_may_not_read_the_page_gets_the_404_of_a_missing_one(db, page):
    app = create_gallery_app(db)
    app.dependency_overrides[people.current] = lambda: ANN
    web = TestClient(app)
    closed = web.post(f"/a/{page.id}/view-pass", headers=SAME)
    missing = web.post("/a/nopage/view-pass", headers=SAME)
    assert closed.status_code == missing.status_code == 404
    assert closed.text == missing.text
