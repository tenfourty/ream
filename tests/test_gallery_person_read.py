"""A signed-in person other than the owner reads a page in the gallery only where the one read
predicate (`access.person_may_read`) says so, and a page closed to them is the same 404 as a page
that does not exist, on every gallery route that takes a page, comment or decision id.

`people.OPEN_SIGN_IN` is False today, so only the owner can sign in and nothing is exposed; this
holds the line for the day it is switched on. The second person is made by overriding
`people.current`. The guard at the bottom lists every such route and fails for a new one nobody has
classified (as `tests/test_gate_covers_every_route.py` does for the gate)."""

from __future__ import annotations

import inspect

import pytest
from fastapi.testclient import TestClient

from ream import people, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hello</body></html>"
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
OTHER = people.Person(id="ann", name="Ann", is_owner=False)

# The gallery routes that name a page, a comment or a decision, each classified:
#   "read"   the handler checks the person's read (`require_page_read`, `require_row_read` or
#            `person_may_read`) before it reads or changes anything;
#   "owner"  the route depends on `people.require_owner` (404 to anyone else);
#   anything else is an exemption with its reason.
PAGE_ID_PARAMS = {"artifact_id", "comment_id", "decision_id", "question_id"}
CLASSIFIED: dict[tuple[str, str], str] = {
    ("GET", "/a/{artifact_id}"): "read",
    ("GET", "/a/{artifact_id}/current"): "read",
    ("GET", "/a/{artifact_id}/comments-live"): "read",
    ("GET", "/a/{artifact_id}/live"): "read",
    ("GET", "/a/{artifact_id}/frame"): "read",
    ("GET", "/a/{artifact_id}/history"): "read",
    ("GET", "/a/{artifact_id}/stats"): "read",
    ("GET", "/a/{artifact_id}/share"): "read",
    ("GET", "/a/{artifact_id}/move"): "read",
    ("GET", "/a/{artifact_id}/folder"): "read",
    ("GET", "/a/{artifact_id}/forms.json"): "read",
    ("POST", "/a/{artifact_id}/forms/{form}"): "read",
    ("POST", "/a/{artifact_id}/changes-strip"): "read",
    ("GET", "/thumb/{artifact_id}.png"): "read",
    ("POST", "/c/{artifact_id}"): "read",
    ("POST", "/c/{artifact_id}/image"): "read",
    ("POST", "/c/{comment_id}/resolve"): "read",
    ("POST", "/c/{comment_id}/reopen"): "read",
    ("POST", "/c/{comment_id}/delete"): "read",
    ("POST", "/c/{comment_id}/restore"): "read",
    ("POST", "/d/{decision_id}/answer"): "read",
    ("POST", "/a/{artifact_id}/archive"): "owner",
    ("POST", "/a/{artifact_id}/agents"): "owner",
    ("POST", "/a/{artifact_id}/pin"): "owner",
    ("POST", "/a/{artifact_id}/duplicate"): "owner",
    ("POST", "/a/{artifact_id}/delete"): "owner",
    ("POST", "/a/{artifact_id}/restore"): "owner",
    ("POST", "/a/{artifact_id}/destroy"): "owner",
    ("POST", "/a/{artifact_id}/rename"): "owner",
    ("POST", "/a/{artifact_id}/folder"): "owner",
    ("POST", "/a/{artifact_id}/share"): "owner",
    ("POST", "/a/{artifact_id}/share/email"): "owner",
    ("POST", "/a/{artifact_id}/share/email/{share_id}/withdraw"): "owner",
    ("POST", "/a/{artifact_id}/share/stop"): "owner",
    ("GET", "/a/{artifact_id}/readers"): "owner",
    ("POST", "/a/{artifact_id}/readers"): "owner",
    ("POST", "/a/{artifact_id}/move"): "owner",
    ("POST", "/d/{decision_id}/mode"): "owner",
    ("POST", "/pq/{question_id}/answer"): "owner",
    ("HEAD", "/a/{artifact_id}"): (
        "exempt: answers only a mangled link's redirect or a 405, never anything about the page"
    ),
}
READ_CALLS = ("require_page_read", "require_row_read", "person_may_read")


def _walk(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _walk(inner.routes)
        else:
            yield route


def _id_routes(app):
    for route in _walk(app.router.routes):
        # `/api/v1/` is the agent API: scoped to the calling key, not to a person.
        if route.path.startswith("/api/v1/") or route.path.startswith("/mcp"):
            continue
        if PAGE_ID_PARAMS & set(route.param_convertors):
            for method in sorted(route.methods):
                yield method, route


@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return create_gallery_app(db=db)


def _checks_read(route) -> bool:
    return any(c in inspect.getsource(route.endpoint) for c in READ_CALLS)


def _owner_only(route) -> bool:
    return any(d.call is people.require_owner for d in route.dependant.dependencies)


def test_every_gallery_route_with_a_page_id_is_classified(app):
    seen = {(m, r.path) for m, r in _id_routes(app)}
    assert len(seen) > 30, "the walk is broken"
    assert seen == set(CLASSIFIED), seen ^ set(CLASSIFIED)


def test_each_classification_is_true_of_its_handler(app):
    for method, route in _id_routes(app):
        why = CLASSIFIED[(method, route.path)]
        if why == "read":
            assert _checks_read(route), (method, route.path)
        elif why == "owner":
            assert _owner_only(route), (method, route.path)
        else:
            assert why.startswith("exempt: ") and len(why) > 20, (method, route.path)


@pytest.fixture()
def pages(db):
    closed = store.publish(db, "bot", "Closed", PAGE, agents_can_read=False).id
    open_ = store.publish(db, "bot", "Open", PAGE, agents_can_read=True).id
    return closed, open_


def _as_other(app):
    app.dependency_overrides[people.current] = lambda: OTHER
    return TestClient(app)


GETS = (
    "/a/{p}",
    "/a/{p}/current",
    "/a/{p}/comments-live",
    "/a/{p}/live",
    "/a/{p}/frame",
    "/a/{p}/history",
    "/a/{p}/stats",
    "/a/{p}/share",
    "/a/{p}/move",
    "/a/{p}/folder",
    "/a/{p}/forms.json",
    "/thumb/{p}.png",
)


def test_a_page_closed_to_a_person_is_the_404_of_a_page_that_is_not_there(app, pages):
    closed, _ = pages
    client = _as_other(app)
    for path in GETS:
        got = client.get(path.format(p=closed))
        missing = client.get(path.format(p="nopage000000"))
        assert got.status_code == 404, path
        assert got.status_code == missing.status_code, path
        assert got.json() == missing.json(), path
    posted = client.post(f"/c/{closed}", data={"body": "hi"}, headers=SAME)
    assert posted.status_code == 404
    strip = client.post(
        f"/a/{closed}/changes-strip", data={"state": "hide"}, headers=SAME
    )
    assert strip.status_code == 404


def test_the_unversioned_view_is_the_owners_and_a_page_open_to_agents(app, pages):
    closed, open_ = pages
    owner = TestClient(app)
    assert owner.get(f"/a/{closed}").status_code == 200
    assert owner.get(f"/a/{open_}").status_code == 200
    other = _as_other(app)
    assert other.get(f"/a/{open_}").status_code == 200
    assert other.get(f"/a/{closed}").status_code == 404


def test_a_page_in_the_bin_is_the_owners_alone(app, db, pages):
    _, open_ = pages
    assert store.set_deleted(db, open_, True, agent=None)
    assert TestClient(app).get(f"/a/{open_}").status_code == 200
    assert _as_other(app).get(f"/a/{open_}").status_code == 404
