"""`ream wait` and a reader's write on the office's live page (runcove-5t3oj.211.7): the wait wakes
on `page_data_changed`, prints the page and the command that reads the change, never a path or a
value, and exits 11. The question board's ✕ depends on it: the room removes, the office hears."""

import json

import pytest
from test_client import key_file, live  # noqa: F401
from test_page_data_events import BODY, RULES, S, reader_write

from ream import decide, news, pagedb, store

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>"


@pytest.fixture()
def page(db, key_file):
    return store.publish(
        db, "ops-seat", "Board", PAGE, session="cove/1", db_rules=RULES
    )


def _wait(path, monkeypatch, *args, session="cove/1") -> int:
    monkeypatch.setenv("REAM_SESSION", session)
    return decide.main(["--key-file", str(path), "wait", *args])


@pytest.mark.parametrize("writer", ["person:ann", "link:abc123"])
def test_the_wait_wakes_on_a_readers_write(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen, writer
):
    path, _ = key_file
    on_first_listen(lambda: reader_write(db, page, S("pub/secretpath"), writer=writer))
    code = _wait(path, monkeypatch, "--page", page.id, "--timeout", "40s")
    assert code == decide._DATA_EXIT == 11
    got = capsys.readouterr()
    assert (
        f"DATA CHANGED on your page {page.id}: read it: ream db changes {page.id} --since 0"
        in got.out
    )
    assert BODY not in got.out + got.err
    assert "secretpath" not in got.out + got.err


def test_the_json_form_and_the_office_wide_wait(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen
):
    path, _ = key_file
    on_first_listen(lambda: reader_write(db, page, S("pub/a"), S("hidden/b")))
    assert _wait(path, monkeypatch, "--json", "--timeout", "40s") == 11
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("{"))
    assert json.loads(line) == {
        "event": "data_changed",
        "page": page.id,
        "since": 0,
        "seq": 2,
    }


@pytest.mark.parametrize("why", ["answers-only", "another office", "agent write"])
def test_it_does_not_wake(
    db, live, key_file, page, capsys, monkeypatch, on_first_listen, why
):
    path, _ = key_file
    if why == "agent write":
        ops = pagedb.check_ops([S("pub/a")])
        on_first_listen(lambda: pagedb.apply(db, None, "ops-seat", page.id, ops, None))
    else:
        on_first_listen(lambda: reader_write(db, page, S("pub/a")))
    args = ["--answers-only"] if why == "answers-only" else []
    session = "other/1" if why == "another office" else "cove/1"
    assert _wait(path, monkeypatch, *args, "--timeout", "3s", session=session) == 3
    assert "DATA CHANGED" not in capsys.readouterr().out


def test_the_command_named_reaches_every_write_of_a_full_batch():
    assert decide._READER_BATCH == pagedb.READER.max_ops


def test_the_news_says_so():
    texts = {entry[0]: entry[1] for entry in news.NEWS}
    assert "exits 11" in texts["2026-12-21f"]
