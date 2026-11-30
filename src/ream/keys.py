from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ream import settings

if TYPE_CHECKING:  # annotations only: `artifacts-admin new-key` runs without psycopg
    from ream.db import Database

# A rotating key is swapped once it is this old (by the tools), and refused
# once it is this much older without having been (homelab-ij8.34).
ROTATE_AFTER = timedelta(days=7)
ROTATING_MAX_AGE = timedelta(days=14)

# What an agent may be called: `artifacts-admin` checks every name it is typed
# against this, and so does a rename.
AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

# Names no agent may take: the gallery stores the reader's own comments, pictures
# and answers under the owner id (`settings.owner_id`), so an agent called that would
# read as the owner's work. The pattern forces lower case, so no case variants arise.
RESERVED_REASON = "reserved: it is the reader's own name"


def reserved_agent_names() -> frozenset[str]:
    """The names no agent may take: the configured owner id, read when asked."""
    return frozenset({settings.current().owner_id})


def is_reserved_agent_name(name: str) -> bool:
    """Whether `name` is one no agent may be minted, connected or renamed to."""
    return name in reserved_agent_names()


# One lock for every step that gives an agent a name: a key made for a new name
# (`register`, `connect.collect`), a rename or alias release (`rename`), and a
# person-and-app agent's first consent (`mcp_apps.agent_for`). Each takes it first
# in its transaction, before any row lock, so two of them never wait on each other
# in opposite orders. Distinct from db's and owner's fixed keys and from the hashed
# keys of idempotency and image_store (spread over the whole bigint range).
NAME_LOCK_KEY = 0x72656E61_6D650001  # "rename" + 1: the lock a rename always took

APP_AGENT_REASON = "it is a person-and-app agent's (an MCP app's) name"
PERSON_REASON = "it is a person's id"


class NameHeld(Exception):
    """A key may not be made under this name: the words say why."""


def person_holds(conn, name: str) -> bool:
    """Whether `name` is a person's id (a row of `person`): no agent may take it. Call inside a
    transaction that holds the name lock."""
    return (
        conn.execute("select 1 from person where id = %s", (name,)).fetchone()
        is not None
    )


def refuse_app_agent_name(conn, agent: str) -> None:
    """Take the name lock and refuse `agent` when a person-and-app agent or a person holds it, so
    no key publishes under (and shares the pages of) an MCP app's agent. Call inside
    the transaction that inserts the key, before it takes any row lock."""
    conn.advisory_lock(NAME_LOCK_KEY)
    held = conn.execute("select 1 from mcp_agent where agent = %s", (agent,)).fetchone()
    if held is not None:
        raise NameHeld(f"no key may be made for {agent!r}: {APP_AGENT_REASON}")
    if person_holds(conn, agent):
        raise NameHeld(f"no key may be made for {agent!r}: {PERSON_REASON}")


@dataclass(frozen=True)
class AgentKey:
    id: str
    agent: str
    created_at: datetime | None = None
    rotating: bool = False


@dataclass(frozen=True)
class KeyRow:
    id: str
    agent: str
    created_at: datetime
    revoked_at: datetime | None
    revoked_by: str | None = None
    revoked_reason: str | None = None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def register(db: Database, agent: str, token_sha256: str) -> str:
    """Insert a key from an already-hashed token. Returns the new key_id.
    Never sees, and never could see, the plaintext token: `artifacts-admin
    new-key` generates it on the machine that will use it and hashes it
    there, so only `token_sha256` ever reaches this function or the
    database. Raises `NameHeld` for a name a person-and-app agent holds."""
    key_id = secrets.token_hex(8)
    with db.connect() as conn, conn.transaction():
        refuse_app_agent_name(conn, agent)
        conn.execute(
            "insert into agent_key (id, agent, token_sha256) values (%s, %s, %s)",
            (key_id, agent, token_sha256),
        )
    return key_id


def mint(db: Database, agent: str) -> tuple[str, str]:
    """Mint a new bearer token for `agent`. Returns (token, key_id); only the
    token's hash is ever persisted — the plaintext is returned once and not kept."""
    token = "art_" + secrets.token_urlsafe(32)
    key_id = register(db, agent, _hash(token))
    return token, key_id


def verify(db: Database, token: str) -> AgentKey | None:
    """Look up the agent owning `token`, or None if it's malformed, unknown or revoked."""
    if not token.startswith("art_"):
        return None
    with db.connect() as conn:
        row = conn.execute(
            "select id, agent, created_at, rotating from agent_key"
            " where token_sha256 = %s and revoked_at is null",
            (_hash(token),),
        ).fetchone()
    if row is None:
        return None
    key = AgentKey(id=row[0], agent=row[1], created_at=row[2], rotating=row[3])
    if key.rotating and datetime.now(UTC) - key.created_at > ROTATING_MAX_AGE:
        return None
    return key


