"""The bounded html5lib parse, for the readers that need a page as a browser's tree builder reads it:
the section readings (`sections.py`) and the secret scan's exact path (`scan._exact_views`).
Neither imports the other's module for it: this one imports `scan` (its clock and `ScanTimeout`)
and `scan` imports this one only inside the function that uses it.

`parse` stops a parse past a `scan._Deadline` (CPU and wall clock), past its node and attribute
caps (`MAX_TREE_NODES`, `MAX_TREE_ATTRS`, counted on the deadline) and, through `on_token`, shows
every token the tokenizer makes to a caller. It does not catch html5lib's own exceptions: a
caller maps them (`sections._html5lib_refusal`; the scan refuses the page on any of them).

html5lib 1.1 is a pinned dependency and reads some pages differently from the WHATWG parsing
spec (the copy in use: 13.2.6.4.7 "in body" and the sections named below). Where the difference
changes how a page tokenizes or what is on the tree, it is patched here, in our own copy of html5lib's insertion modes, tree builder and parser
(`parse(patched=True)`; html5lib's module, and any `HTMLParser` of anyone else's, is never
changed), each patch with its spec section and a test in `tests/test_htmltree.py`:

  1. special elements (13.2.4.2 and the list in 13.2.4.3): the spec adds `details`, `dir`,
     `figcaption`, `hgroup`, `keygen`, `main`, `search`, `source`, `summary`, `template` and
     `track`, and has no `command`, `image` or `isindex`; they decide where an unmatched end
     tag stops and which element a formatting end tag adopts;
  2. `dialog` and `search` start tags close a `p` in button scope, and `</search>` is a block end
     tag (13.2.6.4.7; html5lib has `dialog` for end tags only);
  3. `rb` and `rtc` start tags (13.2.6.4.7), and `rp`/`rt` generate implied end tags except for
     `rtc`; implied end tags also pop `rb` and `rtc` (13.2.6.3);
  4. `command` and `isindex` start tags are ordinary elements, not void or rewritten (13.2.6.4.7);
  5. `template`: its start tag in body, head and table, its end tag, the stack of template
     insertion modes and the "in template" mode (13.2.6.4.7, 13.2.6.4.4, 13.2.6.4.18), and
     `template` as a scope boundary (13.2.4.2; `treebuilders.base.listElementsMap`). Not done: a
     template with a `for` attribute (its insertion target), a template after the head element,
     and the fragment case;
  8. "in column group" (13.2.6.4.12): with a template as the current node a token that is not
     `col`, `html`, `template` or a comment or space is ignored (html5lib pops the template and
     reads it in the table), a template start or end tag goes through "in head";
  6. foreign content, an end tag `br` or `p` (13.2.6.5): pop foreign elements to an HTML or
     integration-point node, then handle the token by the current HTML insertion mode (html5lib
     looks for a foreign element of that name first);
  7. `select` (13.2.6.4.7, 2025 text): the current spec has no "in select" insertion mode, a
     `select` is an ordinary element (a start tag with one in scope pops it first) and
     `</select>` a block end tag; html5lib still has the legacy mode where every tag in a select
     is ignored. Browsers differ, so `parse(relaxed_select=True)` reads `select` tags as the
     spec does and the default reads them as html5lib does; a caller that must find what either
     shows parses twice;
  9. foster parenting (13.2.6.1): a template nearer the top of the stack than the last table
     (or with no table) is the foster parent, and the node goes at the END of its contents.
     html5lib puts it before the table, or in the root element when there is no table, which
     is before the template's rows where Chromium shows it after them (checked in Chromium
     1217: `<template><tr>B<td>A</td></tr></template>` reads `A` then `B`), so the text of the
     tree (`scan._dom_texts`) joins what a browser joins. The adoption agency then calls
     `insertBefore(node, None)` on that template, which html5lib's etree node cannot do: it appends
     (the DOM's meaning of a null reference).

  10. "clear the stack back to a table / table body / table row context" (13.2.6.4.9, .13, .14) stops
     at an HTML `table`, `tbody`, `tr`, `template` or `html` element only. html5lib (and item 5's
     copy) stopped at any element of that NAME, so a MathML or SVG `template` or `tr` (what
     `<math><svg><template>` makes) held a row's start tag inside the foreign element, where
     Chromium pops it: the text after it sat inside `<math>` in the tree, and after it in the page
     (`<table><tr><math><mtext>AKIA<tr><td>x</td></tr>IOS...`: the tree is read in DOM order, so
     the key was in two pieces);
  11. `<![CDATA[` where the current node is an HTML or MathML text integration point (`mi`, `mo`,
     `mn`, `ms`, `mtext`, `annotation-xml`, SVG `desc`, `title`, `foreignObject`): the
     specification reads a CDATA section there (13.2.5.42; its text is the node's), as Chrome 157
     does, and older Chromium builds (such as 1217) a bogus comment (its text is not text, and it ends at
     the first `>`). Browsers differ, as
     with `select` (item 7), so `parse(cdata_comment=True)` reads it as Chromium does and the
     default as the specification does; a caller that must find what either shows parses twice
     (`<math><mtext>AKIA<![CDATA[x]]>IOS...` is `AKIAxIOS...` in one and `AKIAIOS...` in the
     other).
  12. `</td>`, `</th>` in a cell and `</caption>` in a caption (13.2.6.4.14, .11, and the cell
     they close for a table-part start tag): pop to an HTML element of that name; html5lib popped
     to the first node of that name, which an svg or math `td`, `th` or `caption` is, leaving the
     real cell or caption open and the parse in foreign content while a browser is in HTML.

  13. an end tag `br` in body sets frameset-ok to "not ok" (13.2.6.4.7), as the `br` start tag it
     acts as does; html5lib's did not, so `</br><frameset>` made a frameset page and dropped
     the rest of it. The other tokens that set it (a non-space character, `pre`, `listing`, `li`,
     `dd`, `dt`, `button`, `applet`, `marquee`, `object`, `table`, `area`, `br`, `embed`, `img`,
     `keygen`, `wbr`, a visible `input`, `hr`, `textarea`, `xmp`, `iframe`, `select`, `body`,
     `template`) were each read in html5lib and set it already.

Item 1 also adds the special foreign elements html5lib lacks (it has only svg `foreignObject`):
MathML `mi`, `mo`, `mn`, `ms`, `mtext` and `annotation-xml`, svg `desc` and `title`. Without them
an end tag the spec ignores (`</x>`, and `</a>` or `</font>` out of scope) walked past an
integration point, popped a foreign element of that name and left html5lib in foreign content
while a browser stays in HTML.

  14. the "any other end tag" of body matches an HTML element of that name only (html5lib matched
     the name first, so `<svg><desc><b></desc>` popped the desc, an integration point, and the
     parse stayed in foreign content while a browser stays in HTML).

Both pops of an unmatched end tag, in body and past an integration point, are now
namespace-aware. The other pops by name (`</p>`, a block, `li`, a heading, `applet`/`marquee`/`object`, the table
end tag) are not patched: each is guarded by a scope test that is namespace-aware, and the
boundary list of the default scope has every element that can hold such a foreign element open
under an integration point (`desc`, `foreignObject`, `annotation-xml`, `mi`...); the table scope
is the one whose boundaries are only `html`, `table` and `template`, which is why 12 and the
clears (item 10) are needed. That is an argument, not a proof, and a new row in
`tests/test_htmltree.py` is the way to show it wrong.

Not patched, and so a limit of this parse (the scan names them in its own docstring): `<template for>`
and fragment parsing.
"""

