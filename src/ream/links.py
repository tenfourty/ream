"""Contributor links and the live check of a link (live pages slice 4;
docs/agent/specs/2026-12-21-live-pages-slice4-design.md, sections 2 and 3).

A link is a bearer address for a reader with no person: the page's share link (`share:<sha256 of
its token>`, read through `artifact_share`, level `view`) or a contributor link (`link:<id>`, a
`page_link` row, level `interact`). The token of a contributor link is 32 random bytes, shown once
and kept only as its sha256. `level_now` is the one control: every token minted from a link asks it
again on every call, so a withdrawn link, a binned page or a removed declaration stops at the next
one. A principal (`link.<id>` or `share.<16 hex>`) is what the link is known as in `view_token.person`
and the rate limits; the `.` keeps it out of the person namespace (ids are lower-case letters,
digits and hyphens)."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime

from ream import dbrules, pagedb
from ream.db import Database

MAX_LIVE_LINKS = 4
LABEL_MAX = 60
_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_ID_RE = re.compile(r"[a-z2-7]{12}")


class Refused(Exception):
    """A link the service will not make or change; `status` is the HTTP answer for it."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def share_ref(share_token: str) -> str:
    """The `link_ref` of a page's share link."""
    return "share:" + token_hash(share_token)


def clean_label(label: str) -> str:
    label = label.strip()
    if len(label) > LABEL_MAX or any(not c.isprintable() for c in label):
        raise Refused(400, f"a label is at most {LABEL_MAX} printable characters")
    return label


def _new_id() -> str:
    return "".join(secrets.choice(_ID_ALPHABET) for _ in range(12))


def mint(db: Database, artifact_id: str, label: str, by: str) -> tuple[str, str]:
    """A new contributor link for the page: `(id, token)`. The token is returned once. 404 for a
    page that is missing or binned, 409 for a page with no declaration or with
    `MAX_LIVE_LINKS` live links already."""
    label = clean_label(label)
    token = secrets.token_urlsafe(32)
    link_id = _new_id()
    with db.connect() as conn, conn.transaction():
        page = conn.execute(
            "select deleted_at from artifact where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
            (artifact_id,),
        ).fetchone()
        # The page row is locked (Postgres; SQLite's write lock is taken up front) so two
        # concurrent mints cannot both count 3 live links and make 5.
        if page is None or page[0] is not None:
            raise Refused(404, "no such page")
        if pagedb.rules_in_force(conn, artifact_id) is None:
            raise Refused(409, "the page declares no database")
        live = conn.execute(
            "select count(*) from page_link where artifact_id = %s and withdrawn_at is null",
            (artifact_id,),
        ).fetchone()[0]
        if live >= MAX_LIVE_LINKS:
            raise Refused(409, f"at most {MAX_LIVE_LINKS} live links on a page")
        conn.execute(
            "insert into page_link"
            " (id, artifact_id, token_sha256, level, label, created_by, created_at)"
            " values (%s, %s, %s, %s, %s, %s, %s)",
            (
                link_id,
                artifact_id,
                token_hash(token),
                dbrules.link_level("contributor"),
                label,
                by,
                datetime.now(UTC),
            ),
        )
    return link_id, token


def withdraw(db: Database, artifact_id: str, link_id: str, by: str) -> bool:
    """Withdraw a link of this page, and revoke its view tokens in the same transaction. False
    when there is no such live link on the page."""
    now = datetime.now(UTC)
    with db.connect() as conn, conn.transaction():
        done = conn.execute(
            "update page_link set withdrawn_at = %s, withdrawn_by = %s"
            " where id = %s and artifact_id = %s and withdrawn_at is null",
            (now, by, link_id, artifact_id),
        ).rowcount
        if not done:
            return False
        conn.execute(
            "update view_token set revoked_at = %s"
            " where link_ref = %s and artifact_id = %s and revoked_at is null",
            (now, f"link:{link_id}", artifact_id),
        )
    return True


def listing(db: Database, artifact_id: str) -> list[dict]:
    """Every link of the page, newest first, withdrawn ones too (the label and counts stay
    readable). Never a token."""
    with db.connect() as conn:
        rows = conn.execute(
            "select id, label, level, created_by, created_at, withdrawn_at, withdrawn_by,"
            " writes, docs_written, last_write_at from page_link"
            " where artifact_id = %s order by created_at desc, id",
            (artifact_id,),
        ).fetchall()
    keys = (
        "id",
        "label",
        "level",
        "created_by",
        "created_at",
        "withdrawn_at",
        "withdrawn_by",
        "writes",
        "docs_written",
        "last_write_at",
    )
    return [dict(zip(keys, r, strict=True)) for r in rows]


def level_now(conn, artifact_id: str, link_ref: str | None) -> str | None:
    """`'view'` (a share link), `'interact'` (a contributor link) or None: the page is missing or
    binned, has no declaration, or the link is not live. The one answer for every failure."""
    if not link_ref or len(link_ref) > 100:
        return None
    page = conn.execute(
        "select deleted_at from artifact where id = %s", (artifact_id,)
    ).fetchone()
    if page is None or page[0] is not None:
        return None
    if pagedb.rules_in_force(conn, artifact_id) is None:
        return None
    kind, _, rest = link_ref.partition(":")
    if kind == "share":
        row = conn.execute(
            "select token from artifact_share where artifact_id = %s", (artifact_id,)
        ).fetchone()
        if row is None or not hmac.compare_digest(token_hash(row[0]), rest):
            return None
        return dbrules.link_level("share")
    if kind == "link" and _ID_RE.fullmatch(rest):
        row = conn.execute(
            "select 1 from page_link where id = %s and artifact_id = %s"
            " and withdrawn_at is null",
            (rest, artifact_id),
        ).fetchone()
        return dbrules.link_level("contributor") if row else None
    return None


def principal(link_ref: str) -> str:
    """What the link is known as in `view_token.person` and the limits: `link.<id>` or
    `share.<first 16 hex of the hash>`. Always holds a `.`, so never a person id."""
    kind, _, rest = link_ref.partition(":")
    if kind == "link":
        return f"link.{rest}"
    return f"share.{rest[:16]}"