def refusal_reason(db: Database, token: str) -> str:
    """Why a key that did NOT verify was refused, in words for its holder. Only
    ever shown to whoever presented that exact key, so saying it existed tells
    them nothing they did not already hold (homelab-ij8.34)."""
    if not token.startswith("art_"):
        return "unknown or revoked key"
    with db.connect() as conn:
        row = conn.execute(
            "select revoked_at, revoked_reason, rotating, created_at from agent_key"
            " where token_sha256 = %s",
            (_hash(token),),
        ).fetchone()
    if row is None:
        return "unknown or revoked key"
    revoked_at, reason, rotating, created_at = row
    if revoked_at is not None and reason == "replaced":
        return (
            "this key was replaced by a newer one. If this machine did not replace "
            "it, someone else has held its key: tell "
            + settings.current().owner_name
            + ", and connect again with artifacts-connect"
        )
    if revoked_at is not None and reason == "moved":
        return (
            "this agent moved to a new machine and this key was retired when the new "
            "one was first used. If this is the machine that moved, connect again "
            "with artifacts-connect"
        )
    if (
        revoked_at is None
        and rotating
        and datetime.now(UTC) - created_at > ROTATING_MAX_AGE
    ):
        return (
            "this key expired: machine keys replace themselves weekly and this one "
            "was not replaced in two weeks. Connect again with artifacts-connect"
        )
    if revoked_at is not None and reason == "folded":
        return (
            "this key was retired when its agent was folded into another. If this "
            "machine still needs to publish, connect again with artifacts-connect"
        )
    if revoked_at is not None and reason and reason != "superseded":
        # Only this key's own record, said to whoever holds this exact key.
        return f"this key was revoked: {reason}"
    return "unknown or revoked key"


def first_use(db: Database, key: AgentKey) -> None:
    """The first time a rotated or moved key is used, the keys it supersedes die. Until
    then both work, so a rotate whose response was lost cannot lock a machine out, and
    an agent's old machine is not cut off before the new one is proven; after it, a copy
    of an old key is worthless.

    Two things die: the key this one `replaces` (a rotation), and every key marked
    `retire_after` this one (a move to a new machine, `connect.collect`). One
    transaction, and the `first_used_at is null` guard makes a second call a no-op, so
    it is atomic and idempotent."""
    if not key.rotating:
        return
    now = datetime.now(UTC)
    with db.connect() as conn, conn.transaction():
        row = conn.execute(
            "update agent_key set first_used_at = %s"
            " where id = %s and first_used_at is null returning replaces",
            (now, key.id),
        ).fetchone()
        if row is None:
            return
        if row[0]:
            revoke_in(
                conn, row[0], actor=key.agent, reason="replaced", now=now, event=False
            )
        retired = conn.execute(
            "select id from agent_key where retire_after = %s and revoked_at is null",
            (key.id,),
        ).fetchall()
        for (old_id,) in retired:
            revoke_in(conn, old_id, actor=key.agent, reason="moved", now=now)
        if retired:
            note_on_latest_page(
                conn,
                key.agent,
                kind="agent_keys_retired",
                summary=f"{len(retired)} earlier key(s) retired: the new machine's key was first used",
                ref_id=key.id,
            )


def note_on_latest_page(
    conn,
    agent: str,
    *,
    kind: str,
    summary: str,
    ref_id: str | None,
    actor: str | None = None,
) -> None:
    """Write an agent-level event, on the agent's most recently changed live page (an
    event row belongs to a page). Nothing when the agent has no page. Inside the
    caller's transaction."""
    from ream import events

    page = conn.execute(
        "select id from artifact where agent = %s and deleted_at is null"
        " order by updated_at desc limit 1",
        (agent,),
    ).fetchone()
    if page is not None:
        events.append(
            conn,
            artifact_id=page[0],
            agent=agent,
            actor=actor or agent,
            kind=kind,
            summary=summary,
            ref_id=ref_id,
        )


class NotRotating(Exception):
    """A house seat's key: vaulted and encrypted at rest, not swapped by tools."""


