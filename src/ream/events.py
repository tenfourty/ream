r"""The nudge journal: `append` writes the one row every interaction Jeremy has
with a page produces, and `list_for_agent` is how an agent -- on this machine or,
per Jeremy's own requirement, anywhere he gives access to -- reads them back.

`append` takes an open connection, not a `Database`: it is always called from
inside a caller's own `with db.connect() as conn:` block, in the same statement
group as the write the event describes (see `decisions.answer`, the first
caller), so the two commit or roll back together. Calling it with a fresh
connection of its own would defeat the entire point -- an event that outlives a
rolled-back cause, or a cause with no event at all -- so this module never opens
one itself for a write.

`list_for_agent` is the opposite: always a fresh, read-only connection, exactly
like `decisions.list_for_agent`/`comments.list_for_agent`. It is scoped to the
calling agent alone (never another agent's events) and ordered strictly by
`seq`, which is what makes `since` a real cursor -- two events sharing one
`created_at` still come back in a fixed, repeatable order, so a caller polling
with `since=<last seq it saw>` can never skip or repeat a row.
"""

import json
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from ream import ids, text
from ream.db import TRANSIENT, Database, in_list

# The three kinds the design names (schema.sql's own CHECK constraint is the
# enforced copy of this set) -- defined here even though only
# "decision_answered" has a live producer this slice, so wiring up the other
# two later is a line of code at a new call site, never a migration to widen
# what this journal accepts.
# `data` key set to True on an event whose summary and note are a signed-in app's words
# (a comment an app wrote): a webhook sends it without them, a plug-in is told to do the same.
APP_WORDS = "app_words"


def app_marker(conn, agent: str | None) -> dict:
    """`{APP_WORDS: True}` when `agent` is a signed-in app (an agent with an `mcp_agent` row),
    else `{}`: the one app check, merged into the `data` of every event that carries its words."""
    if (
        agent
        and conn.execute(
            "select 1 from mcp_agent where agent = %s", (agent,)
        ).fetchone()
    ):
        return {APP_WORDS: True}
    return {}


