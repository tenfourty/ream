"""Named readers, slice 4: the owner's checklist in the gallery (`/a/{id}/readers`), the twin of
`PUT /api/v1/pages/{id}/readers` and over the same `store.set_readers`. Both databases."""

import pytest
from fastapi.testclient import TestClient

from ream import events, keys, settings, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>x</body></html>"
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
CROSS = {"origin": store.gallery_origin(), "sec-fetch-site": "cross-site"}


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


@pytest.fixture()
def page(db):
    for name in ("security", "ops"):
        keys.mint(db, agent=name)
    _, gone = keys.mint(db, agent="retired")
    keys.revoke(db, gone, actor="admin")
    return store.publish(db, "author", "Plan", PAGE, agents_can_read=False).id


def _post(client, page, names, headers=SAME):
    return client.post(
        f"/a/{page}/readers",
        data={"reader": names},
        headers=headers,
        follow_redirects=False,
    )


def test_the_checklist_offers_live_agents_but_not_the_publisher_or_the_owner(
    client, db, page
):
    keys.mint(db, agent="author")
    body = client.get(f"/a/{page}/readers").text
    assert 'value="security"' in body and 'value="ops"' in body
    assert 'value="author"' not in body and 'value="retired"' not in body
    assert f'value="{settings.owner_id()}"' not in body


def test_saving_sets_the_readers_closes_the_page_and_tells_both_sides(client, db, page):
    r = _post(client, page, ["security"])
    assert r.status_code == 200 and "Saved: security" in r.text
    assert store.list_readers(db, page, agent="author") == ["security"]
    assert [
        e.kind for e in events.list_for_agent(db, "security", include_watched=True)
    ] == ["page_shared"]
    kinds = [e.kind for e in events.list_for_agent(db, "author", include_watched=True)]
    assert kinds == ["page_readers_changed"]
    # the page's own menu says who may read it, on its header line
    assert (
        "<span>Only you, author and security can read it</span>"
        in client.get(f"/a/{page}").text
    )
    # ticked again: nothing new is announced; cleared: the list is empty
    _post(client, page, ["security"])
    assert [
        e.kind for e in events.list_for_agent(db, "security", include_watched=True)
    ] == ["page_shared"]
    _post(client, page, [])
    assert store.list_readers(db, page, agent="author") == []


def test_a_refused_name_stores_nothing_and_says_so(client, db, page):
    r = _post(client, page, ["ops", "nobody-here"])
    assert r.status_code == 200 and "Not saved" in r.text and "nobody-here" in r.text
    assert store.list_readers(db, page, agent="author") == []


def test_a_cross_site_post_is_refused_and_a_missing_page_is_a_404(client, db, page):
    assert _post(client, page, ["ops"], headers=CROSS).status_code == 403
    assert store.list_readers(db, page, agent="author") == []
    assert _post(client, "abcdefghijklmnopqrstuvwxyz", ["ops"]).status_code == 404
    assert client.get("/a/abcdefghijklmnopqrstuvwxyz/readers").status_code == 404


def test_an_apps_agent_is_not_offered_and_posting_it_is_refused(client, db, page):
    keys.mint(db, agent="laptop-app")
    with db.connect() as conn:
        conn.execute(
            "insert into mcp_agent (agent, person, client_id, host)"
            " values ('laptop-app', %s, 'c', 'h')",
            (settings.owner_id(),),
        )
    assert 'value="laptop-app"' not in client.get(f"/a/{page}/readers").text
    r = _post(client, page, ["laptop-app"])
    assert r.status_code == 200 and "Not saved" in r.text
    assert store.list_readers(db, page, agent="author") == []


def test_posting_the_owner_id_is_refused_and_changes_nothing(client, db, page):
    _post(client, page, ["ops"])
    r = _post(client, page, [settings.owner_id()])
    assert r.status_code == 200 and "Not saved" in r.text
    assert store.list_readers(db, page, agent="author") == ["ops"]


def test_more_than_eight_names_is_refused_and_changes_nothing(client, db, page):
    names = [f"r{i}" for i in range(9)]
    for name in names:
        keys.mint(db, agent=name)
    _post(client, page, ["ops"])
    r = _post(client, page, names)
    assert r.status_code == 200 and "Not saved" in r.text
    assert "at most 8" in r.text
    assert store.list_readers(db, page, agent="author") == ["ops"]
    assert [e.kind for e in events.list_for_agent(db, "r0", include_watched=True)] == []


def test_a_name_or_a_list_over_the_form_caps_is_refused_and_changes_nothing(
    client, db, page
):
    _post(client, page, ["ops"])
    long_name = "x" * (store.READER_NAME_MAX + 1)
    for names in (
        [long_name],
        [f"n{i}" for i in range(store.READERS_LIST_MAX + 1)],
    ):
        r = _post(client, page, names)
        assert r.status_code == 200 and "Not saved: at most" in r.text
        assert store.list_readers(db, page, agent="author") == ["ops"]
