"""Hold or live: whether Jeremy's marks on a page under review reach the agent
as he makes them (`live`) or wait for his verdict (`held`).

The mode is a server-side preference (`human_pref`, one per person), never a cookie, so every
device he uses agrees. Each review stores the mode it was opened under
(`decision.review_mode`); a mark is held only while an open review on its page
is held. Every function here takes the caller's connection, so a release runs
inside the caller's own transaction.
"""

from datetime import UTC, datetime

from ream import events, folders
from ream.db import in_list

MODES = ("held", "live")
_KEY = "review_mode"


def get_mode(conn, person: str | None = None) -> str:
    """`person`'s remembered mode (the owner's when none is named: an agent opening a review
    asks for the owner's); `held` before they have ever chosen."""
    row = conn.execute(
        "select value from human_pref where person = %s and key = %s",
        (person or folders.his(), _KEY),
    ).fetchone()
    return row[0] if row is not None and row[0] in MODES else "held"


def set_mode(conn, mode: str, person: str | None = None) -> None:
    if mode not in MODES:
        raise ValueError(mode)
    conn.execute(
        "insert into human_pref (person, key, value) values (%s, %s, %s)"
        " on conflict (person, key) do update set value = excluded.value, updated_at = %s",
        (person or folders.his(), _KEY, mode, datetime.now(UTC)),
    )


def page_mode(conn, artifact_id: str, *, lock: bool = False) -> str | None:
    """`held` if ANY open review on the page is held, `live` if open reviews
    exist and none is held, None if the page has no open review.

    `lock` takes a share lock on the open review rows it reads, so a verdict's
    update of them waits for the caller's transaction to finish."""
    modes = [
        r[0]
        for r in conn.execute(
            "select coalesce(review_mode, 'live') from decision"  # noqa: S608 -- fixed strings
            " where artifact_id = %s and kind = 'review'"
            " and answer is null and closed_at is null"
            # In id order, as `decisions._advance_rounds` locks them, so a mark
            # and a republish on a page with two open reviews cannot deadlock.
            " order by id" + (conn.for_share() if lock else ""),
            (artifact_id,),
        ).fetchall()
    ]
    if not modes:
        return None
    return "held" if "held" in modes else "live"


def held_count(conn_or_db, artifact_id: str, person: str) -> int:
    """`person`'s own open held root marks on the page, for their review card. Takes a
    connection or a Database."""
    sql = (
        "select count(*) from comment where artifact_id = %s and held"
        " and thread_root is null and resolved_at is null"
        " and author_kind = 'human' and author = %s"
    )
    if hasattr(conn_or_db, "connect"):
        with conn_or_db.connect() as conn:
            return conn.execute(sql, (artifact_id, person)).fetchone()[0]
    return conn_or_db.execute(sql, (artifact_id, person)).fetchone()[0]