KINDS = (
    "decision_answered",
    "comment_added",
    "thread_resolved",
    # Written until 2 Nov 2026, when archiving stopped closing questions: the page
    # holding an open question left the wall and the question was closed. Kept in
    # the CHECK for the history; nothing writes it any more.
    "decision_shelved",
    # GitGuardian flagged the agent's own comment after it was saved.
    "comment_withdrawn",
    # The page holding an open question was archived or binned (2 Nov 2026): the
    # question is SET ASIDE, not closed. The kind that means "stop waiting for now":
    # an agent holding a waiter on that decision would otherwise sit until its own
    # timeout, unable to tell "not yet" from "he is not being shown this".
    "decision_set_aside",
    # The page came back (unarchived or restored) and the question with it, open and
    # unanswered, same id. The agent re-arms its waiter on this.
    "decision_reopened",
    # An agent stated what it did with his answer (receipts.py). Never wakes a waiter and
    # is left out of /events unless the caller asks for it: it is the agent's own
    # statement, not something that happened to the agent.
    "receipt_set",
    # He reopened a resolved comment thread (5 Nov 2026; `comments.reopen`). ref_id is the
    # thread's root. Like `thread_resolved` it is never written for the owner's own act.
    "thread_reopened",
    # A comment's author deleted it, or took the deletion back within the short window
    # (9 Nov 2026; `comments.delete`, `comments.restore`). ref_id is the comment. Never written
    # for the page owner's own act on its own comment, nor for a comment still held back.
    "comment_deleted",
    "comment_restored",
    # A comment's writer changed its words after they were sent (26 Dec 2026; `comments.edit`).
    # ref_id is the comment, `note` its words now. Never written for the page owner's own edit.
    "comment_edited",
    # A signed-in app put a question on this agent's page (MCP design 11.4). ref_id is the
    # question; the answer goes to the app, not here. Never written for a question an agent
    # asks on its own page.
    "question_asked",
    # An agent moved to a new machine (9 Nov 2026; `connect.collect`): the new key was issued
    # and the agent's earlier keys will retire at its first use. Written on the agent's most
    # recently changed live page (an event needs a page); none when it has no page.
    "agent_moved",
    # The agent's earlier keys stopped working because the new machine's key was first used
    # (`keys.first_use`). Same placement as `agent_moved`.
    "agent_keys_retired",
    # A key was revoked on purpose (10 Nov 2026; `keys.revoke_in`): by an administrator, the owner
    # on the Machines page, or a fold. Summary names the key id, who and why, never the token.
    # ref_id is the key id. Same placement as `agent_moved`.
    "agent_key_revoked",
    # Watching (26 Nov 2026; `watches.fan_out`): written for an agent that WATCHES a page it
    # does not own. `watched_page_changed`: a version was minted (ref_id is the version number;
    # at most one per watcher and page every 10 minutes). `watched_comment_added`: someone
    # else's comment. Never in a feed, and never waking a waiter, unless the caller asks for
    # them (`include_watched`). Stored names: never renamed.
    "watched_page_changed",
    "watched_comment_added",
    # `watched_data_changed` (21 Dec 2026): a reader wrote documents into a live page the agent
    # watches; same fields as `page_data_changed`, at most one per watcher and page every 10
    # minutes, and only for a watcher that may read a written path at `view`. Opt-in like the rest.
    "watched_data_changed",
    # Named readers (30 Nov 2026; `store.set_readers`). `page_shared`: written for an agent newly
    # named a reader of a page it does not own (ref_id none; the summary names the title and the
    # publisher, never the body); a name already granted hears nothing again, a removal tells
    # nobody. `page_readers_changed`: written for the page's own agent when the owner changed its
    # readers in the gallery. Like the watching kinds, left out of a feed and never waking a
    # waiter unless the caller asks (`include_watched`). Stored names: never renamed.
    "page_shared",
    "page_readers_changed",
    # The owner restored an older version of this agent's page in the gallery (18 Dec 2026;
    # `store.restore`): written for the page's own agent, ref_id the NEW version, the summary
    # naming both numbers. Not written when an agent restores its own page. Like the readers
    # kinds, left out of a feed unless the caller asks (`include_watched`). Stored name:
    # never renamed.
    "page_restored",
    # The background render of this agent's page stored the verdict `broken` (13 Dec 2026;
    # `store.save_render_errors`). ref_id is the version number; the summary names the finding
    # kinds and their counts, never a finding's detail. Written once for a broken version, and
    # again only after a version in between rendered `ok` (`unchecked` neither writes nor
    # resets). In a feed and waking a waiter by default: it is about the agent's own page.
    # Stored name: never renamed.
    "page_render_broken",
    # A reader (`person:<id>`, later `link:<id>`) wrote documents into this agent's live page from
    # the gallery (21 Dec 2026; `pagedb.apply_at`). One per batch, ref_id the batch's journal seq,
    # the summary names the writer, a count and the title, never a path or a body (the agent reads
    # those fenced through `GET /db-changes`); only paths the agent may read at its own level count,
    # none left means no event. Never written for an agent's own writes. In a feed and waking a
    # waiter by default, as `comment_added` does. Stored name: never renamed.
    "page_data_changed",
)

# The kinds a caller sees only by asking (`include_watched`): the two watching kinds and the two
# that name readers. Not `page_restored`: it is about the agent's own page, so it is in the feed
# and wakes a waiter by default, as `page_render_broken` does.
WATCHED_KINDS = (
    "watched_page_changed",
    "watched_comment_added",
    "page_shared",
    "page_readers_changed",
    "watched_data_changed",
)

# The other namespace (core-and-plugins design, 4.1): what the partner bridge carries.
# Not in the journal and never seen by an agent polling /events. Sink `kinds` may name
# either list.
BRIDGE_KINDS = (
    "asked",
    "answered",
    "withdrawn",
    "replaced",
    "message_added",
    "edited",
    # The page holding the question was archived or binned (2 Nov 2026): the hub takes
    # the Slack copy's buttons away; `reopened` puts them back. Body {"reason": str},
    # like `withdrawn`.
    "set_aside",
    "reopened",
)

