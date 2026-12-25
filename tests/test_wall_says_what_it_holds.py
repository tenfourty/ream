"""What the wall says about itself is true: how many pages a view has, who publishes on it, what
an empty tab means, and whether there is more to see.

The numbers were read off the 200 rows of the first page, so a wall of 205 said "200 pages", and
its second page "5 pages". Waiting and Pinned were narrowed after those rows were read: an empty
one said "No pages published yet" and offered "Older pages", which led to another empty page."""

import re

import pytest
from fastapi.testclient import TestClient

from ream import decisions, store
from ream.app import create_gallery_app

PAGE = (
    "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
)
N = 205


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def put(db, agent, title, **kw):
    return store.publish(db, agent, title, PAGE, **kw).id


def ask(db, page_id, agent="bosun"):
    return decisions.ask(
        db,
        agent=agent,
        artifact_id=page_id,
        question="Which?",
        options=[{"letter": "a", "label": "Yes"}, {"letter": "b", "label": "No"}],
        recommended="a",
    ).id


def ids(html):
    return re.findall(r'href="/a/([^"/#]+)"', html)


def older(html):
    found = re.findall(r'<a href="([^"]+)" rel="next">Older pages</a>', html)
    return found[0].replace("&amp;", "&") if found else None


def count(html):
    return re.search(r'<span class="count">([^<]*)</span>', html)[1]


def empty(html):
    found = re.search(r'<p class="empty">(.*?)</p>', html, re.DOTALL)
    return re.sub(r"<[^>]+>", "", found[1]) if found else None


def test_every_page_of_the_wall_gives_the_whole_number(client, db):
    for i in range(N):
        put(db, "bosun", f"P{i}")
    for i in range(3):
        put(db, "bosun", f"F{i}", folder="shelf")
    first = client.get("/").text
    assert count(first) == f"{N + 3} pages"
    assert count(client.get(older(first)).text) == f"{N + 3} pages"


def test_a_folder_an_agent_and_the_archive_give_the_whole_number(client, db):
    made = [put(db, "bosun", f"P{i}", folder="shelf") for i in range(N)]
    put(db, "other", "Theirs", folder="shelf")
    with db.connect() as conn:
        fid = conn.execute("select id from folder where owner = 'bosun'").fetchone()[0]
    assert count(client.get(f"/f/{fid}").text) == f"{N} pages"
    assert count(client.get("/?agent=bosun").text) == f"{N} pages"
    for page_id in made:
        store.set_archived(db, page_id, True, agent=None)
    first = client.get("/?filter=archived&agent=bosun").text
    assert count(first) == f"{N} pages"
    assert count(client.get(older(first)).text) == f"{N} pages"


def test_a_search_with_more_than_a_page_says_at_least(client, db):
    for i in range(N):
        put(db, "bosun", f"Alpha {i}")
    first = client.get("/?q=alpha").text
    assert count(first) == "200+ pages"
    assert count(client.get(older(first)).text) == "200+ pages"
    assert count(client.get("/?q=nosuch").text) == "0 pages"


def test_waiting_and_pinned_offer_older_pages_only_when_there_are_some(client, db):
    made = [put(db, "bosun", f"P{i}") for i in range(N)]
    ask(db, made[0])
    store.set_pinned(db, made[1], True, agent=None)
    for tab, page_id in (("waiting", made[0]), ("pinned", made[1])):
        html = client.get(f"/?filter={tab}").text
        assert set(ids(html)) == {page_id} and count(html) == "1 page"
        assert older(html) is None, tab


def test_more_than_a_page_pinned_can_all_be_reached(client, db):
    made = [put(db, "bosun", f"P{i}") for i in range(N)]
    for page_id in made:
        store.set_pinned(db, page_id, True, agent=None)
    put(db, "bosun", "Not pinned")
    first = client.get("/?filter=pinned").text
    second = client.get(older(first)).text
    assert set(ids(first)) | set(ids(second)) == set(made) and older(second) is None
    assert count(first) == count(second) == f"{N} pages"
    assert f'Pinned<span class="tn">{N}</span>' in first


def test_an_agent_whose_pages_are_all_on_a_later_page_can_be_picked(client, db):
    put(db, "quiet", "Long ago")
    for i in range(N):
        put(db, "bosun", f"P{i}")
    assert "agent=quiet" in client.get("/").text


def test_an_answered_wall_says_nothing_waits_not_that_it_is_empty(client, db):
    page_id = put(db, "bosun", "Board")
    shelved = put(db, "bosun", "Old")
    store.set_archived(db, shelved, True, agent=None)
    for tab, words in (
        ("waiting", "No page here has a question waiting for you."),
        ("pinned", "No page here is pinned."),
    ):
        said = empty(client.get(f"/?filter={tab}").text)
        assert said.startswith(words), said
        assert "published" not in said and "Nothing on the wall" not in said
    decision = ask(db, page_id)
    assert empty(client.get("/?filter=waiting").text) is None
    decisions.answer(db, decision, letter="a", by="jeremy")
    assert empty(client.get("/?filter=waiting").text).startswith("No page here has")


def test_an_empty_tab_leads_back_to_the_whole_wall(client, db):
    put(db, "bosun", "Board", folder="shelf")
    with db.connect() as conn:
        fid = conn.execute("select id from folder").fetchone()[0]
    for base in ("/", f"/f/{fid}"):
        html = client.get(f"{base}?filter=pinned").text
        link = re.search(r'<p class="empty">.*?<a href="([^"]+)">', html, re.DOTALL)[1]
        assert link.startswith(f"{base}?view=")


def test_an_agent_with_nothing_on_the_wall_is_named(client, db):
    put(db, "bosun", "Board")
    said = empty(client.get("/?agent=ghost").text)
    assert said.startswith("Nothing here from ghost.")


def test_a_wall_with_no_page_at_all_still_says_so(client, db):
    assert empty(client.get("/").text) == "No pages published yet."
