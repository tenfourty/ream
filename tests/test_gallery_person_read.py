"""A signed-in person other than the owner reads a page in the gallery only where the one read
predicate (`access.person_may_read`) says so, and a page closed to them is the same 404 as a page
that does not exist, on every gallery route that takes a page, comment or decision id.

`people.OPEN_SIGN_IN` is False today, so only the owner can sign in and nothing is exposed; this
holds the line for the day it is switched on. The second person is made by overriding
`people.current`. The guard at the bottom lists every such route and fails for a new one nobody has
classified (as `tests/test_gate_covers_every_route.py` does for the gate)."""

from __future__ import annotations

import ast
import inspect
import pathlib
import re
import textwrap

import pytest
from fastapi.testclient import TestClient

from ream import access, comments, decisions, gallery, people, store
from ream import db as ream_db
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hello</body></html>"
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
OTHER = people.Person(id="ann", name="Ann", is_owner=False)

# The gallery routes that name a page, a comment or a decision, each classified:
#   "read"   the handler checks the person's read (`require_page_read`, `require_row_read` or
#            `person_may_read`) before it reads or changes anything;
#   "owner"  the route depends on `people.require_owner` (404 to anyone else);
#   anything else is an exemption with its reason.
ID_PARAMS = {
    "id",
    "artifact_id",
    "comment_id",
    "decision_id",
    "question_id",
    "folder_id",
    "page_id",
}
CLASSIFIED: dict[tuple[str, str], str] = {
    ("GET", "/a/{artifact_id}"): "read",
    ("GET", "/a/{artifact_id}/current"): "read",
    ("GET", "/a/{artifact_id}/comments-live"): "read",
    ("GET", "/a/{artifact_id}/live"): "read",
    ("GET", "/a/{artifact_id}/frame"): "read",
    ("POST", "/a/{artifact_id}/view-pass"): "read",
    ("POST", "/a/{artifact_id}/db/batch"): "read",
    ("GET", "/a/{artifact_id}/history"): "read",
    ("GET", "/a/{artifact_id}/pdf"): "read",
    ("GET", "/a/{artifact_id}/manifest.json"): "read",
    ("GET", "/a/{artifact_id}/stats"): "owner",
    ("GET", "/a/{artifact_id}/share"): "owner",
    ("GET", "/a/{artifact_id}/move"): "owner",
    ("GET", "/a/{artifact_id}/folder"): "owner",
    ("GET", "/a/{artifact_id}/forms.json"): "read",
    ("POST", "/a/{artifact_id}/forms/{form}"): "read",
    ("POST", "/a/{artifact_id}/changes-strip"): "read",
    ("POST", "/a/{artifact_id}/comments/send"): "read",
    ("GET", "/thumb/{artifact_id}.png"): "read",
    ("POST", "/c/{artifact_id}"): "read",
    ("POST", "/c/{artifact_id}/image"): "read",
    ("POST", "/c/{comment_id}/edit"): "read",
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
    ("POST", "/a/{artifact_id}/restore-version"): "owner",
    ("POST", "/a/{artifact_id}/destroy"): "owner",
    ("POST", "/a/{artifact_id}/rename"): "owner",
    ("POST", "/a/{artifact_id}/folder"): "owner",
    ("POST", "/a/{artifact_id}/share"): "owner",
    ("POST", "/a/{artifact_id}/share/email"): "owner",
    ("POST", "/a/{artifact_id}/share/email/{share_id}/withdraw"): "owner",
    ("POST", "/a/{artifact_id}/share/stop"): "owner",
    ("POST", "/a/{artifact_id}/share/links"): "owner",
    ("POST", "/a/{artifact_id}/share/links/{link_id}/withdraw"): "owner",
    ("GET", "/a/{artifact_id}/readers"): "owner",
    ("POST", "/a/{artifact_id}/readers"): "owner",
    ("POST", "/a/{artifact_id}/move"): "owner",
    ("POST", "/d/{decision_id}/mode"): "owner",
    ("POST", "/pq/{question_id}/answer"): "owner",
    ("GET", "/f/{folder_id}"): (
        "exempt: a listing, not a page: its SQL is filtered by access.and_reads in "
        "_wall_where and _folder_pages, and a folder with no readable page is a 404"
    ),
    ("GET", "/f/{folder_id}/rename"): "owner",
    ("POST", "/f/{folder_id}/rename"): "owner",
    ("GET", "/f/{folder_id}/archive"): "owner",
    ("POST", "/f/{folder_id}/archive"): "owner",
    ("POST", "/machines/{key_id}/rename"): "owner",
    ("POST", "/machines/{key_id}/belongs"): "owner",
    ("POST", "/machines/{key_id}/revoke"): "owner",
    ("POST", "/machines/apps/{app_id}/revoke"): "owner",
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
        if any(p in ID_PARAMS or p.endswith("_id") for p in route.param_convertors):
            for method in sorted(route.methods):
                yield method, route


@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return create_gallery_app(db=db)


_NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _walk_reached(body, names: set[str], nested: dict[str, ast.AST]) -> None:
    """Collect the calls in `body`, not descending into a nested function or lambda: those
    are recorded in `nested` and read only if the reached code calls or hands them on."""
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nested[node.name] = node
            continue
        if isinstance(node, ast.Lambda):
            continue  # never counted: a lambda's call may never run
        if isinstance(node, ast.Call):
            for a in (node.func, *node.args):
                if isinstance(a, ast.Attribute):
                    names.add(a.attr)
                elif isinstance(a, ast.Name):
                    names.add(a.id)
        stack.extend(ast.iter_child_nodes(node))


def _calls(source: str) -> set[str]:
    """The names of everything called in the function `source` as code (a docstring or a
    comment is not a call), as `f(...)` or `x.f(...)`, also handed on as
    `run_in_threadpool(x.f, ...)`. A nested function counts only once the reached code calls
    it or hands it on (`run_in_threadpool(inner)`); one defined and never used does not, so a
    read check placed in dead code cannot satisfy the guard. (Order is not checked: that the
    check runs before the first read is held by the behaviour tests below, which see a 404.)"""
    tree = ast.parse(textwrap.dedent(source))
    top = tree.body[0] if tree.body and isinstance(tree.body[0], _NESTED[:2]) else tree
    names: set[str] = set()
    nested: dict[str, ast.AST] = {}
    _walk_reached(top.body, names, nested)
    done: set[str] = set()
    while True:
        todo = [n for n in nested if n in names and n not in done]
        if not todo:
            return names
        for n in todo:
            done.add(n)
            _walk_reached(nested[n].body, names, nested)


def _checks_read(route) -> bool:
    return bool(_calls(inspect.getsource(route.endpoint)) & set(READ_CALLS))


def test_the_call_walk_ignores_a_docstring_and_a_comment():
    src = (
        "def f():\n"
        '    """calls require_page_read(x)"""\n'
        "    # access.person_may_read(x)\n"
        "    return 1\n"
    )
    assert not _calls(src) & set(READ_CALLS)
    assert "require_page_read" in _calls(
        "def f():\n    access.require_page_read(db, p, a)\n"
    )
    assert "require_page_read" in _calls(
        "async def f():\n    await run_in_threadpool(access.require_page_read, db)\n"
    )


def test_a_check_in_dead_code_does_not_count():
    dead = (
        "async def f():\n"
        "    def never():\n"
        "        access.require_page_read(db, p, a)\n"
        "    g = lambda: access.person_may_read(db, p, a)\n"
        "    return 1\n"
    )
    assert not _calls(dead) & set(READ_CALLS)
    used = (
        "async def f():\n"
        "    def work():\n"
        "        access.require_page_read(db, p, a)\n"
        "    return await run_in_threadpool(work)\n"
    )
    assert "require_page_read" in _calls(used)
    called = (
        "def f():\n    def inner():\n        access.require_row_read(db)\n    inner()\n"
    )
    assert "require_row_read" in _calls(called)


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


def test_the_owner_only_pages_say_nothing_to_another_person(app, pages):
    _, open_ = pages
    client = _as_other(app)
    for path in (
        "/a/{p}/stats",
        "/a/{p}/share",
        "/a/{p}/move",
        "/a/{p}/folder",
        "/f/nofolder0000/rename",
    ):
        assert client.get(path.format(p=open_)).status_code == 404, path


def _answer(r):
    return r.status_code, r.content, dict(r.headers)


def test_a_missing_comment_or_decision_is_the_answer_of_one_on_a_closed_page(
    app, db, pages
):
    closed, _ = pages
    cid = comments.add(
        db,
        artifact_id=closed,
        author_kind="agent",
        author="bot",
        body="x",
        agent="bot",
    ).id
    did = decisions.ask(
        db,
        agent="bot",
        artifact_id=closed,
        question="q?",
        options=[{"letter": "a", "label": "A"}, {"letter": "b", "label": "B"}],
    ).id
    client = _as_other(app)
    for verb, path in (("post", "/c/{i}/resolve"), ("post", "/c/{i}/delete")):
        a = getattr(client, verb)(path.format(i=cid), headers=SAME)
        b = getattr(client, verb)(path.format(i="c-nothere-0000"), headers=SAME)
        assert a.status_code == 404, path
        assert _answer(a) == _answer(b), path
    a = client.post(f"/d/{did}/answer", data={"letter": "a"}, headers=SAME)
    b = client.post("/d/d-nothere-0000/answer", data={"letter": "a"}, headers=SAME)
    assert a.status_code == b.status_code == 404
    assert _answer(a) == _answer(b)


def test_the_all_pages_drawer_leaves_out_a_page_closed_to_the_person(app, db, pages):
    closed, open_ = pages
    comments.add(
        db,
        artifact_id=closed,
        author_kind="agent",
        author="bot",
        body="SECRETWORDS",
        agent="bot",
    )
    other = _as_other(app).get(f"/a/{open_}?comments=all")
    assert other.status_code == 200
    assert "SECRETWORDS" not in other.text
    live = _as_other(app).get(f"/a/{open_}/comments-live?comments=all")
    assert "SECRETWORDS" not in live.text
    app.dependency_overrides.clear()
    mine = TestClient(app).get(f"/a/{open_}?comments=all").text
    assert "SECRETWORDS" in mine


# ---- the list views: the wall, a folder, "older pages", search, the inbox, the bin ----

CLOSED_TITLE = "ClosedSecretTitle"
OPEN_TITLE = "OpenVisibleTitle"


@pytest.fixture()
def listed(db):
    """A closed page and an open one, each in its own folder with a question and a comment."""
    from ream import folders

    out = {}
    for key, title, can in (
        ("closed", CLOSED_TITLE, False),
        ("open", OPEN_TITLE, True),
    ):
        pid = store.publish(db, "bot", title, PAGE, agents_can_read=can).id
        with db.connect() as conn:
            folders.file_page(
                conn, pid, people.owner_person().id, f"f-{key}", f"F {title}"
            )
            fid = conn.execute(
                "select folder_id from artifact where id = %s", (pid,)
            ).fetchone()[0]
        asked = decisions.ask(
            db,
            agent="bot",
            artifact_id=pid,
            question=f"question on {title}?",
            options=[{"letter": "a", "label": "A"}, {"letter": "b", "label": "B"}],
        )
        with db.connect() as conn:  # addressed to ann, so it is hers to answer
            conn.execute(
                "update decision set addressed_to = %s where id = %s",
                (OTHER.id, asked.id),
            )
        decisions.ask(  # one for the page's owner (the wall's owner)
            db,
            agent="bot",
            artifact_id=pid,
            question=f"owner question on {title}?",
            options=[{"letter": "a", "label": "A"}, {"letter": "b", "label": "B"}],
        )
        root = comments.add(
            db,
            artifact_id=pid,
            author_kind="human",
            author=OTHER.id,
            body="mine",
        )
        comments.add(
            db,
            artifact_id=pid,
            author_kind="agent",
            author="bot",
            body=f"reply on {title}",
            thread_root=root.id,
            agent="bot",
        )
        out[key] = (pid, fid)
    return out


def _mine(app):
    app.dependency_overrides.clear()
    return TestClient(app)


def test_the_wall_lists_only_what_the_person_may_read(app, listed):
    for path in (
        "/",
        "/?q=closedsecrettitle",
        "/?q=OpenVisibleTitle",
        "/?filter=pinned",
        "/?filter=waiting",
        "/?filter=archived",
        "/?filter=deleted",
        "/?agent=bot",
    ):
        r = _as_other(app).get(path)
        assert r.status_code == 200, path
        assert CLOSED_TITLE not in r.text, path
        assert listed["closed"][0] not in r.text, path
        assert listed["closed"][1] not in r.text, path
    wall = _as_other(app).get("/")
    assert OPEN_TITLE in wall.text or "F " + OPEN_TITLE in wall.text
    owner = _mine(app).get("/").text
    assert "F " + CLOSED_TITLE in owner and "F " + OPEN_TITLE in owner


def test_the_wall_counts_do_not_count_a_closed_page(app, db, listed):
    # Flat (a search lists pages, not folder tiles): one open page, one waiting question.
    other = _as_other(app).get("/?agent=bot").text
    assert OPEN_TITLE in other
    assert "1 question for you" in other
    assert "2 question" not in other
    both = _mine(app).get("/?agent=bot").text
    assert CLOSED_TITLE in both and OPEN_TITLE in both


def test_older_pages_never_reaches_a_closed_page(app, db, listed, monkeypatch):
    from ream import gallery

    monkeypatch.setattr(gallery, "_WALL_PAGE", 1)
    for q in ("", "?q=Visible"):
        got = _as_other(app).get("/" + q)
        assert CLOSED_TITLE not in got.text
        got = _as_other(app).get("/?older=zzzz&agent=bot")
        assert got.status_code in (200, 400)
        assert CLOSED_TITLE not in got.text


def test_a_folder_of_closed_pages_is_a_404_to_the_person(app, listed):
    closed_folder = listed["closed"][1]
    open_folder = listed["open"][1]
    other = _as_other(app)
    missing = other.get("/f/nofolder0000")
    got = other.get(f"/f/{closed_folder}")
    assert got.status_code == 404 == missing.status_code
    assert CLOSED_TITLE not in got.text
    ok = other.get(f"/f/{open_folder}")
    assert ok.status_code == 200 and OPEN_TITLE in ok.text
    assert _mine(app).get(f"/f/{closed_folder}").status_code == 200


def test_a_folder_holding_both_lists_only_the_readable_page(app, db, listed):
    from ream import folders

    with db.connect() as conn:
        folders.file_page(
            conn, listed["closed"][0], people.owner_person().id, "f-open", None
        )
    got = _as_other(app).get(f"/f/{listed['open'][1]}")
    assert got.status_code == 200
    assert OPEN_TITLE in got.text and CLOSED_TITLE not in got.text
    both = _mine(app).get(f"/f/{listed['open'][1]}").text
    assert OPEN_TITLE in both and CLOSED_TITLE in both


def test_the_inbox_and_its_count_leave_out_a_closed_page(app, db, listed):
    from ream import inbox

    rows, _ = inbox.gather(db, person=OTHER.id)
    pages = {i.artifact_id for i in rows}
    assert listed["open"][0] in pages and listed["closed"][0] not in pages
    kinds = {(i.kind, i.artifact_id) for i in rows}
    assert ("question", listed["open"][0]) in kinds
    assert ("reply", listed["open"][0]) in kinds
    total, _ = inbox.count(db, person=OTHER.id)
    assert total == len(rows)
    page = _as_other(app).get("/inbox")
    assert page.status_code == 200
    assert CLOSED_TITLE not in page.text and OPEN_TITLE in page.text
    owner_rows, _ = inbox.gather(db, person=people.owner_person().id)
    assert {i.artifact_id for i in owner_rows if i.kind == "question"} == {
        listed["open"][0],
        listed["closed"][0],
    }


def test_the_bin_is_the_owners_alone(app, db, listed):
    assert store.set_deleted(db, listed["open"][0], True, agent=None)
    other = _as_other(app).get("/?filter=deleted")
    assert OPEN_TITLE not in other.text
    assert OPEN_TITLE in _mine(app).get("/?filter=deleted").text


def _called_in(path: str, name: str) -> set[str]:
    tree = ast.parse(pathlib.Path(path).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return _calls(ast.unparse(node))
    raise AssertionError(f"{name} not found in {path}")


def test_every_list_query_goes_through_the_read_clause():
    """The list views read pages for a person without a page id, so the route guard above cannot
    see them: this names each function whose SQL lists pages and says it asks `and_reads`.
    A new list view is added here, or its reason for needing none is."""
    src = pathlib.Path(__file__).resolve().parent.parent / "src" / "ream"
    for file, fn in (
        ("gallery.py", "_wall_where"),
        ("gallery.py", "_folder_pages"),
        ("gallery.py", "_folder_readable"),
        ("decisions.py", "across_seats"),
        ("decisions.py", "open_counts"),
        ("inbox.py", "_reply_items"),
        ("inbox.py", "count"),
    ):
        assert "and_reads" in _called_in(str(src / file), fn), (file, fn)
    # What the wall lists and what it counts take that clause from one place.
    for fn in ("_wall_fetch", "_wall_totals"):
        assert "_wall_where" in _called_in(str(src / "gallery.py"), fn), fn


def test_the_count_of_a_long_wall_holds_only_what_the_person_may_read(
    app, db, listed, monkeypatch
):
    """Past one page the number, the tabs and the list of agents come from a count of their
    own: it must not tell a second person of the pages closed to them."""
    monkeypatch.setattr(gallery, "_WALL_PAGE", 1)
    for n in range(2):
        store.publish(db, "bot", f"Another {n}", PAGE)
    store.publish(db, "hidden-agent", "Closed too", PAGE, agents_can_read=False)

    def said(client, url="/?view=grid"):
        return re.search(r'<span class="count">(\d+)', client.get(url).text)[1]

    def reachable(client, url="/?view=grid"):
        seen = set()
        while url:
            html = client.get(url).text
            seen |= set(re.findall(r'href="/a/([a-z2-7]{26})"', html))
            more = re.search(r'<a href="([^"]+)" rel="next">Older pages', html)
            url = more and more[1].replace("&amp;", "&")
        return seen

    flat = "/?agent=bot"
    # One client at a time: both are the same app, and `_mine` takes the second person off it.
    theirs = _as_other(app)
    their_number, their_pages = int(said(theirs, flat)), reachable(theirs, flat)
    their_wall = theirs.get("/").text
    his = _mine(app)
    his_number, his_pages = int(said(his, flat)), reachable(his, flat)
    assert their_number == len(their_pages) == 3
    assert his_number == len(his_pages) == 4
    assert his_pages - their_pages == {listed["closed"][0]}
    assert "agent=hidden-agent" in his.get("/").text
    assert "hidden-agent" not in their_wall


def test_a_search_finds_the_closed_page_for_the_owner_only(app, listed):
    assert CLOSED_TITLE in _mine(app).get("/?q=closedsecrettitle").text
    assert CLOSED_TITLE not in _as_other(app).get("/?q=closedsecrettitle").text


# --- the recorder: every statement a list page runs, read as the second person --------------------

# A fragment only `access.reads_sql`'s clause for a non-owner holds (whatever alias it is given),
# read from its output so a change to the clause moves this with it.
READ_MARK = (
    access.reads_sql("x")[0].split(" or ")[0].split("(", 1)[1].split(" in ", 1)[1]
)
READS_ARTIFACT = re.compile(r"\b(?:from|join)\s+artifact\b", re.IGNORECASE)

# Statements that read `artifact` with no read clause on purpose, matched by a fragment of their
# text, each with its reason. Anything else a list page runs must carry READ_MARK.
UNFILTERED: dict[str, str] = {
    "select count(*) from artifact a where a.current_version is not null and not exists": (
        "walltile's housekeeping: a count of pages missing a wall tile, never listed or shown"
    ),
}


class Recorder:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def reset(self) -> None:
        self.statements.clear()


@pytest.fixture()
def recorder(monkeypatch):
    """Records the SQL of every statement run on either connection class."""
    rec = Recorder()
    for cls in (ream_db.Connection, ream_db.SqliteConnection):
        real = cls.execute

        def execute(self, query, params=None, _real=real):
            rec.statements.append(query)
            return _real(self, query, params)

        monkeypatch.setattr(cls, "execute", execute)
    return rec


def _offenders(statements: list[str]) -> list[str]:
    return [
        s
        for s in statements
        if READS_ARTIFACT.search(s)
        and READ_MARK not in s
        and not any(frag in s for frag in UNFILTERED)
    ]


LIST_PATHS = (
    "/",
    "/?q=OpenVisibleTitle",
    "/?q=closedsecrettitle",
    "/?filter=pinned",
    "/?filter=waiting",
    "/?filter=archived",
    "/?filter=deleted",
    "/?agent=bot",
    "/?older=zzzz&agent=bot",
    "/?older=zzzz",
    "/inbox",
)


def test_the_read_mark_is_in_the_clause_and_not_in_the_owners():
    assert READ_MARK in access.reads_sql("ann")[0]
    assert READ_MARK in access.reads_sql("ann", "a2")[0]
    assert READ_MARK not in access.reads_sql(people.owner_person().id)[0]


def test_every_statement_a_list_page_runs_on_artifact_carries_the_read_clause(
    app, db, listed, recorder, monkeypatch
):
    """The list views are found by running them: a new one that forgets the clause fails here
    without being named. Run as a person who is not the owner, with the wall paged to one."""
    from ream import gallery

    monkeypatch.setattr(gallery, "_WALL_PAGE", 1)
    assert store.set_pinned(db, listed["open"][0], True, agent=None, person=OTHER.id)
    # Page routes (`/a/{id}...`) are not lists: the route guard and `require_page_read` hold them.
    paths = LIST_PATHS + (f"/f/{listed['open'][1]}",)
    for path in paths:
        recorder.reset()
        r = _as_other(app).get(path)
        assert r.status_code in (200, 400), path
        assert any(READS_ARTIFACT.search(s) for s in recorder.statements), (
            f"{path} read no artifact: the recorder is not seeing its SQL"
        )
        assert not _offenders(recorder.statements), (
            path,
            "\n".join(_offenders(recorder.statements)),
        )


# Enough form fields for any "read" route to get past its own validation to the check.
FORM = {"state": "hide", "body": "hi", "letter": "a"}
# Statements that look a page up from a comment or decision id: they read the page's id and
# nothing of its content, which is how the read check learns which page to ask about.
ID_LOOKUPS = (
    (
        "select artifact_id from comment where id = %s"
        " and (not held or (author_kind = 'human' and author = %s))"
    ),
    "select artifact_id from decision where id = %s",
)
CONTENT_READ = re.compile(
    r"\b(?:from|join)\s+(?:version|comment|decision|wall_tile)\b", re.IGNORECASE
)


def test_a_read_route_reads_no_page_content_before_it_says_404(
    app, db, pages, recorder
):
    """The route guard shows a read check is CALLED; this shows it runs FIRST: for each route
    classified "read", asked by a second person about a closed page, no statement reads the page's
    versions, comments or decisions (the whole request is "before the 404": it ends in one)."""
    closed, _ = pages
    ids = {
        "artifact_id": closed,
        "form": "x",
        "comment_id": comments.add(
            db,
            artifact_id=closed,
            author_kind="agent",
            author="bot",
            body="x",
            agent="bot",
        ).id,
        "decision_id": decisions.ask(
            db,
            agent="bot",
            artifact_id=closed,
            question="q?",
            options=[{"letter": "a", "label": "A"}, {"letter": "b", "label": "B"}],
        ).id,
    }
    client = _as_other(app)
    seen = 0
    for (method, path), kind in CLASSIFIED.items():
        if kind != "read":
            continue
        recorder.reset()
        got = client.request(method, path.format(**ids), data=FORM, headers=SAME)
        assert got.status_code == 404, (method, path, got.status_code)
        reads = [
            s
            for s in recorder.statements
            if CONTENT_READ.search(s) and s.strip() not in ID_LOOKUPS
        ]
        assert not reads, (method, path, "\n".join(reads))
        seen += 1
    assert seen >= 15