from __future__ import annotations

import functools
import gc
import threading

from ream import scan

# How many of html5lib's tokenizer steps (and tokens and queued errors) go by between
# two looks at the clock. A step is one call of a tokenizer state (a run of characters,
# not a token): a start tag of 60,000 attributes is one token but some 180,000 steps, and
# html5lib compares each new attribute name with every earlier one inside it, so only a
# check between steps can stop it. Each step's own work is bounded by the page cap (one
# comparison loop or one string join over at most SECTION_PAGE_MAX). Two things a step
# could queue without bound: the input stream's per-character error list, switched off
# (`_watch`); and the tokenizer's own queue (one error per NUL inside CDATA, say),
# whose items `__iter__` counts toward the same look as it yields them. The tree
# builder's work for ONE token is the third, and a token can cost much: html5lib's rebuild
# of the active formatting elements tested every stale entry against the whole stack of
# open elements, and `elementInScope` walks that stack up to 12 times for one `</h1>`.
# So the clock is looked at after every token the tokenizer yields, in `_reconstruct`
# (a set lookup instead of the list scans) and before every `elementInScope`. Work
# between two looks is then one call of html5lib's own tree code over at most the page
# cap: the longest gap measured is under half a second of CPU (0.40 s, from a
# garbage-collection pass after the parse; 0.23 s inside the parse), over pages of 60,000 to 140,000 open
# elements built to stress each path (`</h1>`, `</p>`, `</y>`, `<li>`, `</body>`,
# foster parenting, adoption agency, formatting rebuild:
# `tests/test_sections.py::test_the_clock_is_looked_at_often_inside_the_tree_work`). Not every
# list walk of html5lib's tree builder has a look of its own (the adoption agency's
# `index` calls, an unmatched end tag's walk): each runs once or a bounded few times per
# token, over the stack, and the per-token look bounds the rest.
_CHECK_EVERY = 64

