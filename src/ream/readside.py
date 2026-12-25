"""The read side of the partner bridge, one place (core-and-plugins design, step 9e-2).

The inbox, the gallery, the question list, the listening state and the outbox report read
"copies" (questions whose home is a chat partner), the bridge's on/off state and its outbox
from here, never from `partner_in` or `partner` directly. Core's own partner code is the
built-in contributor and always answers first; a plug-in adds its own through
`api.read_side(...)` (API 1.3) and its answers are merged in behind core's.

A contributor is isolated like every plug-in call: one that raises, or returns something of
the wrong shape, is logged by exception type only, counted as `<plug-in>:read_side`, and
treated as if it had contributed nothing, so a page still renders.
"""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ream import decisions, partner, settings, store
from ream.db import Database

_log = logging.getLogger(__name__)
_lock = threading.Lock()


class AnswerFailed(Exception):
    """A plug-in's `answer` raised something other than a store refusal: the answer was
    not saved. Names the plug-in, never the fault; the gallery answers 503."""

    def __init__(self, plugin: str) -> None:
        super().__init__(f"plug-in {plugin!r} read-side answer failed")
        self.plugin = plugin


@dataclass(frozen=True)
class Copy:
    """A question whose home is the partner. Carries the attributes
    `inbox.key` reads from a decision (id, created_at, needed_by, urgency,
    topic), so one order serves both."""

    source: str
    version: int
    asking_office: str
    title: str
    options: list
    recommended: str | None
    context: str
    link: str | None
    topic: dict | None
    depends_on: list
    replaces: str | None
    replaced_by: str | None
    urgency: str
    blocked_on: str | None
    needed_by: str | None
    for_offices: list
    state: str
    answer: str | None
    answer_note: str
    answered_by: str | None
    answered_at: str | None
    pending_answer: str | None
    pending_note: str
    pending_at: str | None
    created_at: datetime
    # Since API 1.6; a plug-in that builds a Copy without them shows its question in the inbox
    # only. The page and place it names, what the person wrote under it ({"text", "at",
    # "answer"}; with "counted": False for an answer the home said did not count, its words
    # possibly empty), where the home says it was answered, why it was withdrawn, its last change.
    page_id: str | None = None
    place: str | None = None
    remarks: tuple = ()
    answer_source: str | None = None
    reason: str = ""
    updated_at: str | None = None

    @property
    def id(self) -> str:
        return self.source

    @property
    def qid(self) -> str:
        return self.source.removeprefix(partner.FOREIGN_PREFIX)


@dataclass(frozen=True)
class Contributor:
    plugin: str
    open_copies: Callable | None = None
    settled_copies: Callable | None = None
    page_copies: Callable | None = None
    remark: Callable | None = None
    answer: Callable | None = None
    enabled: Callable | None = None
    outbox_status: Callable | None = None
    delivered: Callable | None = None


# What a contributor's `answer` may raise on purpose besides NotFound: the store's refusals
# and a wrong letter.
_PASS = (
    store.BodyTooLarge,
    store.InvalidText,
    store.SecretFound,
    store.ScanFailed,
    decisions.InvalidAnswer,
)

# Registration order. Tests replace the list.
_CONTRIBUTORS: list[Contributor] = []


def register(contributor: Contributor) -> None:
    with _lock:
        _CONTRIBUTORS.append(contributor)


def contributors() -> list[Contributor]:
    with _lock:
        return list(_CONTRIBUTORS)


def _fail(plugin: str, why: str) -> None:
    from ream import plugin_api

    plugin_api.count_failure(plugin, "read_side")
    _log.warning("plug-in %s: read side failed: %s", plugin, why)


def _call(c: Contributor, fn: Callable | None, *args, **kwargs):
    """`fn`'s answer, or None when it is absent or raised (counted)."""
    if fn is None:
        return None
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - a plug-in's fault is isolated
        _fail(c.plugin, type(exc).__name__)
        return None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _moment(value) -> datetime:
    """A copy's stored time (an aware datetime or an ISO string) for ordering; never raises."""
    if isinstance(value, datetime):
        return _aware(value)
    try:
        return _aware(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=UTC)


def _text_or_none(value) -> bool:
    return value is None or isinstance(value, str)


