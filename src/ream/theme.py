"""An install's look as a validated token file (docs/agent/specs/2026-12-08-theming-design.md).

`REAM_THEME_FILE` names a TOML file that overrides a fixed subset of `design.VALUES`: the
colours and fonts `design.Value.kind` marks `colour` or `font`, plus the page chart hue
`bar`. It is data, not a plug-in: parsed and checked once, every problem listed at once, and
a bad file stops start-up (no fallback to the standard look, which would leave the operator
believing the install is branded). `css()` is the block the gallery's stylesheet, `/_shared.css`, the templates and markdown
pages carry (slices 2 and 3); `settings.problems()` and `artifacts-admin theme-check` use the
checks.

The security core is the value grammar. A value is interpolated into CSS inside a `<style>`,
so it is accepted only if it is exactly a colour (`#rgb`, `#rrggbb`, `#rrggbbaa`, or
`rgb()`/`rgba()` with plain numbers) or a font stack (generic keywords and family names of
`[A-Za-z0-9 _-]`, optionally quoted), and what is emitted is rebuilt from what was parsed,
never the file's own text. This module is stdlib-only: `theme-check` runs where only the
client is installed.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
import stat
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import NamedTuple

from ream import design, marksvg

SCHEMA = 1
MAX_BYTES = 32 * 1024  # the file's size cap
MAX_VALUE = 200  # a font stack's length cap (a colour's is far shorter)
_NAME = re.compile(r"[A-Za-z0-9 ._-]{1,64}")

# The page chart hue is a page-only token (templates/_shared.css), not a design value, so
# its standard (light, dark) is held here. `bar-soft` and `rule` are derived from `bar` and
# `ink` and cannot be set; their standard values are what the pages carry today.
PAGE_COLOURS = {"bar": ("#067e66", "#069c97")}
_BAR_SOFT_ALPHA = (0.14, 0.18)
_BAR_SOFT_STANDARD = ("rgba(6,126,102,.14)", "rgba(6,156,151,.18)")
_RULE_STANDARD = (design.light("ink"), design.dark("ink"))  # the page rule is the ink
# Names a theme may not set though no design value carries them.
_PAGE_LOCKED = frozenset({"bar-soft", "rule", "wait"})

COLOUR_KEYS = tuple(v.name for v in design.VALUES if v.kind == design.COLOUR) + tuple(
    PAGE_COLOURS
)
FONT_KEYS = tuple(v.name for v in design.VALUES if v.kind == design.FONT)
# One theme font sets every stack that is a variant of it.
FONT_VARS = {
    "sans": ("sans", "sans-system", "sans-short"),
    "display": ("display",),
    "mono": ("mono", "mono-short"),
}
_TOP_KEYS = ("schema", "name", "light", "dark", "fonts", "mark")
_MARK_KEYS = ("file", "small")

_GENERIC = frozenset(
    {
        "serif",
        "sans-serif",
        "monospace",
        "cursive",
        "fantasy",
        "system-ui",
        "ui-serif",
        "ui-sans-serif",
        "ui-monospace",
        "ui-rounded",
        "math",
        "emoji",
        "fangsong",
        "-apple-system",  # not a family name: Safari's keyword for the system face
    }
)
_CSS_WIDE = frozenset(
    {"inherit", "initial", "unset", "revert", "revert-layer", "default"}
)
_FAMILY = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9 _-]*")
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_RGB = re.compile(
    r"rgba?\( *([0-9]{1,3}) *, *([0-9]{1,3}) *, *([0-9]{1,3}) *"
    r"(?:, *([0-9]*\.?[0-9]+) *)?\)"
)
_MAX_COLOUR = 64

# (text, surface, floor): WCAG AA, 4.5 for text and 3 for large text and graphics.
CHECKS: tuple[tuple[str, str, float], ...] = (
    ("ink", "paper", 4.5),
    ("ink", "card", 4.5),
    ("accent-ink", "paper", 4.5),
    ("accent-ink", "card", 4.5),
    ("on-accent", "accent", 4.5),
    ("on-chosen", "accent", 4.5),
    ("muted", "paper", 4.5),
    ("muted", "card", 4.5),
    ("accent", "paper", 3.0),
    ("bar", "paper", 3.0),
    ("bar", "card", 3.0),
)

RGBA = tuple[int, int, int, float]


class ThemeError(Exception):
    """A theme that cannot be used; `problems` lists every reason."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class Contrast(NamedTuple):
    scheme: str
    fg: str
    bg: str
    ratio: float
    floor: float

    @property
    def ok(self) -> bool:
        return self.ratio >= self.floor


