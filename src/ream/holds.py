"""Hold or live: whether a person's marks on a page under review reach the agent
as they make them (`live`) or wait for the verdict (`held`).

Held marks are sent by the person who wrote them and nobody else: with their verdict, by
their switch to live, or on their own (`send`, for a person whose review it is not, or whose
marks were still held when somebody else ended it). When nobody ends the review by hand (the
agent closes it, the page is archived), the marks of the person it was for are sent.

The mode is a server-side preference (`human_pref`, one per person), never a cookie, so every
device he uses agrees. Each review stores the mode it was opened under
(`decision.review_mode`); a mark is held only while an open review on its page
is held. Every function here takes the caller's connection, so a release runs
inside the caller's own transaction.
"""

from datetime import UTC, datetime

from ream import agents, events, folders
from ream.db import in_list

MODES = ("held", "live")

# A comment its writer deleted before it was sent was never said: it is not counted and does not
# go. Only the start of a thread that still has a reply in it goes with that reply, without its
# words, since nobody could open or answer the reply without it.
_SAID = (
    "(comment.deleted_at is null or exists (select 1 from comment as live"
    " where live.thread_root = comment.id and live.deleted_at is null"
    " and live.withdrawn_at is null))"
)
# What the person's verdict will send: an open mark, or the new text of a comment they edited.
_WAITS = (
    "author_kind = 'human' and ((held and thread_root is null and resolved_at is null"
    f" and {_SAID}) or (edit_held is not null and deleted_at is null and withdrawn_at is null))"
)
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
    """`person`'s own open held root marks on the page, and their edits that wait, for their
    review card. Takes a connection or a Database."""
    sql = f"select count(*) from comment where artifact_id = %s and {_WAITS} and author = %s"  # noqa: S608 -- fixed constant
    if hasattr(conn_or_db, "connect"):
        with conn_or_db.connect() as conn:
            return conn.execute(sql, (artifact_id, person)).fetchone()[0]
    return conn_or_db.execute(sql, (artifact_id, person)).fetchone()[0]


def review_person(conn, artifact_id: str, addressed_to: str | None) -> str:
    """Whom a review on this page is for: the person it is addressed to, else the page's owner."""
    if addressed_to is not None:
        return addressed_to
    row = conn.execute(
        "select agent from artifact where id = %s", (artifact_id,)
    ).fetchone()
    return agents.page_owners(conn, row[0])[0]


def why_unsent(conn, artifact_id: str, person: str) -> str:
    """Why `person`'s held comments on this page will not go by themselves, or "" when they go
    with the person's own verdict. `ended`: no review is open any more; `live`: the open review
    sends as people write, and these are from before; `theirs`: the review is somebody else's,
    whose verdict sends only that person's."""
    mode = page_mode(conn, artifact_id)
    if mode != "held":
        return "ended" if mode is None else "live"
    for (addressed_to,) in conn.execute(
        "select addressed_to from decision where artifact_id = %s and kind = 'review'"
        " and answer is null and closed_at is null and review_mode = 'held'",
        (artifact_id,),
    ).fetchall():
        if review_person(conn, artifact_id, addressed_to) == person:
            return ""
    return "theirs"


def send(db, artifact_id: str, person: str, *, person_id: str | None = None) -> int:
    """`person` sends what they hold on this page, now; returns how many comments went. There is
    no agent's twin: an agent never learns of an unsent comment, so it has none to send.
    `person_id` as in `release`."""
    emissions: list = []
    with db.connect() as conn, conn.transaction():
        sent = release(
            conn,
            artifact_id,
            person,
            emit=True,
            emissions=emissions,
            person_id=person_id,
        )
    for emission in emissions:
        emission.fire()
    return len(sent)


def _settle_answers(conn, artifact_id: str, person: str) -> None:
    """Before `person`'s held replies are sent: one that answers a question somebody else ended
    first, that is put to somebody else, or that the agent took back, becomes a remark with the letter in its words. An answer is
    final, and the first one SENT is the answer. The thread is locked as `comments.add` locks it,
    so two people sending at once take turns."""
    from ream import comments

    mine = conn.execute(
        "select id, thread_root, answer_to, answer, body from comment"
        " where artifact_id = %s and held and author_kind = 'human' and author = %s"
        " and answer_to is not null and deleted_at is null and withdrawn_at is null"
        " order by created_at, id",
        (artifact_id, person),
    ).fetchall()
    writer: dict[str, str] = {}
    for root in sorted({r[1] for r in mine}):
        writer[root] = conn.execute(
            "select author from comment where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
            (root,),
        ).fetchone()[0]
    answered: set[str] = set()
    for cid, root, question, letter, body in mine:
        waiting = comments.open_question(conn, root, unsent_of=None)
        first = question not in answered and waiting is not None
        # Options stand only under a person's comment, so its writer is who was asked.
        if first and waiting[0] == question and writer[root] == person:
            answered.add(question)
            continue
        said = f"({letter}) {body}".strip() if letter else body
        conn.execute(
            "update comment set answer = null, answer_to = null, body = %s where id = %s",
            (said, cid),
        )


