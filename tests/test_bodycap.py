"""Every request body is capped before any route reads it (bodycap.py, 18 Dec 2026).

The front door used to cut uploads at 12 MiB; the deployment's new entrance streams them
uncounted, and /api/v1/ is reachable without signing in, so the service caps them itself.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from ream import bodycap, internal_port
from ream.app import create_app

GALLERY = "gallery.invalid"
API = "api.invalid"
CONTENT = "content.invalid"


@pytest.fixture()
def hosts(monkeypatch):
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", f"https://{GALLERY}")
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", CONTENT)
    monkeypatch.setenv("REAM_API_HOST", API)


def run(headers, chunks):
    """One request through the cap by hand: (status, whether the app was called, bytes the
    app was given, how many body messages were taken from the server)."""
    taken = []
    sent = []
    called = {"app": False, "body": b""}
    queue = [
        {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
        for i, c in enumerate(chunks)
    ] or [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        message = queue.pop(0) if queue else {"type": "http.disconnect"}
        taken.append(message)
        return message

    async def send(message):
        sent.append(message)

    async def inner(scope, receive, send):
        called["app"] = True
        while True:
            m = await receive()
            called["body"] += m.get("body", b"")
            if not m.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    scope = {"type": "http", "method": "POST", "path": "/x", "headers": headers}
    asyncio.run(bodycap.cap(inner, limit=10)(scope, receive, send))
    return sent[0]["status"], called["app"], called["body"], len(taken)


def test_a_declared_length_over_the_cap_is_refused_unread():
    status, called, _, taken = run([(b"content-length", b"11")], [b"x" * 11])
    assert (status, called, taken) == (413, False, 0)


def test_a_declared_length_at_the_cap_passes():
    status, called, body, _ = run([(b"content-length", b"10")], [b"x" * 10])
    assert (status, called, body) == (200, True, b"x" * 10)


@pytest.mark.parametrize("value", [b"", b"-1", b"1e3", b"0x10", b"12 3", b"9" * 21])
def test_a_bad_declared_length_is_refused(value):
    status, called, _, taken = run([(b"content-length", value)], [b"x"])
    assert (status, called, taken) == (400, False, 0)


def test_a_small_declared_length_beside_chunked_framing_is_still_counted():
    """h11 frames such a request by its chunks: the declared length bounds nothing."""
    headers = [(b"content-length", b"1"), (b"transfer-encoding", b"chunked")]
    status, called, _, taken = run(headers, [b"x" * 6, b"x" * 6])
    assert (status, called, taken) == (413, False, 2)


def test_a_body_longer_than_it_declared_is_still_counted():
    status, called, _, _ = run([(b"content-length", b"3")], [b"x" * 6, b"x" * 6])
    assert (status, called) == (413, False)


def test_two_different_declared_lengths_are_refused():
    headers = [(b"content-length", b"1"), (b"Content-Length", b"2")]
    assert run(headers, [b"x"])[:2] == (400, False)


def test_a_chunked_body_is_stopped_once_it_passes_the_cap():
    status, called, _, taken = run([], [b"x" * 6, b"x" * 6, b"x" * 6])
    assert (status, called, taken) == (413, False, 2)


def test_a_chunked_body_under_the_cap_reaches_the_app_whole():
    status, called, body, _ = run([], [b"abc", b"def", b"g"])
    assert (status, called, body) == (200, True, b"abcdefg")


def test_a_request_with_no_body_passes():
    assert run([], [])[:2] == (200, True)


def test_the_cap_is_twelve_mib():
    assert bodycap.MAX_REQUEST_BYTES == 12 * 1024 * 1024


def _big(n):
    for _ in range(n):
        yield b"x" * (1024 * 1024)


@pytest.mark.parametrize(
    "host", [API, GALLERY, f"abcdefghijklmnopqrstuvwxyz.{CONTENT}"]
)
def test_the_routed_app_caps_every_host(db, hosts, host):
    client = TestClient(create_app(db), base_url=f"http://{host}")
    declared = client.post(
        "/api/v1/pages",
        content=b"x",
        headers={"content-length": str(bodycap.MAX_REQUEST_BYTES + 1)},
    )
    assert declared.status_code == 413
    chunked = client.post("/api/v1/pages", content=_big(13))
    assert chunked.status_code == 413
    assert chunked.json() == {"detail": bodycap.TOO_LARGE}


def test_the_internal_listener_caps_too(db, hosts):
    client = TestClient(internal_port.create_internal_app(db, None))
    assert client.post("/anything", content=_big(13)).status_code == 413


def test_an_ordinary_publish_still_works(db, hosts):
    from ream import keys

    token, _ = keys.mint(db, agent="seat")
    client = TestClient(create_app(db), base_url=f"http://{API}")
    got = client.post(
        "/api/v1/pages",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "title": "T",
            "comments": "on",
            "body": "<!doctype html><html><head><title>T</title></head><body><p>a</p></body></html>",
        },
    )
    assert got.status_code in (200, 201), got.text
