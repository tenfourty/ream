"""A second person's signed-in app reads as its person (agents design, slice 2,
docs/agent/specs/2026-11-26-agents-and-watching-design.md): the pages of that person's personal
agents and pages open to agents, never the owner's closed page, and "not yours" answers as "no
such page". The owner's app and every key are unchanged. `people.OPEN_SIGN_IN` is flipped as
`test_agent_belongs.py` does, and the app is built directly, as `test_mcp_reach.py` does."""

from __future__ import annotations

import json

import pytest
from starlette.requests import Request

from ream import access, mcp, mcp_apps, people, reach, settings, store

CLAUDE_AI = "https://claude.ai/oauth/claude-ai/client.json"
CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"


@pytest.fixture(autouse=True)
def _sign_in_open(monkeypatch):
    monkeypatch.setattr(people, "OPEN_SIGN_IN", True)


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "query_string": b"",
            "headers": [(b"host", b"artifacts.tenfourty.site")],
        }
    )


def _app(db, person, client_id=CLAUDE_AI):
    agent = mcp_apps.agent_for(db, person, client_id, "claude.ai")
    return mcp_apps.create_app(
        db,
        person=person,
        client_id=client_id,
        agent=agent.agent,
        permissions=["read", "write", "relay"],
        redirect_uri="https://claude.ai/api/mcp/auth_callback",
    )


def _as(db, app) -> mcp.Call:
    return mcp.app_call(db, _request(), app, "test/person", mcp.LATEST_LEGACY)