# A note is his own words and must survive the trip whole. 1000 is the same
# ceiling the decision itself enforces, so nothing can be stored that this
# cannot carry.
MAX_NOTE_IN_EVENT = 1_000

_COLUMNS = (
    "event.seq, event.artifact_id, event.agent, event.actor, event.kind,"
    " event.summary, event.ref_id, event.created_at, event.note, event.session"
)


@dataclass(frozen=True)
class EventRow:
    seq: int
    artifact_id: str
    agent: str
    actor: str
    kind: str
    summary: str
    ref_id: str | None
    created_at: str
    # What Jeremy actually wrote, verbatim. Empty when he wrote nothing.
    # Its own field, never folded into `summary`: a consumer showing the
    # summary in one line has to be able to show this differently, and
    # concatenating them would take that choice away from every consumer.
    note: str
    # Which session this event is ABOUT, when the thing it happened to carried
    # one. None for everything written before sessions existed, and for any
    # caller that did not declare one -- see `api.session`.
    session: str | None


def _row_to_event(row) -> EventRow:
    # `summary` is sanitised on the way in (see `append`) AND again here. Not
    # belt-and-braces for its own sake: rows written before that existed are
    # still in the table, and any future writer that reaches the table another
    # way is covered without having to remember. Sanitising is idempotent, so
    # a clean row is unchanged by it.
    return EventRow(
        seq=row[0],
        artifact_id=row[1],
        agent=row[2],
        actor=row[3],
        kind=row[4],
        summary=text.sanitize(row[5]),
        ref_id=row[6],
        created_at=row[7].isoformat(),
        note=text.sanitize(row[8], limit=MAX_NOTE_IN_EVENT),
        session=row[9],
    )


def append(
    conn,
    *,
    artifact_id: str,
    agent: str,
    actor: str,
    kind: str,
    summary: str,
    ref_id: str | None = None,
    note: str = "",
    session: str | None = None,
) -> int:
    """Insert one event row on `conn`, inside the caller's own transaction --
    see the module docstring. `agent` is the seat the event is FOR (the
    artifact's owner); `actor` is WHO caused it, and the caller must always
    say so explicitly -- this function never infers one from the other or
    from `kind`, because an event means "something happened on your page
    that you did not do", and inferring `actor` is exactly how that stops
    being true the first time it's wrong (see the module docstring, and
    `test_events.py`'s own test for this).

    Returns the new row's `seq`, which reaches an after-commit sink (a doorbell) as
    `event.id` only after `conn`'s transaction has actually committed: a
    nudge for a row that then rolls back would tell another agent about
    something that never happened."""
    # The table had a CHECK on `kind` until slice 5 of the core-and-plugins design; the
    # check is here now, so a plug-in's kind needs no migration.
    if kind not in KINDS:
        raise ValueError(f"unknown event kind {kind!r}: not one of events.KINDS")
    # The summary carries viewer-typed free text (a decision note, a comment)
    # and it is stored FLAT: whitespace collapsed, control characters gone,
    # length bounded. A consumer of this feed prints it into a terminal or an
    # agent's context, where an escape sequence is not inert and a newline can
    # fake a second line -- and there is no list of consumers to keep in step,
    # which is why this happens here rather than at each of them.
    # The note is sanitised too, and for the same reason -- but with a much
    # larger bound than the summary. A summary is a line in someone else's list;
    # a note is the thing Jeremy actually said, and truncating it to a line is
    # how "start with (b) but then (a) if we can" becomes "start with (b)".
    # `session` is which SESSION this event concerns -- the one that raised the
    # decision, or published the page -- not who caused it. It exists so a seat
    # sharing a key with two others can narrow its feed to its own work
    # (homelab-ij8.32). A label, never a scope: `agent` remains the only thing
    # that decides which rows a key may see.
    row = conn.execute(
        "insert into event"
        " (artifact_id, agent, actor, kind, summary, ref_id, note, session)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s) returning seq",
        (
            artifact_id,
            agent,
            actor,
            kind,
            text.sanitize(summary),
            ref_id,
            text.sanitize(note, limit=MAX_NOTE_IN_EVENT),
            session,
        ),
    ).fetchone()
    return row[0]


