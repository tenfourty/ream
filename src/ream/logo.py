"""The Ream mark as the gallery draws it (docs/decisions.md, 8 Nov 2026).

The drawings live in `brand/`, one file per size and theme, and those files are the only
geometry: everything here is cut from the light files, so the bar and the icon cannot drift
from them. The small drawing is the one made to read at tab size; the large one needs about
32 px. One palette for both uses, the named mark colours in `design.py`, so a light or dark
reader gets the mark as it was drawn for that theme.

An install's theme may replace the drawings (`[mark]` in its theme file, `theme.Mark`,
validated by `marksvg`), and may set the two mark colours: `css()`, `icon()`, `large()` and
`small()` are therefore functions of the theme in force, and with none they are what they
always were, byte for byte. The standard drawings are cut from the files; a theme's are its
own, one for 32 px and up and an optional small one, the large one standing in for it when
there is none.
"""

import functools
import re
from pathlib import Path

from ream import design, marksvg, theme

_BRAND = Path(__file__).resolve().parent / "brand"
_INK = f'fill="{design.light("mark-ink")}"'
_LIFT = f'stroke="{design.light("mark-lift")}"'
_STANDARD_BOX = 'viewBox="0 0 512 512"'

# Class names a stylesheet can hold beside the gallery's own without colliding. The colours
# are the named `--mark-ink` and `--mark-lift` (design.py): the gallery's stylesheet defines
# them (a theme's included), so its pages take `PAGE_CSS`; the icon stands alone, so `css()`
# writes their values in.
PAGE_CSS = ".mark-i{fill:var(--mark-ink)}.mark-l{stroke:var(--mark-lift)}"


def _value(name: str, scheme: int) -> str:
    """A mark colour for `scheme` (0 light, 1 dark): the theme's, else the standard one."""
    active = theme.active()
    own = (active.light, active.dark)[scheme] if active else {}
    return own.get(name) or theme.standard(name, scheme)


def css() -> str:
    """The icon's own stylesheet: both schemes' mark colours as values."""
    return (
        f".mark-i{{fill:{_value('mark-ink', 0)}}}.mark-l{{stroke:{_value('mark-lift', 0)}}}"
        "@media (prefers-color-scheme:dark){"
        f".mark-i{{fill:{_value('mark-ink', 1)}}}.mark-l{{stroke:{_value('mark-lift', 1)}}}}}"
    )


@functools.cache
def _drawing(size: str) -> str:
    """The `<g>` of the light file, its colours swapped for the classes in `css()` and its
    `id` gone (a page holds the mark beside other markup)."""
    text = (_BRAND / f"rooted-{size}-lt.svg").read_text(encoding="utf-8")
    found = re.search(r"<g .*</g>", text, re.DOTALL)
    if found is None:
        raise ValueError(f"no drawing in the {size} mark")
    drawing = re.sub(r">\s+<", "><", found[0]).replace(' id="mark"', "")
    return drawing.replace(_INK, 'class="mark-i"').replace(_LIFT, 'class="mark-l"')


def _custom(size: str) -> marksvg.Drawing | None:
    """The theme's drawing for `size` (`lg` or `sm`), None when the install has none."""
    active = theme.active()
    if active is None or active.mark is None:
        return None
    mark = active.mark
    return (mark.small or mark.large) if size == "sm" else mark.large


def _parts(size: str) -> tuple[str, str, str]:
    """(viewBox attribute, the root's own paint, the drawing) of the mark in force."""
    own = _custom(size)
    if own is None:
        return _STANDARD_BOX, "", _drawing(size)
    return f'viewBox="{own.viewbox}"', own.attrs, own.body


def _inline(size: str) -> str:
    """For the bar: inline, so it costs no request and takes the page's stylesheet."""
    box, attrs, drawing = _parts(size)
    return (
        f'<svg class="mark mark-{size}" {box}{attrs} aria-hidden="true">{drawing}</svg>'
    )


def large() -> str:
    """The bar's mark at 32 px and up."""
    return _inline("lg")


def small() -> str:
    """The bar's mark as the way back, below 32 px."""
    return _inline("sm")


def icon() -> str:
    """The tab icon. Standalone, so it carries its own style: a browser honours
    prefers-color-scheme inside an SVG icon, which is what makes one file right on a light
    and a dark tab strip."""
    box, attrs, drawing = _parts("sm")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" {box}{attrs}>'
        f"<title>Ream</title><style>{css()}</style>{drawing}</svg>"
    )