def _tool(call, name, **arguments):
    status, body = mcp._dispatch(
        call,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert status == 200, body
    return body["result"]


def _closed(db, agent, title="Closed"):
    page = store.publish(db, agent, title, PAGE.format("hidden words"))
    store.set_agents_can_read(db, page.id, False, agent=agent)
    return page.id


@pytest.fixture()
def world(db):
    ann = _app(db, "ann")
    ann2 = _app(db, "ann", CLAUDE_CODE)
    owner = _app(db, settings.owner_id())
    return {
        "ann": ann,
        "ann2": ann2,
        "owner_app": owner,
        "ann_closed": _closed(db, ann2.agent, "Ann closed"),
        "ann_open": store.publish(db, ann2.agent, "Ann open", PAGE.format("a")).id,
        "owner_closed": _closed(db, owner.agent, "Owner app closed"),
        "office_closed": _closed(db, "office", "Office closed"),
        "office_open": store.publish(db, "office", "Open", PAGE.format("o")).id,
        "trash": store.publish(db, ann2.agent, "Trashed", PAGE.format("t")).id,
    }


def test_reach_of_carries_the_person(db, world):
    wide = mcp_apps.reach_of(db, world["ann"])
    assert wide.person == "ann" and not wide.reads_all() and wide.reads_person()
    assert set(wide.writes()) == {world["ann"].agent, world["ann2"].agent}
    owner = mcp_apps.reach_of(db, world["owner_app"])
    assert owner.reads_all() and owner.person == settings.owner_id()
    assert reach.of_key("office").person is None


def test_a_second_persons_app_reads_its_persons_pages_and_open_pages(db, world):
    ann = world["ann"]
    with reach.acting(mcp_apps.reach_of(db, ann)):
        for page in ("ann_closed", "ann_open", "office_open"):
            assert (
                store.get_owned(db, ann.agent, world[page], as_reader=True).id
                == world[page]
            )
        listed = {r.id for r in store.list_readable(db, ann.agent)}
    assert listed == {
        world["ann_closed"],
        world["ann_open"],
        world["office_open"],
        world["trash"],
    }


def test_it_never_reads_the_owners_closed_page_and_the_404_is_the_same(db, world):
    ann = world["ann"]
    errors = []
    with reach.acting(mcp_apps.reach_of(db, ann)):
        for page in (world["owner_closed"], world["office_closed"], "no-such-page"):
            with pytest.raises(store.NotFound) as caught:
                store.get_owned(db, ann.agent, page, as_reader=True)
            errors.append((type(caught.value), str(caught.value)))
        for page in ("owner_closed", "office_closed"):
            assert world[page] not in {r.id for r in store.list_readable(db, ann.agent)}
    assert len(set(errors)) == 1


def test_over_mcp_not_yours_is_byte_identical_to_no_such_page(db, world):
    call = _as(db, world["ann"])
    mine = _tool(call, "read_page", page_id=world["ann_closed"])
    assert mine["isError"] is False and "hidden words" in json.dumps(mine)
    outcomes = [
        json.dumps(_tool(call, "read_page", page_id=page), sort_keys=True)
        for page in (world["owner_closed"], world["office_closed"])
    ]
    missing = json.dumps(_tool(call, "read_page", page_id="nopagehere"), sort_keys=True)
    # The id the caller passed is the only thing that may differ.
    for page, out in zip(("owner_closed", "office_closed"), outcomes, strict=True):
        assert json.loads(out)["isError"] is True
        assert out.replace(world[page], "X") == missing.replace("nopagehere", "X")
    listed = json.dumps(_tool(call, "list_pages", scope="all"))
    assert world["owner_closed"] not in listed and world["office_closed"] not in listed


def test_it_never_reads_the_trash(db, world):
    ann = world["ann"]
    assert store.set_deleted(db, world["trash"], True, agent=world["ann2"].agent)
    with reach.acting(mcp_apps.reach_of(db, ann)):
        with pytest.raises(store.NotFound):
            store.get_owned(db, ann.agent, world["trash"], as_reader=True)
        assert world["trash"] not in {r.id for r in store.list_readable(db, ann.agent)}


def test_it_changes_its_persons_agents_pages_and_nobody_elses(db, world):
    ann = world["ann"]
    with reach.acting(mcp_apps.reach_of(db, ann)):
        assert store.rename(db, world["ann_open"], "Renamed", agent=ann.agent)
        assert not store.rename(db, world["office_open"], "Mine", agent=ann.agent)
        assert not store.rename(db, world["owner_closed"], "Mine", agent=ann.agent)
    assert store.get_owned(db, "office", world["office_open"]).title == "Open"


def test_the_owners_app_is_unchanged(db, world):
    owner = world["owner_app"]
    with reach.acting(mcp_apps.reach_of(db, owner)):
        for page in ("office_closed", "ann_closed", "owner_closed"):
            assert (
                store.get_owned(db, owner.agent, world[page], as_reader=True).id
                == world[page]
            )
        assert {world["ann_closed"], world["office_closed"]} <= {
            r.id for r in store.list_readable(db, owner.agent)
        }


def test_a_key_is_unchanged(db, world):
    assert {r.id for r in store.list_readable(db, "office")} == {
        world["office_closed"],
        world["office_open"],
        world["ann_open"],
        world["trash"],
    }
    with pytest.raises(store.NotFound):
        store.get_owned(db, "office", world["ann_closed"], as_reader=True)


def test_a_nudge_for_another_agent_inside_the_apps_request_sees_key_reach(db, world):
    ann = world["ann"]
    with reach.acting(mcp_apps.reach_of(db, ann)):
        assert reach.widened("office") is None
        with pytest.raises(store.NotFound):
            store.get_owned(db, "office", world["ann_closed"], as_reader=True)
        assert {r.id for r in store.list_readable(db, "office")} == {
            world["office_closed"],
            world["office_open"],
            world["ann_open"],
            world["trash"],
        }
        assert store.rename(db, world["ann_open"], "x", agent="office") is False


def test_reads_sql_is_the_one_predicate(db, world):
    def readable(person, page):
        clause, params = access.reads_sql(person)
        with db.connect() as conn:
            return (
                conn.execute(
                    "select 1 from artifact where id = %s and deleted_at is null"  # noqa: S608 -- a fixed clause with placeholders
                    f" and {clause}",
                    (page, *params),
                ).fetchone()
                is not None
            )

    for page, expect in (
        ("ann_closed", True),
        ("ann_open", True),
        ("office_open", True),
        ("office_closed", False),
        ("owner_closed", False),
    ):
        assert readable("ann", world[page]) is expect, page
    assert readable("ann", "no-such-page") is False
    # The owner reads every live page; a person with no app agent only what is open.
    assert readable(settings.owner_id(), world["office_closed"]) is True
    assert readable("bob", world["office_open"]) is True
    assert readable("bob", world["ann_closed"]) is False


# --- review round: whoami, relay, and second-person negatives over MCP ------------------------

OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]


def _same_as_missing(call, name, page_id, **more):
    """The tool's answer for `page_id` equals its answer for an id that is not there."""
    got = json.dumps(_tool(call, name, page_id=page_id, **more), sort_keys=True)
    gone = json.dumps(_tool(call, name, page_id="nopagehere", **more), sort_keys=True)
    assert json.loads(got)["isError"] is True, got
    assert got.replace(page_id, "X") == gone.replace("nopagehere", "X")


