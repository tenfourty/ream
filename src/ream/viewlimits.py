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
# A reader's writes through the gallery relay (slice 3): batches and bytes per (person, page), and
# batches per person across pages.
WRITES_PER_MINUTE = 30
WRITE_BYTES_PER_MINUTE = 256 * 1024
WRITES_PER_PERSON_MINUTE = 120
# A link (live pages slice 4) is keyed by its principal (`link.<id>`, `share.<hex>`: the `.` is
# never in a person id), so a room of screens on one link shares one budget.
LINK_CALLS_PER_MINUTE = 1200
LINK_PASSES_PER_MINUTE = 60
LINK_WRITES_PER_MINUTE = 60
LINK_WRITE_BYTES_PER_MINUTE = 512 * 1024
LINK_WRITES_PER_PROCESS_MINUTE = 600
MAX_HOLDS_PER_LINK = 32
MAX_LINK_HOLDS = 128  # of MAX_LIVE_HOLDS: links cannot starve signed-in readers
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
_link_holds = 0  # holds open by links, all together
_writes: dict[
    str, list[tuple[float, int]]
] = {}  # key -> (time, bytes) of recent batches
_clock: Callable[[], float] = time.monotonic


def is_link(principal: str) -> bool:
    """Whether a view token's `person` is a link's principal (never a person id: it holds a `.`)."""
    return "." in principal


def _reset_link_holds() -> None:
    global _link_holds
    _link_holds = 0


def key(person: str, artifact_id: str) -> str:
    return hashlib.sha256(f"{person}\0{artifact_id}".encode()).hexdigest()


def reset() -> None:
    """Forget everything. For tests."""
    with _lock:
        _calls.clear()
        _holds.clear()
        _person.clear()
        _writes.clear()
        _reset_link_holds()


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


def hit_read(person: str, artifact_id: str) -> float:
    """Count one read (or the start of a live read) for this (person, page); a link's principal
    has its own, larger budget. 0.0 when allowed, else seconds to wait."""
    limit = LINK_CALLS_PER_MINUTE if is_link(person) else CALLS_PER_MINUTE
    return hit(key(person, artifact_id), limit)


def hit_pass(person: str, artifact_id: str) -> float:
    """Count one renewal pass for this (person, page); 0.0 when allowed, else seconds to wait."""
    limit = LINK_PASSES_PER_MINUTE if is_link(person) else PASSES_PER_MINUTE
    return hit("pass:" + key(person, artifact_id), limit)


FAILED_PASSES_PER_MINUTE = (
    30  # failed link credential checks a minute per client address
)


def failed_wait(client: str) -> float:
    """Seconds this client address must wait before another link credential check, or 0.0.
    Counts nothing: `note_failed` does. Read at call time."""
    now = _clock()
    k = "fail:" + hashlib.sha256(client.encode()).hexdigest()
    with _lock:
        recent = [t for t in _calls.get(k, []) if now - t < WINDOW_SECONDS]
        if len(recent) >= FAILED_PASSES_PER_MINUTE:
            return max(WINDOW_SECONDS - (now - recent[0]), 1.0)
    return 0.0


def note_failed(client: str) -> None:
    """One failed link credential check by this client address."""
    now = _clock()
    k = "fail:" + hashlib.sha256(client.encode()).hexdigest()
    with _lock:
        recent = [t for t in _calls.pop(k, []) if now - t < WINDOW_SECONDS]
        recent.append(now)
        _calls[k] = recent
        while len(_calls) > MAX_TRACKED:
            _calls.pop(next(iter(_calls)))


def take_write(person: str, artifact_id: str, nbytes: int) -> float:
    """Count one write batch of `nbytes` by `person` on the page: 0.0 when allowed, else the
    seconds until it would be (a refused batch is counted nowhere). Per (person, page):
    `WRITES_PER_MINUTE` batches and `WRITE_BYTES_PER_MINUTE` bytes; per person across pages
    `WRITES_PER_PERSON_MINUTE` batches. The limits are read here, at call time."""
    return _take(
        "w:" + key(person, artifact_id),
        "wp:" + hashlib.sha256(person.encode()).hexdigest(),
        nbytes,
        WRITES_PER_MINUTE,
        WRITE_BYTES_PER_MINUTE,
        WRITES_PER_PERSON_MINUTE,
    )


def take_link_write(principal: str, artifact_id: str, nbytes: int) -> float:
    """`take_write` for a contributor link (live pages slice 4): `LINK_WRITES_PER_MINUTE` batches
    and `LINK_WRITE_BYTES_PER_MINUTE` bytes for the link, however many screens share it, and
    `LINK_WRITES_PER_PROCESS_MINUTE` batches for every link together. Read at call time."""
    return _take(
        "lw:" + key(principal, artifact_id),
        "lwp:all",
        nbytes,
        LINK_WRITES_PER_MINUTE,
        LINK_WRITE_BYTES_PER_MINUTE,
        LINK_WRITES_PER_PROCESS_MINUTE,
    )


def _take(
    page_key: str,
    person_key: str,
    nbytes: int,
    batches: int,
    byte_cap: int,
    wide_cap: int,
) -> float:
    now = _clock()
    with _lock:
        mine = [e for e in _writes.pop(page_key, []) if now - e[0] < WINDOW_SECONDS]
        every = [e for e in _writes.pop(person_key, []) if now - e[0] < WINDOW_SECONDS]
        over = len(mine) >= batches or (sum(e[1] for e in mine) + nbytes > byte_cap)
        wait = 0.0
        if over and mine:
            wait = WINDOW_SECONDS - (now - mine[0][0])
        if len(every) >= wide_cap:
            over = True
            wait = max(wait, WINDOW_SECONDS - (now - every[0][0]))
        if not over:
            mine.append((now, nbytes))
            every.append((now, 1))
        for k, v in ((page_key, mine), (person_key, every)):
            if v:
                _writes[k] = v  # re-inserted last: eviction drops the quietest first
        while len(_writes) > MAX_TRACKED:
            _writes.pop(next(iter(_writes)))
        return max(wait, 1.0) if over else 0.0


def try_hold(page_key: str, person: str) -> str:
    """Take one of the person's held reads on the page and a process slot together, or say why
    not. A link's principal is held `MAX_HOLDS_PER_LINK` at a time, and all links together
    `MAX_LINK_HOLDS`."""
    global _link_holds
    link = is_link(person)
    with _lock:
        if link:
            if _holds.get(page_key, 0) >= MAX_HOLDS_PER_LINK:
                return HOLD_TWICE
            if _link_holds >= MAX_LINK_HOLDS:
                return HOLD_FULL
        else:
            if _holds.get(page_key, 0) >= MAX_HOLDS_PER_PAGE:
                return HOLD_TWICE
            if _person.get(person, 0) >= MAX_HOLDS_PER_PERSON:
                return HOLD_PERSON
        if sum(_holds.values()) >= MAX_LIVE_HOLDS:
            return HOLD_FULL
        _holds[page_key] = _holds.get(page_key, 0) + 1
        _person[person] = _person.get(person, 0) + 1
        if link:
            _link_holds += 1
        return HOLD_OK


def release(page_key: str, person: str) -> None:
    global _link_holds
    with _lock:
        for table, k in ((_holds, page_key), (_person, person)):
            n = table.get(k, 0) - 1
            if n > 0:
                table[k] = n
            else:
                table.pop(k, None)
        if is_link(person):
            _link_holds = max(_link_holds - 1, 0)


def live_holds() -> int:
    with _lock:
        return sum(_holds.values())