@dataclass(frozen=True)
class Event:
    """Something happened. `kind` is a journal kind (`KINDS`) or a bridge kind
    (`BRIDGE_KINDS`); `agent` is who it is for, `actor` who caused it. `data` is a
    small JSON-able dict the producer adds for sinks (a sink reads only what it
    knows; readers accept fields they do not know). `id` is set by `emit`: the
    journal row's seq for a journal kind, a fresh id otherwise, and the
    idempotency key a sink passes on."""

    kind: str
    artifact_id: str
    agent: str
    actor: str
    ref_id: str | None = None
    summary: str = ""
    note: str = ""
    session: str | None = None
    data: dict = field(default_factory=dict)
    id: str | None = None

    def as_json(self) -> dict:
        return {
            "kind": self.kind,
            "artifact_id": self.artifact_id,
            "agent": self.agent,
            "actor": self.actor,
            "ref_id": self.ref_id,
            "summary": self.summary,
            "note": self.note,
            "session": self.session,
            "data": self.data,
            "id": self.id,
        }

    @classmethod
    def from_json(cls, raw) -> "Event":
        if isinstance(raw, (str, bytes)):
            raw = json.loads(raw)
        known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass(frozen=True)
class Emission:
    """What `emit` hands back: the event as stamped, the journal `seq` (None for
    a bridge kind), and the after-commit work still to do. Call `fire()` once
    the caller's transaction has committed; it never raises."""

    event: Event
    seq: int | None
    late: tuple = ()

    def fire(self) -> None:
        from ream import sinks

        sinks.deliver_late(list(self.late), self.event)


def emit(conn, event: Event, *, journal: bool = True) -> Emission:
    """The one place an action says "this happened", in the action's own
    transaction on `conn`: the journal row for a journal kind, then for each
    registered sink that wants the kind either an outbox row (or the sink's own
    staging) in the same transaction, or a place on the after-commit list that
    `Emission.fire()` runs. If any step here raises, the caller's transaction
    rolls back with it.

    `journal=False` gives a journal kind to the sinks alone, with a fresh id: for a reply that is
    sent together with its thread, which the journal tells of in one row (`holds.release`)."""
    from ream import partner, sinks

    seq = None
    if event.kind in KINDS and journal:
        seq = append(
            conn,
            artifact_id=event.artifact_id,
            agent=event.agent,
            actor=event.actor,
            kind=event.kind,
            summary=event.summary,
            ref_id=event.ref_id,
            note=event.note,
            session=event.session,
        )
        event = replace(event, id=str(seq))
    elif event.kind in KINDS + BRIDGE_KINDS:
        event = replace(event, id=event.id or ids.new_id())
    else:
        raise ValueError(f"unknown event kind {event.kind!r}")
    late = []
    # Every stage of this event sees one answer to "who holds the partner bridge"
    # (`partner.bridge_owner`), so exactly one of them writes it.
    with partner.one_owner_per_dispatch(conn):
        for sink in sinks.matching(event.kind):
            if sink.delivery == "after_commit":
                late.append(sink)
            elif sink.stage is not None:
                sink.stage(conn, event)
            else:
                sinks.write_outbox(conn, sink.name, event)
    return Emission(event, seq, tuple(late))