def release(conn, artifact_id: str, *, emit: bool, emissions: list) -> list[str]:
    """Make every held comment of the page visible to the agent; returns the ids.

    With `emit`, one `comment_added` event per released ROOT comment, built as
    `comments.add` builds it. Without it (a verdict, whose message carries the marks)
    the page's own agent gets none. Either way the agents that WATCH the page get one
    `watched_comment_added` per such comment (`watches.fan_out`, as a live comment gets
    it): a verdict is not sent to them. Runs in the caller's transaction. The page
    owner's `comment_added` is journalled and never fired (no nudge). The watchers'
    `Emission`s are appended to `emissions`, which the caller must `fire()` once its
    transaction has committed, as `comments.add` does for a live comment."""
    from ream import comments, watches

    released = conn.execute(
        "update comment set held = false where artifact_id = %s and held"
        " returning id, thread_root, kind, quote, body, author, created_at, resolved_at,"
        " author_kind, withdrawn_at, deleted_at, answer_to, answer",
        (artifact_id,),
    ).fetchall()
    if released:
        page_id, title, agent, page_session = conn.execute(
            "select id, title, agent, session from artifact where id = %s",
            (artifact_id,),
        ).fetchone()
        released_ids = {r[0] for r in released}
        # A reply under a root GitGuardian withdrew is hidden with it: no event.
        roots = [r[1] for r in released if r[1] is not None]
        withdrawn_roots = {
            r[0]
            for r in conn.execute(
                f"select id from comment where id in {in_list(roots)}"  # noqa: S608 -- placeholders only
                " and withdrawn_at is not null",
                tuple(roots),
            ).fetchall()
        }
        for (
            cid,
            root,
            kind,
            quote,
            body,
            author,
            _,
            resolved_at,
            author_kind,
            withdrawn_at,
            deleted_at,
            answer_to,
            letter,
        ) in sorted(released, key=lambda r: (r[6], r[0])):
            # A root gets an event unless it is resolved (the agent's list
            # hides resolved threads). A reply gets one only when its root was
            # not released with it -- the root's event covers a whole thread,
            # but a waiter never saw a thread that was already visible.
            if root is None and resolved_at is not None:
                continue
            if root is not None and root in released_ids:
                continue
            if root in withdrawn_roots:
                continue
            said = comments.answer_summary(
                conn, answer_to, letter, body
            ) or comments._event_summary(kind, quote, body)
            if emit:
                events.append(
                    conn,
                    artifact_id=artifact_id,
                    agent=agent,
                    actor=author,
                    kind="comment_added",
                    summary=said,
                    ref_id=cid,
                    note=comments._event_note(kind, body),
                    session=page_session,
                )
            # The page's watchers hear it as they would a live comment (the page's own
            # agent has the event above, or its verdict), unless it was withdrawn or deleted
            # meanwhile: nothing a reader can see is left to hear of. Written here, in the
            # caller's transaction; the caller fires the emissions after its commit.
            if withdrawn_at is not None or deleted_at is not None:
                continue
            emissions += watches.fan_out(
                conn,
                (page_id, title, agent),
                "watched_comment_added",
                actor=author,
                summary=said,
                ref_id=cid,
                note=body
                if author_kind == "human" and not comments.LABEL.get(kind)
                else "",
            )
    return [r[0] for r in released]


def approved_letter(conn, artifact_id: str, letter: str) -> str:
    """`a` (Approved) becomes `b` (Approved with notes) while an open held ROOT
    mark of his exists on the page; every other letter passes through. Call it
    inside the verdict's transaction, after locking the decision row."""
    if letter != "a":
        return letter
    held = conn.execute(
        "select 1 from comment where artifact_id = %s and held"
        " and author_kind = 'human' and thread_root is null and resolved_at is null"
        " limit 1",
        (artifact_id,),
    ).fetchone()
    return "b" if held is not None else letter


def set_review_mode(
    db, decision_id: str, mode: str, person: str | None = None
) -> tuple[str, int]:
    """`person`'s switch on an open review: remember `mode` for them, and on `live` release
    what is held, with events. Returns (artifact_id, released_count). Takes the
    decision row `for update`, the same lock a verdict takes, so a flip and a
    verdict serialise."""
    from ream import decisions, store

    emissions: list = []
    if mode not in MODES:
        raise ValueError(mode)
    with db.connect() as conn, conn.transaction():
        found = conn.execute(
            f"select {decisions._COLUMNS} from decision"  # noqa: S608 -- fixed constant
            " where decision.id = %s and decision.kind = 'review'" + conn.for_update(),
            (decision_id,),
        ).fetchone()
        if found is None:
            raise store.NotFound()
        if found[6] is not None or found[11] is not None:
            raise decisions._already(conn, found)
        artifact_id = found[1]
        conn.execute(
            "update decision set review_mode = %s where id = %s", (mode, decision_id)
        )
        set_mode(conn, mode, person)
        # Another open review on the page may still hold his marks.
        released = (
            release(conn, artifact_id, emit=True, emissions=emissions)
            if mode == "live" and page_mode(conn, artifact_id) != "held"
            else []
        )
    for emission in emissions:
        emission.fire()
    return artifact_id, len(released)
