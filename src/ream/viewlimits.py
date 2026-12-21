"""The limits on a live page's database reads from the content origin (live pages slice 2;
docs/agent/specs/2026-12-21-live-pages-slice2-design.md, "Limits").

In-process, like `ratelimit.py`: counts are per process and not shared across replicas (revisit
with a second one). Everything is keyed by (person, page), never by token: one person minting many tokens gets one
rate and one hold per page, and at most `MAX_HOLDS_PER_PERSON` holds across pages. A key enters
the tables only after the token checked out, so made-up tokens grow nothing."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable

CALLS_PER_MINUTE = 120
MAX_HOLDS_PER_PERSON = 16
WINDOW_SECONDS = 60.0
MAX_LIVE_HOLDS = 256
MAX_TRACKED = 10_000

HOLD_OK = "ok"
HOLD_TWICE = "twice"  # this person already holds a read on this page: 429
HOLD_PERSON = "person"  # this person is at MAX_HOLDS_PER_PERSON across pages: 429
HOLD_FULL = "full"  # the process is at MAX_LIVE_HOLDS: answer at once, polling

_lock = threading.Lock()
_calls: dict[str, list[float]] = {}
_holds: dict[str, str] = {}  # (person, page) key -> person
_clock: Callable[[], float] = time.monotonic


def key(person: str, artifact_id: str) -> str:
    return hashlib.sha256(f"{person}\0{artifact_id}".encode()).hexdigest()


def reset() -> None:
    """Forget everything. For tests."""
    with _lock:
        _calls.clear()
        _holds.clear()


def hit(token_key: str) -> float:
    """Count one call. 0.0 when it is allowed, else the seconds until a call would be (the
    refused call is not counted)."""
    now = _clock()
    with _lock:
        recent = [t for t in _calls.pop(token_key, []) if now - t < WINDOW_SECONDS]
        if len(recent) >= CALLS_PER_MINUTE:
            wait = WINDOW_SECONDS - (now - recent[0])
            _calls[token_key] = recent
            return max(wait, 1.0)
        recent.append(now)
        _calls[token_key] = (
            recent  # re-inserted last: eviction drops the quietest first
        )
        while len(_calls) > MAX_TRACKED:
            _calls.pop(next(iter(_calls)))
        return 0.0


def try_hold(page_key: str, person: str) -> str:
    """Take the person's one held read on the page and a process slot together, or say why
    not."""
    with _lock:
        if page_key in _holds:
            return HOLD_TWICE
        if sum(1 for p in _holds.values() if p == person) >= MAX_HOLDS_PER_PERSON:
            return HOLD_PERSON
        if len(_holds) >= MAX_LIVE_HOLDS:
            return HOLD_FULL
        _holds[page_key] = person
        return HOLD_OK


def release(token_key: str) -> None:
    with _lock:
        _holds.pop(token_key, None)


def live_holds() -> int:
    with _lock:
        return len(_holds)
