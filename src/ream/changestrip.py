"""The strip on a page's view: "Changed since you last looked" (runcove-5t3oj.56, slice 5).

What it says comes from `partchanges` (the one place the `/changes` route and this take a span's
answer from), for the span from the version a person had read BEFORE this visit to the live one.
This module holds the person's two switches, the span, and the server-rendered markup. The
jump-and-outline of a part is the gallery's `comments.js` asking the frame's own script
(`content.py`, `artifact-part-show`); nothing here draws in a page.

Two switches, both a person's own state in `human_pref` (no key twin: an agent has `/changes`,
which shows exactly what the strip would):

* the wall's: `changes_strip` = `on` (the default) or `off`, kept between visits;
* a page's: `changes_strip:page:<id>` = `show` or `hide`, kept for that page and person.

A page's own choice wins over the wall's. Every name that reaches markup is escaped here; part
labels were cleaned and capped when `partdiff` made them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from ream import partchanges, partdiff, store

WALL_KEY = "changes_strip"
_PAGE_PREFIX = "changes_strip:page:"
# Leave room in the strip for the names; the rest is said as a count.
MAX_SHOWN = 12


def _page_key(artifact_id: str) -> str:
    return _PAGE_PREFIX + artifact_id


def wall_on(conn, person: str) -> bool:
    """The wall's switch. On until the person has turned it off."""
    row = conn.execute(
        "select value from human_pref where person = %s and key = %s",
        (person, WALL_KEY),
    ).fetchone()
    return not (row is not None and row[0] == "off")


def page_choice(conn, person: str, artifact_id: str) -> str | None:
    """`show`, `hide`, or None when this person has made no choice for the page."""
    row = conn.execute(
        "select value from human_pref where person = %s and key = %s",
        (person, _page_key(artifact_id)),
    ).fetchone()
    return row[0] if row is not None and row[0] in ("show", "hide") else None


def wanted(conn, person: str, artifact_id: str) -> bool:
    """Whether the strip is drawn on this page for this person: the page's choice, else the wall's."""
    choice = page_choice(conn, person, artifact_id)
    if choice is not None:
        return choice == "show"
    return wall_on(conn, person)


def _set(conn, person: str, key: str, value: str) -> None:
    conn.execute(
        "insert into human_pref (person, key, value) values (%s, %s, %s)"
        " on conflict (person, key) do update set value = excluded.value, updated_at = %s",
        (person, key, value, datetime.now(UTC)),
    )


def set_wall(conn, person: str, on: bool) -> None:
    _set(conn, person, WALL_KEY, "on" if on else "off")


def set_page(conn, person: str, artifact_id: str, show: bool) -> None:
    _set(conn, person, _page_key(artifact_id), "show" if show else "hide")


def span(db, artifact_id: str, frm: int, to: int) -> dict | None:
    """`{from, to, parts, more, unknown_reason}` for the span, or None when there is nothing to
    say: no newer version, or a version of it no longer there. Never an empty list for a page
    that could not be read: that carries its `unknown_reason`."""
    if not 1 <= frm < to:
        return None
    try:
        end, old, new, stored = store.changes_span(db, artifact_id, frm, to)
    except (store.NotFound, store.BadSpan):
        return None
    found = partchanges.found_for(db, artifact_id, frm, end, old, new, stored)
    return {"from": frm, "to": end, **found}


def worth_showing(view: dict | None) -> bool:
    """A span that changed a part, or one that could not be read. A change that touched only
    markup with no visible text is not a changed part, and says nothing."""
    return bool(view) and bool(view["parts"] or view.get("unknown_reason"))


def _link(part: dict) -> str:
    label = str(part.get("label", ""))
    attrs = ""
    if part.get("id"):
        attrs += f' data-part-id="{escape(str(part["id"]))}"'
    elif label == partdiff.TOP_LABEL:
        attrs += ' data-part-top="1"'
    attrs += f' data-part-label="{escape(label)}"'
    what = "Added" if part.get("change") == "added" else "Changed"
    return (
        f'<a class="chgpart" href="#artifact-sheet" title="{what}"{attrs}>'
        f"{escape(label)}</a>"
    )


