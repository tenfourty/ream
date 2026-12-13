"""A page that pastes the shared look's tokens with other values, and does not link the sheet.

The shared stylesheet (`templates/_shared.css`, `sharedcss.py`) is the house look; its FLOOR
(the region between its `floor: begin` and `floor: end` lines) holds the design tokens as custom
properties, light and dark. A page made from an older copy of a template carries the whole
sheet pasted in, and a page written by hand may carry the tokens with its own numbers: either
shows a different look from the pages around it, and it will not follow the install's theme.

`drift(html, meter)` says whether a page does this, for an ADVISORY publish finding
(`traps.py`, shape `shared_look_drift`): the page declares three or more of the floor's tokens
on `:root` or `html` with a value that is neither the current sheet's light value nor its dark
value, and links no shared stylesheet at all (`/_shared.css` or a pinned
`/_shared.<16 hex>.css`; a page that links an older pinned version has chosen its look and is
never reported). The page is read by `htmlbound.BoundedParser` under the caller's meter, never
by a pattern over the page; a style's text is read by linear scans only (no pattern that can
back up over it) and at most `MAX_STYLE_CHARS` of it.

Values are compared after `_norm`: lower case, whitespace collapsed and removed beside
`,` `(` `)` and `:`, `!important` dropped, a three-digit hex colour written in six. A value
that differs in some other way (`0.1` for `.1`) counts as different; three of those are needed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ream import sharedcss
from ream.htmlbound import TooComplex
from ream.sharedinline import _Links

MIN_DIFFERING = 3
MAX_STYLE_CHARS = 512 * 1024  # of style text read in one page; the rest is ignored

_DECL = re.compile(r"\s*(--[A-Za-z][\w-]*)\s*:(.*)", re.DOTALL)
_SPACE = re.compile(r"\s+")
_TIGHT = re.compile(r"\s*([,():])\s*")
_HEX3 = re.compile(r"#([0-9a-f])([0-9a-f])([0-9a-f])(?![0-9a-f])")
_ROOTS = frozenset({":root", "html", "html,:root", ":root,html"})


def _norm(value: str) -> str:
    value = _SPACE.sub(" ", value.strip().lower())
    if value.endswith("!important"):
        value = value[: -len("!important")].rstrip()
    value = _TIGHT.sub(r"\1", value)
    return _HEX3.sub(r"#\1\1\2\2\3\3", value)


def _no_comments(css: str) -> str:
    """`css` without its `/* */` comments (an unclosed one takes the rest), by two finds."""
    at = css.find("/*")
    if at < 0:
        return css
    out, done = [], 0
    while at >= 0:
        out.append(css[done:at])
        end = css.find("*/", at + 2)
        if end < 0:
            return "".join(out)
        done = end + 2
        at = css.find("/*", done)
    out.append(css[done:])
    return "".join(out)


_PIECE = re.compile(r"([^;{}]*)([;{}]|\Z)")


def declarations(css: str) -> list[tuple[str, str]]:
    """(name, normalised value) of each custom property declared directly in a `:root` or
    `html` rule of `css` (inside an `@media` too), in order."""
    css = _no_comments(css)
    out: list[tuple[str, str]] = []
    stack: list[str] = []
    at = 0
    while at < len(css):
        m = _PIECE.match(css, at)
        if m is None or m.end() == at:
            break
        text, mark = m.group(1), m.group(2)
        at = m.end()
        if mark == "{":
            stack.append(_SPACE.sub("", text.strip().lower()))
            continue
        if stack and stack[-1] in _ROOTS:
            d = _DECL.fullmatch(text)
            if d is not None:
                out.append((d.group(1), _norm(d.group(2))))
        if mark == "}" and stack:
            stack.pop()
    return out


@dataclass(frozen=True)
class Reading:
    drifted: int  # custom properties declared with a value the sheet does not have
    first_at: int  # where the first of them is in the text read (the style's start)


class _Page(_Links):
    """`_Links` (every `<link>` to the shared sheet) that also gathers the text of `<style>`."""

    def __init__(self, meter) -> None:
        super().__init__(meter)
        self._in_style = False
        self._room = MAX_STYLE_CHARS
        self.styles: list[tuple[int, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "style":
            self._in_style = True
            self.styles.append((self.absolute_position, ""))
        else:
            super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False

    def handle_data(self, data):
        if self._in_style and self._room > 0:
            data = data[: self._room]
            self._room -= len(data)
            at, text = self.styles[-1]
            self.styles[-1] = (at, text + data)


def _sheet() -> tuple[dict[str, str], dict[str, str]]:
    """The current sheet's token values: (light, dark), normalised."""
    floor = sharedcss.floor(sharedcss.CURRENT_FILE.read_text(encoding="utf-8"))
    cut = floor.find("@media")
    light = dict(declarations(floor[:cut] if cut >= 0 else floor))
    dark = dict(declarations(floor[cut:])) if cut >= 0 else {}
    return light, dark


def drift(html: str, meter) -> Reading | None:
    """A `Reading` when the page pastes `MIN_DIFFERING` or more of the sheet's tokens with other
    values and links no shared sheet; None otherwise. `TooComplex` from the parser or the
    meter goes to the caller."""
    parser = _Page(meter)
    parser.feed(html)
    parser.close()
    if parser.found or not parser.styles:
        return None  # it links a sheet (the latest or a pinned one): its look is its choice
    light, dark = _sheet()
    names: set[str] = set()
    first = -1
    for at, css in parser.styles:
        meter.step()
        for name, value in declarations(css):
            if name in light and value not in (light[name], dark.get(name)):
                names.add(name)
                if first < 0:
                    first = at
    if len(names) < MIN_DIFFERING:
        return None
    return Reading(len(names), first)


__all__ = ["Reading", "TooComplex", "declarations", "drift"]
