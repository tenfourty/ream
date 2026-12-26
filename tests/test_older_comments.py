"""An agent's list of comments across its pages says when older threads are not in it, and
leads to them. It gave the newest 500 comments and said nothing of the rest, and a thread could
be cut in two."""

import shlex

import httpx
import pytest
from test_client import key_file, live  # noqa: F401

from ream import comments, decide, store

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>"


@pytest.fixture()
def page(db, key_file):
    return store.publish(db, "ops-seat", "Board", PAGE)


@pytest.fixture()
def two_at_a_time(monkeypatch):
    whole = comments.list_for_agent
    monkeypatch.setattr(
        comments, "list_for_agent", lambda *a, **kw: whole(*a, **{**kw, "limit": 2})
    )


def _say(db, page, body, root=None):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body=body,
        thread_root=root.id if root else None,
    )


def _five(db, page):
    """Five threads; the first was answered last, so it is the newest."""
    said = [_say(db, page, f"word{n}.") for n in range(5)]
    _say(db, page, "word5.", said[0])
    return said


def _run(args, key_path) -> int:
    return decide.main(["--key-file", str(key_path), *args])


def _bodies(rows):
    return [r.body if hasattr(r, "body") else r["body"] for r in rows]


def test_each_thread_is_whole_and_comes_once(db, page):
    _five(db, page)
    first = comments.list_for_agent(db, "ops-seat", limit=2)
    assert _bodies(first) == ["word5.", "word4.", "word0."]
    second = comments.list_for_agent(db, "ops-seat", limit=2, older=first.older)
    assert _bodies(second) == ["word3.", "word2."]
    last = comments.list_for_agent(db, "ops-seat", limit=2, older=second.older)
    assert _bodies(last) == ["word1."] and last.older == ""
    assert comments.list_for_agent(db, "ops-seat", limit=5).older == ""


def test_the_service_says_whether_there_are_older_ones(
    db, page, live, key_file, two_at_a_time
):
    _five(db, page)
    head = {"Authorization": f"Bearer {key_file[1]}"}
    url, seen, after = f"{live}/api/v1/comments", [], ""
    for _ in range(3):
        got = httpx.get(url, params={"after": after}, headers=head)
        seen += _bodies(got.json())
        after = got.headers.get("x-ream-next", "")
        assert got.headers["x-ream-truncated"] == ("true" if after else "false")
    assert sorted(seen) == [f"word{n}." for n in range(6)] and not after
    # A broken place is said to be one, never read as the newest.
    for bad in ("x", "2026-12-26T00:00:00+00:00|", "|a", "\x00"):
        got = httpx.get(url, params={"after": bad}, headers=head)
        assert got.status_code == 422 and got.json()["detail"]["field"] == "after"


def test_the_command_names_the_way_to_the_older_ones(
    db, page, live, key_file, two_at_a_time, capsys
):
    path, _ = key_file
    _five(db, page)
    args, listed = ["comments"], []
    for _ in range(3):
        assert _run(args, path) == 0
        out = capsys.readouterr().out
        listed.append([n for n in range(6) if f"word{n}." in out])
        if "NOT in this list" not in out:
            break
        line = out.rstrip().splitlines()[-1]
        args = shlex.split(line)[1:]  # as a shell reads it, after `ream`
    assert listed == [[0, 4, 5], [2, 3], [1]]
    # One page's list is whole: nothing to say, and nowhere to go on from.
    assert _run(["comments", page.id], path) == 0
    out = capsys.readouterr().out
    assert "NOT in this list" not in out and "word1." in out
    assert _run(["comments", page.id, "--after", "x"], path) == 2


def test_a_filter_that_finds_nothing_says_so_of_this_part_only(
    db, page, live, key_file, two_at_a_time, capsys
):
    path, _ = key_file
    _five(db, page)
    assert _run(["comments", "--outdated"], path) == 0
    out = capsys.readouterr().out
    assert "no open comment threads with an outdated pin among these" in out
    assert "ream comments --outdated --after " in out


def test_a_thread_older_than_the_newest_500_is_answered_and_settled(
    db, page, live, key_file, capsys
):
    path, _ = key_file
    old = comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author="ops-seat",
        agent="ops-seat",
        body="the first of 501",
    )
    for n in range(500):
        _say(db, page, f"word{n}.")
    newest = comments.list_for_agent(db, "ops-seat")
    assert newest.older and old.id not in {r.id for r in newest}
    assert _run(["reply", old.id, "still true"], path) == 0
    # The reply made it the newest; two more threads and it is out of the list again.
    comments.delete(
        db,
        comments.list_for_agent(db, "ops-seat", thread=old.id)[0].id,
        author_kind="agent",
        author="ops-seat",
    )
    assert old.id not in {r.id for r in comments.list_for_agent(db, "ops-seat")}
    assert _run(["settle", old.id], path) == 0
    assert f"settled {old.id}" in capsys.readouterr().out


def test_one_thread_by_its_id_comes_whole_and_only_from_pages_of_ones_own(
    db, page, live, key_file, two_at_a_time
):
    _, token = key_file
    said = _five(db, page)
    head = {"Authorization": f"Bearer {token}"}

    def ask(ident, **more):
        got = httpx.get(
            f"{live}/api/v1/comments", params={"thread": ident, **more}, headers=head
        )
        assert got.status_code == 200 and got.headers["x-ream-truncated"] == "false"
        return sorted(_bodies(got.json()))

    assert ask(said[1].id) == ["word1."] and ask(said[0].id) == ["word0.", "word5."]
    theirs = store.publish(db, "other", "Board", PAGE, agents_can_read=True)
    assert ask(_say(db, theirs, "not yours").id) == ask("a" * 26) == []
    odd = httpx.get(f"{live}/api/v1/comments", params={"thread": "\x00"}, headers=head)
    assert odd.status_code in (200, 422)
    comments.resolve(db, said[1].id, by="jeremy")
    assert ask(said[1].id) == [] and ask(said[1].id, include_resolved=True) == [
        "word1."
    ]