# What one slot's section readings may build, in tree nodes and in attribute entries, counted
# together over every parse the slot makes (`verify` parses twice and keeps the first tree).
# Neither the page cap nor the clock bounds it: html5lib re-opens every stale formatting
# element at each paragraph, so a few hundred distinct `<b x=i>` tags and a thousand `<p>`
# build hundreds of thousands of nodes from 9 KB (560,000 nodes, 496 MB peak), and each
# re-opened element copies its whole attribute dictionary, so a few wide tags do the same
# with entries. A node is an element or a comment; an entry is one attribute of an element,
# charged where the tree builder sets it and where it copies it (`_counted`: the rebuild's
# and the adoption agency's copies are counted too). No real page is near either: the
# pages agents update run 40-140 KB with one element to 30 bytes or more (about 17,000 nodes
# and 65,000 entries at the 512 KB cap), and the stress pages below (up to 140,000 open
# elements) stay under them. Past either the reading ends with `TreeCapExceeded`, a
# `scan.ScanTimeout` (the section readings answer it as the deadline's); the scan's exact path
# refuses it as `scan.ScanTooComplex`, since the same page will not fit on a retry.
MAX_TREE_NODES = 150_000
MAX_TREE_ATTRS = 300_000


@functools.cache
def _watched_class():
    from html5lib import _tokenizer
    from html5lib.constants import tokenTypes

    class _WatchedTokenizer(_tokenizer.HTMLTokenizer):
        # html5lib's loop reads `self.state` once per step and calls it, so reading it
        # is the one place every step passes through. Assigning it is unchanged.
        @property
        def state(self):
            self._tick()
            return self._state

        @state.setter
        def state(self, value) -> None:
            self._state = value

        def _tick(self) -> None:
            self._steps += 1
            if not self._steps % _CHECK_EVERY:
                scan._check_deadline(self._deadline)

        def __iter__(self):
            # Every token and every parse error that comes out counts as a step and is
            # followed by a look at the clock (the tree work for one token can be long), so a
            # queue that one step filled is drained under the clock as well.
            on_token, rename = self._on_token, self._rename_select
            for item in super().__iter__():
                self._tick()
                scan._check_deadline(self._deadline)
                if rename and item["type"] in _TAG_TOKENS and item["name"] == "select":
                    item["name"] = RELAXED_SELECT
                if on_token is not None:
                    on_token(item, self)
                yield item

        def markupDeclarationOpenState(self):
            probe = self._cdata_probe
            if self._cdata_comment or probe is not None:
                char = self.stream.char()
                self.stream.unget(char)
                open_elements = self.parser.tree.openElements
                if (
                    char == "["
                    and open_elements
                    and _integration_point(open_elements[-1])
                ):
                    if probe is not None:
                        probe.append(
                            True
                        )  # the page reads differently with `cdata_comment`
                    if self._cdata_comment:
                        # item 11: `<![CDATA[` is a bogus comment in an integration point
                        self.tokenQueue.append(
                            {
                                "type": tokenTypes["ParseError"],
                                "data": "expected-dashes-or-doctype",
                            }
                        )
                        self.state = self.bogusCommentState
                        return True
            return super().markupDeclarationOpenState()

    return _WatchedTokenizer


def _reconstruct(tree, deadline):
    """html5lib's `reconstructActiveFormattingElements` with the same result, but one pass
    over the open elements to build a set of them (its own tests every stale entry against
    the list: entries x open elements per call, minutes on a page under the cap), and a
    look at the clock on each call and every `_CHECK_EVERY` entries it re-opens."""
    from html5lib.treebuilders.base import Marker

    active = tree.activeFormattingElements
    if not active:
        return
    scan._check_deadline(deadline)
    marker = Marker
    i = len(active) - 1
    entry = active[i]
    if entry is marker or entry in tree.openElements:
        return
    open_ids = {id(e) for e in tree.openElements}
    while entry is not marker and id(entry) not in open_ids:
        if i == 0:
            i = -1
            break
        i -= 1
        entry = active[i]
        if not i % _CHECK_EVERY:
            scan._check_deadline(deadline)
    while True:
        i += 1
        entry = active[i]
        clone = entry.cloneNode()
        element = tree.insertElement(
            {
                "type": "StartTag",
                "name": clone.name,
                "namespace": clone.namespace,
                "data": clone.attributes,
            }
        )
        active[i] = element
        if element == active[-1]:
            break
        if not i % _CHECK_EVERY:
            scan._check_deadline(deadline)


def _in_scope(tree, deadline, original, *args, **kwargs):
    """`elementInScope`, after a look at the clock: html5lib calls it several times for one
    token (12 for each `</h1>`), each walking the whole stack of open elements."""
    scan._check_deadline(deadline)
    return original(*args, **kwargs)


# the token types of a start and an end tag (`html5lib.constants.tokenTypes`): 3 and 4
_TAG_TOKENS = frozenset([3, 4])
_MATHML = "http://www.w3.org/1998/Math/MathML"
_SVG = "http://www.w3.org/2000/svg"
_INTEGRATION_POINTS = {
    _MATHML: frozenset(["mi", "mo", "mn", "ms", "mtext", "annotation-xml"]),
    _SVG: frozenset(["foreignobject", "desc", "title"]),
}


def _integration_point(node) -> bool:
    """Whether `node` is a MathML text integration point or an HTML integration point
    (annotation-xml whatever its encoding: over-read)."""
    names = _INTEGRATION_POINTS.get(node.namespace)
    return names is not None and node.name.lower() in names


