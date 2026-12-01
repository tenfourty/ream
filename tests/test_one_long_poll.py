"""One held read per open gallery tab, and none while it is hidden (1 Dec 2026).

Jeremy: pages loaded very slowly. Each open tab held two 25 s reads (`/current` and
`/comments-live`) on the gallery host; the proxy speaks HTTP/1.1 only, so Chrome's six
connections per host were full at three tabs and a new page queued for up to 25 s.
`/a/{id}/live` waits on the version and the comments together; the old two routes
stay (tests/test_newer_version.py, tests/test_live_comments.py).
"""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from ream import comments, events, gallery, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>hi</p></body></html>"


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    real_wait = events.wait_for_shutdown
    monkeypatch.setattr(
        events, "wait_for_shutdown", lambda timeout: real_wait(min(timeout, 0.02))
    )
    return TestClient(create_gallery_app(db=db), base_url="https://testserver")


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "Board", PAGE)


def _agent(db, page, body):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author="seat",
        body=body,
        agent="seat",
    )


def _held(monkeypatch, client, page, params, change):
    """Start a held read, wait until it is holding, run `change`; (json, seconds)."""
    fresh = threading.BoundedSemaphore(gallery._MAX_WATCHERS)
    monkeypatch.setattr(gallery, "_watchers", fresh)
    out = {}

    def ask():
        began = time.monotonic()
        out["r"] = client.get(f"/a/{page.id}/live", params=params).json()
        out["s"] = time.monotonic() - began

    t = threading.Thread(target=ask)
    t.start()
    deadline = time.monotonic() + 10
    while fresh._value >= gallery._MAX_WATCHERS and time.monotonic() < deadline:
        time.sleep(0.002)
    assert fresh._value < gallery._MAX_WATCHERS, "the read never began holding"
    change()
    t.join(10)
    assert not t.is_alive()
    return out["r"], out["s"]


def test_a_republish_ends_the_hold_and_carries_the_version(
    client, db, page, monkeypatch
):
    sig = comments.signature(db, page.id)
    got, took = _held(
        monkeypatch,
        client,
        page,
        {"since": 1, "csig": sig, "wait": 20},
        lambda: store.patch(
            db, "seat", page.id, PAGE.replace("hi", "hi again"), page.revision
        ),
    )
    assert got["n"] == 2 and got["same"] is True and got["sig"] == sig
    assert took < 5


def test_a_comment_ends_the_hold_and_carries_the_panel(client, db, page, monkeypatch):
    sig = comments.signature(db, page.id)
    got, took = _held(
        monkeypatch,
        client,
        page,
        {"since": 1, "csig": sig, "wait": 20},
        lambda: _agent(db, page, "ONEPOLLNOTE"),
    )
    assert got["n"] == 1
    assert got["sig"] != sig and "ONEPOLLNOTE" in got["panel"]
    assert got["open"] == 1 and "marks" in got
    assert took < 5


def test_no_change_times_out_plainly(client, db, page):
    sig = comments.signature(db, page.id)
    got = client.get(
        f"/a/{page.id}/live", params={"since": 1, "csig": sig, "wait": 0.1}
    ).json()
    assert got == {"n": 1, "same": True, "sig": sig}


def test_an_empty_csig_is_the_panel_now_and_never_held(client, db, page):
    _agent(db, page, "NOWNOTE")
    began = time.monotonic()
    got = client.get(
        f"/a/{page.id}/live", params={"since": 1, "csig": "", "wait": 20}
    ).json()
    assert time.monotonic() - began < 5
    assert "NOWNOTE" in got["panel"] and got["sig"] == comments.signature(db, page.id)


def test_without_csig_only_the_version_is_watched(client, db, page):
    got = client.get(f"/a/{page.id}/live", params={"since": 1, "wait": 0.1}).json()
    assert got == {"n": 1}


def test_a_stale_version_answers_at_once(client, page):
    began = time.monotonic()
    got = client.get(f"/a/{page.id}/live", params={"since": 0, "wait": 20}).json()
    assert got == {"n": 1} and time.monotonic() - began < 5


def test_an_unknown_or_deleted_page_is_a_404_as_on_the_old_routes(client, db, page):
    assert client.get("/a/nosuchpageatallxxxxxxxxxx/live").status_code == 404
    assert client.get(f"/a/{page.id}/live", params={"wait": 600}).status_code == 422
    store.set_deleted(db, page.id, True, agent=None)
    assert client.get(f"/a/{page.id}/live").status_code == 404


def test_the_page_script_holds_one_read_and_none_while_hidden(client):
    text = client.get("/live.js").text
    # Exactly one call site that holds (wait=25); the other reads do not wait.
    assert text.count("w===0?0:25") == 1
    assert text.count('"/live?since="') == 1
    assert "/current?" not in text
    assert '/comments-live?since="+encodeURIComponent(sig)' not in text
    # Hidden: nothing is started, what is in flight is aborted, shown asks once with
    # no wait and then resumes.
    assert "document.hidden" in text and "AbortController" in text
    assert "ctl.abort()" in text and "ask(0)" in text
    assert "visibilitychange" in text