@dataclass(frozen=True)
class Mark:
    """An install's own mark: `large` for 32 px and up, `small` (optional) for below it.
    Drawings are validated and re-serialised (`marksvg`); `digest` says which pair this is."""

    large: marksvg.Drawing
    small: marksvg.Drawing | None = None

    @property
    def digest(self) -> str:
        parts = [self.large, self.small or self.large]
        text = "\0".join(f"{d.viewbox}\0{d.attrs}\0{d.body}" for d in parts)
        return hashlib.sha256(text.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Theme:
    """A validated theme. Values are canonical: rebuilt from what was parsed."""

    name: str = ""
    light: dict[str, str] = field(default_factory=dict)
    dark: dict[str, str] = field(default_factory=dict)
    fonts: dict[str, str] = field(default_factory=dict)
    mark: Mark | None = None

    def css(self) -> str:
        """One `:root{}` block, then the dark blocks (the media query's, and the one a reader's
        choice of dark selects) shaped like `_shared.css`'s.
        The dark block restates the standard dark value of every name the theme sets in
        light only: the standard dark block comes first, so a later light `:root` would
        otherwise win in dark mode."""
        touched = set(self.light) | set(self.dark)
        light = self._pairs(0, touched)
        for key, stack in self.fonts.items():
            light += [(var, stack) for var in FONT_VARS[key]]
        dark = self._pairs(1, touched)
        out = ""
        if light:
            out += ":root{" + _block(light) + "\n}\n"
        if dark:
            # The same selectors as the standard sheet's dark blocks (`_shared.css`), which are
            # more specific than a bare `:root`: a theme's dark values must follow them there,
            # and win again when the reader has chosen dark (`data-theme`, the page menu).
            out += (
                "@media (prefers-color-scheme:dark){\n:root:not([data-theme=light]){"
                + _block(dark)
                + "\n}}\n"
                ":root[data-theme=dark]{" + _block(dark) + "\n}\n"
            )
        return out

    def _pairs(self, scheme: int, touched: set[str]) -> list[tuple[str, str]]:
        own = (self.light, self.dark)[scheme]
        # Light carries only what the theme sets in light; dark carries every name the
        # theme touches, falling back to the standard dark value.
        wanted = set(own) if scheme == 0 else touched
        pairs = [
            (key, own.get(key) or standard(key, scheme))
            for key in COLOUR_KEYS
            if key in wanted
        ]
        if "ink" in wanted:
            pairs.append(("rule", own.get("ink") or _RULE_STANDARD[scheme]))
        if "bar" in wanted:
            if "bar" in own:
                r, g, b, _ = parse_colour(own["bar"])  # type: ignore[misc]
                soft = _colour_text(r, g, b, _BAR_SOFT_ALPHA[scheme])
            else:
                soft = _BAR_SOFT_STANDARD[scheme]
            pairs.append(("bar-soft", soft))
        return pairs


def standard(key: str, scheme: int) -> str:
    """The standard value of a themable colour: 0 light, 1 dark."""
    if key in PAGE_COLOURS:
        return PAGE_COLOURS[key][scheme]
    return (design.light, design.dark)[scheme](key)


def _block(pairs: list[tuple[str, str]]) -> str:
    return "".join(f"\n  --{name}:{value};" for name, value in pairs)


# --- the value grammar -------------------------------------------------------------


def _colour_text(r: int, g: int, b: int, a: float) -> str:
    if a >= 1:
        return f"#{r:02x}{g:02x}{b:02x}"
    alpha = f"{a:.3f}".rstrip("0").rstrip(".")
    return f"rgba({r},{g},{b},{alpha})"


def parse_colour(value: str) -> RGBA | None:
    """(r, g, b, alpha) for a value of the colour grammar, else None."""
    if len(value) > _MAX_COLOUR:
        return None
    if _HEX.fullmatch(value):
        digits = value[1:]
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        r, g, b = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
        a = int(digits[6:8], 16) / 255 if len(digits) == 8 else 1.0
        return r, g, b, round(a, 3)
    m = _RGB.fullmatch(value)
    if m:
        r, g, b = (int(m[i]) for i in (1, 2, 3))
        a = float(m[4]) if m[4] is not None else 1.0
        if max(r, g, b) <= 255 and a <= 1:
            return r, g, b, a
    return None


def colour(value: object) -> str | None:
    """The canonical text of an acceptable colour, else None."""
    if not isinstance(value, str):
        return None
    parsed = parse_colour(value)
    return None if parsed is None else _colour_text(*parsed)


def font_stack(value: object) -> str | None:
    """The canonical text of an acceptable font stack, else None: comma-separated generic
    keywords and family names of letters, digits, space, underscore and hyphen, a name
    optionally in matching quotes; every family is emitted double-quoted."""
    if not isinstance(value, str) or not value.strip(" ") or len(value) > MAX_VALUE:
        return None
    out = []
    for part in value.split(","):
        part = part.strip(" ")
        if len(part) >= 2 and part[0] in "\"'" and part[-1] == part[0]:
            name = part[1:-1]
            if name != name.strip(" ") or not _FAMILY.fullmatch(name):
                return None
            out.append(f'"{name}"')
        elif part.lower() in _GENERIC:
            out.append(part.lower())
        elif part.lower() in _CSS_WIDE or not _FAMILY.fullmatch(part):
            return None
        else:
            out.append(f'"{part}"')
    return ",".join(out)


# --- contrast (WCAG 2.x) -----------------------------------------------------------


def _over(fg: RGBA, bg: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b, a = fg
    return (r * a + bg[0] * (1 - a), g * a + bg[1] * (1 - a), b * a + bg[2] * (1 - a))


def _luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def contrasts(
    theme: Theme, skip: frozenset[tuple[int, str]] = frozenset()
) -> list[Contrast]:
    """Every floor, on the effective values (the theme's, else the standard's) of each
    scheme, alpha composited. A surface with alpha sits on white (light) or black (dark);
    a text colour with alpha on the surface it is read on. `skip` holds (scheme, key)
    pairs whose value was refused: checks naming one are left out."""
    rows = []
    for scheme, own in enumerate((theme.light, theme.dark)):
        base = (255.0, 255.0, 255.0) if scheme == 0 else (0.0, 0.0, 0.0)

        def rgba(key: str, own: dict[str, str] = own, scheme: int = scheme) -> RGBA:
            parsed = parse_colour(own.get(key) or standard(key, scheme))
            if parsed is None:  # a standard value and a canonical one both parse
                raise RuntimeError(f"unparseable colour for {key}")
            return parsed

        for fg, bg, floor in CHECKS:
            if (scheme, fg) in skip or (scheme, bg) in skip:
                continue
            if bg == "accent":
                surface = _over(rgba("accent"), _over(rgba("paper"), base))
            else:
                surface = _over(rgba(bg), base)
            text = _over(rgba(fg), surface)
            rows.append(
                Contrast(("light", "dark")[scheme], fg, bg, ratio(text, surface), floor)
            )
    return rows


# --- parse and check ---------------------------------------------------------------


_SAFE_KEY = re.compile(r"[A-Za-z0-9_.-]{1,40}")


def _show(name: object) -> str:
    """A key as the problems name it: itself when it is plain, else only that it is not."""
    if isinstance(name, str) and _SAFE_KEY.fullmatch(name):
        return repr(name)
    return "(a name with characters outside letters, digits and . _ -)"


def _unknown(
    where: str, key: str, valid: tuple[str, ...], hint_from: dict[str, str]
) -> str:
    if key in hint_from:
        return f"{where} {_show(key)} {hint_from[key]}"
    near = difflib.get_close_matches(key, valid, n=1, cutoff=0.5)
    tail = f"; nearest: {near[0]}" if near else f"; known: {', '.join(valid)}"
    return f"{where} {_show(key)} is not a theme key{tail}"


def _hints(*, colours: bool) -> dict[str, str]:
    """What to say for a name that exists but is not this table's to set."""
    hints = {
        v.name: "is locked: a theme may not change it"
        for v in design.VALUES
        if v.kind == design.LOCKED
    }
    hints.update({k: "is locked: a theme may not change it" for k in _PAGE_LOCKED})
    for key in FONT_KEYS if colours else COLOUR_KEYS:
        hints[key] = (
            "is a font: set it under [fonts]"
            if colours
            else "is a colour: set it under [light] and [dark]"
        )
    return hints


def _drawing(
    base: str | None, key: str, value: object, problems: list[str]
) -> marksvg.Drawing | None:
    """The drawing `[mark] <key>` names, a path relative to the theme file (`base` is its
    directory), or None with what is wrong added to `problems`. Problems never quote the
    path or the drawing's text."""
    where = f"[mark] {key}"
    parts = value.replace("\\", "/").split("/") if isinstance(value, str) else []
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 255
        or "\0" in value
        or os.path.isabs(value)
        or value.startswith(("/", "\\"))
        or ".." in parts
        or "" in parts
    ):
        problems.append(
            f"{where}: must be a file name relative to the theme file, inside its directory"
        )
        return None
    if base is None:
        problems.append(f"{where}: can only be read when the theme comes from a file")
        return None
    # A link is fine (a ConfigMap mount is made of them) when it resolves inside the theme
    # file's directory. The resolved path is what is opened, with no further following, no
    # blocking on a pipe, and the kind and size read from the open descriptor.
    home = os.path.realpath(base)
    path = os.path.realpath(os.path.join(base, value))
    if os.path.commonpath([home, path]) != home:
        problems.append(
            f"{where}: resolves to a place outside the theme file's directory"
        )
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        problems.append(f"{where}: cannot be read ({type(exc).__name__})")
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            problems.append(f"{where}: is not a file")
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(marksvg.MAX_BYTES + 1)
    except OSError as exc:
        problems.append(f"{where}: cannot be read ({type(exc).__name__})")
        return None
    finally:
        os.close(fd)
    found, issues = marksvg.check(data)
    problems.extend(f"{where}: {issue}" for issue in issues)
    return found


def _mark(raw: object, base: str | None, problems: list[str]) -> Mark | None:
    """The `[mark]` table: `file` (required) and `small` (optional)."""
    if not isinstance(raw, dict):
        problems.append("[mark] must be a table")
        return None
    start = len(problems)
    for key in raw:
        if key not in _MARK_KEYS:
            problems.append(_unknown("[mark]", key, _MARK_KEYS, {}))
    if "file" not in raw:
        problems.append("[mark] file: is required (the drawing for 32 px and up)")
    large = _drawing(base, "file", raw["file"], problems) if "file" in raw else None
    small = _drawing(base, "small", raw["small"], problems) if "small" in raw else None
    if len(problems) > start or large is None:
        return None
    return Mark(large, small)


def check(data: bytes, base: str | None = None) -> tuple[Theme | None, list[str]]:
    """The theme in `data` and no problems, or None and every problem found. Problems name
    keys and reasons, never the value that was refused. `base` is the directory of the file
    `data` came from: a `[mark]` drawing is a path relative to it, so with none (the bytes
    alone) a `[mark]` is a problem."""
    if len(data) > MAX_BYTES:
        return None, [f"the file is larger than {MAX_BYTES // 1024} KiB"]
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except UnicodeDecodeError:
        return None, ["the file is not UTF-8"]
    except tomllib.TOMLDecodeError as exc:
        # tomllib's own message can quote a character of the file: say only where.
        line, col = getattr(exc, "lineno", None), getattr(exc, "colno", None)
        where = f" at line {line}, column {col}" if line and col else ""
        return None, [f"the file is not valid TOML{where}"]
    problems: list[str] = []
    for key in raw:
        if key not in _TOP_KEYS:
            problems.append(_unknown("the file's key", key, _TOP_KEYS, {}))
    version = raw.get("schema")
    if type(version) is not int or version != SCHEMA:  # not 1.0, not True
        problems.append(f"schema must be the whole number {SCHEMA}")
    name = raw.get("name", "")
    if not isinstance(name, str) or (name and not _NAME.fullmatch(name)):
        problems.append(
            "name must be 1 to 64 characters of letters, digits, space, . _ -"
        )
        name = ""
    tables: dict[str, dict] = {}
    for table in ("light", "dark", "fonts"):
        value = raw.get(table, {})
        if isinstance(value, dict):
            tables[table] = value
        else:
            problems.append(f"[{table}] must be a table")
            tables[table] = {}
    out_mark = _mark(raw["mark"], base, problems) if "mark" in raw else None
    out = Theme(name=name, mark=out_mark)
    invalid: set[tuple[int, str]] = set()
    for scheme, table in enumerate(("light", "dark")):
        for key, value in tables[table].items():
            where = f"[{table}]"
            if key not in COLOUR_KEYS:
                problems.append(_unknown(where, key, COLOUR_KEYS, _hints(colours=True)))
                continue
            text = colour(value)
            if text is None:
                problems.append(
                    f"{where} {key}: not a colour; use #rgb, #rrggbb, #rrggbbaa,"
                    " rgb(r,g,b) or rgba(r,g,b,a) with plain numbers"
                )
                invalid.add((scheme, key))
            else:
                (out.light, out.dark)[scheme][key] = text
    for key, value in tables["fonts"].items():
        if key not in FONT_KEYS:
            problems.append(_unknown("[fonts]", key, FONT_KEYS, _hints(colours=False)))
            continue
        text = font_stack(value)
        if text is None:
            problems.append(
                f"[fonts] {key}: not a font stack; use up to {MAX_VALUE} characters of"
                " comma-separated family names (letters, digits, space, _ -) and generic"
                " keywords such as sans-serif"
            )
        else:
            out.fonts[key] = text
    for row in contrasts(out, frozenset(invalid)):
        if not row.ok:
            problems.append(
                f"contrast: {row.scheme} {row.fg} on {row.bg} is {row.ratio:.2f}:1,"
                f" below the {row.floor:g}:1 floor"
            )
    return (None, problems) if problems else (out, [])


def check_file(path: str) -> tuple[Theme | None, list[str]]:
    """`check` of a file, which must be readable and no larger than the cap; a `[mark]`
    drawing is read from beside it."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        return None, [f"cannot be read ({type(exc).__name__})"]
    return check(data, os.path.dirname(os.path.abspath(path)))


def parse(data: bytes | str, base: str | None = None) -> Theme:
    """A validated theme, or `ThemeError` listing every problem. `base`: see `check`."""
    theme, problems = check(
        data.encode("utf-8") if isinstance(data, str) else data, base
    )
    if theme is None:
        raise ThemeError(problems)
    return theme


def load(path: str) -> Theme:
    theme, problems = check_file(path)
    if theme is None:
        raise ThemeError(problems)
    return theme


# --- the theme in force ------------------------------------------------------------

_UNSET: object = object()
_forced: object = _UNSET
_loaded: tuple[str, Theme] | None = None


def active() -> Theme | None:
    """The theme `REAM_THEME_FILE` names (read once per path), None when unset. A file
    that fails raises `ThemeError`: start-up has refused such a file already."""
    global _loaded
    if _forced is not _UNSET:
        return _forced  # type: ignore[return-value]
    from ream import settings

    path = settings.theme_file()  # not `current()`: the gallery asks on every render
    if not path:
        return None
    if _loaded is None or _loaded[0] != path:
        _loaded = (path, load(path))
    return _loaded[1]


def css() -> str:
    """The theme's CSS, empty with no theme (the standard look, byte for byte)."""
    theme = active()
    return "" if theme is None else theme.css()


def describe() -> dict:
    """What `GET /api/v1/theme` and the MCP `get_theme` answer: the effective value of every
    themable colour in each scheme and of each font stack (the theme's, else the standard
    look's), the page stylesheet that carries it, whether the install has its own `mark` (a
    boolean: the drawing is not sent), and an `etag` of the whole. With no theme it is the
    standard look and `name` is None. No file text, only validated values."""
    theme = active()
    own = theme or Theme()
    body: dict = {
        "schema": SCHEMA,
        "name": (theme.name or None) if theme else None,
        "light": {k: own.light.get(k) or standard(k, 0) for k in COLOUR_KEYS},
        "dark": {k: own.dark.get(k) or standard(k, 1) for k in COLOUR_KEYS},
        "fonts": {k: own.fonts.get(k) or design.light(k) for k in FONT_VARS},
        "stylesheet": "/_shared.css",
        "mark": own.mark is not None,
    }
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    )
    if (
        own.mark is not None
    ):  # the drawing is not in the answer, but a change to it is one
        digest.update(own.mark.digest.encode())
    body["etag"] = digest.hexdigest()[:32]
    return body


def reset() -> None:
    """Forget the loaded file, so the next `active()` reads it again."""
    global _loaded
    _loaded = None


@contextlib.contextmanager
def override(theme: Theme | None) -> Iterator[None]:
    """Force the theme in force (None: no theme) until the block ends (tests). Process-wide,
    like `settings.override`."""
    global _forced
    before = _forced
    _forced = theme
    try:
        yield
    finally:
        _forced = before