def _sound(i) -> bool:
    """Whether a plug-in's value is shaped as the readers need it, so one wrong field
    cannot break a sort or a render."""
    return (
        isinstance(i, Copy)
        and isinstance(i.source, str)
        and bool(i.source)
        and isinstance(i.created_at, datetime)
        and isinstance(i.title, str)
        and isinstance(i.asking_office, str)
        and isinstance(i.options, list)
        and all(isinstance(o, dict) for o in i.options)
        and (i.topic is None or isinstance(i.topic, dict))
        and isinstance(i.depends_on, list)
        and isinstance(i.for_offices, list)
        and _text_or_none(i.answered_at)
        and _text_or_none(i.needed_by)
        and _text_or_none(i.pending_at)
        and _text_or_none(i.page_id)
        and _text_or_none(i.place)
        and _text_or_none(i.answer_source)
        and _text_or_none(i.updated_at)
        and isinstance(i.reason, str)
        and isinstance(i.remarks, tuple)
        and all(
            isinstance(r, dict) and isinstance(r.get("text"), str) for r in i.remarks
        )
    )


def _copies(c: Contributor, got) -> list[Copy]:
    """Only well-shaped `Copy` values pass (`_sound`), with `created_at` made
    aware (naive means UTC, as `inbox.moment` reads it); anything else is dropped and the
    contributor counted once."""
    if got is None:
        return []
    try:
        items = list(got)
    except TypeError:
        _fail(c.plugin, "NotAList")
        return []
    good = [replace(i, created_at=_aware(i.created_at)) for i in items if _sound(i)]
    if len(good) != len(items):
        _fail(c.plugin, "BadCopy")
    return good


def _merge(core: list, extra: list[Copy]) -> list:
    """Core's copies first; a plug-in's copy whose source core already holds is dropped
    (and one plug-in's repeat of another's), so a source appears once."""
    seen = {c.source for c in core}
    out = list(core)
    for copy in extra:
        if copy.source not in seen:
            seen.add(copy.source)
            out.append(copy)
    return out


def open_copies(
    db: Database, limit: int = 500, *, waiting_on_him: bool = True
) -> list[Copy]:
    """Open copies, oldest first, from core and every contributor."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    core = partner_in.open_copies(db, limit, waiting_on_him=waiting_on_him)
    extra: list[Copy] = []
    for c in contributors():
        extra += _copies(
            c, _call(c, c.open_copies, db, limit, waiting_on_him=waiting_on_him)
        )
    if not extra:
        return core
    merged = _merge(core, extra)
    merged.sort(key=lambda x: (x.created_at, x.source))
    return merged[:limit]


def settled_copies(db: Database, since: datetime, limit: int = 50) -> list[Copy]:
    """Copies answered since `since`, the latest answer first."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    core = partner_in.settled_copies(db, since, limit)
    extra: list[Copy] = []
    for c in contributors():
        extra += _copies(c, _call(c, c.settled_copies, db, since, limit))
    if not extra:
        return core
    merged = _merge(core, extra)
    merged.sort(key=lambda x: _moment(x.answered_at), reverse=True)
    return merged[:limit]


def page_copies(db: Database, page_id: str) -> list[Copy]:
    """Every copy that names this page, the oldest first, whatever its state."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    core = partner_in.page_copies(db, page_id)
    extra: list[Copy] = []
    for c in contributors():
        got = _copies(c, _call(c, c.page_copies, db, page_id))
        extra += [i for i in got if i.page_id == page_id]
    if not extra:
        return core
    return sorted(_merge(core, extra), key=lambda x: (x.created_at, x.source))


def count_waiting(db: Database, limit: int = 500) -> int:
    """How many open copies wait on him, counted the way the list is built: core's count,
    plus each plug-in copy from `open_copies(waiting_on_him=True)` whose source core and
    earlier plug-ins do not already hold, so the badge and the list never disagree."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    total = partner_in.count_waiting(db)
    extra: list[Copy] = []
    for c in contributors():
        extra += _copies(c, _call(c, c.open_copies, db, limit, waiting_on_him=True))
    if not extra:
        return total
    held = {x.source for x in partner_in.open_copies(db, limit)}
    for copy in extra:
        if copy.source not in held:
            held.add(copy.source)
            total += 1
    return total


def _takes_person(fn: Callable) -> bool:
    """Whether a contributor's `answer` has a `person_id` argument (API 1.6)."""
    try:
        given = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "person_id" or p.kind is p.VAR_KEYWORD for p in given)