def release(
    conn,
    artifact_id: str,
    person: str,
    *,
    emit: bool,
    emissions: list,
    person_id: str | None = None,
) -> list[str]:
    """Make `person`'s held comments on the page visible to the agent; returns the ids. None
    that they deleted (`_SAID`), and nobody else's: those stay their writer's, unsent (`why_unsent`).

    With `emit`, one `comment_added` event per released ROOT comment, built as
    `comments.add` builds it, and the outbox sinks also get one for each reply sent with its
    root: they have no journal to read the thread from. Without it (a verdict, whose message
    carries the marks) the page's own agent gets none. Either way the agents that WATCH the page get one
    `watched_comment_added` per such comment (`watches.fan_out`, as a live comment gets
    it): a verdict is not sent to them. Runs in the caller's transaction. The
    `Emission`s, the page's agent's and the watchers', are appended to `emissions`, which the caller must `fire()` once its
    transaction has committed, as `comments.add` does for a live comment. `person_id` is who was
    signed in for this request (`people.verified_id`), None when an agent ends the review: the
    events name them only when the comments are their own."""
    from ream import comments, watches

    _settle_answers(conn, artifact_id, person)
    released = conn.execute(
        "update comment set held = false where artifact_id = %s and held"  # noqa: S608 -- fixed constant
        f" and author_kind = 'human' and author = %s and {_SAID}"
        " returning id, thread_root, kind, quote, body, author, created_at, resolved_at,"
        " author_kind, withdrawn_at, deleted_at, answer_to, answer, anchor",
        (artifact_id, person),
    ).fetchall()
    if released:
        page_id, title, agent, page_session = conn.execute(
            "select id, title, agent, session from artifact where id = %s",
            (artifact_id,),
        ).fetchone()
        # A deleted root tells nobody anything; the replies that took it along speak for
        # themselves.
        released_ids = {r[0] for r in released if r[10] is None}
        resolved_roots = {r[0] for r in released if r[7] is not None and r[10] is None}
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
            anchor,
        ) in sorted(released, key=lambda r: (r[6], r[0])):
            # Nothing a reader can see is left to hear of.
            if withdrawn_at is not None:
                continue
            # A root gets an event unless it is resolved (the agent's list
            # hides resolved threads). A reply gets one only when its root was
            # not released with it -- the root's event covers a whole thread,
            # but a waiter never saw a thread that was already visible. A sink
            # has only what it is sent, so it is given that reply too.
            if root is None and (resolved_at is not None or deleted_at is not None):
                continue
            if root in withdrawn_roots or root in resolved_roots:
                continue
            with_root = root is not None and root in released_ids
            if with_root and (deleted_at is not None or not emit):
                continue
            said = comments.answer_summary(
                conn, answer_to, letter, body
            ) or comments._event_summary(kind, quote, body)
            if emit:
                chosen = {"answer_to": answer_to, "answer": letter} if letter else {}
                emission = events.emit(
                    conn,
                    events.Event(
                        kind="comment_added",
                        artifact_id=artifact_id,
                        agent=agent,
                        actor=author,
                        ref_id=cid,
                        session=page_session,
                        **comments._event_words(
                            said,
                            comments._event_note(kind, body),
                            author_kind=author_kind,
                            anchor=anchor,
                            quote=quote,
                            thread_root=root,
                            person_id=person_id if person_id == author else None,
                            data={"title": title, "nudge_note": "", **chosen},
                        ),
                    ),
                    journal=not with_root,
                )
                if with_root:
                    continue  # one nudge and one word to the watchers for a thread
                emissions.append(emission)
            # The page's watchers hear it as they would a live comment (the page's own
            # agent has the event above, or its verdict). Written here, in the caller's
            # transaction; the caller fires the emissions after its commit.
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
    # The page's own agent finds an edit in the journal, as it does a held comment.
    edited = comments.send_edits(conn, artifact_id, person, person_id=person_id)
    emissions += [e for e in edited if e.event.kind != "comment_edited"]
    sent = [r[0] for r in released if r[10] is None]
    return sent + sorted({e.event.ref_id for e in edited} - set(sent))


def approved_letter(conn, artifact_id: str, letter: str, person: str) -> str:
    """`a` (Approved) becomes `b` (Approved with notes) while an open held ROOT mark or a waiting
    edit of `person`, whose verdict it is, exists on the page; every other letter passes through. Call it
    inside the verdict's transaction, after locking the decision row."""
    if letter != "a":
        return letter
    held = conn.execute(
        f"select 1 from comment where artifact_id = %s and {_WAITS} and author = %s limit 1",  # noqa: S608 -- fixed constant
        (artifact_id, person),
    ).fetchone()
    return "b" if held is not None else letter


def set_review_mode(
    db,
    decision_id: str,
    mode: str,
    person: str | None = None,
    *,
    person_id: str | None = None,
) -> tuple[str, int]:
    """`person`'s switch on an open review: remember `mode` for them, and on `live` release
    what they hold, with events. Returns (artifact_id, released_count). Takes the
    decision row `for update`, the same lock a verdict takes, so a flip and a
    verdict serialise. `person_id` as in `release`."""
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
        # Another open review on the page may still hold them.
        released = (
            release(
                conn,
                artifact_id,
                person or folders.his(),
                emit=True,
                emissions=emissions,
                person_id=person_id,
            )
            if mode == "live" and page_mode(conn, artifact_id) != "held"
            else []
        )
    for emission in emissions:
        emission.fire()
    return artifact_id, len(released)