def test_whoami_says_what_each_app_reads(db, world):
    ann = _tool(_as(db, world["ann"]), "whoami")["structuredContent"]["reach"]
    assert "closed to agents" not in ann["reads"]
    assert "open to agents" in ann["reads"] and "ann" in ann["reads"]
    assert set(ann["changes_pages_of"]) == set(
        mcp_apps.reach_of(db, world["ann"]).writes()
    )
    owner = _tool(_as(db, world["owner_app"]), "whoami")["structuredContent"]["reach"]
    assert owner["reads"] == "every page the owner can read, closed to agents included"


@pytest.mark.parametrize("name", ["comments"])
def test_comments_on_an_unreadable_page_is_no_such_page(db, world, name):
    call = _as(db, world["ann"])
    for page in ("owner_closed", "office_closed"):
        _same_as_missing(call, name, world[page])


def test_read_page_history_and_version_on_an_unreadable_page(db, world):
    call = _as(db, world["ann"])
    for page in ("owner_closed", "office_closed"):
        _same_as_missing(call, "read_page", world[page], history=True)
        _same_as_missing(call, "read_page", world[page], version=1)


def test_screenshot_of_an_unreadable_page_is_no_such_page(db, world):
    call = _as(db, world["ann"])
    for page in ("owner_closed", "office_closed"):
        _same_as_missing(call, "screenshot_page", world[page])


def test_pdf_of_an_unreadable_page_is_no_such_page(db, world):
    call = _as(db, world["ann"])
    for page in ("owner_closed", "office_closed"):
        _same_as_missing(call, "export_pdf", world[page])


def test_comment_image_on_an_unreadable_page_is_no_such_image(db, world):
    import base64

    from test_comment_images import GOOD_PNG

    owner = _as(db, world["owner_app"])
    page = world["owner_closed"]
    up = _tool(
        owner,
        "comment",
        action="upload_image",
        page_id=page,
        data=base64.b64encode(GOOD_PNG).decode(),
    )
    assert up["isError"] is False, up
    image_id = up["structuredContent"]["image_id"]
    made = _tool(owner, "comment", page_id=page, body="look", images=[image_id])
    assert made["isError"] is False, made
    comment_id = made["structuredContent"]["comment"]["id"]
    # The owner's app sees it; the second person's app is told what a missing image is told.
    assert (
        _tool(owner, "comment_image", comment_id=comment_id, image_id=image_id)[
            "isError"
        ]
        is False
    )
    ann = _as(db, world["ann"])
    got = _tool(ann, "comment_image", comment_id=comment_id, image_id=image_id)
    gone = _tool(ann, "comment_image", comment_id="nocommenthere", image_id="x" * 26)
    assert got["isError"] is True and got == gone


def _ask(db, agent, page_id):
    from ream import decisions

    return decisions.ask(
        db, agent=agent, artifact_id=page_id, question="which?", options=OPTIONS
    )


def test_a_second_persons_app_cannot_relay_for_the_owner(db, world):
    ann = _as(db, world["ann"])
    closed = _ask(db, "office", world["office_closed"])
    shared = _ask(db, "office", world["office_open"])  # a page it CAN read
    mine = _ask(db, world["ann2"].agent, world["ann_open"])
    for row in (closed, shared, mine):
        out = _tool(ann, "record_answer", decision_id=row.id, letter="a", words="ok")
        gone = _tool(
            ann, "record_answer", decision_id="nodecisionhere", letter="a", words="ok"
        )
        assert out["isError"] is True and out == gone, out
    with db.connect() as conn:
        left = conn.execute(
            "select count(*) from decision where id in (%s, %s, %s)"
            " and answer is not null",
            (closed.id, shared.id, mine.id),
        ).fetchone()[0]
    assert left == 0
    # The owner's app still relays (unchanged).
    own = _tool(
        _as(db, world["owner_app"]),
        "record_answer",
        decision_id=shared.id,
        letter="a",
        words="he said a",
    )
    assert own["isError"] is False, own


# --- asking and listing for another person's app (runcove-5t3oj.160.10) -------------------------


def _ask_via(call, page_id, question="which?"):
    return _tool(call, "ask", page_id=page_id, question=question, options=OPTIONS)


def _listed(call, **more) -> list[str]:
    out = _tool(call, "questions", **more)
    assert out["isError"] is False, out
    return [q["id"] for q in out["structuredContent"]["questions"]]


def _decision_count(db) -> int:
    with db.connect() as conn:
        return conn.execute("select count(*) from decision").fetchone()[0]