def answer_here(
    db: Database,
    qid: str,
    *,
    letter: str,
    note: str = "",
    person_id: str | None = None,
) -> Copy:
    """He answers a copy in the gallery. Core's own copies first; a question core does
    not hold goes to each contributor in turn, which raises `store.NotFound` for one that is
    not its own. `decisions.InvalidAnswer` and the store's refusals pass through from
    whoever owns the question; any other fault in a contributor (or a result that is not a `Copy`) is counted and
    raises `AnswerFailed`, which the gallery answers 503: an outage never reads as 404.

    `person_id` is who was signed in for this press, or None (`people.verified_id`). A plug-in
    whose `answer` has no such argument is called without it and sends no id."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    try:
        return partner_in.answer_here(
            db, qid, letter=letter, note=note, person_id=person_id
        )
    except store.NotFound:
        pass

    def call(c: Contributor):
        who = {"person_id": person_id} if _takes_person(c.answer) else {}
        return c.answer(db, qid, letter=letter, note=note, **who)

    return _ask_plugins("answer", call, note, "note")


def remark_here(db: Database, qid: str, *, text: str, person_id: str) -> Copy:
    """He writes under a copy without answering it (`partner_in.remark_here`), the same way:
    core's own first, then each contributor that takes remarks."""

    from ream import partner_in  # here, not at the top: partner_in imports this module

    try:
        return partner_in.remark_here(db, qid, text=text, person_id=person_id)
    except store.NotFound:
        pass
    return _ask_plugins(
        "remark",
        lambda c: c.remark(db, qid, text=text, person_id=person_id),
        text,
        "remark",
    )


def _ask_plugins(what: str, call: Callable, words: str, field: str) -> Copy:
    # Core does not hold it. Before any plug-in sees the words, run core's own gates
    # once (as `partner_in.answer_here` does), so a plug-in's path is held to the same
    # size and secret checks. Core keeps its own gate, so a core-only install keeps its
    # order (404 first) and scans once.
    owner = settings.owner_id()
    store._check_size(
        words, decisions.MAX_NOTE_BYTES, field, agent=owner, artifact_id=None
    )
    store._check_secrets(words, field, agent=owner, artifact_id=None)
    for c in contributors():
        if getattr(c, what) is None:
            continue
        try:
            got = call(c)
        except store.NotFound:
            continue  # not this plug-in's: the next may own it
        except _PASS:
            raise
        except Exception as exc:  # noqa: BLE001 - a plug-in's fault is isolated
            _fail(c.plugin, type(exc).__name__)
            raise AnswerFailed(c.plugin) from None
        if isinstance(got, Copy):
            return got
        _fail(c.plugin, "BadCopy")
        raise AnswerFailed(c.plugin)
    raise store.NotFound()


def bridge_on() -> bool:
    """Whether a bridge is running here: core's own, or any contributor's `enabled()`."""
    if partner.enabled():
        return True
    for c in contributors():
        if _call(c, c.enabled):
            return True
    return False


def delivered(db: Database, decision_ids: list[str]) -> dict[str, bool]:
    """Of these questions (whose home is here), which a contributor's outbox holds an
    `asked` for, and whether it went out (API 1.4): the listening state's "sent" for a
    question announced after the switch to a plug-in's own outbox. Merged by "any says
    delivered". A contributor that raises or answers other than a dict of str to bool is
    counted and ignored; ids not asked for are dropped. Core's own `partner_outbox` is
    read by the caller."""
    asked = set(decision_ids)
    out: dict[str, bool] = {}
    if not asked:
        return out
    for c in contributors():
        got = _call(c, c.delivered, db, list(decision_ids))
        if got is None:
            continue
        if not isinstance(got, dict) or not all(
            isinstance(k, str) and isinstance(v, bool) for k, v in got.items()
        ):
            _fail(c.plugin, "BadDelivered")
            continue
        for key, sent in got.items():
            if key in asked:
                out[key] = out.get(key, False) or sent
    return out


def outbox_statuses(db: Database) -> dict[str, dict]:
    """Each contributor's own outbox report, by plug-in: whatever small dict of counts and
    codes it returns (never a body or a key). One that is not a dict is dropped."""
    out: dict[str, dict] = {}
    for c in contributors():
        got = _call(c, c.outbox_status, db)
        if got is None:
            continue
        if not isinstance(got, dict):
            _fail(c.plugin, "BadStatus")
            continue
        out[c.plugin] = got
    return out
