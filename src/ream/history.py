"""The History view of a page: one row for each version, newest first (runcove-5t3oj.56, slice 7).

A row says when the version was published (in the gallery's display zone), by which agent and
session, the agent's note if it gave one, and which parts it changed against the version before it:
the round `partchanges` stored (`version.part_changes`, from `partdiff`), read here and never worked
out again, so a long history costs one query. A version whose round was not worked out says so
plainly; it is never shown as an empty list, which would read as "nothing changed". Each row links
to the page view of that version with its changes marked (`/a/<id>?version=N`).

Everything an agent wrote (note, agent, session, part names) reaches markup through `escape`.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

from ream import stamp
from ream.store import VersionRow

# How many names one kind lists before the rest is said as a count.
_NAMES_SHOWN = 12

NOT_WORKED_OUT = "Which parts changed was not worked out for this version."
FIRST_VERSION = "The first version: nothing before it to compare with."


def link(artifact_id: str, n: int) -> str:
    """The page view of version `n`, with its changes marked against the version before it."""
    return f"/a/{escape(artifact_id)}?version={int(n)}"


def when(created_at: str) -> str:
    """ "13 December 2026, 14:05 CET": the time in the display zone, as a page's own stamp says it."""
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return created_at
    return stamp.format_for_display(moment)


def parts_html(n: int, found: dict | None) -> str:
    """What version `n` changed, as markup: the names by kind, or the plain reason there are none."""
    if found is None:
        return escape(FIRST_VERSION if n < 2 else NOT_WORKED_OUT)
    reason = found.get("unknown_reason")
    if reason:
        return escape(f"Could not tell which parts changed ({reason}).")
    parts = found.get("parts") or []
    if not parts:
        return "No part with visible text changed."
    out = []
    for change, heading in (
        ("changed", "Changed"),
        ("added", "Added"),
        ("removed", "Removed"),
    ):
        names = [str(p.get("label", "")) for p in parts if p.get("change") == change]
        if not names:
            continue
        shown = ", ".join(escape(name) for name in names[:_NAMES_SHOWN])
        if len(names) > _NAMES_SHOWN:
            shown += f" and {len(names) - _NAMES_SHOWN} more"
        out.append(f"<b>{heading}:</b> {shown}")
    more = int(found.get("more") or 0)
    if more:
        out.append(f"and {more} more not listed")
    return ". ".join(out) + "."


def _restore_form(artifact_id: str, n: int, revision: str) -> str:
    """The owner's button for one older version: a plain POST form (no script, so the gallery's
    same-origin check is its guard), carrying the page's CURRENT revision so a page that moved
    on since this view was drawn is refused rather than overwritten."""
    return (
        f'<form class="hrestore" method="post" action="/a/{escape(artifact_id)}/restore-version">'
        f'<input type="hidden" name="version" value="{int(n)}">'
        f'<input type="hidden" name="if_revision" value="{escape(revision)}">'
        '<button class="btn" type="submit">Restore this version</button></form>'
    )


def _row(artifact_id: str, row: VersionRow, live_revision: str | None = None) -> str:
    who = escape(row.created_by)
    if row.session:
        who += f' <span class="muted">via session {escape(row.session)}</span>'
    live = ' <span class="hlive">the live version</span>' if row.live else ""
    note = f'<p class="hnote">{escape(row.note)}</p>' if row.note else ""
    label = (
        "See this version with its changes marked" if row.n > 1 else "See this version"
    )
    return (
        '<li class="hrow">'
        f'<div class="hhead"><b>Version {int(row.n)}</b>{live}'
        f' <span class="muted">{escape(when(row.created_at))}</span></div>'
        f'<div class="hwho">By {who}</div>'
        f"{note}"
        f'<p class="hparts">{parts_html(row.n, row.part_changes)}</p>'
        f'<a class="hsee" href="{link(artifact_id, row.n)}">{label}</a>'
        + (
            _restore_form(artifact_id, row.n, live_revision)
            if live_revision is not None and not row.live
            else ""
        )
        + "</li>"
    )


_CSS = (
    "<style>.cx .hlist{list-style:none;margin:0;padding:0}"
    ".cx .hrow{border-bottom:1px solid var(--line);padding:var(--space-5) 0}"
    ".cx .hrow:last-child{border-bottom:0}"
    ".cx .hrow p{margin:var(--space-2) 0}"
    ".cx .hlive{font:600 .7rem var(--mono);text-transform:uppercase;letter-spacing:.06em;"
    "color:var(--accent);margin:0 var(--space-3)}"
    ".cx .hnote{font-style:italic}"
    ".cx .hrestore{margin:var(--space-3) 0 0}"
    ".cx .hsee{color:var(--accent);text-decoration:underline}"
    ".cx .muted{color:var(--muted)}</style>"
)


def page_html(
    artifact_id: str, title: str, rows: list[VersionRow], *, can_restore: bool = False
) -> str:
    """The History body: a heading and one row for each version, newest first. For the owner
    (`can_restore`) each row but the live one has a "Restore this version" button."""
    live_revision = next((r.revision for r in rows if r.live), None)
    if not can_restore:
        live_revision = None
    items = "".join(_row(artifact_id, row, live_revision) for row in rows)
    return (
        f'{_CSS}<div class="cx"><section><h2>History of {escape(title)}</h2>'
        "<p>Each version the page has had, newest first, with what the agent said about it and "
        "which parts of the page it changed.</p>"
        f'<ol class="hlist">{items}</ol></section></div>'
    )


def strip_html(
    artifact_id: str, n: int, live_n: int, base: int | None, found: dict | None
) -> str:
    """The strip over a page view of version `n`: which version this is, what it is marked
    against, what it changed, and the way back."""
    page = escape(artifact_id)
    here = "the live version" if n == live_n else f"the live version is v{int(live_n)}"
    if base is None:
        head = f"Version {int(n)}, the first version of this page ({here})"
        body = ""
    else:
        head = f"Version {int(n)}, changes marked against version {int(base)} ({here})"
        body = f" {parts_html(n, found)}"
    return (
        '<div class="chgstrip" id="artifact-changes" role="region" '
        'aria-label="A version of this page, with its changes marked">'
        f'<span class="chgtag">{head}{":" if body else ""}</span>{body}'
        '<span class="chgacts">'
        f'<a href="/a/{page}/history">History</a>'
        f'<a href="/a/{page}">Back to the live page</a></span></div>'
    )
