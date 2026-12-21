"""Passes that let a browser read one page body, once, within minutes.

homelab-ij8.101. The gallery sits behind Jeremy's login; the page bodies sit on
their own origins (`<id>.<content domain>`) precisely so that an agent's page
can never touch that login. So the login cannot follow a page into its frame --
it is carried there instead by one of these, minted by the gallery each time it
shows the page and spent by the content origin on the first framed load.

WHY SINGLE USE AND NOT A COOKIE AFTER IT (claude.ai trades its pass for a
partitioned cookie): a cookie set inside a frame whose top page is another site
is a third-party cookie, and Safari -- Jeremy's phone -- is the browser most
likely to drop it. A pass that serves the body directly on its one use needs no
cookie in any browser. The price is that a frame which asks again (a reload
that restores the frame's last URL, which Firefox does and Chrome does on
back/forward) presents a spent pass. That case is answered with a small page
that asks the gallery for a fresh pass (`content.expired_page`, and the
`artifact-expired` handler in gallery.js) rather than with a dead frame.

WHY THIS LIFETIME: long enough for a phone on a poor connection to get from the
gallery's HTML to the frame's request; short enough that a pass copied out of a
page source is worthless by the time anyone could use it. Spent or not, it is
refused after this.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from ream.db import Database

LIFETIME_SECONDS = 120

# How long a spent or expired row is kept before `mint` sweeps it: long enough
# that a support question ("why did that frame say expired?") can still be
# answered from the table, short enough that the table never grows.
_KEEP_SECONDS = 3600


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Spent:
    artifact_id: str
    version: int | None
    # The base version of a changes view (page review step 4): the frame shows
    # the page marked up against it. None for the plain page.
    changes_from: int | None = None
    # Who the gallery minted it for (None: a pass made before people, or for no one). The content
    # app reads that person's page-theme choice from it, so no cookie is needed on its origin.
    person: str | None = None
    # When the gallery minted it: a person who signed out after this may not use it (`spend`,
    # `viewtoken.mint_from_pass`).
    created_at: datetime | None = None
    # The link a pass was minted for (live pages slice 4): `share:<sha256>` or `link:<id>`, with no
    # person. `viewtoken.mint_from_link_pass` reads it.
    link_ref: str | None = None


class SignedOut(HTTPException):
    """The session the request came in on ended (sign-out, expiry) before the pass was minted:
    a 401 to whoever asked."""

    def __init__(self) -> None:
        super().__init__(401, "signed out")


def signed_out_since(conn, person: str, since: datetime) -> bool:
    """True when `person` signed out after `since`. The no-op update takes the person's row lock
    (it is how a sign-out's own write waits for the caller's transaction, on Postgres and on
    SQLite alike), so inside the caller's transaction a sign-out is either seen here or runs
    after the caller's insert has committed, and its later sweeps find the row."""
    row = conn.execute(
        "update person set signed_out_at = signed_out_at where id = %s"
        " returning (signed_out_at >= %s)",
        (person, since),
    ).fetchone()
    return bool(row and row[0])


def mint(
    db: Database,
    artifact_id: str,
    version: int | None = None,
    changes_from: int | None = None,
    person: str | None = None,
    session: str | None = None,
    link_ref: str | None = None,
) -> str:
    """A fresh pass for one page (the live one when `version` is None). The
    plaintext is returned once and never stored. `changes_from` makes it a pass
    for the changes view: the page marked up against that earlier version.
    `person` is who the gallery minted it for (people design, slice 2); the spend is by the
    pass alone, and the content app reads the person's page theme (`pagetheme`) from it.
    `session` is the hash of the session the request came in on (`people.Person.session`): in
    the same transaction as the insert the session must still be live, else `SignedOut` and
    nothing is stored (a sign-out between resolving the person and this insert). `link_ref` makes
    it a link's pass (`/l/{id}/pass` only): it has no person, and `ValueError` when given with
    `person`, `version` or `changes_from`."""
    if link_ref is not None and (
        person is not None or version is not None or changes_from is not None
    ):
        raise ValueError("a link pass has no person, version or changes_from")
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    with db.connect() as conn, conn.transaction():
        if session is not None and not _hold_live_session(conn, session, now):
            raise SignedOut()
        conn.execute(
            "delete from frame_pass where expires_at < %s",
            (now - timedelta(seconds=_KEEP_SECONDS),),
        )
        conn.execute(
            "insert into frame_pass"
            " (token_sha256, artifact_id, version, changes_from, person, expires_at, created_at,"
            " link_ref) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                _hash(token),
                artifact_id,
                version,
                changes_from,
                person,
                now + timedelta(seconds=LIFETIME_SECONDS),
                now,
                link_ref,
            ),
        )
    return token


def _hold_live_session(conn, session: str, now: datetime) -> bool:
    """Lock the session's row (a no-op write: sign-out's delete waits for our commit) and say
    whether it is still there and unexpired."""
    row = conn.execute(
        "update person_session set last_seen_at = last_seen_at"
        " where token_sha256 = %s and expires_at > %s returning 1",
        (session, now),
    ).fetchone()
    return row is not None


def spend(db: Database, token: str, artifact_id: str) -> Spent | None:
    """Use the pass, if it is unused, unexpired, and for THIS page. One
    statement, so two requests racing with the same pass cannot both win.

    A pass for another page is refused and NOT spent: presenting it on the
    wrong host must not burn it for the right one. It is also indistinguishable
    from an unknown pass, so a pass cannot be used to learn which ids exist."""
    if not token or len(token) > 128:
        return None
    now = datetime.now(UTC)
    with db.connect() as conn:
        row = conn.execute(
            "update frame_pass set used_at = %s"
            " where token_sha256 = %s and artifact_id = %s"
            " and used_at is null and expires_at > %s"
            # a person who signed out after the pass was minted cannot use it, in this statement
            " and not exists (select 1 from person p where p.id = frame_pass.person"
            " and p.signed_out_at >= frame_pass.created_at)"
            " returning artifact_id, version, changes_from, person, created_at, link_ref",
            (now, _hash(token), artifact_id, now),
        ).fetchone()
    return (
        Spent(
            artifact_id=row[0],
            version=row[1],
            changes_from=row[2],
            person=row[3],
            created_at=row[4],
            link_ref=row[5],
        )
        if row
        else None
    )


def expire_person(db: Database, person: str) -> int:
    """Spend every unspent pass minted for `person` (sign-out): a pass minted before it can
    neither frame a page nor mint a view token afterwards. The number expired."""
    with db.connect() as conn:
        return conn.execute(
            "update frame_pass set used_at = %s where person = %s and used_at is null",
            (datetime.now(UTC), person),
        ).rowcount
