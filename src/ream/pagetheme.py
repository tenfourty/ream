"""Which look a person wants pages in: light, dark, or the device's own (runcove-5t3oj.159).

A person's own state in `human_pref`, key `page_theme`, value `light` or `dark`; no row (or any
other value) is auto, which sets nothing and leaves a page following `prefers-color-scheme`.
No key twin: it is how one reader sees pages, not something an agent does (an agent's
screenshot takes its own `theme`).

It reaches a page without a cookie on the content origin: the gallery's frame pass carries the
person (`frame_pass.Spent.person`), the content app reads the choice for that person when it
serves the frame, and the script it adds at the top of the page sets `data-theme` on the root
element. `_shared.css` (in its floor, so a template has it inline too) and an install's theme
(`theme.py`) honour `:root[data-theme=dark]`, and `:root:not([data-theme=light])` for the
device's dark; a page that does not link or inline the shared look is unaffected.
"""

from __future__ import annotations

from datetime import UTC, datetime

KEY = "page_theme"
CHOICES = ("auto", "light", "dark")


def get(conn, person: str | None) -> str:
    """`light`, `dark` or `auto` for this person (`auto` for no person, or no choice yet)."""
    if not person:
        return "auto"
    row = conn.execute(
        "select value from human_pref where person = %s and key = %s",
        (person, KEY),
    ).fetchone()
    return row[0] if row is not None and row[0] in ("light", "dark") else "auto"


def put(conn, person: str, choice: str) -> None:
    """Keep the choice; `auto` removes the row, so the default stays the absence of one."""
    if choice not in CHOICES:
        raise ValueError(f"page theme must be one of {CHOICES}")
    if choice == "auto":
        conn.execute(
            "delete from human_pref where person = %s and key = %s", (person, KEY)
        )
        return
    conn.execute(
        "insert into human_pref (person, key, value) values (%s, %s, %s)"
        " on conflict (person, key) do update set value = excluded.value, updated_at = %s",
        (person, KEY, choice, datetime.now(UTC)),
    )


def next_choice(choice: str) -> str:
    """The menu's one row cycles auto, light, dark, auto."""
    return CHOICES[(CHOICES.index(choice) + 1) % len(CHOICES)]


def shim(choice: str) -> str:
    """The script that sets the attribute, or "" for auto. A fixed string per choice."""
    if choice not in ("light", "dark"):
        return ""
    return f'<script>document.documentElement.setAttribute("data-theme","{choice}");</script>'


_LABEL = {
    "auto": "Pages follow this device's light or dark (switch to light)",
    "light": "Pages are shown light (switch to dark)",
    "dark": "Pages are shown dark (switch to this device's own)",
}


def menu_row(artifact_id: str, choice: str, icon: str) -> str:
    """The page menu's one row: a form that posts the NEXT choice and returns to this page."""
    from html import escape

    return (
        '<form method="post" action="/page-theme">'
        f'<input type="hidden" name="choice" value="{next_choice(choice)}">'
        f'<input type="hidden" name="page" value="{escape(artifact_id)}">'
        f'<button class="mrow" type="submit">{icon}{_LABEL[choice]}</button></form>'
    )
