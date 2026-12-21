"""The copy of a page that is handed to the renderer (a tile, a preview, a screenshot, a PDF).

A render has no origin, no reader and no view token, so what the content origin adds when it
serves a page has to be put into the copy here: the shared stylesheet (`sharedinline`), and the
page runtime, which answers null. Without the runtime a live page's `await runtime.use("db")`
threw "runtime is not defined" in every render, so its agent was told that a working page is
broken, and its picture stopped at that line. With it the page takes the branch it already needs
for a view with no database (`content.INERT_SHIM`, what an older version is served with).

Every render path calls `for_render`, so one cannot have the sheet and miss the runtime.
Only the copy is changed, never what is stored.
"""

from __future__ import annotations

from ream import content, rendercore, sharedinline

# A page that says neither word cannot be using the runtime, and is handed over as it is.
_WORDS = ("runtime", "claude")


def for_render(html: str) -> str:
    return _with_null_runtime(sharedinline.inline_shared_for_render(html))


def _with_null_runtime(html: str) -> str:
    if not any(word in html for word in _WORDS):
        return html
    out = content.inject(html, content.INERT_SHIM)
    # At the very edge of the size cap the page is rendered as it was, not refused.
    return html if rendercore.too_big_to_render(out) else out