def rotate(db: Database, key: AgentKey) -> tuple[str, str]:
    """Mint this key's successor: same machine, same name. Returns (token,
    key_id); the plaintext is returned once. A pending successor from an earlier
    rotate that was never used is revoked, so there is only ever one."""
    if not key.rotating:
        raise NotRotating()
    token = "art_" + secrets.token_urlsafe(32)
    key_id = secrets.token_hex(8)
    with db.connect() as conn, conn.transaction():
        now = datetime.now(UTC)
        pending = conn.execute(
            "select id from agent_key"
            " where replaces = %s and first_used_at is null and revoked_at is null",
            (key.id,),
        ).fetchall()
        for (pending_id,) in pending:
            revoke_in(
                conn,
                pending_id,
                actor=key.agent,
                reason="superseded",
                now=now,
                event=False,
            )
        conn.execute(
            "insert into agent_key"
            " (id, agent, token_sha256, rotating, replaces, label, retire_after)"
            " select %s, agent, %s, true, id, label, retire_after from agent_key"
            " where id = %s",
            (key_id, _hash(token), key.id),
        )
    return token, key_id


_REVOKE_LOCK_TRIES = 5


def revoke_in(
    conn,
    key_id: str,
    *,
    actor: str,
    reason: str,
    now: datetime,
    event: bool = True,
) -> int:
    """Revoke one live key on `conn`, inside the caller's transaction, recording WHO
    (`revoked_by`) and WHY (`revoked_reason`) and writing an `agent_key_revoked` event on the
    agent's latest page. Returns the rows changed: 0 for an unknown or already revoked key
    -- `revoked_at is null` in the WHERE clause leaves an earlier revocation untouched --
    and no event then. Every path that revokes a key by hand goes through here, so none
    can skip the record (runcove-5t3oj.110). The key row always records who, why and when;
    the event goes on the agent's latest live page and is skipped when the agent has none, or
    with `event=False` (routine rotation, which would only be noise to sinks)."""
    reason = " ".join(reason.split())[:200] or "revoked"
    # Every live key of the agent is locked before this one is revoked, so two revocations of a
    # shared agent's last two keys at once (no `agent_person` row to serialise them) cannot each
    # see the other's key as live and leave `page_reader` rows behind (Postgres, read committed):
    # the second waits, then re-reads. `set_readers` locks the same rows before it grants. SQLite's
    # write lock already serialises both. A concurrent rename can re-point the keys between the
    # read of the name and the lock (the lock then takes nothing), so the key's agent is read
    # again once the lock is held and, if it moved and the key is still live, locked again under
    # the new name, up to `_REVOKE_LOCK_TRIES` times.
    owner_agent = conn.execute(
        "select agent from agent_key where id = %s", (key_id,)
    ).fetchone()
    if owner_agent is not None:
        locked = owner_agent[0]
        for _ in range(_REVOKE_LOCK_TRIES):
            conn.execute(
                "select 1 from agent_key"  # noqa: S608 -- clause from the db layer, no caller input
                " where agent = %s and revoked_at is null order by id"
                + conn.for_update(),
                (locked,),
            ).fetchall()
            again = conn.execute(
                "select agent, revoked_at from agent_key where id = %s", (key_id,)
            ).fetchone()
            if again is None or again[1] is not None or again[0] == locked:
                break
            locked = again[0]
        else:
            raise RuntimeError(
                f"key {key_id} kept changing agent while its keys were being locked"
            )
    row = conn.execute(
        "update agent_key set revoked_at = %s, revoked_reason = %s, revoked_by = %s"
        " where id = %s and revoked_at is null returning agent",
        (now, reason, actor, key_id),
    ).fetchone()
    if row is None:
        return 0
    # A move this key started and nobody has collected dies with it.
    conn.execute(
        "update connect_request set denied_at = %s where origin_key = %s"
        " and move = 'self' and delivered_at is null and denied_at is null",
        (now, key_id),
    )
    # A machine with no live key left is retired: its personal mark goes with it, so a new
    # machine connected under the name starts shared (a moved or rotated agent keeps a live key,
    # the new one is inserted before the old retires, so it never gets here). The mark is locked
    # first, so two revocations of an agent's last two keys at once cannot both see the other's
    # key as live and leave the mark behind (Postgres, read committed): the second re-reads.
    conn.execute(
        "select 1 from agent_person"  # noqa: S608 -- clause from the db layer, no caller input
        " where agent = %s" + conn.for_update(),
        (row[0],),
    ).fetchone()
    if not conn.execute(
        "select 1 from agent_key where agent = %s and revoked_at is null limit 1",
        (row[0],),
    ).fetchone():
        conn.execute("delete from agent_person where agent = %s", (row[0],))
        # ... and so are the pages it was named a reader of: a name is no grant once no key holds it,
        # and a new machine connected under it must not inherit the old one's reading.
        conn.execute("delete from page_reader where agent = %s", (row[0],))
    if not event:
        return 1
    note_on_latest_page(
        conn,
        row[0],
        kind="agent_key_revoked",
        summary=f"key {key_id} revoked by {actor}: {reason}",
        ref_id=key_id,
        actor=actor,
    )
    return 1