@pytest.mark.parametrize("page", ["ann_open", "ann_closed"])
def test_app_asks_on_its_persons_other_agents_page(db, world, page):
    from ream import decisions

    ann, ann2 = world["ann"], world["ann2"]
    out = _ask_via(_as(db, ann), world[page])
    assert out["isError"] is False, out
    got = out["structuredContent"]
    with db.connect() as conn:
        asked_by, addressed = conn.execute(
            "select asked_by, addressed_to from decision where id = %s", (got["id"],)
        ).fetchone()
    assert asked_by == ann.agent and ann.agent != ann2.agent
    # Addressed to no one, so it waits on the page's owner: ann, not the owner or anyone else.
    assert addressed is None
    with db.connect() as conn:
        assert decisions.addressed_ok_id(conn, "ann", addressed, ann2.agent)
        assert not decisions.addressed_ok_id(
            conn, settings.owner_id(), addressed, ann2.agent
        )


def test_app_cannot_ask_on_pages_it_does_not_own(db, world):
    call = _as(db, world["ann"])
    before = _decision_count(db)
    for page in ("office_open", "owner_closed", "office_closed"):
        _same_as_missing(call, "ask", world[page], question="which?", options=OPTIONS)
    assert _decision_count(db) == before


def test_questions_lists_what_waits_on_its_person(db, world):
    from ream import decisions

    ann = world["ann"]
    call = _as(db, ann)
    theirs = decisions.ask(
        db,
        agent=world["ann2"].agent,
        artifact_id=world["ann_open"],
        question="ann2 asks",
        options=OPTIONS,
    )
    office = decisions.ask(
        db,
        agent="office",
        artifact_id=world["office_open"],
        question="office asks",
        options=OPTIONS,
    )
    owners = decisions.ask(
        db,
        agent=world["owner_app"].agent,
        artifact_id=world["owner_closed"],
        question="owner asks",
        options=OPTIONS,
    )
    gone = decisions.ask(
        db,
        agent=world["ann2"].agent,
        artifact_id=world["trash"],
        question="binned",
        options=OPTIONS,
    )
    assert store.set_deleted(db, world["trash"], True, agent=world["ann2"].agent)
    mine = _ask_via(call, world["ann_closed"])["structuredContent"]["id"]
    listed = _listed(call)
    assert theirs.id in listed and mine in listed
    assert office.id not in listed and owners.id not in listed
    assert gone.id not in listed
    # The route-level view carries the page's own agent and title for each.
    from ream import api

    with reach.acting(mcp_apps.reach_of(db, ann)):
        views = {v["id"]: v for v in api.open_questions(db, ann.agent, "mine")}
    assert views[theirs.id]["agent"] == world["ann2"].agent
    assert views[theirs.id]["artifact_title"] == "Ann open"


def test_owner_app_list_and_ask_unchanged(db, world):
    from ream import decisions

    call = _as(db, world["owner_app"])
    office = decisions.ask(
        db,
        agent="office",
        artifact_id=world["office_closed"],
        question="office asks",
        options=OPTIONS,
    )
    anns = decisions.ask(
        db,
        agent=world["ann2"].agent,
        artifact_id=world["ann_closed"],
        question="ann2 asks",
        options=OPTIONS,
    )
    assert {office.id, anns.id} <= set(_listed(call))
    for page in ("office_closed", "ann_closed", "office_open"):
        assert _ask_via(call, world[page])["isError"] is False
    assert _decision_count(db) == 5


def _address(db, decision_id, person):
    with db.connect() as conn:
        conn.execute(
            "update decision set addressed_to = %s where id = %s", (person, decision_id)
        )


def test_questions_never_lists_one_addressed_to_its_person_on_an_unreadable_page(
    db, world
):
    from ream import decisions

    call = _as(db, world["ann"])
    hidden = decisions.ask(
        db,
        agent="office",
        artifact_id=world["office_closed"],
        question="addressed to ann",
        options=OPTIONS,
    )
    _address(db, hidden.id, "ann")
    assert hidden.id not in _listed(call)


def test_questions_lists_one_addressed_to_its_person_on_a_page_she_reads_but_does_not_own(
    db, world
):
    from ream import api, decisions

    ann = world["ann"]
    shown = decisions.ask(
        db,
        agent="office",
        artifact_id=world["office_open"],
        question="addressed to ann",
        options=OPTIONS,
    )
    _address(db, shown.id, "ann")
    with reach.acting(mcp_apps.reach_of(db, ann)):
        views = {v["id"]: v for v in api.open_questions(db, ann.agent, "mine")}
    assert views[shown.id]["agent"] == "office"
    assert views[shown.id]["artifact_title"] == "Open"
    assert shown.id in _listed(_as(db, ann))
