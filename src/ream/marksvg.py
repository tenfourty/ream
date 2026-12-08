"""The one SVG reader an install's own mark goes through (docs/agent/specs/2026-12-08-theming-design.md,
"Security notes"; docs/decisions.md, 8 Dec 2026, question 4).

A theme's `[mark]` drawing is inlined into every gallery page and served as the tab icon, so
it is held to an allowlist, never a blocklist: a fixed set of drawing elements and attributes,
`class` only `mark-i` or `mark-l` (the two classes the gallery's stylesheet colours, so the
mark follows the theme and the reader's light or dark setting), no external reference of any
kind, 16 KiB at most. What is emitted is rebuilt from what was parsed, never the file's bytes.

Stdlib only (`theme-check` runs where only the client is installed). The parse is expat's own,
with no DOCTYPE, no entity declaration and no processing instruction allowed at all, so there
is nothing to expand and nothing to fetch. Problems name the element or attribute and the
reason, never a value, and are listed together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.parsers import expat

MAX_BYTES = 16 * 1024
MAX_ELEMENTS = 400
MAX_DEPTH = 24
SVG_NS = "http://www.w3.org/2000/svg"
CLASSES = frozenset({"mark-i", "mark-l"})

ELEMENTS = frozenset(
    {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
)
ATTRIBUTES = frozenset(
    {
        "d",
        "points",
        "x",
        "y",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "width",
        "height",
        "viewBox",
        "fill",
        "stroke",
        "stroke-width",
        "stroke-linecap",
        "stroke-linejoin",
        "transform",
        "class",
    }
)
# What the root svg may carry: its box, and the inherited paint of the whole drawing. Its
# `width`, `height` and `class` are dropped (the gallery sizes and classes the mark itself).
_ROOT_KEPT = ("fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin")
_ROOT_DROPPED = frozenset({"width", "height"})
# The whitespace of an HTML attribute list, and nothing a Unicode `split()` would add.
_ASCII_SPACE = " \t\n\f\r"

_ANY_VALUE = re.compile(r"[A-Za-z0-9 \t\r\n.,#%()+_-]{0,8192}")
_PATH_DATA = re.compile(r"[MmLlHhVvCcSsQqTtAaZz0-9eE.,+ \t\r\n-]{0,12288}")
_POINTS = re.compile(r"[0-9eE.,+ \t\r\n-]{0,12288}")
_NUMBER = r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_VIEWBOX = re.compile(
    rf"\s*({_NUMBER})[\s,]+({_NUMBER})[\s,]+({_NUMBER})[\s,]+({_NUMBER})\s*"
)
_CALL = re.compile(r"([A-Za-z_-][A-Za-z0-9_-]*)\s*\(")
_URL = re.compile(r"url\s*\(", re.IGNORECASE)
# The only functions a value may call: colours and transforms. `url(`, `image-set(`, `var(`,
# `src(` and the rest of the ways CSS fetches or indirects are not on the list.
_FUNCTIONS = frozenset(
    {
        "rgb",
        "rgba",
        "hsl",
        "hsla",
        "matrix",
        "translate",
        "scale",
        "rotate",
        "skewx",
        "skewy",
    }
)
_PLAIN = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_MAX_PROBLEMS = 12


def show(name: object) -> str:
    """A name as a problem gives it: itself when plain, else only that it is not."""
    if isinstance(name, str) and _PLAIN.fullmatch(name):
        return repr(name)
    return "(a name with characters outside letters, digits and . _ -)"


@dataclass(frozen=True)
class Drawing:
    """A validated drawing: `viewbox` and the root's own paint (`attrs`, already escaped
    text of the form ` fill="none"`), and the re-serialised `body` that goes inside the
    `<svg>` an install's page or icon wraps it in."""

    viewbox: str
    attrs: str
    body: str


class _Refused(Exception):
    """A document that cannot be read on at all."""


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list[_Node] = field(default_factory=list)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _attrs_text(attrs: dict[str, str]) -> str:
    return "".join(f' {key}="{_escape(value)}"' for key, value in attrs.items())


def _serialise(node: _Node) -> str:
    inner = "".join(_serialise(child) for child in node.children)
    head = f"{node.tag}{_attrs_text(node.attrs)}"
    return f"<{head}>{inner}</{node.tag}>" if inner else f"<{head}/>"


def _value_problem(name: str, value: str) -> str | None:
    """Why `value` may not be the value of attribute `name`, or None."""
    if name == "class":
        if value.strip(_ASCII_SPACE) not in CLASSES:
            return "may only be mark-i or mark-l"
        return None
    if name == "d":
        return None if _PATH_DATA.fullmatch(value) else "is not path data"
    if name == "points":
        return None if _POINTS.fullmatch(value) else "is not a list of points"
    if name == "viewBox":
        return None if _viewbox(value) else "is not four numbers with a positive size"
    if _URL.search(value):
        return "may not hold url("
    if not _ANY_VALUE.fullmatch(value):
        return "holds a character outside letters, digits and . , # % ( ) + - _"
    for call in _CALL.findall(value):
        if call.lower() not in _FUNCTIONS:
            return "calls a function a drawing may not"
    return None


