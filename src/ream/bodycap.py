"""The service's own cap on a request body, in front of every route (18 Dec 2026).

WHY. Until now the front door counted upload bytes as they arrived and cut at 12 MiB
(nginx's `proxy-body-size: 12m`), and the app checked its 8 MiB page limit only after
FastAPI had read the whole body. The deployment's new entrance (Envoy) streams uploads
without counting them, and `/api/v1/` is reachable without signing in (it takes a key, which
is checked only after the body is read), so without this an unauthenticated client could send
a body of any size into the process. homelab asked for it before that move.

WHAT. One ASGI wrapper (`cap`), applied by `app.create_app` around everything it serves
(gallery, API, content, partner and plug-in hosts) and by `internal_port` around the
second listener:

- a `Content-Length` over `MAX_REQUEST_BYTES` is answered 413 before a byte of the body
  is read; one that is not a plain decimal number, or that appears twice with different
  values, is answered 400;
- every body (chunked, or with any length it declares) is read here, counting, and answered 413 as
  soon as it passes the cap; under the cap it is handed to the app exactly as it arrived.
  That holds at most `MAX_REQUEST_BYTES` in memory, which the app would hold anyway: every
  route that takes a body reads it whole.

Every body is counted as it is read, whatever it declares: a declared length is only an early
refusal, never trusted to bound the body. h11 (what uvicorn runs here) frames a request that
carries both `Transfer-Encoding: chunked` and a `Content-Length` by its chunks, so a small
declared length can sit in front of a body of any size (found in review, 18 Dec 2026). A
request with any `Transfer-Encoding` is therefore never refused or passed on its
`Content-Length` alone.

12 MiB, not the 8 MiB page limit: a page travels as JSON, and an 8 MiB page with its escaping
must still arrive whole (`client._exchange` sends UTF-8 for that reason); the page limit
itself is still checked where it was. `mcp.MAX_BODY` is this same number.
"""

from __future__ import annotations

import json

MAX_REQUEST_BYTES = 12 * 1024 * 1024
TOO_LARGE = f"request body is larger than {MAX_REQUEST_BYTES // (1024 * 1024)} MiB"


async def _answer(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-content-type-options", b"nosniff"),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _declared(scope) -> int | None | str:
    """The request's Content-Length as a number, None when it has none, or "bad"."""
    values = {
        v for k, v in scope.get("headers") or () if k.lower() == b"content-length"
    }
    if not values:
        return None
    if len(values) > 1:
        return "bad"
    (raw,) = values
    text = raw.strip()
    if not text or not text.isdigit() or len(text) > 20:
        return "bad"
    return int(text)


def cap(app, limit: int = MAX_REQUEST_BYTES):
    """`app`, refusing any request whose body is larger than `limit` bytes."""

    async def capped(scope, receive, send):
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        declared = _declared(scope)
        if declared == "bad":
            await _answer(send, 400, "bad Content-Length")
            return
        chunked = any(
            k.lower() == b"transfer-encoding" for k, _ in scope.get("headers") or ()
        )
        if declared is not None and not chunked and declared > limit:
            await _answer(send, 413, TOO_LARGE)  # refused before a byte is read
            return
        # Every body is read here, counting, before the app sees any of it.
        messages, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                messages.append(message)  # a disconnect: the app hears it in turn
                break
            size += len(message.get("body", b""))
            if size > limit:
                await _answer(send, 413, TOO_LARGE)
                return
            messages.append(message)
            if not message.get("more_body", False):
                break
        replay = iter(messages)

        async def receive_replayed():
            message = next(replay, None)
            return message if message is not None else await receive()

        await app(scope, receive_replayed, send)

    return capped