def list_for_agent(
    db: Database,
    agent: str,
    *,
    since: int = 0,
    limit: int = 100,
    session: str | None = None,
    exclude_actor: str | None = None,
    include_receipts: bool = False,
    include_watched: bool = False,
) -> list[EventRow]:
    """Every event recorded for `agent`, strictly above `since`, oldest first --
    the order a cursor needs: a caller that stores the last `seq` it saw and asks
    again with `since=<that seq>` sees each row exactly once, in the order it was
    written. `limit` protects an agent that has been away a long time from
    pulling an unbounded backlog in one call.

    `session` narrows to one session's own work. IT IS A CONVENIENCE, NOT A
    BOUNDARY -- every row it hides was already visible to this key, and asking
    without it still returns all of them. The distinction matters because the
    value is caller-declared: treating it as a scope would be a check any key
    holder defeats by sending a different string.

    WHY IT EXISTS. homelab-31, 21 Sep 2026, after two false wakes in ten minutes
    on another seat's decisions: "a watcher which cries wolf trains its reader
    to stop looking, and the one wake that matters is indistinguishable from
    these." Three seats on this machine share one key, so `agent` cannot
    separate them and this can.

    A row with no session is EXCLUDED when filtering. The cautious direction, on
    purpose: everything written before sessions existed has NULL here, and
    folding those into every filtered feed would reproduce exactly the noise the
    filter is for. A caller that wants them omits the filter."""
    sql = f"select {_COLUMNS} from event where event.agent = %s and event.seq > %s"  # noqa: S608 -- _COLUMNS is a fixed module constant, never caller input
    params: tuple = (agent, since)
    # `receipt_set` is the agent's own statement about its work (receipts.py). It is
    # left out unless asked for, so no existing reader changes and no waiter wakes on
    # it: `wait_for_agent` never passes `include_receipts`.
    if not include_receipts:
        sql += " and event.kind <> 'receipt_set'"
    # The watching kinds and the reader kinds are left out the same way, and for the same reason: no
    # existing reader changes and no waiter wakes on them unless it passes the flag.
    if not include_watched:
        sql += f" and event.kind not in {in_list(WATCHED_KINDS)}"
        params += WATCHED_KINDS
    if session is not None:
        sql += " and event.session = %s"
        params += (session,)
    # An agent's OWN actions, left out when it asks (homelab-ij8.106): the first
    # outside agent's listener woke on its own `record` of an answer he gave in
    # the terminal. A convenience like `session`, never a boundary.
    if exclude_actor is not None:
        # An answer is never the agent's own action, even when its key relayed
        # it: the decision is his and the relay only carried it. A key is
        # shared by every session on a machine, so leaving it out made a waiter
        # sleep through a verdict another session relayed (live proof of page
        # review step 2, 29 Sep 2026). A duplicate wake costs one look.
        # A comment_added event is only ever raised for a comment that is not the
        # owner's own: on a key several offices share, the actor's agent name is
        # the owner's, and leaving it out would hide the other office's comment.
        sql += (
            " and (event.actor <> %s"
            " or event.kind in ('decision_answered', 'comment_added'))"
        )
        params += (exclude_actor,)
    sql += " order by event.seq asc limit %s"
    params += (limit,)
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_event(row) for row in rows]


def safe_cursor(since: int, pre: int, rows: list[EventRow], limit: int) -> int:
    """A cursor that is always safe to save as the next `since`: every event
    matching the request's filters with a seq at or below it was returned in this
    answer or is at or below `since`.

    `pre` is `latest_seq` read BEFORE the first look, so any matching event at or
    below it was already committed when the look ran. With no rows that makes
    `pre` safe. With fewer rows than `limit` the page is complete, so the last
    row or `pre`, whichever is higher. A full page may have matching events
    below `pre` that did not fit, so only its last row is safe. `latest_seq`
    (the "from now" header) is computed after the hold and is none of these."""
    top = max((r.seq for r in rows), default=None)
    if top is None:
        return max(since, pre)
    if len(rows) >= limit:
        return top
    return max(pre, top)


# How long past a hold's planned end a session still reads as waiting, when the
# hold never reports its end (the process died mid-hold, so note_hold_end never
# ran). A hold that returns normally is pulled back to now by note_hold_end, so a
# waiter between two holds reads as not waiting for that round trip. A waiter
# backing off 20 s after a dropped connection is deliberately not covered: that
# session is not listening at that moment, and the page should not say it is.
HOLD_GRACE_SECONDS = 30


