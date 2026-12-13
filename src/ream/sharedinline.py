"""A render of a page that links the shared stylesheet, with the sheet pasted in.

A page that links `<link rel="stylesheet" href="/_shared.css">` (or the pinned
`/_shared.<16 hex>.css`, `sharedcss.py`) is styled on its own origin, where the browser
fetches it. A render is handed an HTML string and has no network and no origin (the head of
`rendercore.py`), so without this every thumbnail, preview and screenshot of such a page is
plain. `inline_shared_for_render` swaps each such `<link>` for a `<style>` holding exactly what
the content origin would serve at that address (`templates.shared_css`, `shared_css_version`:
the deployment's words and theme included).

Only the copy handed to the renderer is changed: what is stored, and what `read_page` and the
content origin serve, keep the link. A link is found by `htmlbound.BoundedParser` and spliced
in by its source position, so a `<link` in a comment, a script or an attribute's text is never
taken for one. A link is left as it is when its address is not exactly one of the two
root-relative ones, when the digest names no version (the browser would get a 404 too), when
the sheet would close the `<style>` early, and when the inlined page would be over the render
size cap (`rendercore.RENDER_MAX_BYTES`): then the render is as it was before.
"""

from __future__ import annotations

import re
from html import escape

from ream import rendercore, templates
from ream.htmlbound import BoundedParser, Budget, TooComplex

_VERSIONED = re.compile(r"/_shared\.([0-9a-f]{16})\.css")
_LATEST = "/_shared.css"


class _Links(BoundedParser):
    """Every `<link>` that asks for the shared stylesheet: (start, source text, digest or
    None for the latest, media)."""

    def __init__(self, meter: Budget | None = None) -> None:
        super().__init__(meter=meter if meter is not None else Budget())
        self.found: list[tuple[int, str, str | None, str | None]] = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        first: dict[str, str] = {}
        for name, value in attrs:  # a browser takes the first of a repeated attribute
            first.setdefault(name, value if value is not None else "")
        rel = first.get("rel", "").lower().split()
        # An alternate sheet is not applied until chosen, so it is not pasted in.
        if "stylesheet" not in rel or "alternate" in rel:
            return
        href = first.get("href", "")
        if href == _LATEST:
            digest = None
        else:
            m = _VERSIONED.fullmatch(href)
            if m is None:
                return
            digest = m.group(1)
        self.found.append(
            (
                self.absolute_position,
                self.get_starttag_text() or "",
                digest,
                first.get("media"),
            )
        )


def inline_shared_for_render(html: str) -> str:
    """`html` with each link to the shared stylesheet replaced by a `<style>` of its text, or
    `html` itself (the same string) when there is none to replace, a link cannot be read
    safely, or the result would be over the render cap."""
    parser = _Links()
    try:
        parser.feed(html)
        parser.close()
    except TooComplex:
        return html
    if not parser.found:
        return html
    sheets: dict[str | None, str | None] = {}
    out: list[str] = []
    at = 0
    for start, text, digest, media in parser.found:
        end = start + len(text)
        if not text or start < at or html[start:end] != text:
            continue  # the parser's position and the page disagree: leave it
        if digest not in sheets:
            found = (
                templates.shared_css()
                if digest is None
                else templates.shared_css_version(digest)
            )
            css = None if found is None else found[0]
            # A sheet that holds `</style` would end the element early. None does today;
            # the check is what keeps it so if one ever does.
            sheets[digest] = None if css is None or "</style" in css.lower() else css
        css = sheets[digest]
        if css is None:
            continue
        attr = "" if media is None else f' media="{escape(media, quote=True)}"'
        out.append(html[at:start])
        out.append(f"<style{attr}>{css}</style>")
        at = end
    if not out:
        return html
    out.append(html[at:])
    result = "".join(out)
    return html if rendercore.too_big_to_render(result) else result
