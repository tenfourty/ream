"""What the gallery wall reads of a page's live version, kept apart from the version row
(9 Dec 2026).

`version` rows are wide: the body (up to 8 MiB), the thumbnail and `session` sit after them
in the row, so reading `session` walks the body's overflow pages. On a network volume every
uncached page is a round trip, and a wall of 800 pages took 5-9 s. `wall_tile` holds one
narrow row per page for the version that is live: `head` (the first `SEARCH_LIMIT` characters
of its body, what the tile text and the search read), its `session`, the `section` it updated
and its `notify` flag (a non-NULL `section` sits after the body, so reading it walks the body's
overflow pages), and whether it has a thumbnail. `version_n` says which version the row describes.

WRITERS, all inside the transaction that changes the version: `store.publish` and `store.patch`
call `upsert` (a new live version has no thumbnail yet), `store.save_thumbnail` calls
`mark_thumbnail`. The live version's thumbnail is never cleared (only a superseded version's is,
by `store.save_thumbnail`; a version is only ever replaced), and a
page's deletion cascades the row away. Nothing else changes a live version's body, session
or thumbnail, section or notify.

A thumbnail written by an older image (a rolling deploy, or after a rollback) does not reach
the tile: it shows on the wall only with the page's next version.

FALLBACK, never expected after the migration: `ensure` runs at the start of each wall load,
finds pages whose live version has no tile (or an older one) and rebuilds them from `version`
in the same SQL the migration used. The wall query itself never reads `version.body`. If the
rebuild fails the wall still loads, with those pages' text, session and thumbnail left blank
(never slow, never wrong; blank until the next change or load).
"""

from __future__ import annotations

import logging

from ream.text import SEARCH_LIMIT

_log = logging.getLogger("ream.walltile")

_UPSERT = (
    "insert into wall_tile (artifact_id, version_n, head, session, section, notify, has_thumb)"
    " values (%s, %s, %s, %s, %s, %s, false)"
    " on conflict (artifact_id) do update set version_n = excluded.version_n,"
    " head = excluded.head, session = excluded.session, section = excluded.section,"
    " notify = excluded.notify, has_thumb = false"
)

_NO_TILE = (
    "a.current_version is not null"
    " and not exists (select 1 from wall_tile t where t.artifact_id = a.id"
    "                   and t.version_n = a.current_version)"
)


def upsert(
    conn,
    artifact_id: str,
    n: int,
    body: str,
    session: str | None,
    section: str | None,
    notify: bool,
) -> None:
    """Make version `n` (just stored, plain `body`) the page's tile. Call in the same
    transaction as the version insert."""
    conn.execute(
        _UPSERT, (artifact_id, n, body[:SEARCH_LIMIT], session, section, bool(notify))
    )


def mark_thumbnail(conn, artifact_id: str, n: int) -> None:
    """Version `n` now has a thumbnail. A tile of another version is left alone."""
    conn.execute(
        "update wall_tile set has_thumb = true where artifact_id = %s and version_n = %s",
        (artifact_id, n),
    )


def ensure(conn) -> int:
    """Rebuild the tile of every page whose live version has none. Returns how many were
    missing (0 on a healthy database). Best-effort: a failure is logged and swallowed."""
    try:
        missing = conn.execute(
            f"select count(*) from artifact a where {_NO_TILE}"  # noqa: S608 -- fixed text
        ).fetchone()[0]
        if not missing:
            return 0
        with conn.transaction():
            conn.execute(
                "delete from wall_tile where artifact_id in"  # noqa: S608 -- fixed text
                f" (select a.id from artifact a where {_NO_TILE})"
            )
            conn.execute(
                "insert into wall_tile (artifact_id, version_n, head, session, section,"  # noqa: S608 -- an int constant
                " notify, has_thumb)"
                f" select a.id, a.current_version, substr(v.body, 1, {int(SEARCH_LIMIT)}),"
                "        v.session, v.section, v.notify, v.thumbnail is not null"
                "   from artifact a join version v"
                "     on v.artifact_id = a.id and v.n = a.current_version"
                "  where not exists (select 1 from wall_tile t where t.artifact_id = a.id)"
            )
        _log.warning("wall_tile: rebuilt %d missing tile(s)", missing)
        return int(missing)
    except Exception as exc:  # noqa: BLE001 -- best-effort; the wall must load
        _log.warning("wall_tile: rebuild failed (%s)", type(exc).__name__)
        return 0