def note_read(
    db: Database, agent: str, session: str | None = None, hold_seconds: float = 0
) -> datetime | None:
    """Record that this seat -- and this SESSION -- asked for its events, just now.

    Called at the START of a read, before anything is looked up, because a
    request that holds for 280 seconds is listening for every one of them --
    recording the time it finished would make the most attentive listener look
    like the most absent one, which is exactly backwards for the question this
    answers.

    Per SESSION, not merely per seat. Three sessions on this machine share one
    key, so a row keyed on the agent alone answered for whichever of them read
    most recently -- and the alert built on it could report a live listener
    while the session that actually asked had been gone for hours, which is the
    wrong answer in the one case it exists for (homelab-ij8.64).

    That question is "is anybody still listening on this seat?", and it exists
    because an answer Jeremy gave that nobody collected has two opposite causes:
    the agent is gone, so someone else has to collect it, or the agent is alive
    and stuck. Without this, those two are indistinguishable.

    `hold_seconds` > 0 says this read is a HOLD: it also sets `held_until` to
    now + hold + `HOLD_GRACE_SECONDS`, which is what "a session is waiting now"
    means on a page. A plain poll (`hold_seconds` 0) never touches it, so a glance
    at the feed cannot pass for a wait. A later `held_until` is never replaced by
    an earlier one. Returns the `held_until` it set, for `note_hold_end`, or None.

    Never raises. This is bookkeeping ALONGSIDE a read, not part of it: an agent
    asking for its events must still get them if the bookkeeping write fails, and
    a failure here degrades the alert, which is a safety net, rather than the feed,
    which is the feature. The cost of being wrong in the other direction is an
    agent that cannot read its answers because a statistics table was unhappy.
    """
    now = datetime.now(UTC)
    until = (
        now + timedelta(seconds=hold_seconds + HOLD_GRACE_SECONDS)
        if hold_seconds > 0
        else None
    )
    try:
        with db.connect() as conn:
            # An unlabelled caller is stored as session '' (not NULL), so
            # `on conflict (agent, session)` folds every caller that declares
            # no session into one row on both Postgres and SQLite, which has no
            # NULLS NOT DISTINCT.
            conn.execute(
                "insert into seat_read (agent, session, last_read_at, held_until)"
                " values (%s, %s, %s, %s)"
                " on conflict (agent, session)"
                " do update set last_read_at = excluded.last_read_at,"
                " held_until = case"
                "   when excluded.held_until is null then seat_read.held_until"
                "   when seat_read.held_until is null"
                "     or seat_read.held_until < excluded.held_until"
                "   then excluded.held_until"
                "   else seat_read.held_until end",
                (agent, session or "", now, until),
            )
    except Exception:  # noqa: BLE001 -- see the docstring: this must never fail a read
        return None
    return until


def note_hold_end(
    db: Database, agent: str, session: str | None, until: datetime
) -> None:
    """The hold that set `held_until = until` has returned: stop reading as
    waiting, now, rather than at the end of the grace. A newer hold by the same
    session (a later `held_until`) is left alone. Never raises, like `note_read`."""
    try:
        with db.connect() as conn:
            conn.execute(
                "update seat_read set held_until = %s"
                " where agent = %s and session = %s and held_until <= %s",
                (datetime.now(UTC), agent, session or "", until),
            )
    except Exception:  # noqa: BLE001 -- bookkeeping beside a read, never a failure of it
        return