def _viewbox(value: str) -> str | None:
    found = _VIEWBOX.fullmatch(value)
    if found is None:
        return None
    x, y, width, height = (float(part) for part in found.groups())
    if not (0 < width <= 1e6 and 0 < height <= 1e6 and abs(x) <= 1e6 and abs(y) <= 1e6):
        return None
    return " ".join(found.groups())


class _Reader:
    """Collects a drawing's problems while expat reads it, then the tree."""

    def __init__(self) -> None:
        self.problems: dict[str, None] = {}
        self.stack: list[_Node] = []
        self.root: _Node | None = None
        self.elements = 0
        self.skip = (
            0  # depth inside an element already refused: its contents are not judged
        )

    def note(self, problem: str) -> None:
        if len(self.problems) < _MAX_PROBLEMS:
            self.problems[problem] = None

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.elements += 1
        if self.skip:
            self.skip += 1
            return
        if self.elements > MAX_ELEMENTS:
            self.note(f"has more than {MAX_ELEMENTS} elements")
            raise _Refused
        if len(self.stack) >= MAX_DEPTH:
            self.note(f"nests elements more than {MAX_DEPTH} deep")
            raise _Refused
        ns, _, local = name.rpartition(" ")
        shown = show(local)
        if ns != SVG_NS:
            if self.root is None:
                self.note(f"the root must be an svg in the namespace {SVG_NS} (xmlns)")
            else:
                self.note(f"element {shown} is not in the svg namespace")
            self.skip = 1
            return
        if local not in ELEMENTS:
            self.note(f"element {shown} is not allowed")
            self.skip = 1
            return
        if self.root is None and local != "svg":
            self.note("the root must be an svg element")
            self.skip = 1
            return
        if self.root is not None and local == "svg":
            self.note("an svg inside the drawing is not allowed")
            self.skip = 1
            return
        kept: dict[str, str] = {}
        for key, value in attrs.items():
            if " " in key or key not in ATTRIBUTES:
                self.note(
                    f"attribute {show(key.rpartition(' ')[2])} on {shown} is not allowed"
                )
                continue
            if self.root is None and key in _ROOT_DROPPED:
                continue
            if self.root is None and key != "viewBox" and key not in _ROOT_KEPT:
                self.note(f"attribute {key} on the root svg is not allowed")
                continue
            if self.root is not None and key == "viewBox":
                self.note(
                    f"attribute viewBox on {shown} is only allowed on the root svg"
                )
                continue
            problem = _value_problem(key, value)
            if problem:
                self.note(f"attribute {key} on {shown} {problem}")
                continue
            kept[key] = value.strip(_ASCII_SPACE) if key == "class" else value
        node = _Node(local, kept)
        if self.stack:
            self.stack[-1].children.append(node)
        else:
            self.root = node
        self.stack.append(node)

    def end(self, _name: str) -> None:
        if self.skip:
            self.skip -= 1
        else:
            self.stack.pop()

    def text(self, data: str) -> None:
        if data.strip():
            self.note("holds text, which a drawing may not")


def _parse(text: str, reader: _Reader) -> None:
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartElementHandler = reader.start
    parser.EndElementHandler = reader.end
    parser.CharacterDataHandler = reader.text
    parser.StartCdataSectionHandler = lambda: reader.note(
        "holds text, which a drawing may not"
    )

    def refuse(what: str):
        def handler(*_args: object) -> None:
            reader.note(f"holds {what}, which is not allowed")
            raise _Refused

        return handler

    parser.StartDoctypeDeclHandler = refuse("a DOCTYPE")
    parser.EntityDeclHandler = refuse("an entity declaration")
    parser.ProcessingInstructionHandler = refuse("a processing instruction")
    # Comments are dropped: no handler. A prefixed namespace declaration is harmless unused
    # and refused where used (every name in it fails the namespace or attribute check).
    parser.Parse(text, True)


def check(data: bytes) -> tuple[Drawing | None, list[str]]:
    """The drawing in `data` and no problems, or None and every problem found."""
    if len(data) > MAX_BYTES:
        return None, [f"is larger than {MAX_BYTES // 1024} KiB"]
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, ["is not UTF-8"]
    # Before the parse, on the text as it will be read: a declaration expat would act on.
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        return None, ["holds a DOCTYPE or entity declaration, which is not allowed"]
    reader = _Reader()
    try:
        _parse(text, reader)
    except _Refused:
        return None, list(reader.problems)
    except expat.ExpatError as exc:
        # Only where, never expat's wording, which can quote a name from the file.
        return None, [
            f"is not well-formed SVG at line {exc.lineno}, column {exc.offset}"
        ]
    problems = list(reader.problems)
    root = reader.root
    if root is not None and not problems:
        box = _viewbox(root.attrs.get("viewBox", ""))
        if box is None:
            problems.append(
                "the root svg needs a viewBox of four numbers with a positive size"
            )
        else:
            root.attrs["viewBox"] = box
    if root is None and not problems:
        problems.append("holds no svg element")
    if problems or root is None:
        return None, problems
    own = {key: root.attrs[key] for key in _ROOT_KEPT if key in root.attrs}
    body = "".join(_serialise(child) for child in root.children)
    return Drawing(root.attrs["viewBox"], _attrs_text(own), body), []