def parts_html(view: dict) -> str:
    """The names: each a link, then the removed ones as plain text. Server-rendered, escaped."""
    parts = view["parts"]
    here = [p for p in parts if p.get("change") != "removed"]
    gone = [p for p in parts if p.get("change") == "removed"]
    out = " · ".join(_link(p) for p in here[:MAX_SHOWN])
    extra = len(here) - MAX_SHOWN + int(view.get("more") or 0)
    if extra > 0:
        out += f" · +{extra} more"
    if gone:
        names = ", ".join(escape(str(p.get("label", ""))) for p in gone)
        out += (
            " " if out else ""
        ) + f'<span class="chgremoved">Removed: {names}</span>'
    return out


def strip_html(
    artifact_id: str,
    view: dict,
    *,
    marks_on: bool,
) -> str:
    """The strip under the bar, for the span in `view`. `marks_on`: the frame is already
    drawing this span's marks (then the link takes them off again)."""
    page = escape(artifact_id)
    n = int(view["to"]) - int(view["from"])
    count = f"{n} version{'' if n == 1 else 's'}"
    if view.get("unknown_reason"):
        body = f"could not tell which parts changed ({escape(str(view['unknown_reason']))})"
    else:
        body = parts_html(view)
    if marks_on:
        marks = f'<a class="chgmarks" href="/a/{page}">Hide marks</a>'
        head = f"Changed since v{int(view['from'])} ({count})"
    else:
        marks = (
            f'<a class="chgmarks" href="/a/{page}?marks={int(view["from"])}">'
            "Show marks</a>"
        )
        head = f"Changed since you last looked ({count})"
    hide = (
        f'<form method="post" action="/a/{page}/changes-strip">'
        '<input type="hidden" name="state" value="hide">'
        '<button type="submit" title="Hide this on this page; Show what changed in the page menu '
        'brings it back">Hide here</button></form>'
    )
    return (
        '<div class="chgstrip" id="artifact-changes" role="region" '
        'aria-label="Changed since you last looked">'
        f'<span class="chgtag">{head}:</span> {body}'
        f'<span class="chgacts">{marks}{hide}</span></div>'
    )


def round_list_html(view: dict | None) -> str:
    """The same list inside a review round's block ("Round 3, showing what changed since v4")."""
    if view is None or not worth_showing(view):
        return ""
    if view.get("unknown_reason"):
        body = f"could not tell which parts changed ({escape(str(view['unknown_reason']))})"
    else:
        body = parts_html(view)
    return (
        f'<p class="chgstrip chground">Changed since v{int(view["from"])}: {body}</p>'
    )


def menu_rows(
    artifact_id: str, *, shown: bool, wall_is_on: bool, icon_off: str, icon_on: str
) -> list[str]:
    """The page menu's two rows: this page's choice, and the wall's. `shown` is whether the strip
    would be drawn on this page for this person now."""
    page = escape(artifact_id)
    return [
        (
            f'<form method="post" action="/a/{page}/changes-strip">'
            f'<input type="hidden" name="state" value="{"hide" if shown else "show"}">'
            f'<button class="mrow" type="submit">{icon_off if shown else icon_on}'
            f"{'Hide what changed on this page' if shown else 'Show what changed on this page'}</button></form>"
        ),
        (
            f'<form method="post" action="/changes-strip">'
            f'<input type="hidden" name="state" value="{"off" if wall_is_on else "on"}">'
            f'<input type="hidden" name="page" value="{page}">'
            f'<button class="mrow" type="submit">{icon_off if wall_is_on else icon_on}'
            f"{'Stop showing what changed on every page' if wall_is_on else 'Show what changed on every page'}"
            "</button></form>"
        ),
    ]
