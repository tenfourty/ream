"""The token a live page's runtime reads its database with (live pages slice 2;
docs/agent/specs/2026-12-21-live-pages-slice2-design.md, "The view token").

Minted only when the content origin spends a LIVE frame pass (not a changes view or an older
version) that carries a person, for a page with a declared database the person may read. A random
32-byte token, only its sha256 stored (the shape of `frame_pass`), twelve hours at most. `check`
runs on every `/_db/*` call and works the level out again, so losing read, binning the page or
removing the declaration stops the token at its next call; every failure is the one answer
`None`, so a token cannot be used to learn why or which ids exist."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ream import access, dbrules, frame_pass, pagedb, settings
from ream.db import Database

LIFETIME_SECONDS = 12 * 3600

# A spent or expired row stays this long before `mint_from_pass` sweeps it, as `frame_pass` does.
_KEEP_SECONDS = 3600


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Minted:
    token: str
    level: str
    expires_in: int
    write: bool = False  # whether any rule's write is met by this person (`canEdit`)


@dataclass(frozen=True)
class Viewer:
    artifact_id: str
    person: str
    level: str
    rules: tuple[dbrules.Rule, ...]
    rules_version: int  # of these rules, read on the same connection


def _level(
    conn, person: str, artifact_id: str
) -> tuple[str, tuple[dbrules.Rule, ...], int] | None:
    """The person's level on the page, the rules in force and their version, or None: no such
    page, a page in the trash, no declaration, or a person who may not read it. The owner reads
    everything."""
    row = conn.execute(
        "select deleted_at from artifact where id = %s", (artifact_id,)
    ).fetchone()
    if row is None or row[0] is not None:
        return None
    # the version first: a declaration changing between the two reads leaves an OLD version with
    # new rules, which the next poll's comparison turns into one spurious reset, never a miss
    version = pagedb.rules_version(conn, artifact_id)
    rules = pagedb.rules_in_force(conn, artifact_id)
    if rules is None:
        return None
    is_owner = person == settings.owner_id()
    if is_owner:
        return dbrules.person_level(True, read=True), rules, version
    if access.person_may_read(conn, person, artifact_id):
        return dbrules.person_level(False, read=True), rules, version
    return None


def write_possible(person: str, rules: tuple[dbrules.Rule, ...]) -> bool:
    """Whether the person's write from the page (the gallery relay's level: `admin` for the
    owner, `interact` for another reader, `self_id` the person) meets any rule's write."""
    level = dbrules.person_level(person == settings.owner_id())
    return dbrules.may_write_somewhere(rules, dbrules.Caller(level, self_id=person))


def mint_from_pass(db: Database, spent: frame_pass.Spent | None) -> Minted | None:
    """A token for the person a spent LIVE pass was minted for, or None."""
    if (
        spent is None
        or spent.version is not None
        or spent.changes_from is not None
        or not spent.person
    ):
        return None
    now = datetime.now(UTC)
    with db.connect() as conn, conn.transaction():
        # a person who signed out after the pass was minted gets no token (the check holds the
        # person's row lock until this insert commits, so a sign-out's revoke then finds it)
        if spent.created_at is not None and frame_pass.signed_out_since(
            conn, spent.person, spent.created_at
        ):
            return None
        found = _level(conn, spent.person, spent.artifact_id)
        if found is None:
            return None
        token = secrets.token_urlsafe(32)
        conn.execute(
            "delete from view_token where expires_at < %s",
            (now - timedelta(seconds=_KEEP_SECONDS),),
        )
        conn.execute(
            "insert into view_token"
            " (token_sha256, artifact_id, person, level, expires_at, created_at)"
            " values (%s, %s, %s, %s, %s, %s)",
            (
                _hash(token),
                spent.artifact_id,
                spent.person,
                found[0],
                now + timedelta(seconds=LIFETIME_SECONDS),
                now,
            ),
        )
    return Minted(
        token, found[0], LIFETIME_SECONDS, write_possible(spent.person, found[1])
    )


def check(db: Database, token: str, artifact_id: str) -> Viewer | None:
    """The viewer a token stands for on THIS page right now, or None for every failure (unknown,
    for another page, expired, revoked, lost read, page binned, declaration removed)."""
    if not token or len(token) > 128:
        return None
    now = datetime.now(UTC)
    with db.connect() as conn:
        row = conn.execute(
            "select person from view_token"
            " where token_sha256 = %s and artifact_id = %s"
            " and revoked_at is null and expires_at > %s",
            (_hash(token), artifact_id, now),
        ).fetchone()
        if row is None:
            return None
        found = _level(conn, row[0], artifact_id)
    if found is None:
        return None
    return Viewer(artifact_id, row[0], found[0], found[1], found[2])


def revoke_person(db: Database, person: str) -> int:
    """Revoke every live token of `person` (sign-out); the number revoked."""
    with db.connect() as conn:
        return conn.execute(
            "update view_token set revoked_at = %s where person = %s and revoked_at is null",
            (datetime.now(UTC), person),
        ).rowcount
