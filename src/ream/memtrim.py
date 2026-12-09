"""Hand freed heap back to the operating system after a large page has been read.

Reading and storing a page of several megabytes makes many transient copies of it. Python
frees them, but glibc's allocator keeps freed blocks that sit below live ones, so the
process's resident memory climbs in a step after each large write and stays there. A call
to `malloc_trim(0)` returns those blocks (tens of megabytes each time, on a heap of a few
hundred). It is the one thing here that is not portable: musl and macOS have no such
call, and there `trim` does nothing.

The trim comes after a full `gc.collect()`, never alone. A request's leftovers (frames, cells,
events and the large copies they refer to) can sit in reference cycles, which reference
counting never frees: until a full collection runs they stay in use, and `malloc_trim` has
nothing to hand back, so the trim alone returns next to nothing. Collecting first frees them,
and the trim then returns their blocks.

When it runs:

* `scanslots.slot` calls `mark` as any slot it handed out is given back (a page over
  `scanslots.SMALL_PAGE`, or the scan's exact reading, which takes one whatever the size), outside the scan's clock and its hold. That only sets a flag. The work after the
  scan (storing, packing, the reply) still holds copies, so the trim waits for the end of
  the request:
* the two apps (`app._trim_after_large_reads`) schedule (`schedule`) `trim_if_marked` `SETTLE_SECONDS`
  after the response of a request that finds the mark (work that follows a response, such as
  the page's picture, frees its copies a little later), on a timer thread, never on every
  request, and at most once in `MIN_INTERVAL` seconds;
* the comment sweeper calls `trim` once a pass, as an idle catch-all.

Never raises, never blocks a caller on another trim (one runs at a time), and costs a few
milliseconds to a few tens for the `malloc_trim` on a heap of a few hundred megabytes (measured
in the change that added it), plus the full collection, about 65 ms on a heap of 100,000 live
objects after several 7 MB page updates (measured when it was added; it grows with the object count). Standard library only: the command-line tools import `scanslots`.
"""

from __future__ import annotations

import ctypes
import gc
import sys
import threading
import time

MIN_INTERVAL = 2.0  # seconds between two trims caused by requests
SETTLE_SECONDS = (
    3.0  # how long after a request's response its leftovers are given to go
)


def _load():
    if not sys.platform.startswith("linux"):
        return None
    try:
        lib = ctypes.CDLL("libc.so.6")
        fn = lib.malloc_trim  # AttributeError where the libc has none (musl)
        fn.argtypes = [ctypes.c_size_t]
        fn.restype = ctypes.c_int
        return fn
    except (OSError, AttributeError):
        return None


_malloc_trim = _load()
_running = threading.Lock()
_marked = False
_timer: threading.Timer | None = None
_timer_lock = threading.Lock()
_last = float("-inf")


def available() -> bool:
    """Whether this process's libc has `malloc_trim`."""
    return _malloc_trim is not None


def trim() -> bool:
    """Return freed heap to the system now. True if a trim ran; False where there is none
    or another trim is running. Never raises."""
    global _last
    if _malloc_trim is None or not _running.acquire(blocking=False):
        return False
    try:
        # Request leftovers (frames, cells, events caught in a reference cycle) hold the
        # large copies until a full collection; free them first or the trim has nothing to give.
        gc.collect()
        _malloc_trim(0)
        return True
    except Exception:  # noqa: BLE001 -- a memory courtesy must never fail a caller
        return False
    finally:
        _last = time.monotonic()
        _running.release()


def mark() -> None:
    """Note that a large page was read: the next `trim_if_marked` may trim."""
    global _marked
    _marked = True


def marked() -> bool:
    return _marked


def schedule() -> None:
    """Run `trim_if_marked` once, `SETTLE_SECONDS` from now, on a daemon timer thread of
    its own (none while one is waiting). Called by the apps after a response."""
    global _timer
    with _timer_lock:
        if _timer is not None:
            return
        _timer = threading.Timer(SETTLE_SECONDS, _fire)
        _timer.daemon = True
        _timer.name = "memtrim"
        _timer.start()


def _fire() -> None:
    global _timer
    with _timer_lock:
        _timer = None
    trim_if_marked()


def trim_if_marked() -> bool:
    """Trim if a large page was read since the last trim and `MIN_INTERVAL` has passed
    (when it has not, the mark stays for a later call)."""
    global _marked
    if not _marked or _malloc_trim is None:
        return False
    if time.monotonic() - _last < MIN_INTERVAL:
        return False
    _marked = False
    return trim()