# what `parse(relaxed_select=True)` calls a `select` tag, to the tree builder: a name no page
# can write (a tag name has no space), so the legacy select mode never sees it
RELAXED_SELECT = "relaxed select"


def _watch(
    tokenizer,
    deadline,
    on_token=None,
    rename_select=False,
    cdata_comment=False,
    cdata_probe=None,
) -> None:
    """Make `tokenizer` (html5lib's) ask about `deadline` every `_CHECK_EVERY` steps.
    Done by changing its class, because html5lib makes the tokenizer itself and offers
    no way to give it another. Also stops the input stream from queueing one parse error
    per control character (`reportCharacterErrors`): a page of 500,000 of them queued as
    many errors inside one step, drained in quadratic time. Nothing here reads parse
    errors, so the tree is the same (`tests/test_sections.py`)."""
    watched = _watched_class()
    if not isinstance(tokenizer, watched):
        tokenizer.__class__ = watched
        # What was assigned to `state` so far is in the instance; the property reads `_state`.
        tokenizer._state = tokenizer.__dict__.pop("state")
    tokenizer._steps = 0
    tokenizer._deadline = deadline
    tokenizer._on_token = on_token
    tokenizer._rename_select = rename_select
    tokenizer._cdata_comment = cdata_comment
    tokenizer._cdata_probe = cdata_probe
    tokenizer.stream.reportCharacterErrors = None


class TreeCapExceeded(scan.ScanTimeout):
    """The parse passed its node or attribute limit: a `scan.ScanTimeout` for every caller
    that does not tell it apart (the section readings: 503 with `Retry-After`, as documented).
    The scan's exact path (`scan._exact_views`) does, and turns it into `scan.ScanTooComplex`:
    a page that cannot fit its caps will not fit on a retry."""


class _TreeCap(Exception):
    """The tree passed its node or attribute limit (private: `parse` turns it into
    `TreeCapExceeded` once the half-built tree is out of reach)."""


def _counted(tree, deadline) -> None:
    """Make `tree`'s element and comment classes charge `deadline` (the slot's budget, so
    both parses of a `verify` share it) for each node, and the element class for each
    attribute entry set or copied, ending the parse with `_TreeCap` past the limits.
    Subclasses, so the copies that `cloneNode` makes (it builds `type(self)`) are charged too."""

    def charge(nodes: int, attrs: int) -> None:
        deadline.nodes += nodes
        deadline.attrs += attrs
        if deadline.nodes > MAX_TREE_NODES or deadline.attrs > MAX_TREE_ATTRS:
            raise _TreeCap

    class Comment(tree.commentClass):
        def __init__(self, *args, **kwargs):
            charge(1, 0)
            super().__init__(*args, **kwargs)

    base = tree.elementClass

    class Element(base):
        def __init__(self, *args, **kwargs):
            charge(1, 0)
            super().__init__(*args, **kwargs)

        def _set_attributes(self, attributes):
            charge(0, len(attributes) if attributes else 0)
            base.attributes.fset(self, attributes)

        attributes = property(base.attributes.fget, _set_attributes)

        def cloneNode(self):
            # copies the dictionary without the setter
            charge(0, len(self._element.attrib))
            return super().cloneNode()

    tree.elementClass = Element
    tree.commentClass = Comment


# ---- the patches (see the module docstring) -------------------------------------------------

