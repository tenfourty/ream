"""The trail in a page's top bar (runcove-5t3oj.205): Home > folder > the page, a link back to
the folder, escaped, absent for an unfiled page, and folded when it is deep."""

import re

import pytest
from fastapi.testclient import TestClient

from ream import gallery, people, store
from ream.app import create_gallery_app

PAGE = (
    "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
)


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def folder_id(db, slug):
    with db.connect() as conn:
        return conn.execute(
            "select id from folder where slug = %s", (slug,)
        ).fetchone()[0]


def nav(html):
    found = re.search(r'<nav class="crumbs".*?</nav>', html, re.DOTALL)
    return found.group(0) if found else None


def test_a_page_in_a_folder_has_a_trail_back_to_its_folder(client, db):
    page = store.publish(
        db, "bosun", "Digest one", PAGE, folder="digests", folder_title="Daily digests"
    )
    trail = nav(client.get(f"/a/{page.id}").text)
    assert trail is not None
    assert 'aria-label="Breadcrumb"' in trail and "<ol>" in trail
    fid = folder_id(db, "digests")
    assert trail.index('href="/"') < trail.index(f'href="/f/{fid}"')
    assert trail.index(f'href="/f/{fid}"') < trail.index("Digest one")
    assert "Daily digests" in trail
    # The page is the last item, marked as the current one, with its full name on it.
    assert re.search(
        r'<li class="here" aria-current="page">.*Digest one', trail, re.DOTALL
    )
    assert trail.count("aria-current") == 1
    assert 'title="Digest one"' in trail


def test_an_unfiled_page_has_no_trail(client, db):
    page = store.publish(db, "bosun", "Loose page", PAGE)
    html = client.get(f"/a/{page.id}").text
    assert nav(html) is None
    assert "Loose page" in html


def test_a_hostile_folder_name_is_escaped(client, db):
    name = '<img src=x onerror=alert(1)>"&'
    page = store.publish(db, "bosun", "P", PAGE, folder="evil", folder_title=name)
    html = client.get(f"/a/{page.id}").text
    trail = nav(html)
    assert "<img src=x" not in trail
    assert "&lt;img src=x onerror=alert(1)&gt;" in trail


def test_the_trail_is_not_shown_to_a_person_who_cannot_read_the_page(
    client, db, monkeypatch
):
    page = store.publish(db, "bosun", "P", PAGE, folder="mine", folder_title="Mine")
    with db.connect() as conn:
        conn.execute(
            "update artifact set agents_can_read = false where id = %s", (page.id,)
        )
    assert nav(client.get(f"/a/{page.id}").text) is not None  # the owner reads it
    other = people.Person(id="someone", name="Someone", is_owner=False)
    app = create_gallery_app(db=db)
    app.dependency_overrides[people.current] = lambda: other
    assert nav(TestClient(app).get(f"/a/{page.id}").text) is None


def test_a_deep_trail_folds_its_middle_into_a_list():
    levels = [(f"id{i}", f"Level {i}") for i in range(1, 6)]
    html = gallery._crumbs(levels, "<b>Page</b>")
    assert 'href="/f/id1"' in html and 'href="/f/id5"' in html
    # The middle three sit in the "..." list, once, as rows.
    for i in (2, 3, 4):
        assert html.count(f'href="/f/id{i}"') == 1
    assert '<li class="fold">' in html and "&hellip;" in html
    assert html.index("&hellip;") < html.index('href="/f/id4"')
    assert html.index('href="/f/id4"') < html.index('href="/f/id5"')


def test_a_shallow_trail_does_not_fold():
    levels = [(f"id{i}", f"Level {i}") for i in range(1, 4)]
    html = gallery._crumbs(levels, "<b>Page</b>")
    assert "fold" not in html and html.count("<li") == 5


def test_no_levels_returns_the_last_item_alone():
    assert gallery._crumbs([], "<b>Page</b>") == "<b>Page</b>"
