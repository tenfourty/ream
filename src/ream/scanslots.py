"""How many scans of a large page one server process runs at once.

Reading a large page (the secret scan, the publish checks, the render findings, the readers
of its markup for forms, sections, text and pins) may hold tens of megabytes and take up to two seconds of the
thread's CPU time (`renderfind.SCAN_SECONDS`; a scan that waits is stopped by the wall-time
backstop, `htmlbound.WALL_FACTOR` times that, so ten seconds). That is per budget: the
publish checks (`api.page_warnings`) hold one slot across two budgets (the shared
`renderfind.Budget` and `forms`'), so up to about twice that. One request thread each, a
handful of them at once add up, and the service is one process under one memory limit. So a scan of a page over
`SMALL_PAGE` characters takes a slot first: `REAM_SCAN_SLOTS` of them (default 4, read at
every scan through `settings.current()`). When all are taken it waits up to
`WAIT_SECONDS`, then raises `ScanBusy`, never waiting for good. What a caller does with
`ScanBusy` is its own to decide, and is written where it is caught:

* the publish checks (`api.page_warnings`) answer the warnings that say they did not run;
* the render findings (`thumbs.scan_for_findings`) leave the page unread, which `assess`
  turns into the verdict `unchecked`;
* the comment listings (`comments._pin_states`) leave the page unread, and its pins come
  back with no state, as for a page too large to search: the listing still answers;
* the state told in the reply to a comment written (`comments.with_state`) is the same
  read: the comment is saved and answered 201, its pin state unknown, and a retry with
  the same idempotency key replays that answer;
* the readers that a request needs the answer of (forms on publish and update, sections,
  the text and the headings that a comment's quote or a pin is checked against before it
  is saved) let it go up: the two apps answer 503 with `Retry-After`
  (`app._refuse_busy_scans`), and an MCP tool answers an error;
* the section readings (`sections.check_target`, `verify`, `slots`) hold a slot across
  html5lib's parse, the walks of its tree and its serialising, under the secret scan's
  limits (`sections._deadline`: `scan.SCAN_CPU_SECONDS` of CPU time and the wall
  backstop, checked every 64 tokenizer steps and after every token or queued parse error of the
  parse and every 64 items of each walk): past either, `scan.ScanTimeout`, answered 503
  as above, nothing stored, the slot given back. A parse also ends the same way past
  `sections.MAX_TREE_NODES` tree nodes or `sections.MAX_TREE_ATTRS` attribute entries, counted over
  all the parses one slot makes (measured peak at either limit: 78 MB and 34 MB, the interpreter
  included). The limit is kept to about: the work
  between two checks (64 tokenizer steps, each bounded by the page cap, or the tree work
  of one token or one scope walk, which cannot be interrupted) is not cut short; the clock
  is also looked at after every token and inside the tree builder's formatting-element
  rebuild and scope walks, and the longest gap measured is under half a second of CPU (0.40 s, from a
  garbage-collection pass after the parse; 0.23 s inside the parse), so a slot may
  be held a fraction of a second past it;
* the secret scan (`scan.scan`, through `store._check_secrets`) is one of those: a body it
  could not scan is never stored and is not counted as a scanner failure, and the request
  answers 503. Which 503 depends on why: no slot in time, or the scan ran past
  `scan.SCAN_CPU_SECONDS` of its thread's CPU time or the wall backstop (`scan.ScanTimeout`),
  is as above, with `Retry-After`; a page the scan cannot read exactly within its bounds (the
  exact reading's input cap, node and attribute caps, the CPU clock firing inside it, an
  html5lib exception, too many srcdocs: `scan.ScanTooComplex`, code `page_too_complex`) is
  answered with NO `Retry-After`, since retrying the same page will not help. On an update
  it waits after the page's owner is checked, with that request's database connection open (no
  transaction, no lock held).

A thread that already holds a slot takes no second one, so a scan made of smaller scans
(the publish checks read forms inside theirs) never waits on itself. A slot is held only
across work that waits on nothing else, never across a database or network call. Where the
work runs under a budget, the slot is given back within that budget's bound: its limit in CPU
time, and at the latest the wall-time backstop. A slot given back marks the process for a
`memtrim` at the end of the request (a flag only: nothing runs here). Standard library and `settings` only: the
command-line tools import the readers that call it.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator

from ream import memtrim, settings

# A page this small is read without a slot: its scan takes milliseconds and a few
# megabytes however many run at once. Counted in characters, as `len(body)` gives them.
SMALL_PAGE = 256 * 1024
WAIT_SECONDS = 5.0
RETRY_AFTER_SECONDS = 5
BUSY = "the server is busy reading other pages: try again in a few seconds"
TIMED_OUT = "the page took too long to scan: try again shortly"


class ScanBusy(Exception):
    """Every slot stayed taken for `WAIT_SECONDS`: the page was not read."""

    retry_after = RETRY_AFTER_SECONDS
    code: str | None = (
        None  # a machine word for the 503's body, where a refusal has one
    )

    def __init__(self, message: str = BUSY) -> None:
        super().__init__(message)


class _Mine(threading.local):
    held = False


_mine = _Mine()
_changed = threading.Condition()
_taken = 0


def in_use() -> int:
    """How many slots are taken now (tests)."""
    with _changed:
        return _taken


@contextlib.contextmanager
def slot(size: int | None = None, wait: float | None = None) -> Iterator[None]:
    """Hold one scan slot for the block, or raise `ScanBusy` when none comes free in
    `wait` seconds (`WAIT_SECONDS` when None). `size` is the page's length in
    characters: a page of `SMALL_PAGE` or less takes none. Given back however the block
    ends."""
    global _taken
    if (size is not None and size <= SMALL_PAGE) or _mine.held:
        yield
        return
    limit = settings.current().scan_slot_count()
    deadline = time.monotonic() + (WAIT_SECONDS if wait is None else wait)
    with _changed:
        while _taken >= limit:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ScanBusy
            _changed.wait(left)
        _taken += 1
    _mine.held = True
    try:
        yield
    finally:
        _mine.held = False
        with _changed:
            _taken -= 1
            _changed.notify()
        memtrim.mark()  # the request's copies of the page are freed soon: `memtrim`
