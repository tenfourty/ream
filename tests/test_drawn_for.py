"""A gallery page writes only as the person it was drawn for. A tab left open from before
somebody else signed in in the same browser holds that person's cookie by now: every write says
whom its page was drawn for (`gallery._for_viewer`, `X-Ream-Viewer`), and the gate refuses it
with 409 when that is not who is signed in (`signin.not_theirs`)."""

import re

import pytest
from test_gallery_sign_in import ORIGIN, SAME, _post_routes, sign_in, web  # noqa: F401
from test_oidc import provider  # noqa: F401 -- fixture

from ream import comments, decisions, gallery, store
from ream.forms_ui import FORMS_JS

AS = "X-Ream-Viewer"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]
OLD, OTHER = "This page is from before an update", "Somebody else is signed in now"


@pytest.fixture()
def mine(web, provider):
    """The owner is signed in; no request says whom its page was drawn for."""
    assert sign_in(web, provider).status_code == 303
    return web


@pytest.fixture()
def page(db):
    page = store.publish(
        db,
        "ops",
        "Board",
        "<!doctype html><title>B</title><form data-artifact-form='f'>"
        "<label>Why <input type=text name=why></label></form>",
    )
    asked = decisions.ask(
        db, agent="ops", artifact_id=page.id, question="ship?", options=OPTIONS
    )
    said = comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="first"
    )
    return page.id, asked.id, said.id


def _writes(page):
    ident, asked, said = page
    return [
        (f"/c/{ident}", {"data": {"body": "mine"}}),
        (f"/c/{said}/edit", {"data": {"body": "mine"}}),
        (f"/d/{asked}/answer", {"data": {"letter": "a", "note": "mine"}}),
        (f"/a/{ident}/forms/f", {"json": {"version": 1, "values": {"why": "mine"}}}),
        (f"/a/{ident}/pin", {}),
    ]


def _state(db):
    with db.connect() as conn:
        return (
            conn.execute("select id, body from comment order by id").fetchall(),
            conn.execute("select id, answer from decision order by id").fetchall(),
            conn.execute("select count(*) from event").fetchone(),
        )


@pytest.mark.parametrize("says", ["header", "address", "nothing"])
def test_a_page_of_somebody_else_writes_nothing(db, mine, page, says):
    before = _state(db)
    for path, sent in _writes(page):
        headers = SAME | ({AS: "ann"} if says == "header" else {})
        to = path + ("?viewer=ann" if says == "address" else "")
        got = mine.post(to, headers=headers, **sent)
        assert got.status_code == 409, (path, got.text)
        why = OLD if says == "nothing" else OTHER
        assert got.json()["detail"].startswith(why), path
    assert _state(db) == before


def test_no_write_route_of_the_gallery_is_left_out(db, mine):
    for method, path in _post_routes(db):
        got = mine.request(method, path, headers=SAME)
        if path.endswith("/view-pass"):  # writes nothing: an older page keeps its view
            assert got.status_code != 409
            got = mine.request(method, path, headers=SAME | {AS: "ann"})
        assert got.status_code == 409, (method, path)


def test_the_page_of_the_one_signed_in_writes(db, mine, page):
    for path, sent in _writes(page)[:-1]:
        got = mine.post(path, headers=SAME | {AS: "jeremy"}, **sent)
        assert got.status_code in (200, 201, 303), (path, got.text)
    both = mine.post(
        f"/c/{page[0]}?viewer=jeremy",
        data={"body": "x"},
        headers=SAME | {AS: "ann"},
    )
    assert both.status_code == 409  # the form and the script of one page agree


def test_a_form_sent_without_a_script_shows_its_words_again(mine, page):
    got = mine.post(
        f"/d/{page[1]}/answer?viewer=ann",
        data={"letter": "a", "note": "not on <b>Friday"},
        headers=SAME | {"accept": "text/html,*/*"},
    )
    assert got.status_code == 409 and OTHER in got.text
    assert "<pre>not on &lt;b&gt;Friday</pre>" in got.text


def test_every_form_that_writes_says_whom_it_was_drawn_for(mine, page):
    ident = page[0]
    seen = 0
    for path in ("/", "/inbox", f"/a/{ident}", f"/a/{ident}/share", "/machines"):
        html = mine.get(path).text
        for form in re.findall(r'<form\b[^>]*method="post"[^>]*>', html):
            to = re.search(r'\saction="([^"]*)"', form)[1]
            assert to == "/signout" or to.endswith("viewer=jeremy"), (path, form)
            seen += 1
    assert seen > 10
    live = mine.get(
        f"/a/{ident}/comments-live?since=&wait=0", headers={AS: "jeremy"}
    ).json()["panel"]
    assert f'action="/c/{ident}?viewer=jeremy"' in live
    posted = mine.post(
        f"/c/{ident}",
        data={"body": "x"},
        headers=SAME | {AS: "jeremy", "accept": "application/json"},
    )
    assert f'action="/c/{ident}?viewer=jeremy"' in posted.json()["html"]


def test_the_scripts_say_it_too_and_a_page_never_shows_somebody_elses_panel(mine, page):
    for script in (
        gallery._GALLERY_JS,
        gallery._COMMENTS_JS,
        gallery._LIVE_JS,
        FORMS_JS,
    ):
        calls = len(re.findall(r"\bfetch\(", script))
        assert calls and script.count("headers:asViewer({") == calls
    live = f"/a/{page[0]}/live?since=1&wait=0&csig="
    assert mine.get(live, headers={AS: "jeremy"}).status_code == 200
    assert mine.get(live, headers={AS: "ann"}).status_code == 409


@pytest.mark.parametrize("path", ["live?since=1&csig=", "comments-live?since="])
def test_a_fragment_names_a_viewer_only_to_a_page_that_did(mine, page, path):
    """A page that does not say whom it was drawn for gets a panel that does not either, so
    what is sent from it is refused as before."""
    ask, to = f"/a/{page[0]}/{path}&wait=0", f"/c/{page[0]}"
    named = mine.get(ask, headers={AS: "jeremy"}).json()["panel"]
    assert f'action="{to}?viewer=jeremy"' in named
    panel = mine.get(ask).json()["panel"]
    assert f'action="{to}"' in panel and "viewer=" not in panel
    got = mine.post(to, data={"body": "x"}, headers=SAME)
    assert got.status_code == 409 and got.json()["detail"].startswith(OLD)


def test_signing_out_is_never_refused(mine):
    assert mine.post("/signout", headers=SAME | {AS: "ann"}).status_code == 200


def test_with_sign_in_off_nothing_changes(db, page):
    from fastapi.testclient import TestClient

    from ream.app import create_gallery_app

    off = TestClient(create_gallery_app(db), follow_redirects=False)
    assert "viewer=" not in off.get(f"/a/{page[0]}").text
    for headers in (SAME, SAME | {AS: "ann"}):
        got = off.post(f"/c/{page[0]}", data={"body": "x"}, headers=headers)
        assert got.status_code == 303
