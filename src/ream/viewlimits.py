"""The limits on a live page's database reads from the content origin (live pages slice 2;
docs/agent/specs/2026-12-21-live-pages-slice2-design.md, "Limits").

In-process, like `ratelimit.py`: counts are per process and not shared across replicas (revisit
with a second one). Everything is keyed by (person, page), never by token: one person minting many tokens gets one
budget per page, at most `MAX_HOLDS_PER_PAGE` holds on one page (a second window or tab) and
at most `MAX_HOLDS_PER_PERSON` across pages. A key enters
the tables only after the token checked out, so made-up tokens grow nothing."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable

CALLS_PER_MINUTE = 240
# Renewal passes the gallery mints for one (person, page): a page script can ask for one per message.
PASSES_PER_MINUTE = 6
MAX_HOLDS_PER_PAGE = 4
MAX_HOLDS_PER_PERSON = 16
WINDOW_SECONDS = 60.0
MAX_LIVE_HOLDS = 256
MAX_TRACKED = 10_000

HOLD_OK = "ok"
HOLD_TWICE = (
    "twice"  # this person already holds MAX_HOLDS_PER_PAGE reads on this page: 429
)
HOLD_PERSON = "person"  # this person is at MAX_HOLDS_PER_PERSON across pages: 429
HOLD_FULL = "full"  # the process is at MAX_LIVE_HOLDS: answer at once, polling

_lock = threading.Lock()
_calls: dict[str, list[float]] = {}
_holds: dict[str, int] = {}  # (person, page) key -> holds open
_person: dict[str, int] = {}  # person -> holds open across pages
_clock: Callable[[], float] = time.monotonic


def key(person: str, artifact_id: str) -> str:
    return hashlib.sha256(f"{person}\0{artifact_id}".encode()).hexdigest()


def reset() -> None:
    """Forget everything. For tests."""
    with _lock:
        _calls.clear()
        _holds.clear()
        _person.clear()


def hit(token_key: str, limit: int | None = None) -> float:
    """Count one call. 0.0 when it is allowed, else the seconds until a call would be (the
    refused call is not counted)."""
    limit = CALLS_PER_MINUTE if limit is None else limit  # read at call time
    now = _clock()
    with _lock:
        recent = [t for t in _calls.pop(token_key, []) if now - t < WINDOW_SECONDS]
        if len(recent) >= limit:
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


def hit_pass(person: str, artifact_id: str) -> float:
    """Count one renewal pass for this (person, page); 0.0 when allowed, else seconds to wait."""
    return hit("pass:" + key(person, artifact_id), PASSES_PER_MINUTE)


def try_hold(page_key: str, person: str) -> str:
    """Take one of the person's held reads on the page and a process slot together, or say why
    not."""
    with _lock:
        if _holds.get(page_key, 0) >= MAX_HOLDS_PER_PAGE:
            return HOLD_TWICE
        if _person.get(person, 0) >= MAX_HOLDS_PER_PERSON:
            return HOLD_PERSON
        if sum(_holds.values()) >= MAX_LIVE_HOLDS:
            return HOLD_FULL
        _holds[page_key] = _holds.get(page_key, 0) + 1
        _person[person] = _person.get(person, 0) + 1
        return HOLD_OK


def release(page_key: str, person: str) -> None:
    with _lock:
        for table, k in ((_holds, page_key), (_person, person)):
            n = table.get(k, 0) - 1
            if n > 0:
                table[k] = n
            else:
                table.pop(k, None)


def live_holds() -> int:
    with _lock:
        return sum(_holds.values())