def last_read(db: Database, agent: str, session: str | None = None) -> str | None:
    """When this seat last asked for its events, or None if it never has.

    With `session`, when THAT session last did -- which is the question the
    stranded-answer alert actually needs. Without it, the most recent read by
    any session on the seat, which is the older and weaker fact and is still
    what a human asking "is that box alive at all" wants.
    """
    # The alias's bracketed type is how SQLite types a computed column.
    sql = (
        'select max(last_read_at) as "last [TIMESTAMPTZ]" from seat_read'
        " where agent = %s"
    )
    params: tuple = (agent,)
    if session is not None:
        sql += " and session = %s"
        params += (session,)
    with db.connect() as conn:
        row = conn.execute(sql, params).fetchone()
    return row[0].isoformat() if row and row[0] else None


# How many agents may hold a waiting request at once. Each one occupies a worker
# thread for as long as it waits, and FastAPI's thread pool is finite: without a
# ceiling, enough waiters would starve every ordinary request in the app,
# including the gallery Jeremy is reading. Past the ceiling a caller is answered
# immediately with whatever is there, which is exactly the behaviour it had
# before waiting existed -- it degrades to ordinary polling rather than failing.
MAX_WAITERS = 16

# How often a waiting request looks again. A held request is woken by finding a
# row, not by being told, so this is the worst-case delay between Jeremy pressing
# a button and the agent knowing. Half a second is imperceptible to him and costs
# one indexed lookup per waiter per half-second -- the index is (agent, seq), the
# same one an ordinary poll uses.
_LOOK_EVERY = 0.5

# How long a HELD wait rides out looks that cannot reach the database, before
# it gives up and says so. Measured 21 Sep 2026 from the ingress log: the only
# two 500s this route served all day were a single look failing to resolve
# the database's service name (04:59 and 12:59 UTC), each after 90-120s of
# holding, with requests either side of them succeeding. A held request makes
# a look every half second, so it is the request most exposed to a DNS blip,
# and one failed look threw away the whole hold. Long enough for a resolver
# hiccup; short enough that a database that is really gone is reported as an
# error within one hold rather than disguised as silence.
_TOLERATE_FAILED_LOOKS_FOR = 10.0

_waiters = threading.BoundedSemaphore(MAX_WAITERS)

# Set when the process has been asked to stop. A held request must END when
# that happens, promptly and with a normal answer -- it must not sleep on
# until the platform kills it.
#
# Measured on 19 Sep 2026: every deploy that evening silently broke every
# waiting agent. The pod rolls, the old process is asked to stop, a request
# sleeping out a 280-second hold does not finish, and 30 seconds later the
# platform kills it. The client does not see a clean end; it sees a request
# that never answers, and the old client called that silence. Two seats logged
# the identical signature -- "timed out after 300001 milliseconds with 0 bytes
# received" -- at the minute of a roll, while the same service answered
# wait=5, wait=30, wait=70, wait=110 and wait=180 exactly on time.
#
# So the hold waits on THIS, not on the clock: `Event.wait` returns the moment
# it is set, so shutdown ends every held request at once instead of after up
# to `_LOOK_EVERY` more seconds, and the caller gets a 200 with whatever is
# there. An empty 200 already means "nothing yet, ask again", which is exactly
# what a client should do when the server it was talking to is going away.
_shutdown = threading.Event()


def begin_shutdown() -> None:
    """End every held request now. Wired to SIGTERM in `ream.serve`."""
    _shutdown.set()


def shutting_down() -> bool:
    """True once `begin_shutdown` has been called (and not undone)."""
    return _shutdown.is_set()


def clear_shutdown() -> None:
    """Undo `begin_shutdown`. For tests, and for a process that is told to stop
    and then is not."""
    _shutdown.clear()


def wait_for_shutdown(timeout: float) -> bool:
    """Sleep up to `timeout` seconds, returning True the instant this process is
    asked to stop.

    The one way anything in this service is allowed to wait. A plain
    `time.sleep` in a held request is what turns a rollout into a pod that
    lingers for its whole grace period and then has its connections cut --
    `begin_shutdown` exists so a hold ends the moment SIGTERM lands, and every
    loop that waits has to honour it. Used by `wait_for_agent` below and by the
    gallery's "has this page been republished" hold (homelab-ij8.74).
    """
    return _shutdown.wait(timeout=timeout)


