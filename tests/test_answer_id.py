"""Who gave an answer, as the hub may act on it: `answered_by.id` goes out only for a press by
somebody signed in to Ream itself, on a question of ours and on a copy of the hub's. With sign-in
off, on a relay, and from a plug-in that has no place for it, there is no id, and nothing else
is ever put in its place."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_gallery_sign_in import ORIGIN, SAME, signed_in, web  # noqa: F401 -- fixtures
from test_oidc import provider  # noqa: F401 -- fixture
from test_partner_inbound import (  # noqa: F401 -- fixtures and senders
    _outbox,
    ask,
    asked_body,
    bridge,
    client,
    inbound,
    make,
    page,
    partner_key,
    post,
)
from test_partner_inbound import app as hub_app  # noqa: F401 -- fixture
from test_plugin_read_side import copy, plugin, world  # noqa: F401 -- fixtures

from ream import decisions, partner, people, readside, settings

OWNER = {"name": "Jeremy", "verified_by": "artifacts"}


@pytest.fixture(autouse=True)
def _one_gallery(bridge, monkeypatch):
    """`bridge` names a gallery of its own; here it is the one the sign-in tests use."""
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", ORIGIN)


@pytest.fixture()
def app(hub_app):
    return hub_app


def _sent(db, source):
    return [r[3] for r in _outbox(db) if r[0] == source and r[2] == "answered"]


def _hub_question(client, partner_key):
    assert (
        post(client, partner_key, make("asked", "qd:q1", 1, asked_body())).status_code
        == 200
    )


def test_a_signed_in_press_carries_the_persons_id(
    bridge, web, provider, db, page, client, partner_key
):
    row = ask(db, page)
    _hub_question(client, partner_key)
    signed_in(web, provider)
    for path, source in ((f"/d/{row.id}/answer", row.id), ("/pq/q1/answer", "qd:q1")):
        got = web.post(path, data={"letter": "b", "note": "both"}, headers=SAME)
        assert got.status_code == 303, got.text
        (body,) = _sent(db, source)
        assert body["answered_by"] == {"id": "jeremy", **OWNER}
        assert settings.OWNER_ID.fullmatch(body["answered_by"]["id"])
        assert (body["answer"], body["note"]) == ("b", "both")


def test_with_sign_in_off_nobody_is_verified_whatever_the_request_says(
    bridge, db, page, client, partner_key
):
    row = ask(db, page)
    _hub_question(client, partner_key)
    web = TestClient(client.app, base_url=ORIGIN, follow_redirects=False)
    says = {"Remote-User": "jeremy", "X-Forwarded-User": "jeremy"}
    for path, source in ((f"/d/{row.id}/answer", row.id), ("/pq/q1/answer", "qd:q1")):
        got = web.post(
            path,
            data={"letter": "b", "person_id": "jeremy", "id": "jeremy"},
            headers=SAME | says,
        )
        assert got.status_code == 303, got.text
        assert [b["answered_by"] for b in _sent(db, source)] == [OWNER]


def test_a_press_after_signing_out_sends_nothing(
    bridge, web, provider, db, client, partner_key
):
    _hub_question(client, partner_key)
    signed_in(web, provider)
    assert web.post("/signout", headers=SAME).status_code == 200
    got = web.post("/pq/q1/answer", data={"letter": "b"}, headers=SAME)
    assert got.status_code == 401
    assert _sent(db, "qd:q1") == []


def test_a_relay_never_carries_an_id(bridge, db, page):
    row = ask(db, page)
    decisions.record_elsewhere(
        db, row.id, letter="b", note="", source="terminal", recorded_by="owner"
    )
    (body,) = _sent(db, row.id)
    assert body["answered_by"] == {"name": "Jeremy", "verified_by": "agent"}
    # nor when a caller names one by mistake
    for source, by in (("terminal", "owner"), ("slack", None), ("page", "owner")):
        made = partner.answered_body(
            letter="a",
            note="",
            answered_by="jeremy",
            answered_at=datetime.now(UTC),
            answer_source=source,
            recorded_by=by,
            person_id="jeremy",
        )
        assert "id" not in made["answered_by"], source


def test_a_person_without_a_session_is_not_verified():
    ada = people.Person(id="ada", name="Ada", is_owner=False)
    assert people.verified_id(None) is None and people.verified_id(ada) is None
    assert people.verified_id(people.owner_person()) is None
    signed = people.Person(id="ada", name="Ada", is_owner=False, session="h")
    assert people.verified_id(signed) == "ada"


def test_a_plugin_gets_the_id_only_if_it_has_a_place_for_it(world, db):
    seen = []

    def old(db_, qid, *, letter, note=""):
        seen.append(("old", letter, note))
        return copy("qd:" + qid)

    def new(db_, qid, *, letter, note="", person_id="unset"):
        seen.append(("new", person_id))
        return copy("qd:" + qid)

    world(plugin(answer=old))
    readside.answer_here(db, "x1", letter="a", note="n", person_id="jeremy")
    readside._CONTRIBUTORS.clear()
    world(plugin(answer=new))
    readside.answer_here(db, "x1", letter="a", person_id="jeremy")
    readside.answer_here(db, "x1", letter="a")
    assert seen == [("old", "a", "n"), ("new", "jeremy"), ("new", None)]