def revoke(
    db: Database,
    key_id: str,
    *,
    actor: str,
    reason: str = "revoked by an administrator",
) -> int:
    """Returns the number of rows changed: 0 for an unknown id, or for one
    already revoked, so callers can tell "revoked" from "nothing to do".
    `actor` is who did it (`admin`, the owner's id, ...), never defaulted."""
    with db.connect() as conn, conn.transaction():
        return revoke_in(
            conn, key_id, actor=actor, reason=reason, now=datetime.now(UTC)
        )


def agent_of(db: Database, key_id: str) -> str | None:
    """The agent name owning `key_id`, whether or not it's revoked, or None
    if no such key exists -- so `revoke-key` can report which agent it just
    revoked without `revoke` itself returning anything but a row count."""
    with db.connect() as conn:
        row = conn.execute(
            "select agent from agent_key where id = %s", (key_id,)
        ).fetchone()
    return row[0] if row else None


def list_keys(db: Database) -> list[KeyRow]:
    """Every key's id, agent, and timestamps — never `token_sha256`."""
    with db.connect() as conn:
        rows = conn.execute(
            "select id, agent, created_at, revoked_at, revoked_by, revoked_reason"
            " from agent_key order by created_at"
        ).fetchall()
    return [KeyRow(*row) for row in rows]


def touch(db: Database, key_id: str) -> None:
    """Record that a key was just used -- at most once every five minutes, so a
    busy agent costs an update that matches nothing, not a write per request
    (homelab-ij8.103)."""
    now = datetime.now(UTC)
    with db.connect() as conn:
        conn.execute(
            "update agent_key set last_used_at = %s where id = %s"
            " and (last_used_at is null or last_used_at < %s)",
            (now, key_id, now - timedelta(minutes=5)),
        )


@dataclass(frozen=True)
class Machine:
    id: str
    agent: str
    label: str | None
    created_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    pages: int
    sessions: list[str]
    rotating: bool = False

    @property
    def name(self) -> str:
        return self.label or self.agent


def machines(db: Database) -> list[Machine]:
    """Every key, as the machines page shows it: working ones first, newest
    first. Never the token or its hash."""
    with db.connect() as conn:
        rows = conn.execute(
            "select k.id, k.agent, k.label, k.created_at, k.revoked_at, k.last_used_at,"
            " (select count(*) from artifact a where a.agent = k.agent"
            "   and a.deleted_at is null),"
            " k.rotating"
            " from agent_key k"
            # A key retired by its own weekly swap is not a revocation, and
            # listing one per week per machine would bury the real ones.
            " where coalesce(k.revoked_reason, '') not in ('replaced', 'superseded')"
            " order by k.revoked_at is not null, k.created_at desc"
        ).fetchall()
        # Each working machine's five most recent sessions, in ONE query for all of
        # them (it was one per agent; with a couple of dozen machines that was the
        # page's slowness). row_number() over a grouped aggregate reads the same on
        # Postgres and SQLite. A revoked key's sessions are never shown, so they are
        # not read.
        agents = sorted({row[1] for row in rows if row[4] is None})
        sessions: dict[str, list[str]] = {}
        if agents:
            marks = ", ".join(["%s"] * len(agents))
            for agent, session in conn.execute(
                "select agent, session from ("  # noqa: S608 -- marks are only %s
                " select a.agent as agent, v.session as session,"
                " row_number() over (partition by a.agent"
                "   order by max(v.created_at) desc, v.session) as rn"
                " from version v join artifact a on a.id = v.artifact_id"
                f" where a.agent in ({marks}) and v.session is not null"
                " group by a.agent, v.session"
                ") t where rn <= 5 order by agent, rn",
                tuple(agents),
            ).fetchall():
                sessions.setdefault(agent, []).append(session)
    return [
        Machine(*row[:7], sessions=sessions.get(row[1], []), rotating=bool(row[7]))
        for row in rows
    ]


def set_label(db: Database, key_id: str, label: str) -> bool:
    with db.connect() as conn:
        done = conn.execute(
            "update agent_key set label = %s where id = %s", (label or None, key_id)
        )
        return done.rowcount > 0