_HTML = "http://www.w3.org/1999/xhtml"
_SPECIAL_ADDED = (
    "details dir figcaption hgroup keygen main search source summary template track"
)
_SPECIAL_REMOVED = "command image isindex"
# special foreign elements html5lib lacks (13.2.4.2; it has only svg `foreignObject`): an end tag
# stops at them, so it cannot pop a foreign element of the same name from outside the integration point
_MATHML = "http://www.w3.org/1998/Math/MathML"
_SVG = "http://www.w3.org/2000/svg"
_SPECIAL_MATHML = "mi mo mn ms mtext annotation-xml"
_SPECIAL_SVG = "desc title"
# 13.2.6.3: "generate implied end tags", and the thorough list for `</template>`
_IMPLIED = frozenset(
    ["dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc"]
)
_IMPLIED_THOROUGH = _IMPLIED | frozenset(
    ["caption", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr"]
)
# 13.2.6.4.4: the modes a template's start tag in each of these start tags switches to
_TEMPLATE_SWITCH = {
    "caption": "inTable",
    "colgroup": "inTable",
    "tbody": "inTable",
    "tfoot": "inTable",
    "thead": "inTable",
    "col": "inColumnGroup",
    "tr": "inTableBody",
    "td": "inRow",
    "th": "inRow",
}
_IN_HEAD = [
    "base",
    "basefont",
    "bgsound",
    "link",
    "meta",
    "noframes",
    "script",
    "style",
    "template",
    "title",
]
_RESET_NAMES = frozenset(
    [
        "select",
        "td",
        "th",
        "tr",
        "tbody",
        "thead",
        "tfoot",
        "caption",
        "colgroup",
        "table",
        "head",
        "body",
        "frameset",
        "html",
    ]
)

_lock = threading.Lock()
_private: dict | None = None
# The patch numbers (docstring) left out of the next copy of the insertion modes. Only
# `tests/test_scan_exact.py` sets it, to show that every patch changes what the scan finds.
_SKIP: frozenset[int] = frozenset()


def _is_template(tree, node) -> bool:
    return node.name == "template" and node.namespace == tree.defaultNamespace


def _scoped_maps():
    """`treebuilders.base.listElementsMap` with `template` a boundary of every scope (13.2.4.2),
    as our own copy: the module's is not touched."""
    from html5lib.treebuilders import base

    return {
        variant: (
            (frozenset(scope) | {(_HTML, "template")}, invert)
            if variant != "select" and 5 not in _SKIP
            else (scope, invert)
        )
        for variant, (scope, invert) in base.listElementsMap.items()
    }


def _implied(self, exclude=None):
    names = self.openElements
    while names and names[-1].name in _IMPLIED and names[-1].name != exclude:
        names.pop()


def _tree_class(base_tree):
    """`base_tree` (html5lib's etree builder class) with the patched implied end tags and scopes
    (items 3 and 5); a subclass, so html5lib's own class is as it was."""
    maps = _scoped_maps()
    element_base = base_tree.elementClass

    class _Element(element_base):
        def insertBefore(self, node, refNode):
            # DOM: `insertBefore(node, null)` appends. The adoption agency calls it so when the
            # foster parent is a template (`getTableMisnestedNodePosition`, patch 9); html5lib's
            # own `insertBefore` looks the reference up and fails on None
            if refNode is None:
                self.appendChild(node)
            else:
                super().insertBefore(node, refNode)

    class _Tree(base_tree):
        if 9 not in _SKIP:
            elementClass = _Element

        if 3 not in _SKIP:
            generateImpliedEndTags = _implied

        if 9 not in _SKIP:

            def getTableMisnestedNodePosition(self):
                # 13.2.6.1 "appropriate place for inserting a node", foster parenting: a
                # template that is nearer the top of the stack than the last table (or there
                # is no table) is the foster parent, and the node goes at the END of its
                # contents (html5lib: before the table, or in the root element, which is
                # before the template's rows; Chromium shows it after them)
                stack = self.openElements
                table = template = None
                for index in range(len(stack) - 1, -1, -1):
                    node = stack[index]
                    if table is None and node.name == "table":
                        table = index
                    if template is None and _is_template(self, node):
                        template = index
                    if table is not None and template is not None:
                        break
                if template is not None and (table is None or template > table):
                    return stack[template], None
                return super().getTableMisnestedNodePosition()

        def elementInScope(self, target, variant=None):
            if hasattr(target, "nameTuple"):
                exact, key = True, target
            else:
                exact, key = False, (_HTML, target)
            listed, invert = maps[variant]
            for node in reversed(self.openElements):
                if exact and node == key:
                    return True
                if not exact and node.nameTuple == key:
                    return True
                if invert ^ (node.nameTuple in listed):
                    return False
            raise AssertionError("html5lib: the stack ends at html")

    return _Tree


def _private_phases() -> dict:
    """html5lib's insertion-mode classes as our own copies, patched (once per process). They are
    made by running html5lib's `getPhases` function again over a copy of its module's names
    (the one that differs is `specialElements`), so nothing html5lib itself, or anyone else's
    `HTMLParser`, uses is changed: `tests/test_htmltree.py::test_stock_html5lib_is_unchanged`."""
    global _private
    with _lock:
        if _private is None:
            _private = _patch()
        return _private


def _patch() -> dict:
    import types

    from html5lib import _utils, html5parser
    from html5lib.constants import specialElements

    # `getPhases` is memoized; its own function is the one closure cell that is a function
    original = next(
        c.cell_contents
        for c in html5parser.getPhases.__closure__
        if isinstance(c.cell_contents, types.FunctionType)
    )
    special = set(specialElements)
    if 1 not in _SKIP:
        special = {
            t for t in special if t[0] != _HTML or t[1] not in _SPECIAL_REMOVED.split()
        }
        special |= {(_HTML, n) for n in _SPECIAL_ADDED.split()}
        special |= {(_MATHML, n) for n in _SPECIAL_MATHML.split()}
        special |= {(_SVG, n) for n in _SPECIAL_SVG.split()}
    special.add((_HTML, RELAXED_SELECT))  # item 7
    names = dict(html5parser.__dict__, specialElements=frozenset(special))
    private = types.FunctionType(
        original.__code__, names, original.__name__, original.__defaults__
    )
    phases = private(False)
    body, head, table = phases["inBody"], phases["inHead"], phases["inTable"]
    foreign = phases["inForeignContent"]
    phase_base = body.__bases__[0]

    def handlers(cls, which):
        return cls.__dict__[which]  # the class's own MethodDispatcher, edited in place

    start, end = handlers(body, "startTagHandler"), handlers(body, "endTagHandler")

    # 2. dialog and search close a p; `</search>` is a block end tag
    if 2 not in _SKIP:
        start["dialog"] = start["search"] = body.startTagCloseP
        end["search"] = body.endTagBlock

    # 3. rb, rtc, rp, rt, and the implied end tags
    if 3 not in _SKIP:

        def start_rb_rtc(self, token):
            if self.tree.elementInScope("ruby"):
                self.tree.generateImpliedEndTags()
            self.tree.insertElement(token)

        def start_rp_rt(self, token):
            if self.tree.elementInScope("ruby"):
                self.tree.generateImpliedEndTags(exclude="rtc")
            self.tree.insertElement(token)

        start["rb"] = start["rtc"] = start_rb_rtc
        start["rp"] = start["rt"] = start_rp_rt

    # 4. `command` and `isindex` are ordinary elements
    if 4 not in _SKIP:
        for name in ("command", "isindex"):
            dict.pop(start, name, None)
        dict.pop(handlers(head, "startTagHandler"), "command", None)
        handlers(head, "startTagHandler")["base"] = head.startTagBaseLinkCommand
        for name in ("basefont", "bgsound", "link"):
            handlers(head, "startTagHandler")[name] = head.startTagBaseLinkCommand

    # 5. template
    if 5 not in _SKIP:

        def template_start(self, token):
            parser = self.parser
            self.tree.insertElement(token)
            self.tree.activeFormattingElements.append(None)
            parser.framesetOK = False
            parser.phase = parser.phases["inTemplate"]
            parser._templateModes.append("inTemplate")

        def template_end(self, token):
            tree, parser = self.tree, self.parser
            if not any(_is_template(tree, node) for node in tree.openElements):
                return
            while tree.openElements[-1].name in _IMPLIED_THOROUGH:
                tree.openElements.pop()
            while not _is_template(tree, tree.openElements.pop()):
                pass
            tree.clearActiveFormattingElements()
            if parser._templateModes:
                parser._templateModes.pop()
            parser.resetInsertionMode()

        start["template"] = template_start
        end["template"] = template_end
        handlers(head, "startTagHandler")["template"] = template_start
        handlers(head, "endTagHandler")["template"] = template_end
        handlers(table, "startTagHandler")["template"] = table.startTagStyleScript

        class InTemplatePhase(phase_base):
            __slots__ = ()

            def processEOF(self):
                pass

            def processCharacters(self, token):
                return self.parser.phases["inBody"].processCharacters(token)

            def processSpaceCharacters(self, token):
                return self.parser.phases["inBody"].processSpaceCharacters(token)

            def processComment(self, token):
                return self.parser.phases["inBody"].processComment(token)

            def startTagHtml(self, token):
                return self.parser.phases["inBody"].processStartTag(token)

            def startTagInHead(self, token):
                return self.parser.phases["inHead"].processStartTag(token)

            def startTagSwitch(self, token):
                return self._switch(
                    _TEMPLATE_SWITCH.get(token["name"], "inBody"), token
                )

            def _switch(self, mode, token):
                parser = self.parser
                if parser._templateModes:
                    parser._templateModes[-1] = mode
                parser.phase = parser.phases[mode]
                return token

            def endTagTemplate(self, token):
                template_end(self, token)

            def endTagOther(self, token):
                self.parser.parseError("unexpected-end-tag", {"name": token["name"]})

            startTagHandler = _utils.MethodDispatcher(
                [("html", startTagHtml), (tuple(_IN_HEAD), startTagInHead)]
            )
            startTagHandler.default = startTagSwitch
            endTagHandler = _utils.MethodDispatcher([("template", endTagTemplate)])
            endTagHandler.default = endTagOther

        phases["inTemplate"] = InTemplatePhase

        # "clear the stack back to a table / table body / table row context" also stops at a
        # template (13.2.6.4.9, .13, .14)
        # The stops are HTML elements: a foreign element of the same name (an svg `thead` left
        # open in a table) is not one. Matching on the name alone stopped at it, and the
        # caller, which asks the scope (by namespace) for that name, found none and left the
        # token unconsumed.
        def clearing(stops):
            def clear(self):
                stack = self.tree.openElements
                html = self.tree.defaultNamespace
                # 10: an HTML element of those names; a foreign `template` or `tr` is popped
                while stack[-1].name not in stops or (
                    10 not in _SKIP and stack[-1].namespace != html
                ):
                    stack.pop()

            return clear

        table.clearStackToTableContext = clearing(("table", "html", "template"))
        phases["inTableBody"].clearStackToTableBodyContext = clearing(
            ("tbody", "tfoot", "thead", "html", "template")
        )
        phases["inRow"].clearStackToTableRowContext = clearing(
            ("tr", "html", "template")
        )

    # 12. `</td>`, `</th>` in a cell and `</caption>` in a caption pop to an HTML element of that
    # name (13.2.6.4.14, .11). html5lib pops to the first node of that NAME, so an svg or math
    # `td`, `th` or `caption` (left open by `<td><svg><td>`) ended the pop with the real cell
    # still open: html5lib stayed in foreign content while a browser is back in HTML.
    if 12 not in _SKIP:
        in_cell, in_caption = phases["inCell"], phases["inCaption"]

        def end_cell(self, token):
            name = token["name"]
            tree = self.tree
            if not tree.elementInScope(name, variant="table"):
                self.parser.parseError("unexpected-end-tag", {"name": name})
                return
            tree.generateImpliedEndTags(name)
            if tree.openElements[-1].nameTuple != (_HTML, name):
                self.parser.parseError("unexpected-cell-end-tag", {"name": name})
            while tree.openElements.pop().nameTuple != (_HTML, name):
                pass
            tree.clearActiveFormattingElements()
            self.parser.phase = self.parser.phases["inRow"]

        def end_caption(self, token):
            tree = self.tree
            if not tree.elementInScope("caption", variant="table"):
                self.parser.parseError()  # the fragment case
                return
            tree.generateImpliedEndTags()
            if tree.openElements[-1].nameTuple != (_HTML, "caption"):
                self.parser.parseError("expected-one-end-tag-but-got-another")
            while tree.openElements.pop().nameTuple != (_HTML, "caption"):
                pass
            tree.clearActiveFormattingElements()
            self.parser.phase = self.parser.phases["inTable"]

        in_cell.endTagTableCell = end_cell
        for name in ("td", "th"):
            handlers(in_cell, "endTagHandler")[name] = end_cell
        in_caption.endTagCaption = end_caption
        handlers(in_caption, "endTagHandler")["caption"] = end_caption

    # 14. an unmatched end tag in body (13.2.6.4.7, "any other end tag") matches an HTML element of
    # its name only; html5lib matched the name alone before looking at special, so `</desc>` inside
    # a `desc` popped it and left the parse in foreign content while a browser stays in HTML
    if 14 not in _SKIP:
        frozen_special = frozenset(special)

        def end_other(self, token):
            tree, name = self.tree, token["name"]
            for node in tree.openElements[::-1]:
                if node.nameTuple == (_HTML, name):
                    tree.generateImpliedEndTags(exclude=name)
                    if tree.openElements[-1].nameTuple != (_HTML, name):
                        self.parser.parseError("unexpected-end-tag", {"name": name})
                    while tree.openElements.pop() != node:
                        pass
                    break
                if node.nameTuple in frozen_special:
                    self.parser.parseError("unexpected-end-tag", {"name": name})
                    break

        body.endTagOther = end_other
        end.default = end_other

    # 13. an end tag `br` in body acts as a `br` start tag, which sets frameset-ok to "not ok"
    # (13.2.6.4.7); html5lib's `endTagBr` did not, so `</br><frameset>` replaced the body, and
    # what followed was dropped from the tree, where a browser ignores the frameset and shows it
    if 13 not in _SKIP:
        original_br = body.endTagBr

        def end_br(self, token):
            original_br(self, token)
            self.parser.framesetOK = False

        body.endTagBr = end_br
        end["br"] = end_br

    # 6. foreign content: `</br>` and `</p>`
    if 6 not in _SKIP:
        original_end = foreign.processEndTag

        def foreign_end_tag(self, token):
            if token["name"] in ("br", "p"):
                parser, tree = self.parser, self.tree
                self.parser.parseError("unexpected-end-tag", {"name": token["name"]})
                while (
                    tree.openElements[-1].namespace != tree.defaultNamespace
                    and not parser.isHTMLIntegrationPoint(tree.openElements[-1])
                    and not parser.isMathMLTextIntegrationPoint(tree.openElements[-1])
                ):
                    tree.openElements.pop()
                return parser.phase.processEndTag(token)
            return original_end(self, token)

        foreign.processEndTag = foreign_end_tag

    # 7. the select of the current spec (`parse(relaxed_select=True)` gives the tree builder this
    if 7 not in _SKIP:
        # name for `select`)
        def start_relaxed_select(self, token):
            tree = self.tree
            if tree.elementInScope(RELAXED_SELECT):
                while tree.openElements.pop().name != RELAXED_SELECT:
                    pass
                return
            tree.reconstructActiveFormattingElements()
            tree.insertElement(token)
            self.parser.framesetOK = False

        start[RELAXED_SELECT] = start_relaxed_select
        end[RELAXED_SELECT] = body.endTagBlock

    # 8. "in column group" (13.2.6.4.12): with a template as the current node (`<template><col>`)
    # the mode stays, an "anything else" token is IGNORED (html5lib pops the template and reads
    # the token "in table"), and a template start or end tag goes through "in head". This is the
    # one mode where a raw-text start tag (`<textarea>`, `<title>`, `<style>`...) is ignored
    # outside a select or a frameset (`scan._html_pass_needed` sends such a page here)
    if 8 not in _SKIP and 5 not in _SKIP:
        group = phases["inColumnGroup"]

        def is_group(self):
            node = self.tree.openElements[-1]
            return (
                node.name == "colgroup" and node.namespace == self.tree.defaultNamespace
            )

        def group_eof(self):
            if is_group(self):
                self.tree.openElements.pop()
                self.parser.phase = self.parser.phases["inTable"]
                return True
            return self.parser.phases["inBody"].processEOF()

        def group_other(self, token):
            if not is_group(self):
                self.parser.parseError("unexpected-token-in-column-group")
                return None
            self.tree.openElements.pop()
            self.parser.phase = self.parser.phases["inTable"]
            return token

        def group_end_colgroup(self, token):
            group_other(self, token)

        def group_in_head(self, token):
            return self.parser.phases["inHead"].processStartTag(token)

        def group_end_template(self, token):
            return template_end(self, token)

        group.processEOF = group_eof
        group.processCharacters = group_other
        group.startTagOther = group_other
        group.endTagOther = group_other
        group.endTagColgroup = group_end_colgroup
        handlers(group, "endTagHandler")["colgroup"] = group_end_colgroup
        handlers(group, "startTagHandler")["template"] = group_in_head
        handlers(group, "endTagHandler")["template"] = group_end_template
        handlers(group, "startTagHandler").default = group_other
        handlers(group, "endTagHandler").default = group_other
    return phases


class _PatchedParserMixin:
    """The parser's two methods of the template modes' stack and the insertion-mode reset
    (13.2.4.1), over html5lib's (`super()`)."""

    def reset(self):
        super().reset()
        self._templateModes = []

    def resetInsertionMode(self):
        tree = self.tree
        for node in reversed(tree.openElements):
            if node.namespace != tree.defaultNamespace:
                continue
            if _is_template(tree, node) and self._templateModes:
                self.phase = self.phases[self._templateModes[-1]]
                return
            if node.name == "head":
                # 13.2.4.1: a head that is not the last node is "in head" (html5lib asserts)
                self.phase = self.phases["inHead"]
                return
            if node.name == "colgroup":
                # 13.2.4.1: a colgroup is "in column group" (html5lib asserts a fragment parse)
                self.phase = self.phases["inColumnGroup"]
                return
            if node.name in _RESET_NAMES:
                break
        if len(tree.openElements) == 1 and tree.openElements[0].name == "html":
            # 13.2.4.1, the last node is the html element: html5lib asserts a fragment parse
            ahead = tree.headPointer is not None
            self.phase = self.phases["afterHead" if ahead else "beforeHead"]
            return
        super().resetInsertionMode()


# ---- the parse --------------------------------------------------------------------------------


def parse(
    body: str,
    deadline: scan._Deadline,
    *,
    scripting: bool = False,
    relaxed_select: bool = False,
    on_token=None,
    patched: bool = False,
    cdata_comment: bool = False,
    cdata_probe: list | None = None,
):
    """`body` read by html5lib (stock, or with `patched` our own copy of its insertion modes with
    the patches of the docstring: html5lib itself is never changed), stopped past `deadline` (there is no
        parse without one) by `scan.ScanTimeout`, and past `MAX_TREE_NODES` nodes or
        `MAX_TREE_ATTRS` attribute entries, summed over the parses that share `deadline`, by
        `TreeCapExceeded` (a `scan.ScanTimeout`; the scan's exact path tells it apart). The size of `body` is the caller's to bound (it differs: a section reading, the scan's
        exact path). `scripting` is whether scripts run (it makes `noscript` raw text);
        `on_token(token, tokenizer)` is called for every token the tokenizer makes, before the tree builder
        sees it (`relaxed_select`: see the docstring, item 7; `cdata_comment`, item 11; `cdata_probe`, a list that gets an item when a `<![CDATA[` met an integration point, so the caller knows whether a second parse with `cdata_comment` can read differently). html5lib's own exceptions are not
        caught here."""
    import html5lib
    from html5lib import html5parser

    parser_base = html5parser.HTMLParser
    tree_class = html5lib.getTreeBuilder("etree")
    if patched:
        parser_base = type("_Patched", (_PatchedParserMixin, parser_base), {})
        tree_class = _tree_class(tree_class)

    class _Parser(parser_base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if patched:
                self.phases = {
                    name: cls(self, self.tree)
                    for name, cls in _private_phases().items()
                }

        def mainLoop(self):
            _watch(
                self.tokenizer,
                deadline,
                on_token,
                relaxed_select,
                cdata_comment,
                cdata_probe,
            )
            _counted(self.tree, deadline)
            self.tree.reconstructActiveFormattingElements = functools.partial(
                _reconstruct, self.tree, deadline
            )
            self.tree.elementInScope = functools.partial(
                _in_scope, self.tree, deadline, self.tree.elementInScope
            )
            super().mainLoop()

    capped = False
    try:
        tree = _Parser(tree=tree_class, namespaceHTMLElements=False).parse(
            body, scripting=scripting
        )
    except _TreeCap:
        capped = True
    if capped:
        # Out of the except block the half-built tree is unreferenced, but its nodes point at
        # each other, so it stays allocated until the cyclic collector runs: run it before
        # the slot is given back.
        gc.collect()
        raise TreeCapExceeded from None
    scan._check_deadline(deadline)
    return tree
