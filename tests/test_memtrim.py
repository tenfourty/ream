"""A process that keeps republishing one large page does not keep growing: freed heap is
handed back to the system after the request (`memtrim`). The measuring is done in a child
process, because the test process's own heap is not the thing under test."""

import gc
import json
import os
import subprocess
import sys
import textwrap

import pytest

from ream import memtrim, scanslots

PAGE_KIB = 7000
UPDATES = 5
SETTLE_SECONDS = (
    memtrim.SETTLE_SECONDS + 2
)  # the trim runs that long after the response
MAX_RETAINED_MB = 25
MARGIN_MB = 130  # resting memory also grows by what the bounded caches keep

CHILD = textwrap.dedent(
    """
    import ctypes, json, os, random, sys, tempfile, time
    from fastapi.testclient import TestClient
    from ream import keys, memtrim
    from ream.app import create_gallery_app
    from ream.db import Database

    kib, updates, settle = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
    if sys.argv[4] == "off":
        memtrim.mark = lambda: None

    def anon():
        for line in open("/proc/self/status"):
            if line.startswith("RssAnon:"):
                return int(line.split()[1]) // 1024

    os.environ["REAM_CONTENT_DOMAIN"] = "example.test"
    db = Database("sqlite:///" + tempfile.mkdtemp() + "/t.db")
    db.migrate()
    with db.connect() as c:
        c.execute("insert into service_meta (key,value) values ('owner_id','owner')")
    client = TestClient(create_gallery_app(db=db))
    token, _ = keys.mint(db, agent="ops-seat")
    head = {"Authorization": "Bearer " + token}
    random.seed(2)
    words = ["lorem", "ipsum", "dolor", "amet", "rex", "page", "scan"]
    rows, size = [], 0
    while size < kib * 1024:
        row = '<p class="c%d"><b>Item %d</b> <a href="/p/%d">link</a> %s</p>\\n' % (
            len(rows) % 7, len(rows), len(rows),
            " ".join(random.choice(words) for _ in range(random.randint(5, 30))),
        )
        rows.append(row)
        size += len(row)
    base = "<!doctype html><html><head><title>t</title></head><body>" + "".join(rows) + "</body></html>"
    r = client.post("/api/v1/pages", json={"title": "T", "body": base, "comments": "off"}, headers=head)
    assert r.status_code == 201, r.text
    page, rev = r.json()["id"], r.json().get("revision")
    time.sleep(settle)
    seen = [anon()]
    for i in range(updates):
        body = base.replace("Item 5 ", "Item 5 v%d " % i, 1) + "<!--%d-->" % i
        r = client.patch("/api/v1/pages/" + page, json={"body": body, "expected_revision": rev}, headers=head)
        assert r.status_code == 200, r.text
        rev = r.json().get("revision", rev)
        time.sleep(settle)
        seen.append(anon())
    # What the process still holds that glibc would give back if asked now.
    before = anon()
    ctypes.CDLL("libc.so.6").malloc_trim(0)
    print(json.dumps({"seen": seen, "retained": before - anon()}))
    """
)


def _run(trim: bool) -> dict:
    out = subprocess.run(  # noqa: S603 -- our own interpreter, our own code
        [
            sys.executable,
            "-c",
            CHILD,
            str(PAGE_KIB),
            str(UPDATES),
            str(SETTLE_SECONDS),
            "on" if trim else "off",
        ],
        capture_output=True,
        text=True,
        timeout=280,
        env={**os.environ, "MALLOC_ARENA_MAX": "2"},  # as the image runs it
        check=True,
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.scaling  # runs serially (-n0 -m scaling): a minute of publishing, memory measured
@pytest.mark.skipif(not memtrim.available(), reason="no glibc malloc_trim here")
@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="reads /proc/self/status"
)
def test_republishing_a_large_page_does_not_keep_growing_the_process():
    got = _run(True)
    # Without the trim, a trim asked for here gives back 40-80 MB after five updates; with it,
    # what is left is what a few cache entries hold.
    assert got["retained"] < MAX_RETAINED_MB, got
    assert got["seen"][-1] < got["seen"][0] + MARGIN_MB, got


def test_a_slot_given_back_for_a_large_page_marks_a_trim():
    memtrim._marked = False
    with scanslots.slot(scanslots.SMALL_PAGE):  # small: no slot, no mark
        pass
    assert not memtrim.marked()
    with scanslots.slot(scanslots.SMALL_PAGE + 1):
        assert not memtrim.marked()  # nothing runs while the slot is held
    assert memtrim.marked()
    memtrim._marked = False


def test_a_trim_never_raises_and_one_runs_at_a_time(monkeypatch):
    calls = []
    monkeypatch.setattr(memtrim, "_malloc_trim", lambda n: calls.append(n) or 1)
    assert memtrim.trim() is True and calls == [0]
    assert memtrim._running.acquire(blocking=False)
    try:
        assert memtrim.trim() is False  # another is running: this one does not wait
    finally:
        memtrim._running.release()

    def broken(_n):
        raise OSError

    monkeypatch.setattr(memtrim, "_malloc_trim", broken)
    assert memtrim.trim() is False
    monkeypatch.setattr(memtrim, "_malloc_trim", None)  # musl, macOS
    assert memtrim.trim() is False


def test_a_trim_collects_reference_cycles_before_it_hands_heap_back(monkeypatch):
    order = []
    monkeypatch.setattr(gc, "collect", lambda *a: order.append("collect") or 0)
    monkeypatch.setattr(memtrim, "_malloc_trim", lambda n: order.append("trim") or 1)
    assert memtrim.trim() is True
    # a full collection, then the trim, never the reverse
    assert order == ["collect", "trim"]


def test_requests_trim_at_most_once_in_the_interval(monkeypatch):
    calls = []
    monkeypatch.setattr(memtrim, "_malloc_trim", lambda n: calls.append(n) or 1)
    monkeypatch.setattr(memtrim, "_last", float("-inf"))
    memtrim.mark()
    assert memtrim.trim_if_marked() is True
    memtrim.mark()
    assert memtrim.trim_if_marked() is False  # too soon: the mark waits
    assert memtrim.marked()
    monkeypatch.setattr(memtrim, "_last", float("-inf"))
    assert memtrim.trim_if_marked() is True and calls == [0, 0]
    assert memtrim.trim_if_marked() is False  # no mark, no trim