def wait_for_agent(
    db: Database,
    agent: str,
    *,
    since: int = 0,
    limit: int = 100,
    seconds: float,
    session: str | None = None,
    exclude_actor: str | None = None,
    include_watched: bool = False,
) -> list[EventRow]:
    """Hold until an event lands for `agent` above `since`, or `seconds` pass.

    This is the mechanism by which an agent anywhere hears about an answer.
    A push has to know an address for every agent; a held request does not --
    the agent is already on the other end of it, so answering it IS the
    notification, and an agent on a laptop is served exactly like one on the management machine.

    Returns whatever is there when it gives up, which may be nothing: an empty
    answer means "nothing yet, ask again", never an error, so a caller loops on
    it forever without special-casing a timeout.

    Never holds a database connection while it sleeps -- each look is its own
    short connection through `list_for_agent` -- so a hundred waiting agents
    cost sleeping threads, not a hundred pooled connections nobody can use.
    """
    if not _waiters.acquire(blocking=False):
        # Too many agents already waiting. Answer now with whatever is there
        # rather than queueing behind them: a caller that gets an empty answer
        # early simply asks again, which is ordinary polling.
        return list_for_agent(
            db,
            agent,
            since=since,
            limit=limit,
            session=session,
            exclude_actor=exclude_actor,
            include_watched=include_watched,
        )
    try:
        deadline = time.monotonic() + seconds
        looked_once = False
        failing_since: float | None = None
        while True:
            if _shutdown.is_set():
                # Asked to stop before this hold even began: answer at once
                # rather than opening a request that cannot be honoured.
                return list_for_agent(
                    db,
                    agent,
                    since=since,
                    limit=limit,
                    session=session,
                    exclude_actor=exclude_actor,
                    include_watched=include_watched,
                )
            # The deadline is checked BEFORE the look as well as after. A look
            # is a database round trip, not a free operation, and the caller was
            # promised an answer by a wall-clock moment: starting one more look
            # after the deadline has passed spends time nobody agreed to.
            if time.monotonic() >= deadline:
                return []
            try:
                rows = list_for_agent(
                    db,
                    agent,
                    since=since,
                    limit=limit,
                    session=session,
                    exclude_actor=exclude_actor,
                    include_watched=include_watched,
                )
                failing_since = None
            except TRANSIENT:
                # The FIRST look is never excused: a database that is down
                # when the request arrives is an error now, not after a hold.
                # A later one is "nothing seen this time" and is retried, which
                # loses nothing -- an empty answer means "ask again from the
                # same cursor" -- until it has failed for long enough to be an
                # outage, and then the outage is raised, never reported as
                # nobody having answered.
                now = time.monotonic()
                if not looked_once:
                    raise
                if failing_since is None:
                    failing_since = now
                if now - failing_since >= _TOLERATE_FAILED_LOOKS_FOR:
                    raise
                rows = []
            looked_once = True
            if rows:
                return rows
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            # Never overshoot the deadline: a caller that asked for 30 seconds
            # gets at most 30, not 30 rounded up to the next look. And never
            # outlive a shutdown: `Event.wait` returns the instant `_shutdown`
            # is set, so the answer goes out while the process can still send
            # it -- one last look first, so a row that landed in the same
            # moment is not thrown away.
            if _shutdown.wait(timeout=min(_LOOK_EVERY, remaining)):
                return list_for_agent(
                    db,
                    agent,
                    since=since,
                    limit=limit,
                    session=session,
                    exclude_actor=exclude_actor,
                    include_watched=include_watched,
                )
    finally:
        _waiters.release()


def latest_seq(db: Database, agent: str) -> int:
    """The newest event number for `agent`, or 0: the cursor that means "from
    now". The first outside agent had to page the whole feed from 0 to find it
    (homelab-ij8.106); every /events answer now carries it in a header."""
    with db.connect() as conn:
        row = conn.execute(
            "select coalesce(max(seq), 0) from event where agent = %s", (agent,)
        ).fetchone()
    return int(row[0])
