r"""Comments: an agent's page can be talked to, not just looked at.

A comment's `body` is content exactly like a page's `body` -- an agent writes it, it
is displayed verbatim, and it can just as easily carry a pasted secret as any page
can -- so it passes through the SAME two guards `store.publish`/`store.patch` use:
a size cap (`MAX_COMMENT_BYTES`) and the secret scanner, in that order, cheapest
first. `quote` is the same kind of content (it is, after all, a verbatim slice of a
page body Jeremy selected) and gets its own, smaller cap (`MAX_QUOTE_BYTES`) and the
same scan. This module does not invent its own guard machinery for any of that: it
calls straight into `store`'s private `_check_size`/`_check_secrets` helpers and
raises `store`'s own `BodyTooLarge`, `InvalidText`, `SecretFound`, `ScanFailed` and
`NotFound` -- a caller (the API layer, a future UI) that already knows how to handle
those from publishing a page handles a comment refusal identically, for free.

Ownership is checked before the scanner ever runs, exactly as `store.py`'s module
docstring lays out for `patch`: the scanner holds the GIL while it reads two views
of the text, and that cost is never spent on behalf of a caller with no right to the
artifact in the first place. Concretely, in `add()`: the cheap in-memory checks
(size, `kind`, and anchor shape) run first and touch no database; ownership of the artifact,
and -- for a reply -- existence of the thread it names, run next, one query each;
the scanner runs last, on whatever body and quote are actually about to be stored.
An unknown artifact and someone else's look identical either way (both `NotFound`),
matching `store.publish`/`store.patch`.
"""

import hashlib
import json
import logging
import threading
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from ream import (
    access,
    anchors,
    events,
    holds,
    ids,
    image_store,
    images,
    memtrim,
    scanners,
    scanslots,
    settings,
    store,
    text,
    watches,
)
from ream.anchors import (
    SECTION_MAX,
    SECTION_PAGE_MAX,
    _section_slices,
    _state_against,
    _tight,
)
from ream.db import Connection, Database, in_list, jsonb
from ream.htmlbound import TooComplex

# A comment is a remark about a page, not a page in itself -- 8 KB is generous for
# prose and small enough that a thread of hundreds never becomes its own storage
# problem. Well below MAX_BODY_BYTES (8 MiB): nobody pastes a page into a comment.
MAX_COMMENT_BYTES = 8_000

# A quote is a short excerpt Jeremy selected, not the passage it came from -- 2 KB
# is room for several paragraphs, comfortably more than any real selection, while
# still refusing someone pasting the whole page back in as its own "quote".
MAX_QUOTE_BYTES = 2_000

# What a comment's event carries of it. The passage is a pointer, not the text of the page. The
# words go out twice (`summary` and `note`), each at most this many bytes as JSON writes them: more
# than any ordinary comment of MAX_COMMENT_BYTES takes (a quote mark or a line break is two bytes,
# a control character six), and with the rest of the event well under `webhook.MAX_BODY_BYTES`.
EVENT_QUOTE_CHARS = 500
EVENT_WORDS_BYTES = 20 * 1024

# A comment can be a remark, or one of two marks that carry no note of their own:
# "remove this" and "looks good" (page review step 1, homelab-ij8.108). A reply is
# always 'comment' -- see `add()` -- so a thread's own back-and-forth is never
# mistaken for a fresh mark on the page.
#
# Three more (9 Nov 2026), sent from the comment pill to the page's agent: `explain` (say
# what this passage means), `shorten` (make it shorter) and `fix` (something is wrong
# here; the agent decides the change, it is never applied verbatim). They are kinds, not a
# convention in the body: an agent acts on `kind`, never by parsing the words. A bare tap
# gets the words in `DEFAULT_BODY`, so the comment is never blank; a note is stored after
# them as `<default> — <note>`, so an old tool that prints only the body still shows the kind.
ASK_KINDS = ("explain", "shorten", "fix")
KINDS = ("comment", "remove", "looks_good", *ASK_KINDS)
# What `validate_anchor` stores as an anchor's `kind`: Ream's own words, never an agent's.
ANCHOR_KINDS = ("page", "point", "range", "quote", "element", "decision")
DEFAULT_BODY = {
    "explain": "Explain these words.",
    "shorten": "Shorten these words.",
    "fix": "Fix these words.",
}
# What a kind is called wherever a mark is labelled: summaries, sinks, the gallery.
LABEL = {
    "remove": "Remove this",
    "looks_good": "Looks good",
    "explain": "Explain",
    "shorten": "Shorten",
    "fix": "Fix",
}

# Every read of a comment row, in the fixed column order `_row_to_comment` expects.
# Qualified with `comment.` throughout -- `list_for_agent` joins `artifact`, which
# also has an `id` and a `created_at`, and an unqualified name there is ambiguous to
# Postgres. Qualifying it here too, even where nothing else is joined, means one
# constant serves every query in this file rather than two near-identical ones.
_COLUMNS = (
    "comment.id, comment.artifact_id, comment.version_n, comment.thread_root,"
    " comment.anchor, comment.quote, comment.author_kind, comment.author,"
    " comment.body, comment.created_at, comment.resolved_at, comment.resolved_by,"
    " comment.kind, comment.held, comment.review_round, comment.session,"
    " comment.deleted_at, comment.resolved_version, comment.options,"
    " comment.answer_to, comment.answer, comment.changed,"
    " comment.edits, comment.edited_at, comment.edit_held"
)

# Correlated subquery, not a join: for the comment a given row names -- itself, if it
# is a root (thread_root is null), else the root it points at -- this is that root's
# resolved_at. A reply's OWN resolved_at is not good enough to test here even though
# resolve() always resolves a whole thread in one statement (see resolve() below):
# a reply added to an ALREADY-resolved thread is born with resolved_at still null
# (nothing re-stamps it retroactively), so checking the reply's own column would
# show it -- and only it -- as unresolved while the rest of its thread is hidden.
# Rule: "include_resolved=False hides threads whose ROOT is resolved", always the
# root, which is exactly what this clause tests.
_THREAD = "coalesce(comment.thread_root, comment.id)"
_ROOT_RESOLVED_AT = (
    "(select root.resolved_at from comment as root"
    " where root.id = coalesce(comment.thread_root, comment.id))"
)

# A comment GitGuardian flagged after it was saved is withdrawn: hidden from every
# read, and so are the replies under a withdrawn ROOT (Jeremy may have answered it
# a second before it went). Same root-subquery shape as `_ROOT_RESOLVED_AT`.
#
# A DELETED comment (its author's own act, 9 Nov 2026) is shown only as a placeholder: a
# deleted ROOT that still has a live reply under it stays, so the thread is not torn in
# two; a deleted reply, and a thread with nothing live left in it, are gone from every read.
# `RESTORE_WINDOW` is how long the author may take it back.
#
# A reply that is not sent yet keeps the thread for its writer and for nobody else: `_VISIBLE`
# is for an agent, and for a listing that names no reader; `_SHOWN_TO` (below) for a person.
_STILL_SHOWN = (
    "(comment.deleted_at is null or exists (select 1 from comment as live"
    " where live.thread_root = comment.id and live.deleted_at is null"
    " and live.withdrawn_at is null and not live.held))"
)
# The same for a person: one `%s`, that person.
_STILL_SHOWN_TO = _STILL_SHOWN.replace(
    "not live.held",
    "(not live.held or (live.author_kind = 'human' and live.author = %s))",
)
_NOT_WITHDRAWN = (
    "comment.withdrawn_at is null and (select root.withdrawn_at from comment as root"
    " where root.id = coalesce(comment.thread_root, comment.id)) is null"
)
_VISIBLE = f"{_NOT_WITHDRAWN} and {_STILL_SHOWN}"

# A comment that is not sent yet is its writer's alone: every listing a person is shown takes
# this clause with that person bound (`unsent_of`). None matches nobody, so a listing that names
# no reader holds nothing unsent.
_SENT_OR_OWN = (
    "(not comment.held or (comment.author_kind = 'human' and comment.author = %s))"
)
# A new text of their own that the reader has not sent yet (`edit`): one `%s`, the reader.
_OWN_EDIT_WAITS = (
    "comment.edit_held is not null and comment.author_kind = 'human'"
    " and comment.author = %s"
)
# When a comment last said something. A person's edit is said when it is sent, so a thread
# whose comment was edited after the agent's reply is with the agent again; an agent's own
# edit answers nobody, so it counts from when it was written (`decide._said_at` is the same).
_SAID_AT = (
    "case when comment.author_kind = 'human'"
    " then coalesce(comment.edited_at, comment.created_at) else comment.created_at end"
)
# Everything a person may be shown of a comment: two `%s`, both that person.
_SHOWN_TO = f"{_NOT_WITHDRAWN} and {_STILL_SHOWN_TO} and {_SENT_OR_OWN}"

# How long after deleting a comment its author may restore it, for the gallery's "Deleted ·
# Undo" and the API's restore route alike.
RESTORE_WINDOW = timedelta(minutes=10)
# How many earlier texts of one comment are kept (`edit`); past it, a reply says it better.
MAX_EDITS = 20

_log = logging.getLogger("ream.comments")


@dataclass(frozen=True)
class CommentRow:
    id: str
    artifact_id: str
    version_n: int
    thread_root: str | None
    anchor: dict
    quote: str
    author_kind: str
    author: str
    body: str
    created_at: str  # isoformat
    resolved_at: str | None
    resolved_by: str | None
    # A remark, "remove this" or "looks good" -- see `KINDS`. Defaulted, like
    # `quote_state` below it, so a caller that only ever wrote plain comments
    # before this existed is unaffected.
    kind: str = "comment"
    # "" when the comment quotes nothing, else "current" or "changed" -- see
    # `quote_state`. Not stored: it is a fact about the page as it is NOW, and
    # storing it would make it a fact about the page as it was when somebody
    # last looked.
    quote_state: str = ""
    # Where a pinned comment is on the page as it is NOW: "current", "edited"
    # (the spot is there, its words changed) or "outdated" (the spot is gone);
    # "" when the comment pins nothing or the page is too large to say. Read,
    # not stored, like `quote_state`; `anchor_note` says when a pin moved.
    anchor_state: str = ""
    anchor_note: str = ""
    # For an EDITED pin: what stands there now (an element's text, or the words
    # between a quote's prefix and suffix), so a reader sees the original quote
    # and the current one. "" when it cannot be told.
    anchor_current: str = ""
    # Written by Jeremy while his page's review was held: the agent cannot see it yet.
    held: bool = False
    # The review round open when he made it (page review step 4); None outside
    # an open round, and for an agent's write.
    review_round: int | None = None
    # The session label the writing agent declared (X-Ream-Session), or
    # None: Jeremy's comments, comments made before 21 Oct 2026, and a caller
    # that declared none. A LABEL THE CALLER CHOSE, not a proven office: a key
    # several offices share cannot tell them apart, so the gallery says "via
    # session ..." rather than naming an office as fact.
    session: str | None = None
    # The pictures attached to this comment, in order: id, content_type, width,
    # height, byte_size, sha256 and the API path to fetch each by (never a token).
    # Read, not a column of `comment`; see `images.with_images`.
    images: list = field(default_factory=list)
    # When the author deleted it (isoformat), else None. A deleted comment is read only as a
    # placeholder, under a thread that still has live replies, and its words are blank.
    deleted_at: str | None = None
    # The page's version that was live when the thread was settled (`resolve` writes it on the
    # root and every reply beside `resolved_at`; `reopen` clears it). With `version_n`, the
    # version commented on, it says what to compare. It is what the page was then, not proof
    # that this version answered the comment; the same number as `version_n` means settled with
    # no change. None on an open thread, and on one settled before this was kept.
    resolved_version: int | None = None
    # An agent's reply that asks with options: [{"letter", "label"}, ...]; None otherwise.
    options: list | None = None
    # On a person's reply: the question in the thread it was written to (`options` above), and
    # the option they chose, a letter; `answer` is None when they only wrote something.
    answer_to: str | None = None
    answer: str | None = None
    # On an agent's reply: the version that answers this thread, {"version": N}, with the words
    # at the comment's spot before and after it ("was", "now") where both could be read.
    changed: dict | None = None
    # The texts others were given before the writer changed them (`edit`), oldest first:
    # [{"body", "at"}, ...], `at` being when each was written. Empty: never edited since it
    # was sent. `edited_at` is when the present text was written, None when it is the first.
    edits: list = field(default_factory=list)
    edited_at: str | None = None
    # Only on the writer's own listing: `body` is a new text that is not sent yet, and the last
    # of `edits` is the one everybody else still reads.
    edit_waits: bool = False


class InvalidAnchor(Exception):
    def __init__(self) -> None:
        super().__init__("anchor")
        self.field = "anchor"


class InvalidKind(Exception):
    def __init__(self) -> None:
        super().__init__("kind")
        self.field = "kind"


class NoSuchThread(Exception): ...


class ReplyOwed(Exception):
    """An agent tried to settle an explain, shorten or fix thread it has not replied
    to. A reply is always owed for those kinds, even to a bare tap; only the owner,
    in the gallery, may settle without one."""


class AskRefused(Exception):
    """An agent's reply with options that cannot be asked here; `detail` says why and what to
    do instead."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class QuestionGone(Exception):
    """The option sent belongs to a question that no longer waits: it was answered, or the
    person has written since, or the agent took it back."""


class NotAsked(Exception):
    """An option chosen by a person the question was not put to: it is put to
    whoever wrote the comment it stands under, as a question addressed to a person is theirs."""


class AnswerFinal(Exception):
    """An answer cannot be deleted or edited, nor a question that was answered."""


class EditRefused(Exception):
    """A comment that cannot be edited as asked; `detail` says why and what to do instead, and
    `code` which case it is ("changed": somebody holds an older text of it)."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


class NoSuchDecision(Exception):
    """A decision-anchored thread was started under a decision that is not on
    this page or has not been answered. The two look the same to the caller."""


def office_of(label: str | None) -> str:
    """The part of a session label before the first "/": what the session said
    its office is. Only what it said -- nothing proves it."""
    return (label or "").split("/", 1)[0].strip().casefold()


# THE ONE RULE FOR "A REPLY HE HAS NOT SEEN", as a SQL condition on a comment
# aliased `c`: a live agent comment under a thread in which the READER wrote an earlier
# message (or under the note someone left on a decision, which is theirs by being
# there), made after they last opened the page. The wall's unread mark and the
# inbox both read it, so they can never disagree about what is new.
# `c.artifact_id` is the page; `read_at` is the SQL of when the reader last
# opened it: the caller joins `page_read` for the request's person (people
# design, slice 2: a read mark is one person's) and names its `read_at` column,
# which is NULL when they never have. `me.person` is that same person (slice 3: a
# thread is one person's, so a reply under Ann's comment is not Jeremy's to
# see); the caller joins `(select cast(%s as text) as person) me` beside it.
# Plain SQL on both drivers: `created_at` compares as the one stored format.
_HIS_THREAD = (
    "(exists (select 1 from comment h"
    "  where h.artifact_id = c.artifact_id"
    "    and coalesce(h.thread_root, h.id) = c.thread_root"
    "    and h.author_kind = 'human' and h.author = me.person"
    "    and h.withdrawn_at is null"
    "    and h.deleted_at is null"
    "    and h.created_at < c.created_at)"
    "  or c.anchor->>'kind' = 'decision')"
)
# The join that names `me`: one `%s`, the person.
ME_JOIN = " cross join (select cast(%s as text) as person) me"


def unseen_reply(read_at: str) -> str:
    """The condition, with `read_at` (an SQL expression, e.g. `pr.read_at`) as when the
    reader last opened the page."""
    return (
        "c.author_kind = 'agent'"  # noqa: S608
        " and c.kind = 'comment' and (c.thread_root is not null"
        "      or c.anchor->>'kind' = 'decision')"
        " and c.withdrawn_at is null and c.deleted_at is null and not c.held"
        " and (select root.withdrawn_at from comment root"
        "       where root.id = coalesce(c.thread_root, c.id)) is null"
        f" and ({read_at} is null or {read_at} < c.created_at)"
        f" and {_HIS_THREAD}"
    )


def is_foreign(
    author: str, author_session: str | None, owner: str, owner_session: str | None
) -> bool:
    """Whether a comment is someone else's on the owner's page. A different
    agent always is. On a key several offices share the agent is the same, so
    two session labels that both name an office and name different ones count
    too (a label is the caller's own word, but it is all there is to go on)."""
    if author != owner:
        return True
    mine, theirs = office_of(author_session), office_of(owner_session)
    # An office named for the key's own agent IS the owner's office: a label
    # "harland/x" on harland's key says nothing about another office.
    if mine == owner.strip().casefold():
        return False
    return bool(mine and theirs and mine != theirs)


class VerdictRefused(Exception):
    """An agent tried a kind other than `comment` (a mark or a request) on a page it
    does not own. Those are Jeremy's; another office's view goes in a plain comment."""

    field = "kind"


class TextAnchorError(Exception):
    """A `text` anchor that cannot be placed. `detail` says why and what to
    send instead; `matches` is how many places the quote was found."""

    field = "anchor"

    def __init__(self, detail: str, matches: int = 0) -> None:
        super().__init__(detail)
        self.detail = detail
        self.matches = matches


_TOO_MUCH_TEXT = (
    "this page has too much visible text to search for a quote: comment on the"
    " whole page instead"
)


def _count(needle: str, words: str) -> int:
    tight = "".join(needle.split())
    found = words.count(needle)
    return found or ("".join(words.split()).count(tight) if tight else 0)


def resolve_text_anchor(body: str, quote: str, section: str | None = None) -> None:
    """Check that `quote` is on the page, once, within `section` when one is
    given, or raise `TextAnchorError` saying what to send instead.

    Compared as `quote_state` compares: readable words, case and spacing
    folded. The quote stays the comment's own `quote`, so a later version that
    drops the passage reads "changed" exactly as for a browser-made quote."""
    needle = " ".join(quote.split()).lower()
    if not needle:
        raise TextAnchorError("the anchor's quote is empty")
    if len(body) > text.INPUT_LIMIT:
        raise TextAnchorError(_TOO_MUCH_TEXT)
    if section is not None and section.strip():
        if len(section) > SECTION_MAX:
            raise TextAnchorError(
                f"section is at most {SECTION_MAX} characters: give the heading's text"
            )
        if len(body) > SECTION_PAGE_MAX:
            raise TextAnchorError(
                "this page is too large to search by section: quote more of the"
                " passage instead"
            )
        try:
            slices = _section_slices(body, section)
        except TooComplex:
            raise TextAnchorError(
                "this page's markup is too long or too busy to search by section:"
                " quote more of the passage instead"
            ) from None
        if not slices:
            raise TextAnchorError(
                f"no heading named {section!r} on the current version of the page"
            )
        matches = 0
        for part in slices:
            words, cut = text.visible(part)
            if cut:
                raise TextAnchorError(_TOO_MUCH_TEXT)
            matches += _count(needle, words)
        where = f" under the section {section!r}"
    else:
        words, cut = text.visible(body)
        if cut:
            raise TextAnchorError(_TOO_MUCH_TEXT)
        matches = _count(needle, words)
        where = ""
    if matches == 0:
        raise TextAnchorError(
            f"the quoted text was not found{where} on the current version of the page"
        )
    if matches > 1:
        hint = (
            " Quote more of the passage."
            if where
            else ' Quote more of the passage, or add "section": "<heading text>"'
            " to look only under that heading."
        )
        raise TextAnchorError(
            f"the quoted text was found {matches} times{where}, so it does not"
            f" say which one you mean.{hint}",
            matches,
        )


def _is_number(value: object) -> bool:
    # bool is an int subclass in Python -- True/False must never pass a numeric
    # check meant for a fractional page-position, or {"kind": "point", "x": True,
    # "y": False} would validate as (1.0, 0.0).
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# How much text either side of a quote a range anchor may carry. Short: it exists
# to tell two identical quotes on the same page apart, not to store a paragraph.
ANCHOR_CONTEXT_MAX = 64


def _reject_lone_surrogate(value: str) -> None:
    """Raise `InvalidAnchor` if `value` cannot round-trip through UTF-8.

    A `str` can hold a lone surrogate (half of a UTF-16 pair) -- the page
    shim's own `slice` can produce exactly one, cutting an astral character in
    half at a boundary it slices at -- and Python is happy to carry it this
    far. Postgres's `json` column is not: it raises on the way in, uncaught,
    and turns one mark into a 500 (final review, Item 1). UTF-8 can never
    encode a lone surrogate, so trying is the cheapest possible test for "will
    this actually store", and never echoes what was rejected. Shared by every
    `range`-anchor field that is caller-supplied text -- `path`, `prefix` and
    `suffix` alike -- so there is one place that knows this check, not one
    copy per field (follow-up to the final review, homelab-ij8.111).
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidAnchor() from None


# Where on the page a pin was, beside what it quotes (slice 1 of the pinned
# comments spec): the nearest heading and its id, and the id of the pinned
# element. Optional, and absent rather than empty.
_CONTEXT_KEYS = frozenset({"heading", "heading_id", "el_id"})
# An `element` anchor's keys (slice 2): `id` stands where `range` has `el_id`.
_ELEMENT_KEYS = frozenset(
    {
        "kind",
        "id",
        "tag",
        "path",
        "ordinal",
        "label",
        "row",
        "column",
        "prefix",
        "suffix",
        "heading",
        "heading_id",
    }
)


def _context(anchor: dict) -> dict:
    """The optional heading and id keys of an anchor, validated; a bare
    `InvalidAnchor` for any of them wrong."""
    out = {}
    for key in ("heading", "heading_id", "el_id"):
        if key not in anchor:
            continue
        value = anchor[key]
        if not isinstance(value, str) or not value:
            raise InvalidAnchor()
        if key == "heading":
            # Heading text reaches a terminal through `artifacts-decide comments`:
            # cleaned, not refused, so a heading with an emoji joiner still pins.
            if len(value) > anchors.HEADING_MAX:
                raise InvalidAnchor()
            value = anchors._clean(value)
            if not value:
                raise InvalidAnchor()
        elif not anchors.ID_RE.fullmatch(value):
            raise InvalidAnchor()
        out[key] = value
    return out


def validate_anchor(anchor: dict | None) -> dict:
    """Normalise and validate an anchor. `None` -- the default for a caller who
    doesn't mention where a comment belongs -- means a whole-page comment. Anything
    else must match exactly one of the three shapes the design allows; anything that
    doesn't, for any reason (an unknown `kind`, an extra or missing key, a value of
    the wrong type, a number out of range), raises `InvalidAnchor`.

    The exception never says which of those it was, and never carries the anchor
    itself: `InvalidAnchor.__init__` takes no arguments and names only the field
    `anchor`. An anchor is caller-supplied and, unlike `body`, was never going to be
    scanned for secrets -- echoing its keys or values back (`f"unexpected key
    {key!r}"`, `f"got {anchor!r}"`) would hand a hostile caller a free oracle for
    probing the validator one field at a time, which is exactly the mistake already
    open as homelab-ij8.4 elsewhere in this repo. Every branch below raises the same
    bare `InvalidAnchor()` so there is only one way to get this wrong, not one per
    branch.
    """
    if not isinstance(anchor, dict):
        if anchor is None:
            return {"kind": "page"}
        raise InvalidAnchor()

    kind = anchor.get("kind")

    if kind == "page":
        if anchor.keys() != {"kind"}:
            raise InvalidAnchor()
        return {"kind": "page"}

    if kind == "point":
        if anchor.keys() != {"kind", "x", "y"}:
            raise InvalidAnchor()
        x, y = anchor["x"], anchor["y"]
        if not (_is_number(x) and _is_number(y)):
            raise InvalidAnchor()
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise InvalidAnchor()
        return {"kind": "point", "x": float(x), "y": float(y)}

    if kind == "range":
        keys = set(anchor.keys())
        if not (
            {"kind", "path", "start", "end"}
            <= keys
            <= {"kind", "path", "start", "end", "prefix", "suffix"} | _CONTEXT_KEYS
        ):
            raise InvalidAnchor()
        path, start, end = anchor["path"], anchor["start"], anchor["end"]
        if not isinstance(path, str) or len(path) > 512:
            raise InvalidAnchor()
        _reject_lone_surrogate(path)
        if not (_is_int(start) and _is_int(end)):
            raise InvalidAnchor()
        if not (0 <= start < end):
            raise InvalidAnchor()
        out = {"kind": "range", "path": path, "start": start, "end": end}
        # Text either side of the quote, so a quote that appears twice on the
        # page is placed on the right one (the text-quote-selector idea; see
        # the plannotator study, section A).
        for side in ("prefix", "suffix"):
            if side in anchor:
                value = anchor[side]
                if not isinstance(value, str) or len(value) > ANCHOR_CONTEXT_MAX:
                    raise InvalidAnchor()
                _reject_lone_surrogate(value)
                out[side] = value
        out.update(_context(anchor))
        return out

    if kind == "quote":
        # An agent's quote, found by the server on the version it commented on:
        # no DOM path, because an agent cannot compute one. The quote itself
        # is the comment's `quote`, so `add()` requires one.
        if not anchor.keys() <= {"kind", "prefix", "suffix"} | _CONTEXT_KEYS:
            raise InvalidAnchor()
        out = {"kind": "quote"}
        for side in ("prefix", "suffix"):
            if side in anchor:
                value = anchor[side]
                if not isinstance(value, str) or len(value) > ANCHOR_CONTEXT_MAX:
                    raise InvalidAnchor()
                _reject_lone_surrogate(value)
                out[side] = value
        out.update(_context(anchor))
        return out

    if kind == "element":
        # A spot picked with an element's corner Comment button (or named by an agent by its id): a
        # chart, an image, a table, a paragraph. Every key is optional because
        # what a page offers varies -- `add()` requires an id, a heading or a
        # quote -- and every one is evidence, never trusted position: `path` is
        # a fast path only.
        if not anchor.keys() <= _ELEMENT_KEYS:
            raise InvalidAnchor()
        out = {"kind": "element"}
        if "id" in anchor:
            value = anchor["id"]
            if not isinstance(value, str) or not anchors.ID_RE.fullmatch(value):
                raise InvalidAnchor()
            out["id"] = value
        if "tag" in anchor:
            value = anchor["tag"]
            if not isinstance(value, str) or not anchors.TAG_RE.fullmatch(value):
                raise InvalidAnchor()
            out["tag"] = value
        if "ordinal" in anchor:
            value = anchor["ordinal"]
            if not _is_int(value) or not 1 <= value <= 10_000:
                raise InvalidAnchor()
            out["ordinal"] = value
        if "path" in anchor:
            value = anchor["path"]
            if not isinstance(value, str) or len(value) > 512:
                raise InvalidAnchor()
            _reject_lone_surrogate(value)
            out["path"] = value
        # Words from the page that reach a terminal: cleaned, not refused,
        # like a heading.
        for key in ("label", "row", "column"):
            if key in anchor:
                value = anchor[key]
                if not isinstance(value, str) or len(value) > anchors.HEADING_MAX:
                    raise InvalidAnchor()
                value = anchors._clean(value)
                if not value:
                    raise InvalidAnchor()
                out[key] = value
        for side in ("prefix", "suffix"):
            if side in anchor:
                value = anchor[side]
                if not isinstance(value, str) or len(value) > ANCHOR_CONTEXT_MAX:
                    raise InvalidAnchor()
                _reject_lone_surrogate(value)
                out[side] = value
        out.update(_context({k: v for k, v in anchor.items() if k != "id"}))
        return out

    if kind == "decision":
        # The thread under the note he leaves when answering a decision.
        if anchor.keys() != {"kind", "decision_id"}:
            raise InvalidAnchor()
        decision_id = anchor["decision_id"]
        if not isinstance(decision_id, str) or not decision_id or len(decision_id) > 64:
            raise InvalidAnchor()
        _reject_lone_surrogate(decision_id)
        return {"kind": "decision", "decision_id": decision_id}

    raise InvalidAnchor()


def _row_to_comment(row, reader: str | None = None) -> CommentRow:
    """`reader` is the person a listing is for: a new text of their own that is not sent yet is
    shown to them, and to nobody else in any form."""
    gone = row[16] is not None
    waits = row[24] if not gone and row[6] == "human" and row[7] == reader else None
    edits = [] if gone else list(row[22] or [])
    if waits is not None:
        edits.append({"body": row[8], "at": _edited_or_made(row)})
    return CommentRow(
        id=row[0],
        artifact_id=row[1],
        version_n=row[2],
        thread_root=row[3],
        anchor=row[4],
        quote=row[5],
        author_kind=row[6],
        author=row[7],
        body="" if gone else waits["body"] if waits is not None else row[8],
        created_at=row[9].isoformat(),
        resolved_at=row[10].isoformat() if row[10] is not None else None,
        resolved_by=row[11],
        kind=row[12],
        held=row[13],
        review_round=row[14],
        session=row[15],
        deleted_at=row[16].isoformat() if row[16] is not None else None,
        resolved_version=row[17],
        options=row[18] if row[16] is None else None,
        answer_to=row[19],
        answer=row[20],
        changed=row[21] if row[16] is None else None,
        edits=edits,
        edited_at=(
            waits["at"]
            if waits is not None
            else row[23].isoformat()
            if row[23] is not None and not gone
            else None
        ),
        edit_waits=waits is not None,
    )


def _edited_or_made(row) -> str:
    """When the text a row holds was written."""
    return (row[23] or row[9]).isoformat()


def _mark_note(kind: str, body: str) -> str:
    """The words he added to a mark, without the kind's stock sentence."""
    default = DEFAULT_BODY.get(kind, "")
    note = body.strip()
    if note == default:
        return ""
    if default and note.startswith(default + " — "):
        return note[len(default) + 3 :].strip()
    return note


def _event_summary(kind: str, quote: str, body: str) -> str:
    """What a `comment_added` event says: the body, or for a mark the kind
    label and the quote (the note after it)."""
    label = LABEL.get(kind)
    if not label:
        return body
    short = " ".join((quote or "").split())[:120]
    note = _mark_note(kind, body)
    return f'{label}: "{short}"' + (f" — {note}" if note else "")


def _event_note(kind: str, body: str) -> str:
    """The event's `note`: his words and only his. The MCP fence returns it bare when the
    owner is the actor, so it must never hold the page text a mark quotes: that rides in
    the summary, which is fenced and labelled with the page's agent."""
    return _mark_note(kind, body) if LABEL.get(kind) else body


def _json_bytes(words: str) -> int:
    return len(json.dumps(words, ensure_ascii=False).encode()) - 2


def _cut_words(words: str) -> str:
    """`words`, or as much of their start as `EVENT_WORDS_BYTES` holds and an ellipsis."""
    if _json_bytes(words) <= EVENT_WORDS_BYTES:
        return words
    room = EVENT_WORDS_BYTES - _json_bytes("…")
    for at, char in enumerate(words):
        room -= _json_bytes(char)
        if room < 0:
            return words[:at] + "…"
    return words


def _event_words(
    summary: str,
    note: str,
    *,
    author_kind: str,
    anchor: dict | None,
    quote: str,
    thread_root: str | None,
    person_id: str | None,
    data: dict,
) -> dict:
    """`summary`, `note` and `data` of the event that gives a comment to an agent
    (`comment_added`, `comment_edited`, `comment_restored`): `data` and what the comment is.

    `author_id` is `person_id`: who was signed in to Ream for the request that wrote, changed or
    restored it (`people.verified_id`), as `answered_by.id` in an answer's event. Without one it
    is left out, never put together from the author's name."""
    said = {"summary": _cut_words(summary), "note": _cut_words(note)}
    data = {**data, "author_kind": author_kind}
    if author_kind == "human" and person_id is not None:
        data["author_id"] = person_id
    whole_page = (anchor or {}).get("kind", "page") == "page"
    data["quote"] = "" if whole_page else (quote or "")[:EVENT_QUOTE_CHARS]
    if thread_root is not None:
        data["thread_root"] = thread_root
    if said != {"summary": summary, "note": note}:
        data["note_cut"] = True
    return {**said, "data": data}


def open_question(
    conn, root_id: str, *, unsent_of: str | None
) -> tuple[str, list] | None:
    """The question with options that still waits in a thread, (its id, its options), or None. A
    reply of the person it is put to (who wrote the comment) ends it, whether it names an option or not;
    anybody else's is a remark and leaves it open. A reply that is not sent yet
    ends it for its writer (`unsent_of`) and for nobody else; None counts only what is sent."""
    row = conn.execute(
        "select q.id, q.options from comment q where q.thread_root = %s"
        " and q.options is not null and q.deleted_at is null and q.withdrawn_at is null"
        " and not exists (select 1 from comment p where p.answer_to = q.id"
        " and p.thread_root = q.thread_root"
        " and p.deleted_at is null and p.withdrawn_at is null"
        " and (not p.held or p.author = %s))"
        " order by q.created_at desc, q.id desc limit 1",
        (root_id, unsent_of),
    ).fetchone()
    return None if row is None else (row[0], row[1])


def label_of(options: list | None, letter: str | None) -> str:
    """An option as every reader is shown it: `(b) All day`."""
    label = next((o["label"] for o in options or [] if o["letter"] == letter), "")
    return f"({letter}) {label}".strip() if letter else ""


def answer_summary(conn, answer_to: str | None, letter: str | None, body: str) -> str:
    """What an event says of a reply that chose an option: the option, then the words. "" for
    any other reply. The label is the agent's own text, so it is never in the event's `note`."""
    if not (answer_to and letter):
        return ""
    row = conn.execute(
        "select options from comment where id = %s", (answer_to,)
    ).fetchone()
    said = label_of(row[0] if row else None, letter)
    return f"{said} — {body.strip()}" if body.strip() else said


def _app_marker(conn, author_kind: str, author: str) -> dict:
    """`{events.APP_WORDS: True}` when the comment's author is a signed-in app (an agent with an
    `mcp_agent` row), else `{}`: merged into the `data` of every event that carries its words."""
    return events.app_marker(conn, author) if author_kind == "agent" else {}


def _root_app_marker(conn, root_id: str) -> dict:
    kind, author = conn.execute(
        "select author_kind, author from comment where id = %s", (root_id,)
    ).fetchone()
    return _app_marker(conn, kind, author)


def add(
    db: Database,
    *,
    artifact_id: str,
    author_kind: str,
    author: str,
    body: str,
    anchor: dict | None = None,
    quote: str = "",
    thread_root: str | None = None,
    agent: str | None = None,
    kind: str = "comment",
    second_opinion: bool | None = None,
    conn: Connection | None = None,
    session: str | None = None,
    after_commit: list | None = None,
    image_ids: list[str] | None = None,
    options: object = None,
    answer: tuple[str, str] | None = None,
    changed: dict | None = None,
    person_id: str | None = None,
) -> CommentRow:
    """Write a comment. `agent`, when given, is the identity the artifact must be
    owned by -- an agent answering comments on its OWN pages, via the keyed API.
    `agent=None` means the caller is the gallery, acting for Jeremy, who owns
    everything by definition: only the artifact's existence is checked, never an
    `agent` column match. Either way `author`/`author_kind` are what gets stored and
    displayed -- they are never used for the ownership check itself.

    `author` (not `agent`, which can be None) is what's passed to `store`'s guards
    as their `agent=` logging identity, so a refusal line always names who actually
    wrote the content, human or agent alike.

    `kind` is one of `KINDS` -- `"comment"` (the default, a free-form remark),
    `"remove"` or `"looks_good"` (a mark that says something by being pinned to an
    exact quote, not by its own words), or `"explain"`, `"shorten"` or `"fix"` (a
    request to the page's agent about a passage; an empty body becomes the kind's
    `DEFAULT_BODY`). All of these require a
    `range` anchor (a request also takes an `element` one) and a non-empty `quote`; without one there is nothing they are
    marking, and `InvalidKind` is raised instead of storing a mark that points at
    the whole page. A reply (`thread_root` given) is always stored as `"comment"`,
    whatever `kind` was passed -- a thread is one conversation, and a reply cannot
    put a second, independent mark on the spot its root already marked.

    `second_opinion` is whether GitGuardian is asked BEFORE saving. It defaults
    to False for everyone: Jeremy's comments never wait on the relay, and an
    agent's are checked by `second_scan` after they are saved.

    `conn`, when given, is the caller's open transaction (an
    `Idempotency-Key`'d request): the comment is written inside it and commits
    with whatever the caller stores next, or not at all. Its own transaction
    becomes a savepoint. The owner-event nudge would then fire before the
    caller commits, so a comment that raises one needs `after_commit`, a list
    the nudge is appended to as a no-argument callable for the caller to run
    once its transaction has committed; without one that combination is
    refused.

    AN AGENT MAY COMMENT ON A PAGE IT DOES NOT OWN (21 Oct 2026) when the page
    is open to agents, the same reach as reading it: `agent` is then the
    reader, not the owner. Such a comment is a plain `comment`: `remove` and
    `looks_good` are Jeremy's, and are refused with `VerdictRefused`. Nothing
    here touches a decision: no answer, acknowledgement or closing.

    `session` is the caller's declared label, stored on an agent's comment.

    `image_ids` are pictures the author staged on this page (`image_store.stage`), attached
    in order, all or nothing: `images.ImageRefused` rolls the whole comment back.

    `options` ([{"letter", "label"}, ...]) makes an agent's reply a question the person
    answers with one press. Only the page's own agent, only in an open thread a person
    started, and one at a time (`AskRefused`): it belongs to that comment, and any other
    question goes through `decisions.ask` or the chat hub. The next reply of the person it is put
    to ends it. `answer` is (that question's id, the letter) when the reply names an option;
    `QuestionGone` when it no longer waits, `NotAsked` when it is put to somebody else. `changed` is {"version": N} on the reply an update
    writes for the comment it answers (`version_answers`).

    `person_id` is who was signed in for this request (`people.verified_id`), or None: the
    event's `author_id`."""
    if options is not None:
        if not is_a_reply(thread_root, author_kind):
            raise AskRefused(ASK_ONLY_REPLY)
        if not body.strip():
            raise AskRefused("write the question itself beside its options")
        options, _ = _decisions()._validate_options(options)
        if any("preview" in o or not o["label"].strip() for o in options):
            raise _decisions().InvalidOptions()
    wanted_images = images.check_ids(image_ids)
    if second_opinion is None:
        second_opinion = False
    is_reply = thread_root is not None

    # Cheapest first, no database touched yet. A reply's own `anchor`/`quote`
    # arguments are about to be thrown away entirely in favour of the root's (see
    # below), so there is nothing to gain by validating or size-guarding values
    # that will never be looked at again -- only `body`, which is always the
    # caller's own and always stored, is guarded unconditionally.
    store._check_size(
        body, MAX_COMMENT_BYTES, "body", agent=author, artifact_id=artifact_id
    )
    if kind not in KINDS:
        raise InvalidKind()
    if kind in ASK_KINDS and not body.strip() and thread_root is None:
        body = DEFAULT_BODY[kind]  # a bare tap still says something, in words
    elif kind in ASK_KINDS and thread_root is None:
        body = f"{DEFAULT_BODY[kind]} — {body.strip()}"  # his note after the default
    if is_reply:
        # A thread is one conversation; letting a reply carry its own mark
        # would put a second, independent "remove this" or "looks good" on
        # the same spot the root already marked. A reply is always talk.
        kind = "comment"
        effective_anchor = None  # resolved from the root below
        effective_quote = None
    else:
        store._check_size(
            quote, MAX_QUOTE_BYTES, "quote", agent=author, artifact_id=artifact_id
        )
        effective_anchor = validate_anchor(anchor)
        effective_quote = quote
        # A mark says something by ITSELF -- "remove this", "looks good" -- only
        # when it is pinned to an exact quote: a whole-page "remove this" with no
        # quote does not say what to remove. A plain comment carries no such
        # requirement; it is free-form, exactly as before.
        # A request (explain, shorten, fix) may also be about a part of the page picked
        # by its line: a row, a paragraph, a chart. It too needs words to be named by.
        spots = ("range", "element") if kind in ASK_KINDS else ("range",)
        if kind != "comment" and (
            effective_anchor.get("kind") not in spots or not quote.strip()
        ):
            raise InvalidKind()
        if effective_anchor.get("kind") == "quote" and not quote.strip():
            raise InvalidAnchor()  # a quote anchor is evidence only with the quote
        if effective_anchor.get("kind") == "element" and not (
            effective_anchor.get("id")
            or effective_anchor.get("heading")
            or quote.strip()
        ):
            raise InvalidAnchor()  # nothing to find the spot by

    callers_txn = conn is not None
    # The caller's connection, or one of our own: the same name below either way.
    with nullcontext(conn) if callers_txn else db.connect() as conn:  # noqa: PLR1704
        if agent is not None:
            owned = store._owned(conn, artifact_id, agent, as_reader=True)
        else:
            owned = conn.execute(
                "select id, title, agent, visibility, current_version"
                " from artifact where id = %s",
                (artifact_id,),
            ).fetchone()
        if owned is None:
            raise store.NotFound()
        version_n = owned[4]
        if agent is not None and owned[2] != agent and kind != "comment":
            raise VerdictRefused()

        if is_reply:
            root = conn.execute(
                "select comment.anchor, comment.quote, comment.author_kind,"  # noqa: S608 -- fixed constant
                " comment.resolved_at, comment.author from comment"
                " where comment.id = %s and comment.artifact_id = %s"
                " and comment.thread_root is null and comment.withdrawn_at is null"
                f" and {_STILL_SHOWN_TO}"
                # An unsent thread does not exist as far as anybody but its writer can tell.
                f" and {_SENT_OR_OWN}",
                (thread_root, artifact_id, *[author if agent is None else None] * 2),
            ).fetchone()
            if root is None:
                raise NoSuchThread()
            effective_anchor, effective_quote = root[0], root[1]
            if options is not None:
                if owned[2] != author:
                    raise AskRefused(
                        "only the page's own agent asks with options: the answer goes to it"
                    )
                if root[2] != "human" or effective_anchor.get("kind") == "decision":
                    raise AskRefused(ASK_ONLY_REPLY)
                if root[3] is not None:
                    raise AskRefused(
                        "this comment is resolved: nobody would answer here"
                    )
        elif effective_anchor.get("kind") == "decision":
            # A NEW thread under a question: it must be on this very page and
            # answered (a closed one is fine). A PERSON may also write under an
            # open one, to ask back before answering; an agent has the question
            # itself for what it wants to say there. Not-yours was settled above,
            # so this reads the same as an unknown id.
            found = conn.execute(
                "select 1 from decision where id = %s and artifact_id = %s"
                " and (answer is not null"
                "  or (%s and kind = 'question' and closed_at is null))",
                (
                    effective_anchor["decision_id"],
                    artifact_id,
                    author_kind == "human",
                ),
            ).fetchone()
            if found is None:
                raise NoSuchDecision()
        # A thread under his decision note is never held and never part of a
        # review round: it is not a mark on the page, and a reply to it must
        # not wait on a review verdict.
        on_note = (effective_anchor or {}).get("kind") == "decision"

        # The scanner last, on whatever will actually be stored -- for a reply
        # that's the root's own quote, inherited rather than the caller's, and
        # scanning it again here is cheap and keeps one invariant true without
        # exception: every quote that lands in a row passed a scan on THIS call.
        store._check_secrets(
            _with_labels(body, options),
            "body",
            agent=author,
            artifact_id=artifact_id,
            second_opinion=second_opinion,
        )
        store._check_secrets(
            effective_quote,
            "quote",
            agent=author,
            artifact_id=artifact_id,
            second_opinion=second_opinion,
        )

        owning_agent = owned[2]
        title = owned[1]
        # Which SESSION published the page, so the seat that wrote it can pick
        # its own work out of a shared feed (homelab-ij8.32). A label on the
        # event, never a scope.
        # The LATEST version's session, as the waiter reads it (`last_session`),
        # not the first publisher's: a republish on a shared key moves the page
        # to the office that republished it.
        page_session = conn.execute(
            "select session from version where artifact_id = %s and n = %s",
            (artifact_id, version_n),
        ).fetchone()[0]
        # What the event should say. A mark carries no note of its own, so
        # "body" -- empty for a mark, per the test above -- would tell the
        # agent nothing happened at all. Naming the mark and quoting what it
        # is about says the same thing a human reading the page sees.
        said = _event_summary(kind, effective_quote, body)
        if changed is not None:
            line = f"Changed in version {changed['version']}"
            said = f"{line}: {body}" if body.strip() else line
        answer_to = letter = None
        with conn.transaction():
            comment_id = ids.new_id()
            # Read INSIDE the insert transaction, and locking the open review
            # rows it reads: a verdict's update of the decision then waits for
            # this insert (so its release sees the mark), and a verdict that
            # committed first is seen here as no open review at all.
            held = (
                author_kind == "human"
                and not on_note
                and holds.page_mode(conn, artifact_id, lock=True) == "held"
            )
            # The open round this mark belongs to, read after the review rows
            # were locked (decision, then round): a republish opening the next
            # round waits for this insert, and one that committed first is
            # seen. None between rounds, on a page with no open review, and
            # for an agent's write (a round is his review of the page).
            review_round = None
            if author_kind == "human" and not on_note:
                review_round = conn.execute(
                    "select r.n from review_round r"
                    " join decision d on d.id = r.review_id"
                    " where d.artifact_id = %s and d.kind = 'review'"
                    " and d.answer is null and d.closed_at is null"
                    " and r.closed_at is null"
                    " order by d.created_at desc, r.n desc limit 1",
                    (artifact_id,),
                ).fetchone()
            # The decision rows were locked first, as a verdict does; the root
            # comes second so the two can never wait on each other.
            if is_reply:
                # Locked until the insert commits (the connection is autocommit,
                # so a lock taken by the lookup above would be gone already): a
                # withdrawal of the root now waits for this reply, and one that
                # got in first is seen here.
                still = conn.execute(
                    "select held from comment where id = %s"  # noqa: S608 -- clause from the db layer, no caller input
                    " and withdrawn_at is null"
                    # A question and what ends it take turns: one at a time, answered once.
                    + (
                        conn.for_update()
                        if options is not None or author_kind == "human"
                        else conn.for_share()
                    ),
                    (thread_root,),
                ).fetchone()
                if still is None:
                    raise NoSuchThread()
                # What is said in a thread that is not sent yet is not sent yet either,
                # whatever has become of the review.
                held = held or bool(still[0])
                waiting = open_question(
                    conn,
                    thread_root,
                    unsent_of=author if author_kind == "human" else None,
                )
                if options is not None and waiting is not None:
                    raise AskRefused(
                        "a question with options is still open in this thread: one at a time."
                        f" Take it back first if it is wrong (delete-comment {waiting[0]})"
                    )
                # The rule of a question addressed to a person (`decisions.may_answer`): options
                # stand only under a person's comment, and that person is asked.
                theirs = author_kind == "human" and author == root[4]
                if author_kind == "human" and answer is not None and not theirs:
                    raise NotAsked()
                if theirs:
                    if answer is not None:
                        if waiting is None or waiting[0] != answer[0]:
                            raise QuestionGone()
                        if answer[1] not in {o["letter"] for o in waiting[1]}:
                            raise _decisions().InvalidAnswer()
                        letter = answer[1]
                    answer_to = waiting[0] if waiting is not None else None
                    said = answer_summary(conn, answer_to, letter, body) or said
            conn.execute(
                "insert into comment (id, artifact_id, version_n, thread_root, anchor,"
                " quote, author_kind, author, body, kind, held, review_round,"
                " session, options, answer_to, answer, changed)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s)",
                (
                    comment_id,
                    artifact_id,
                    version_n,
                    thread_root,
                    jsonb(effective_anchor),
                    effective_quote,
                    author_kind,
                    author,
                    body,
                    kind,
                    held,
                    review_round[0] if review_round is not None else None,
                    session if author_kind == "agent" else None,
                    None if options is None else jsonb(options),
                    answer_to,
                    letter,
                    None if changed is None else jsonb(changed),
                ),
            )
            chosen = {"answer_to": answer_to, "answer": letter} if letter else {}
            if wanted_images:
                image_store.attach(conn, artifact_id, comment_id, author, wanted_images)
            # THE HALF THAT WAS MISSING. The comment table, the anchor
            # validator and the agent API have existed since 19 Sep; what did
            # not exist was anything that TOLD the agent. Jeremy ruled (a) on
            # 19 Sep: the agent that owns the page hears while it is still
            # working, and anything unanswered turns up in his digest.
            #
            # Not when the owner comments on its own page: an event means
            # "something happened on your page that you did not do", and a
            # seat woken by its own reply is a watcher crying wolf.
            owner_emission = None
            about = {
                "author_kind": author_kind,
                "anchor": effective_anchor,
                "quote": effective_quote,
                "thread_root": thread_root,
                "person_id": person_id,
            }
            # A signed-in app's words are untrusted text: its events say so (`data`
            # `app_words`), and a webhook sends them without the body (`webhook.wire_event`).
            app_marker = _app_marker(conn, author_kind, author)
            replier_emissions: list[events.Emission] = []
            watcher_emissions: list[events.Emission] = []
            if not held and (
                author_kind == "human"
                or is_foreign(author, session, owning_agent, page_session)
            ):
                if callers_txn and after_commit is None:
                    raise ValueError(
                        "a comment that raises an owner event cannot join a"
                        " caller's transaction: its nudge would precede the commit"
                    )
                owner_emission = events.emit(
                    conn,
                    events.Event(
                        kind="comment_added",
                        artifact_id=artifact_id,
                        agent=owning_agent,
                        actor=author,
                        # The comment itself, so the agent can read the thread, the
                        # quote and where on the page it was anchored.
                        ref_id=comment_id,
                        # His words in full. The summary is one line in a list; the
                        # comment is the thing he actually said. A mark's quote is
                        # the page's text, so it stays out of the note.
                        session=page_session,
                        **_event_words(
                            said,
                            _event_note(kind, body),
                            **about,
                            # The journal carries his words; the nudge never did.
                            data={
                                "title": title,
                                "nudge_note": "",
                                **chosen,
                                **app_marker,
                            },
                        ),
                    ),
                )
            # Under his note, every AGENT already in the thread hears his
            # answer too, not only the page's owner: an office that replied on
            # another office's page would otherwise wait on a waiter that never
            # wakes. Only agents that can still read the page (the owner is
            # skipped: the event above is its one); a deleted page or one shut
            # to agents since reaches nobody.
            if on_note and author_kind == "human" and not held:
                for replier, replier_session in _agents_under(
                    conn, artifact_id, thread_root, owning_agent
                ):
                    replier_emissions.append(
                        events.emit(
                            conn,
                            events.Event(
                                kind="comment_added",
                                artifact_id=artifact_id,
                                agent=replier,
                                actor=author,
                                ref_id=comment_id,
                                session=replier_session,
                                **_event_words(
                                    said,
                                    _event_note(kind, body),
                                    **about,
                                    data={
                                        "title": title,
                                        "nudge_note": "",
                                        **app_marker,
                                    },
                                ),
                            ),
                        )
                    )
            # The agents that WATCH the page hear of anyone else's comment under their own
            # kind (watches.py), except those who already get this one as `comment_added`.
            if not held:
                already = tuple(
                    [owning_agent]
                    + [e.event.agent for e in replier_emissions]
                    + ([owner_emission.event.agent] if owner_emission else [])
                )
                watcher_emissions = watches.fan_out(
                    conn,
                    owned,
                    "watched_comment_added",
                    actor=author,
                    summary=said,
                    ref_id=comment_id,
                    skip=already,
                    # The owner's own plain words ride in `note`, which the MCP fence returns
                    # bare; the summary (a mark's quote is the page's text) never is.
                    note=body if author_kind == "human" and not LABEL.get(kind) else "",
                    data=app_marker,
                )
                if watcher_emissions and callers_txn and after_commit is None:
                    raise ValueError(
                        "a comment that raises a watcher event cannot join a"
                        " caller's transaction: its nudge would precede the commit"
                    )
        created = conn.execute(
            f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- _COLUMNS is a fixed module constant, never caller input
            (comment_id,),
        ).fetchone()
    # Fire-and-forget, and only once the transaction above has committed: a
    # nudge for a row that then rolled back would send an agent to read
    # something that never happened. `emit` never raises and never blocks --
    # commenting is what Jeremy came to do, and telling a seat about it is a
    # courtesy on top of a journal that already has the comment durably.
    for emission in (
        ([owner_emission] if owner_emission else [])
        + replier_emissions
        + watcher_emissions
    ):
        if callers_txn:
            after_commit.append(emission.fire)
        else:
            emission.fire()
    return _row_to_comment(created)


def _agents_under(
    conn, artifact_id: str, root: str | None, owning_agent: str
) -> list[tuple[str, str | None]]:
    """The agents but the page's own that wrote in a thread and can still read the page, with
    the session each wrote from. A deleted page, or one shut to agents since, has none."""
    out = []
    for replier, session in conn.execute(
        "select c.author, max(c.session) from comment c"
        " join artifact a on a.id = c.artifact_id"
        " where c.artifact_id = %s and c.author_kind = 'agent'"
        " and (c.id = %s or c.thread_root = %s)"
        " and c.withdrawn_at is null and c.author <> %s"
        " and a.deleted_at is null"
        " group by c.author order by c.author",
        (artifact_id, root, root, owning_agent),
    ).fetchall():
        # Still able to read it (`access.agent_reads_sql`, as a shared key).
        read_sql, read_params = access.agent_reads_sql(replier, None, "a")
        if conn.execute(
            "select 1 from artifact a where a.id = %s"  # noqa: S608 -- `read_sql` is built from fixed names
            f" and {read_sql}",
            (artifact_id, *read_params),
        ).fetchone():
            out.append((replier, session))
    return out


ASK_ONLY_REPLY = (
    "options go only on a reply in a comment thread a person started on your page. A question of"
    " your own goes through the hub's ask, or `ream ask` where there is no hub"
)


def is_a_reply(thread_root: str | None, author_kind: str) -> bool:
    return thread_root is not None and author_kind == "agent"


def _decisions():
    """`decisions`, which imports `store` as this module does; looked up at call time."""
    from ream import decisions

    return decisions


def _with_labels(body: str, options: list | None) -> str:
    """What the secret scan reads of a comment: its words and its options' words."""
    return "\n".join([body, *(o["label"] for o in options or [])])


class BadAnswers(Exception):
    """`answers` on an update names a comment that is not an open one on this page."""

    def __init__(self, comment_id: str):
        super().__init__(comment_id)
        self.comment_id = comment_id


def threads_answered(
    db: Database, artifact_id: str, agent: str, ids_: list[str]
) -> list[str]:
    """The open threads an update says it answers, each once: `ids_` are comment ids (a reply
    names its thread) on the caller's own page. Asked BEFORE anything is published. A comment
    that is unknown, on another page, resolved, held back or under a question raises
    `BadAnswers`, all of them alike, so nothing is learned of another page's."""
    out: list[str] = []
    with db.connect() as conn:
        for comment_id in ids_:
            row = conn.execute(
                "select root.id from comment"  # noqa: S608 -- fixed constants
                " join comment root on root.id = coalesce(comment.thread_root, comment.id)"
                " join artifact on artifact.id = comment.artifact_id"
                " where comment.id = %s and artifact.id = %s and artifact.agent = %s"
                " and not comment.held and root.resolved_at is null"
                " and coalesce(root.anchor->>'kind', '') <> 'decision'"
                f" and {_VISIBLE}",
                (comment_id, artifact_id, agent),
            ).fetchone()
            if row is None:
                raise BadAnswers(comment_id)
            if row[0] not in out:
                out.append(row[0])
    return out


def version_answers(
    db: Database,
    artifact_id: str,
    agent: str,
    threads: list[str],
    note: str,
    session: str | None,
    written: list[str],
):
    """`store.patch`'s `on_version` for an update that answers comments: one reply of the
    agent's under each thread, in the version's own transaction, so there is never a version
    without its replies or a reply about a version that was not written. Their ids go into
    `written`. The words before and after are read afterwards (`fill_changed`)."""

    def write(conn, n: int) -> list:
        written.clear()  # an optimistic retry writes the version again
        fires: list = []
        for root in threads:
            try:
                row = add(
                    db,
                    conn=conn,
                    artifact_id=artifact_id,
                    author_kind="agent",
                    author=agent,
                    agent=agent,
                    body=note,
                    thread_root=root,
                    session=session,
                    after_commit=fires,
                    changed={"version": n},
                )
            except NoSuchThread as exc:
                raise BadAnswers(root) from exc
            written.append(row.id)
        return [SimpleNamespace(fire=f) for f in fires]

    return write


def _words_at(row: CommentRow, body: str) -> str | None:
    """What stands at a comment's spot in `body`: its words, "" when the spot is gone, None when
    it cannot be told (nothing quoted, or a page too large to read)."""
    if not row.quote:
        return None
    try:
        words, cut = text.visible(body)
        if cut:
            return None
        pins = {(row.anchor or {}).get(k) for k in ("el_id", "id", "heading_id")}
        index = anchors.PageIndex(body, pins - {None, ""}, anchors.FuzzyBudget())
        state, _ = anchors.resolve(
            row.anchor, row.quote, index, facts=(words, _tight(words))
        )
        if state == anchors.CURRENT:
            return row.quote
        if state == anchors.OUTDATED:
            return ""
        return anchors.current_quote(row.anchor, row.quote, index) or None
    except scanslots.ScanBusy:
        return None


def fill_changed(
    db: Database, artifact_id: str, replies: list[str], n: int, body: str
) -> None:
    """Put the words before and after version `n` on the replies `version_answers` wrote.
    After the commit, because reading a page may wait for a scan slot. Where the two cannot
    be read, or say the same, the reply keeps only the version. Never raises: the page is
    published, and the caller must hear that."""
    try:
        _fill_changed(db, artifact_id, replies, n, body)
    except Exception:  # noqa: BLE001 -- the version is live whatever happens here
        _log.error(
            "before and after not filled in: artifact=%s version=%s",
            artifact_id,
            n,
            exc_info=True,
        )


def _fill_changed(
    db: Database, artifact_id: str, replies: list[str], n: int, body: str
) -> None:
    if not replies:
        return
    with db.connect() as conn:
        before = store.version_bodies(conn, artifact_id, [n - 1]).get(n - 1)
    if before is None:
        return
    for reply in replies:
        with db.connect() as conn:
            got = conn.execute(
                f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- fixed constant
                (reply,),
            ).fetchone()
        if got is None:
            continue
        row = _row_to_comment(got)
        now = _words_at(row, body)
        was = _words_at(row, before) or row.quote
        if now is None or now == was:
            continue
        with db.connect() as conn:
            conn.execute(
                "update comment set changed = %s where id = %s and withdrawn_at is null",
                (jsonb({"version": n, "was": was[:2000], "now": now[:2000]}), reply),
            )


def note_threads(db: Database, *artifact_ids: str) -> dict[str, list[CommentRow]]:
    """The threads under the questions of these pages, by decision id: every root
    anchored to the decision (two racing first replies make two roots; they read as one
    thread) with all replies, oldest first. Ownership is the caller's job."""
    if not artifact_ids:
        return {}
    with db.connect() as conn:
        rows = conn.execute(
            f"select {_COLUMNS} from comment"  # noqa: S608 -- clause from the db layer, no caller input
            f" where comment.artifact_id in {in_list(artifact_ids)}"
            f" and {_VISIBLE} and not comment.held"
            " and (select root.anchor->>'kind' from comment as root"
            " where root.id = coalesce(comment.thread_root, comment.id)) = 'decision'"
            " order by comment.created_at asc, comment.id asc",
            artifact_ids,
        ).fetchall()
    out: dict[str, list[CommentRow]] = {}
    root_decision = {
        r[0]: r[4].get("decision_id") for r in rows if r[3] is None and r[4]
    }
    for row in rows:
        c = _row_to_comment(row)
        d = root_decision.get(c.thread_root or c.id)
        if d:
            out.setdefault(d, []).append(c)
    return out


def quote_state(quote: str, current_body: str) -> str:
    """Is the text this comment quotes still on the page? "", "current" or
    "changed".

    homelab-ij8.18's re-anchoring rule, and the reason it is a rule: a comment
    is words about OTHER words. Republish the page and the words it was about
    can be gone, while the comment sits there looking like it is about
    whatever is in that spot now. The design says it plainly -- never silently
    move a comment onto text it was not about -- so when the quote no longer
    matches, the comment stays attached to the version it was made on and says
    so.

    Compared on the page's READABLE WORDS, via `text.searchable`, not on its
    HTML: a quote is what a reader selected, so it never carries the tags that
    may sit inside it, and an untouched sentence that gained an <em> must not
    read as changed. Whitespace collapsed and case folded on both sides for
    the same reason -- neither is something a reader chose.

    "" for a comment that quotes nothing: most of them, today. A whole-page
    comment cannot go stale in this sense, and claiming otherwise would put a
    warning on a comment that is perfectly fine.
    """
    words, cut = text.visible(current_body)
    if cut:
        return ""  # unknown: the page has more text than is searched
    return _state_against(quote, words, _tight(words))


STILL = "still on page"
TEXT_CHANGED = "text changed"
ADDRESSED = "addressed/removed"


def carried_state(row: CommentRow, current_body: str) -> str:
    """What became of a mark from an earlier review round, read off the page as
    it is now (page review step 4). Inferred, never a flag:

    - `addressed/removed`: the thread is resolved, or its quote is gone;
    - `text changed`: its quote is not there as it was, but the text around it
      (the anchor's prefix or suffix) or half of the quote itself still is --
      the words were edited in place;
    - `still on page`: otherwise, including a mark that quotes nothing.

    Compared the way `quote_state` compares -- tags stripped, whitespace and
    case ignored -- so a sentence that only gained emphasis is still on page.
    """
    words, cut = text.visible(current_body)
    if cut:
        return STILL if row.resolved_at is None else ADDRESSED
    return _carried_against(row, words, _tight(words))


def _carried_against(row: CommentRow, words: str, tight_words: str) -> str:
    if row.resolved_at is not None:
        return ADDRESSED
    if _state_against(row.quote, words, tight_words) != "changed":
        return STILL
    if anchors.edited_in_place(row.anchor or {}, row.quote, tight_words):
        return TEXT_CHANGED
    return ADDRESSED


def carried_states(rows: list[CommentRow], current_body: str) -> dict[str, str]:
    """`carried_state` for many rows, reading the page once."""
    words, cut = text.visible(current_body)
    if cut:
        return {row.id: STILL if row.resolved_at is None else ADDRESSED for row in rows}
    tight_words = _tight(words)
    return {row.id: _carried_against(row, words, tight_words) for row in rows}


def carried_marks(
    rows: list[CommentRow], round_n: int, since: str, current_body: str
) -> list[tuple[CommentRow, str]]:
    """His marks from earlier rounds of a review in round `round_n`, each with
    its `carried_state`, oldest first.

    Earlier means a human root stamped with a lower round, or with none: a
    mark made between a verdict and the republish that opened this round
    belongs to no round, and he made it about the version he sent back. A
    mark with no round, and a resolved one, is carried only if it was made
    since the review was asked (`since`): a mark from before this review
    began is not part of its rounds, open or settled."""
    earlier = [
        c
        for c in rows
        if c.thread_root is None
        and c.author_kind == "human"
        and (c.review_round is None or c.review_round < round_n)
        and (
            (c.review_round is not None and c.resolved_at is None)
            or c.created_at >= since
        )
    ]
    states = carried_states(earlier, current_body)
    return [(c, states[c.id]) for c in earlier]


_VISIBLE_CACHE: "OrderedDict[tuple[str, int], tuple[str, str]]" = OrderedDict()
_VISIBLE_CACHE_SIZE = 16
_visible_lock = threading.Lock()


def _visible_cache_get(key):
    with _visible_lock:
        found = _VISIBLE_CACHE.get(key)
        if found is not None:
            _VISIBLE_CACHE.move_to_end(key)
        return found


def _visible_cache_put(key, value) -> None:
    with _visible_lock:
        _VISIBLE_CACHE[key] = value
        while len(_VISIBLE_CACHE) > _VISIBLE_CACHE_SIZE:
            _VISIBLE_CACHE.popitem(last=False)


def _pin_id(anchor: dict | None) -> str:
    """The id of the element a pin is on: a `range`'s `el_id`, an `element`'s `id`."""
    if not isinstance(anchor, dict):
        return ""
    return anchor.get("el_id") or anchor.get("id") or ""


def _context_of(anchor: dict | None) -> bool:
    """Does this anchor carry a heading or an id, which only the page's HTML
    (not its words) can be read against?"""
    return isinstance(anchor, dict) and (
        anchor.get("kind") == "element"  # found by label, which lives in the HTML
        or any(anchor.get(k) for k in ("heading", "heading_id", "el_id", "id"))
    )


# Distinct pins per page, in one listing, read against the page's HTML. More
# than this come back with no state (unknown) rather than costing the listing.
HTML_PINS_MAX = 200


def _resolve_pin(row, words, bodies, indexes, html_resolved, wanted_ids, budget):
    """`anchors.resolve` for one row, against the page's shared index."""
    page = row.artifact_id
    if page not in bodies:
        return anchors.resolve(row.anchor, row.quote, "", facts=words)
    if _context_of(row.anchor):
        html_resolved[page] = html_resolved.get(page, 0) + 1
        if html_resolved[page] > HTML_PINS_MAX:
            return "", ""
    if page not in indexes:
        indexes[page] = anchors.PageIndex(
            bodies[page], wanted_ids.get(page, set()), budget
        )
    return anchors.resolve(row.anchor, row.quote, indexes[page], facts=words)


# Edited pins in one listing that are also told what stands there now (each
# costs a read of the page's words); the rest are still `edited`, unlabelled.
EDITED_NOW_MAX = 50


def _reading(db: Database, conn: Connection | None):
    """The connection for ONE short read: `conn` when the caller owns one (a
    transaction that must stay open), else a connection of its own, given back
    when the block ends. A scan never runs inside it (`scanslots`)."""
    return nullcontext(conn) if conn is not None else db.connect()


def _body_of(db: Database, conn: Connection | None, page: str, n: int) -> str | None:
    with _reading(db, conn) as c:
        got = c.execute(
            "select body from version where artifact_id = %s and n = %s",
            (page, n),
        ).fetchone()
    return None if got is None else got[0]


def _current_of(db, conn, row, bodies, indexes, current_n, wanted_ids, budget) -> str:
    """`anchors.current_quote` for an edited pin, reading the page's HTML now
    if this listing had not needed it yet."""
    page = row.artifact_id
    if page not in bodies:
        got = _body_of(db, conn, page, current_n[page])
        if got is None:
            return ""
        bodies[page] = got
    if page not in indexes:
        indexes[page] = anchors.PageIndex(
            bodies[page], wanted_ids.get(page, set()), budget
        )
    return anchors.current_quote(row.anchor, row.quote, indexes[page])


def _with_quote_state(
    db: Database, rows: list[CommentRow], conn: Connection | None = None
) -> list[CommentRow]:
    """Every row told its pin's state (`_pin_states`) and its pictures. The one funnel
    every listing passes through. A listing passes no `conn`, having read its rows and
    given its connection back: each read here takes one of its own, only for that read."""
    stated = _pin_states(db, rows, conn)
    with _reading(db, conn) as c:
        return image_store.with_images(c, stated)


def _pin_states(
    db: Database, rows: list[CommentRow], conn: Connection | None = None
) -> list[CommentRow]:
    """Every pinning row told whether its quote is still on its page
    (`quote_state`) and where its pin is now (`anchor_state`, `anchor_note`).

    ONE query for every page that has a pinning comment, never one per comment
    and never one per page: a body here is tens of kilobytes, most comments
    quote nothing, and this runs on a listing that can span the whole wall.
    Pages with no pinning comment are not read at all. A page's HTML is read
    only for a comment that names a heading or an id, and is not kept.

    `replace`, not assignment: CommentRow is frozen, which is right -- a row
    read out of the database is a record, and code that can edit one in place
    is code that can silently disagree with it.

    A page is read from the database in one short read of its own, and scanned after
    that read ended: a scan may wait for a slot (`scanslots`), and no connection is
    held while it does. Only a `conn` the caller owns stays open across them. When every
    scan slot stays taken, a page not read comes back with no state, as one too large to
    search does: the listing answers, its pins for that page unknown.
    """
    pinning = [row for row in rows if row.quote or _pin_id(row.anchor)]
    if not pinning:
        return rows
    pages = sorted({row.artifact_id for row in pinning})
    words_by_page: dict[str, tuple[str, str]] = {}
    # Visible text is worked out once per (page, version) and kept in process:
    # a version never changes, so a listing does not re-parse the page.
    with _reading(db, conn) as c:
        versions = c.execute(
            "select id, current_version from artifact"  # noqa: S608 -- placeholders only
            f" where id in {in_list(pages)}",
            tuple(pages),
        ).fetchall()
    needs_html = {row.artifact_id for row in pinning if _context_of(row.anchor)}
    bodies: dict[str, str] = {}
    missing = []
    # The ids each page's pins name, so one pass over a body finds them all.
    wanted_ids: dict[str, set[str]] = {}
    for row in pinning:
        anchor = row.anchor or {}
        for key in ("el_id", "id", "heading_id"):
            if anchor.get(key):
                wanted_ids.setdefault(row.artifact_id, set()).add(anchor[key])
    for artifact_id, n in versions:
        cached = _visible_cache_get((artifact_id, n))
        if cached is None or artifact_id in needs_html:
            missing.append((artifact_id, n))
        if cached is not None:
            words_by_page[artifact_id] = cached
    # Set when every scan slot stayed taken for a scan of this listing: the large pages
    # after it are left unread without waiting again, each its own `scanslots.WAIT_SECONDS`.
    busy = False
    for artifact_id, n in missing:
        body = _body_of(db, conn, artifact_id, n)
        if body is None:
            continue
        if artifact_id in needs_html:
            bodies[artifact_id] = body
        if artifact_id in words_by_page:
            continue
        if busy and len(body) > scanslots.SMALL_PAGE:
            continue
        try:
            words, cut = text.visible(body)
        except scanslots.ScanBusy:
            # Not read: unknown, as when cut, and never cached. The listing still answers.
            busy = True
            continue
        if cut:
            # Truncated text is not authoritative: unknown, and never cached.
            continue
        words_by_page[artifact_id] = (words, _tight(words))
        _visible_cache_put((artifact_id, n), words_by_page[artifact_id])
    # One index per page: the body is parsed once however many pins it carries.
    indexes: dict[str, anchors.PageIndex] = {}
    budget = anchors.FuzzyBudget()  # one for the whole listing, every page
    html_resolved: dict[str, int] = {}
    seen: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    edited: set = set()
    current_n = dict(versions)
    out = []
    for row in rows:
        if row.artifact_id not in words_by_page or not (
            row.quote or _pin_id(row.anchor)
        ):
            out.append(row)
            continue
        words = words_by_page[row.artifact_id]
        # A reply carries its root's anchor and quote: resolve each once.
        key = (row.artifact_id, json.dumps(row.anchor, sort_keys=True), row.quote)
        if key not in seen:
            state = note = now = ""  # unknown, until the page has been read
            held = bodies.get(row.artifact_id, "")
            if not (busy and len(held) > scanslots.SMALL_PAGE):
                try:
                    state, note = _resolve_pin(
                        row, words, bodies, indexes, html_resolved, wanted_ids, budget
                    )
                    if (
                        state == anchors.EDITED
                        and len(edited) < EDITED_NOW_MAX
                        and not busy
                    ):
                        edited.add(key)
                        now = _current_of(
                            db,
                            conn,
                            row,
                            bodies,
                            indexes,
                            current_n,
                            wanted_ids,
                            budget,
                        )
                except scanslots.ScanBusy:
                    busy = True  # what was not read stays unknown
            seen[key] = (state, note, now)
        state, note, now = seen[key]
        out.append(
            replace(
                row,
                quote_state=_state_against(row.quote, *words) if row.quote else "",
                anchor_state=state,
                anchor_note=note,
                anchor_current=now,
            )
        )
    return out


def with_state(
    db: Database, row: CommentRow, conn: Connection | None = None
) -> CommentRow:
    """`row` told where its pin stands on its page now (`anchor_state`,
    `anchor_note`, `anchor_current`), as a listing would tell it. Reads the
    page only, never the comment, so `conn` may be the transaction that wrote
    it."""
    return _with_quote_state(db, [row], conn)[0]


def list_for_artifact(
    db: Database,
    artifact_id: str,
    *,
    include_resolved: bool = False,
    unsent_of: str | None = None,
) -> list[CommentRow]:
    """Roots and replies together, oldest first (`id` breaks a tie on `created_at`,
    which two comments can share). Ownership is the caller's job -- this function
    trusts `artifact_id` outright, exactly as `store`'s own listing helpers do.

    `unsent_of` is the person the listing is for: their own unsent comments are in it, and
    nobody else's ever is. An agent's listing names nobody.

    Threads under his decision notes (anchor kind "decision") are included on
    purpose: they are comments, and `artifacts-decide` labels them."""
    # Every interpolated piece here (`_COLUMNS`, `_ROOT_RESOLVED_AT`) is a fixed
    # module constant, never caller input -- `artifact_id` travels as a bound
    # parameter below, not string-built.
    sql = (
        f"select {_COLUMNS} from comment where comment.artifact_id = %s"  # noqa: S608 -- clause from the db layer, no caller input
        f" and {_SHOWN_TO}"
    )
    if not include_resolved:
        sql += f" and {_ROOT_RESOLVED_AT} is null"
    sql += " order by comment.created_at asc, comment.id asc"
    with db.connect() as conn:
        rows = conn.execute(sql, (artifact_id, unsent_of, unsent_of)).fetchall()
    # The page as it is NOW, read only when something actually quotes it --
    # see `_with_quote_state`, which every listing in this module shares so
    # that an agent is never told "this quote is gone" on one route and
    # nothing at all on another. After the connection is given back: it scans.
    return _with_quote_state(db, [_row_to_comment(row, unsent_of) for row in rows])


def marks_for_page(
    db: Database, artifact_id: str, *, unsent_of: str | None = None
) -> list[dict]:
    """The open marks the page shim paints: id, kind, quote and anchor only,
    NEVER the note -- the page is agent HTML on its own origin and must not read
    what Jeremy wrote about it (page review design, Security).

    Open ROOT comments with a `range`, `quote` or `element` anchor, oldest
    first. A reply carries its root's anchor and quote, so it is the same place
    on the page, not a second mark; a settled thread has nothing left to point at; and a page-level or
    point anchor has no text to paint.

    A held mark is handed only to the frame of the person who made it (`unsent_of`). Its
    quote is visible to page scripts there, because the dotted underline needs it; its note
    and its kind are not (kind is sent as "").

    `yours` says that an agent wrote last in the thread, so it waits for the person: its
    line and its words are drawn amber. Who wrote last, never what."""
    with db.connect() as conn:
        said = conn.execute(
            f"select {_THREAD}, author_kind, id, options is not null, answer_to"  # noqa: S608 -- fixed constant
            " from comment where artifact_id = %s"
            f" and withdrawn_at is null and deleted_at is null and {_SENT_OR_OWN}"
            f" order by {_SAID_AT} asc, id asc",
            (artifact_id, unsent_of),
        ).fetchall()
        last = {r[0]: r[1] for r in said}
        # An open question waits for the person, whatever they edited since.
        ended = {r[4] for r in said}
        last |= {r[0]: "agent" for r in said if r[3] and r[2] not in ended}
        rows = conn.execute(
            "select id, kind, quote, anchor, held, author_kind from comment"  # noqa: S608 -- fixed constant
            " where artifact_id = %s and thread_root is null"
            " and resolved_at is null and withdrawn_at is null"
            f" and {_STILL_SHOWN_TO} and {_SENT_OR_OWN}"
            " and anchor->>'kind' in ('range', 'quote', 'element')"
            " order by created_at asc, id asc",
            (artifact_id, unsent_of, unsent_of),
        ).fetchall()
    return [
        {
            "id": r[0],
            "kind": "" if r[4] else r[1],
            "quote": r[2],
            "anchor": r[3],
            "held": r[4],
            "yours": last.get(r[0], r[5]) == "agent",
        }
        for r in rows
    ]


def signature(db: Database, artifact_id: str, *, unsent_of: str | None = None) -> str:
    """A short token that changes whenever anything the panel of `unsent_of` shows for this
    page changes: a comment or reply added, a thread settled or reopened, a comment
    withdrawn or let through a hold, a comment deleted, restored or edited. Another reader's
    unsent comment or edit changes nothing. One aggregate over the page's own rows (indexed on
    `artifact_id`), so a held read can look at it every second
    without it costing anything. Not a version number and not meant to be
    ordered: the gallery only asks "is it still what I showed?"."""
    with db.connect() as conn:
        row = conn.execute(
            "select count(*), max(created_at), count(resolved_at), max(resolved_at),"  # noqa: S608 -- fixed constant
            " count(withdrawn_at), coalesce(sum(case when held then 1 else 0 end), 0),"
            " count(deleted_at), max(deleted_at), max(edited_at),"
            f" max(case when {_OWN_EDIT_WAITS} then edit_held->>'at' end)"
            f" from comment where artifact_id = %s and {_SENT_OR_OWN}",
            (unsent_of, artifact_id, unsent_of),
        ).fetchone()
        # Why their unsent comments are still unsent is shown too, and can change without them.
        why = (
            holds.why_unsent(conn, artifact_id, unsent_of or "")
            if row[5] or row[9]
            else ""
        )
    row = (*row, why)
    return hashlib.sha256(repr(tuple(str(v) for v in row)).encode()).hexdigest()[:16]


class AgentComments(list):
    """What `list_for_agent` answers: the rows, and the cursor for the older threads when there
    are any ("" when these are the last)."""

    older: str = ""


def list_for_agent(
    db: Database,
    agent: str,
    *,
    include_resolved: bool = False,
    limit: int = 500,
    older: str = "",
    thread: str = "",
) -> AgentComments:
    """Every comment across every artifact `agent` owns, newest first -- the
    polling surface an agent uses to find what Jeremy said, so newest matters
    more than oldest and a hard `limit` protects an agent with a very long history
    from pulling its entire back catalogue on every poll.

    THE LIMIT COUNTS THREADS, by the last thing said in each, and each of them is whole: a
    limit on comments left a reply without the comment it answers. `.older` of the answer is
    the cursor for the next lot. ValueError for a cursor that is not one of ours. `thread` asks
    for one of them by the id of its first comment, however old it is.

    Threads under his decision notes (anchor kind "decision") are included on
    purpose: they are comments, and `artifacts-decide` labels them."""
    source = (
        " from comment join artifact on artifact.id = comment.artifact_id"
        # A deleted page's threads leave the agent's list too (ij8.110): they
        # kept listing as NEEDS YOUR REPLY and waking its waiter.
        " where artifact.agent = %s and artifact.deleted_at is null"
        f" and not comment.held and {_VISIBLE}"
    )
    if not include_resolved:
        source += f" and {_ROOT_RESOLVED_AT} is null"
    if older and not _older_than(older)[0]:
        raise ValueError("not a cursor of this list")
    with db.connect() as conn:
        shown, more = (
            ([thread], "")
            if thread
            else _newest_threads(conn, source, (agent,), limit, older)
        )
        rows = conn.execute(
            f"select {_COLUMNS}{source} and {_THREAD} in {in_list(shown)}"
            " order by comment.created_at desc, comment.id desc",
            (agent, *shown),
        ).fetchall()
    # THE SAME FIELD THE PER-PAGE ROUTE GIVES IT. This one returned "" for
    # every row until 21 Sep, so an agent polling its whole feed was told
    # nothing about quotes that had been edited away, while the same
    # comment read through /artifacts/<id>/comments said "changed". One of
    # those two answers was always wrong.
    out = AgentComments(_with_quote_state(db, [_row_to_comment(row) for row in rows]))
    out.older = more
    return out


@dataclass(frozen=True)
class PageComments:
    """One page's conversations, for the view that spans every page."""

    artifact_id: str
    artifact_title: str
    archived: bool
    rows: list[CommentRow]


class PagesRead(list):
    """What `across_pages` answers: the pages, and the cursor for the older conversations
    when there are any ("" when these are the last). `newest` is False for a lot from
    further back."""

    older: str = ""
    newest: bool = True


def _older_than(cursor: str) -> tuple[str, tuple]:
    """The where-clause for the threads that come after `cursor`, or ("", ()) when it is not
    one of ours: a cut-off address then shows the newest."""
    at, _, ident = cursor.partition("|")
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        return "", ()
    if not ident.isalnum() or moment.tzinfo is None:
        return "", ()
    return (
        " where (t.last_at < %s or (t.last_at = %s and t.id < %s))",
        (moment, moment, ident),
    )


def _newest_threads(
    conn, source: str, params: tuple, limit: int, older: str
) -> tuple[list[str], str]:
    """The ids of the `limit` threads of `source` that were spoken in last, and the cursor for
    the ones after them ("" when there are none). `source` is a from and where clause."""
    after, after_params = _older_than(older) if older else ("", ())
    # One more than is shown, to know whether there are older ones.
    threads = conn.execute(
        f"select t.id, t.last_at from (select {_THREAD} as id,"  # noqa: S608 -- clauses from the db layer, no caller input
        f" max({_SAID_AT}) as last_at{source} group by {_THREAD}) as t{after}"
        " order by t.last_at desc, t.id desc limit %s",
        (*params, *after_params, limit + 1),
    ).fetchall()
    cursor = ""
    if len(threads) > limit:
        ident, last_at = threads[limit - 1]
        cursor = (
            f"{last_at if isinstance(last_at, str) else last_at.isoformat()}|{ident}"
        )
    return [row[0] for row in threads[:limit]], cursor


def across_pages(
    db: Database,
    *,
    include_resolved: bool = False,
    limit: int = 200,
    older: str = "",
    read_clause: tuple[str, tuple] | None = None,
    unsent_of: str | None = None,
) -> PagesRead:
    """Every page's conversations, grouped by page, most recently active page
    first (homelab-ij8.18's "all pages" filter).

    TWO ORDERINGS, on purpose, and both are already argued elsewhere in this
    service: the PAGES come newest-active first, because this view answers
    "where is something being said", and the comments WITHIN a page come oldest
    first, because a conversation is read forwards.

    THE NEWEST `limit` THREADS, by the last thing said in each, and each of them whole. The
    limit was once 500 comments, oldest first, so past that the newest were the ones left out.
    Counting comments would also cut a thread in two: a new reply to an old comment would
    come without the comment and not be shown at all. `.older` of the answer is the cursor
    for the next lot (keyset, so a comment written meanwhile moves nothing).

    Unscoped, unlike `list_for_agent`. This serves Jeremy's own gallery, which
    is his whole wall behind Authelia -- the scoping argument that applies to a
    key does not apply to him. No route hands this to a key.

    A DELETED page's conversations are not here: deleting is how he tidies the
    wall, and a view that kept talking about a page he has deleted would undo
    that. An ARCHIVED one's are, flagged, because archiving is "not now", not
    "gone" -- and a question waiting in an archived page's thread is exactly
    the kind of thing that gets lost.

    `read_clause` is a person's read predicate over `artifact` (`access.page_read_clause`; None
    for the owner, who reads everything): a page closed to that person is left out. `unsent_of`
    is that same person: their own unsent comments are here, nobody else's.
    """
    source = (
        " from comment join artifact on artifact.id = comment.artifact_id"  # noqa: S608 -- fixed constants
        f" where artifact.deleted_at is null and {_SHOWN_TO}"
        # A thread under his answer's note belongs to that decision's entry,
        # not to a page's conversations.
        " and (select root.anchor->>'kind' from comment as root"
        " where root.id = coalesce(comment.thread_root, comment.id)) <> 'decision'"
    )
    params: tuple = (unsent_of, unsent_of)
    if read_clause is not None:
        source += f" and {read_clause[0]}"
        params += tuple(read_clause[1])
    if not include_resolved:
        source += f" and {_ROOT_RESOLVED_AT} is null"

    with db.connect() as conn:
        shown, more = _newest_threads(conn, source, params, limit, older)
        rows = conn.execute(
            f"select {_COLUMNS}, artifact.title, artifact.archived_at{source}"
            f" and {_THREAD} in {in_list(shown)}"
            " order by comment.created_at asc, comment.id asc",
            (*params, *shown),
        ).fetchall()
    stated = _with_quote_state(db, [_row_to_comment(row, unsent_of) for row in rows])
    found = [
        (comment, row[-2], row[-1]) for comment, row in zip(stated, rows, strict=True)
    ]

    grouped: dict[str, PageComments] = {}
    for row, title, archived_at in found:
        group = grouped.get(row.artifact_id)
        if group is None:
            group = PageComments(
                artifact_id=row.artifact_id,
                artifact_title=title,
                archived=archived_at is not None,
                rows=[],
            )
            grouped[row.artifact_id] = group
        group.rows.append(row)

    # A PAGE WITH SOMETHING STILL OPEN COMES FIRST, whatever the clock says.
    # Sorting on recency alone put a page whose every thread was settled -- an
    # archived one, showing nothing but a closed fold -- above two live
    # conversations, which is the opposite of what this view is for. Seen in a
    # render; the tests were happy.
    #
    # Within each half, most recently talked about first. `created_at` is an
    # ISO string and every one of them was stamped by the same database in the
    # same zone, so a lexical max is a chronological one.
    def _rank(page: PageComments) -> tuple[bool, str]:
        has_open = any(
            row.thread_root is None and row.resolved_at is None for row in page.rows
        )
        return (has_open, max(row.edited_at or row.created_at for row in page.rows))

    out = PagesRead(sorted(grouped.values(), key=_rank, reverse=True))
    out.newest = not (older and _older_than(older)[0])
    out.older = more
    return out


def _settled_summary(quote: str, body: str) -> str:
    """Which conversation was settled, in words.

    The quote first when the thread was anchored to something on the page --
    that is how the reader remembers it ("the bit about the backups"), not by
    the reply it opened with. The body when there is no quote. Bounded here
    only to keep the join short; `events.append` does the real flattening and
    truncation, on every field, for every caller.
    """
    about = (quote or "").strip() or (body or "").strip()
    return f"settled: {about[:160]}" if about else "settled"


class PersonsThread(Exception):
    """An agent tried to resolve a thread a person started: only a person resolves it."""


def _lock_thread(conn, root_id: str) -> None:
    """Take a thread's start before any other row of it, as whoever settles or reopens a
    thread, or takes a question or an answer back, does. An update of the whole thread takes
    its rows in the order they are stored in, so two of these could otherwise block each
    other."""
    conn.execute(
        "select 1 from comment where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
        (root_id,),
    ).fetchone()


def resolve(
    db: Database, comment_id: str, *, by: str, agent: str | None = None
) -> CommentRow:
    """Resolve the thread `comment_id` belongs to (its root, if `comment_id` names a
    reply, and every reply alongside it -- one thread is one conversation, resolved
    or not as a whole). `by` is who resolved it and is what gets stored. `agent` is the
    identity the artifact must be owned by, and defaults to `by` -- right for
    the agent API, where the caller and the resolver are the same identity, and
    giving the usual `NotFound` for "no such comment" and "someone else's
    comment" alike.

    `agent=None` is the GALLERY, acting for Jeremy, exactly as `add()`'s
    `agent=None` already means for writing: only the comment's existence is
    checked. This docstring used to predict that such a path "will need its own
    route in -- not this one, unchanged". It needed a parameter, not a route,
    and it needed it the moment the gallery grew a Resolve button -- every
    press 404'd, because no artifact is owned by "jeremy". Found by rendering
    the page, not by a test, which is its own small lesson.

    ONLY A PERSON RESOLVES WHAT A PERSON WROTE: with `agent` set, an open thread whose
    first message is a person's raises `PersonsThread` and nothing changes. The rule is
    here, not in a route, so HTTP, MCP and the command cannot differ. A thread an agent
    started is resolved as before, whoever replied in it.

    Idempotent: if the thread is already resolved, the row named by `comment_id` is
    returned exactly as it stands, and `resolved_at` does not move -- a second
    resolve is a no-op, not a fresh timestamp.

    `resolved_version` is read from the page inside the same statement, so nobody sends it."""
    with db.connect() as conn:
        if agent is None:
            row = conn.execute(
                f"select {_COLUMNS} from comment where comment.id = %s"  # noqa: S608 -- fixed constant, not caller input
                f" and {_SHOWN_TO}",
                (comment_id, by, by),
            ).fetchone()
        else:
            row = conn.execute(
                f"select {_COLUMNS} from comment"  # noqa: S608 -- fixed constant, not caller input
                " join artifact on artifact.id = comment.artifact_id"
                " where comment.id = %s and artifact.agent = %s"
                f" and not comment.held and {_VISIBLE}",
                (comment_id, agent),
            ).fetchone()
        if row is None:
            raise store.NotFound()

        root_id = row[3] if row[3] is not None else row[0]
        root_resolved_at = conn.execute(
            "select resolved_at from comment where id = %s", (root_id,)
        ).fetchone()[0]

        if root_resolved_at is None:
            # The owner of the page, and what the thread was about -- read
            # before the update so the event can say which conversation was
            # settled, in words, rather than only by id.
            owner = conn.execute(
                "select artifact.agent, artifact.title, artifact.session,"
                " root.body, root.quote, root.held, root.deleted_at"
                " from comment root join artifact on artifact.id = root.artifact_id"
                " where root.id = %s",
                (root_id,),
            ).fetchone()
            (
                owning_agent,
                title,
                page_session,
                root_body,
                root_quote,
                root_held,
                gone,
            ) = owner
            if gone is not None:  # a deleted root's words never leave in an event
                root_body = ""
            if agent is not None:
                root_kind, started_by = conn.execute(
                    "select kind, author_kind from comment where id = %s", (root_id,)
                ).fetchone()
                if started_by == "human":
                    raise PersonsThread()
                if (
                    root_kind in ASK_KINDS
                    and not conn.execute(
                        "select 1 from comment where thread_root = %s"
                        " and author_kind <> 'human' limit 1",
                        (root_id,),
                    ).fetchone()
                ):
                    raise ReplyOwed()
            with conn.transaction():
                _lock_thread(conn, root_id)
                conn.execute(
                    "update comment set resolved_at = %s, resolved_by = %s,"
                    " resolved_version = (select current_version from artifact"
                    " where artifact.id = comment.artifact_id)"
                    " where id = %s or thread_root = %s",
                    (datetime.now(UTC), by, root_id, root_id),
                )
                # Settling a thread is one of the interactions Jeremy widened
                # this to on 19 Sep: EVERY interaction he has with a page
                # nudges the agent that owns it. A seat that is mid-reply
                # needs to know the conversation is over as much as it needed
                # to know it had started -- and it must not be woken by its
                # own tidying up, so an owner settling its own thread is
                # silent, exactly as its own comment is.
                emission = None
                if by != owning_agent and not root_held:
                    emission = events.emit(
                        conn,
                        events.Event(
                            kind="thread_resolved",
                            artifact_id=row[1],
                            agent=owning_agent,
                            actor=by,
                            summary=_settled_summary(root_quote, root_body),
                            ref_id=root_id,
                            session=page_session,
                            data={"title": title, **_root_app_marker(conn, root_id)},
                        ),
                    )
            row = conn.execute(
                f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- fixed constant, not caller input
                (comment_id,),
            ).fetchone()
            if emission is not None:
                emission.fire()

    return _row_to_comment(row)


def _reopened_summary(quote: str, body: str) -> str:
    """Which conversation was reopened, in words: as `_settled_summary`."""
    about = (quote or "").strip() or (body or "").strip()
    return f"reopened: {about[:160]}" if about else "reopened"


def reopen(
    db: Database,
    comment_id: str,
    *,
    agent: str | None = None,
    by: str | None = None,
) -> CommentRow:
    """Put a resolved thread back among the open ones: the other half of `resolve`.

    `comment_id` may name the root or any reply, as with `resolve`; the root and
    every reply alongside it lose `resolved_at`, `resolved_by` and `resolved_version` together, so the
    thread is open or resolved as a whole. `agent` is as in `resolve`: the owner of
    the page for the keyed API (anyone else, and a missing comment, are the same
    `NotFound`), None for the gallery acting for Jeremy. `by` is who reopened it,
    for the event; it defaults to `agent`, or to Jeremy when the gallery acts.

    Idempotent: an open thread is returned as it stands, with no event.

    A `thread_reopened` event wakes the page's owner (5 Nov 2026: reopening used
    to be silent, so an agent that had been told "settled" was never told it was
    not), written in the same transaction as the update, and pushed afterwards, as
    for `resolve`. The same two silences as `resolve` apply: an owner reopening its
    own thread (the keyed API only ever lets the owner), and a thread whose root is
    still held back."""
    actor = by or agent or settings.owner_id()
    emission = None
    with db.connect() as conn:
        if agent is None:
            row = conn.execute(
                f"select {_COLUMNS} from comment where comment.id = %s"  # noqa: S608 -- fixed constant, not caller input
                f" and {_SHOWN_TO}",
                (comment_id, actor, actor),
            ).fetchone()
        else:
            row = conn.execute(
                f"select {_COLUMNS} from comment"  # noqa: S608 -- fixed constant, not caller input
                " join artifact on artifact.id = comment.artifact_id"
                " where comment.id = %s and artifact.agent = %s"
                f" and not comment.held and {_VISIBLE}",
                (comment_id, agent),
            ).fetchone()
        if row is None:
            raise store.NotFound()
        root_id = row[3] if row[3] is not None else row[0]
        (
            owning_agent,
            title,
            page_session,
            root_body,
            root_quote,
            root_held,
            was,
            gone,
        ) = conn.execute(
            "select artifact.agent, artifact.title, artifact.session,"
            " root.body, root.quote, root.held, root.resolved_at, root.deleted_at"
            " from comment root join artifact on artifact.id = root.artifact_id"
            " where root.id = %s",
            (root_id,),
        ).fetchone()
        summary = _reopened_summary(root_quote, "" if gone is not None else root_body)
        with conn.transaction():
            _lock_thread(conn, root_id)
            conn.execute(
                "update comment set resolved_at = null, resolved_by = null,"
                " resolved_version = null"
                " where id = %s or thread_root = %s",
                (root_id, root_id),
            )
            if was is not None and actor != owning_agent and not root_held:
                emission = events.emit(
                    conn,
                    events.Event(
                        kind="thread_reopened",
                        artifact_id=row[1],
                        agent=owning_agent,
                        actor=actor,
                        summary=summary,
                        ref_id=root_id,
                        session=page_session,
                        data={"title": title, **_root_app_marker(conn, root_id)},
                    ),
                )
        row = conn.execute(
            f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- fixed constant, not caller input
            (comment_id,),
        ).fetchone()
        if emission is not None:
            emission.fire()
    return _row_to_comment(row)


class RestoreExpired(Exception):
    """The comment was deleted longer ago than `RESTORE_WINDOW`."""


class NeverSent(Exception):
    """Taking this deletion back would send the comment's words: it was deleted before it was
    sent, and its thread went without them."""


def _edit_mark(row) -> str:
    """Which text a row holds for its writer, as `edit`'s `seen` names it. Never empty: a form
    field with nothing in it reaches the route as if it had not been sent."""
    if row[24] is not None:
        return row[24]["at"]
    return row[23].isoformat() if row[23] is not None else "first"


def edit(
    db: Database,
    comment_id: str,
    body: str,
    *,
    author_kind: str,
    author: str,
    seen: str | None = None,
    person_id: str | None = None,
) -> CommentRow:
    """Change the words of a comment its author wrote; anything else is `store.NotFound`, as for
    `delete`. An answer to a question, and a question with options, stay as they are
    (`AnswerFinal`, `EditRefused`); so does a thread that is resolved, until it is reopened.

    Not sent yet: the text changes, and nothing is kept or told, since nobody else read it.
    Sent: the earlier text is kept in `edits` and the page's agent, the agents in the thread and
    the watchers hear of the new one, exactly as of a new comment. While a review holds what
    people write on the page, the new text waits as a comment would (`edit_held`): only its
    writer sees it, and `holds.release` sends it.

    `seen` is the text the writer started from (`_edit_mark`), when the caller knows it: a
    comment that was changed in another window since is refused rather than overwritten.
    `person_id` is who was signed in for this request (`people.verified_id`), or None."""
    if not body.strip():
        raise EditRefused(
            "empty", "a comment needs some words: delete it to take it back"
        )
    store._check_size(body, MAX_COMMENT_BYTES, "body", agent=author, artifact_id="")
    emissions: list[events.Emission] = []
    with db.connect() as conn:
        found = _own_row(conn, comment_id, author_kind, author)
        if found is None or found[16] is not None:
            raise store.NotFound()
        if author_kind == "agent" and (
            store._owned(conn, found[1], author, as_reader=True) is None
        ):
            raise store.NotFound()  # the page was closed to it, or binned, since
        store._check_secrets(body, "body", agent=author, artifact_id=found[1])
        with conn.transaction():
            # The locks sending takes, in its order: the review, then the comment.
            on_note = (found[4] or {}).get("kind") == "decision"
            holding = (
                author_kind == "human"
                and not on_note
                and holds.page_mode(conn, found[1], lock=True) == "held"
            )
            if found[18] is not None or found[19] is not None:
                _lock_thread(conn, found[3])
            conn.execute(
                "select 1 from comment where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
                (comment_id,),
            ).fetchone()
            row = _own_row(conn, comment_id, author_kind, author)
            if row is None or row[16] is not None:
                raise store.NotFound()
            if row[20] is not None:
                raise AnswerFinal()
            if row[18] is not None:
                raise EditRefused(
                    "options",
                    "a question with options stays as it was asked: delete it and ask again",
                )
            resolved = conn.execute(
                "select resolved_at from comment where id = %s", (row[3] or row[0],)
            ).fetchone()[0]
            if resolved is not None:
                raise EditRefused(
                    "resolved", "this comment is resolved: reopen it first"
                )
            if seen is not None and seen != _edit_mark(row):
                raise EditRefused(
                    "changed",
                    "this comment was changed in another window since you opened it",
                )
            now = datetime.now(UTC)
            shown = row[24]["body"] if row[24] is not None else row[8]
            if body == shown:
                pass
            elif row[13]:
                conn.execute(
                    "update comment set body = %s, edited_at = %s where id = %s",
                    (body, now, comment_id),
                )
            elif len(row[22] or []) >= MAX_EDITS:
                raise EditRefused(
                    "too_often", "edited too often: write a reply instead"
                )
            elif (
                body == row[8]
            ):  # back to what everybody reads: nothing is left to send
                conn.execute(
                    "update comment set edit_held = null where id = %s", (comment_id,)
                )
            elif holding:
                conn.execute(
                    "update comment set edit_held = %s where id = %s",
                    (jsonb({"body": body, "at": now.isoformat()}), comment_id),
                )
            else:
                emissions = _send_edit(conn, row, body, now, person_id)
        row = conn.execute(
            f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- fixed constant, not caller input
            (comment_id,),
        ).fetchone()
    for emission in emissions:
        emission.fire()
    return _row_to_comment(row, author if author_kind == "human" else None)


def _send_edit(
    conn, found, body: str, now: datetime, person_id: str | None
) -> list[events.Emission]:
    """Write the new text of a comment others were given, keep the one before it, and tell who
    was told of the comment. `found` is `_own_row`'s; in the caller's transaction, which fires
    what is returned once it has committed. `person_id` is who edits, when they are signed in for
    this request: the event's `author_id` names who wrote the new words."""
    width = len(_COLUMNS.split(","))
    row = found[:width]
    owning_agent, title, page_session = found[width : width + 3]
    cid, page, author = row[0], row[1], row[7]
    conn.execute(
        "update comment set body = %s, edits = %s, edited_at = %s, edit_held = null"  # noqa: S608 -- fixed strings
        + (", gg_scanned_at = null" if row[6] == "agent" else "")
        + " where id = %s",
        (
            body,
            jsonb([*(row[22] or []), {"body": row[8], "at": _edited_or_made(row)}]),
            now,
            cid,
        ),
    )
    said = f"edited a comment: {_event_summary(row[12], row[5], body)}"
    note = _event_note(row[12], body)
    marker = _app_marker(conn, row[6], author)
    told: list[tuple[str, str | None]] = []
    if author != owning_agent:
        told.append((owning_agent, page_session))
    if row[6] == "human" and (row[4] or {}).get("kind") == "decision":
        told += _agents_under(conn, page, row[3] or cid, owning_agent)
    emissions = [
        events.emit(
            conn,
            events.Event(
                kind="comment_edited",
                artifact_id=page,
                agent=agent,
                actor=author,
                ref_id=cid,
                session=session,
                **_event_words(
                    said,
                    note,
                    author_kind=row[6],
                    anchor=row[4],
                    quote=row[5],
                    thread_root=row[3],
                    person_id=person_id,
                    data={"title": title, "nudge_note": "", **marker},
                ),
            ),
        )
        for agent, session in told
    ]
    return emissions + watches.fan_out(
        conn,
        (page, title, owning_agent),
        "watched_comment_added",
        actor=author,
        summary=said,
        ref_id=cid,
        skip=(owning_agent, *(agent for agent, _ in told)),
        note=body if row[6] == "human" and not LABEL.get(row[12]) else "",
        data=marker,
    )


def send_edits(
    conn, artifact_id: str, person: str, *, person_id: str | None = None
) -> list[events.Emission]:
    """Send `person`'s new texts that waited on this page, for `holds.release`. `person_id` is who
    is signed in for this request: the events name them only when the words are their own."""
    editor = person_id if person_id == person else None
    emissions: list[events.Emission] = []
    for (comment_id,) in conn.execute(
        "select id from comment where artifact_id = %s and edit_held is not null"  # noqa: S608 -- fixed clause
        " and author_kind = 'human' and author = %s and deleted_at is null"
        " and withdrawn_at is null order by id" + conn.for_update(),
        (artifact_id, person),
    ).fetchall():
        found = _own_row(conn, comment_id, "human", person)
        if found is not None:
            emissions += _send_edit(
                conn,
                found,
                found[24]["body"],
                datetime.fromisoformat(found[24]["at"]),
                editor,
            )
    return emissions


def _deleted_summary(verb: str, quote: str) -> str:
    about = " ".join((quote or "").split())[:120]
    return f'{verb} a comment on "{about}"' if about else f"{verb} a comment"


def _own_row(conn, comment_id: str, author_kind: str, author: str):
    """The comment `author` wrote, with its page's owner, title and session, or None: a
    comment that is someone else's, one that does not exist and one GitGuardian withdrew are
    all the same None, so no caller can tell them apart. Deleted ones are found (restore
    needs them)."""
    return conn.execute(
        f"select {_COLUMNS}, artifact.agent, artifact.title, artifact.session"  # noqa: S608 -- fixed constant, not caller input
        " from comment join artifact on artifact.id = comment.artifact_id"
        " where comment.id = %s and comment.author_kind = %s and comment.author = %s"
        " and comment.withdrawn_at is null and (select r.withdrawn_at from comment as r"
        " where r.id = coalesce(comment.thread_root, comment.id)) is null",
        (comment_id, author_kind, author),
    ).fetchone()


def _keep_answered(conn, row, deleting: bool) -> None:
    """An answer is final once it is sent, and so is the question it was given to; and a
    question taken back does not come back beside a newer one. An answer that is not sent yet is
    its writer's to delete, and nothing tells an agent of it. Under the lock `add` answers and
    asks under."""
    if row[20] is not None and not row[13]:
        raise AnswerFinal()
    if row[18] is None:
        return
    conn.execute(
        "select 1 from comment where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
        (row[3],),
    ).fetchone()
    if conn.execute(
        "select 1 from comment where answer_to = %s and answer is not null"
        " and not held limit 1",
        (row[0],),
    ).fetchone():
        raise AnswerFinal()
    if not deleting and open_question(conn, row[3], unsent_of=None) is not None:
        raise AskRefused("a newer question is open in this thread: one at a time")


def _set_deleted(
    db: Database,
    comment_id: str,
    *,
    author_kind: str,
    author: str,
    deleting: bool,
    send: bool = False,
    person_id: str | None = None,
) -> CommentRow:
    """Delete (or restore) a comment its author wrote. `author_kind` and `author` are both
    matched: the owner's comments are human and carry `settings.owner_id()`, an agent's are
    agent and carry its own name -- an agent can never touch his, nor another agent's.

    Soft: `deleted_at` is set (or cleared) and nothing is removed. Idempotent either way:
    deleting a deleted comment, or restoring a live one, answers as it stands with no event.
    A restore after `RESTORE_WINDOW` raises `RestoreExpired`. Anything not the author's own
    (or missing, or withdrawn) is `store.NotFound`, the same answer for all three.

    The page's owning agent hears of it (`comment_deleted`, `comment_restored`) unless it is
    the actor, and unless the thread is still held back from it. A restored one comes with its
    words again, as a new comment does; `person_id` is who was signed in for this request."""
    emission = None
    with db.connect() as conn:
        found = _own_row(conn, comment_id, author_kind, author)
        if found is None:
            raise store.NotFound()
        width = len(_COLUMNS.split(","))
        row = found[:width]
        owning_agent, title, page_session = found[width : width + 3]
        was = row[16]
        if was is not None and not deleting:
            at = was if was.tzinfo is not None else was.replace(tzinfo=UTC)
            if datetime.now(UTC) - at > RESTORE_WINDOW:
                raise RestoreExpired()
        if (deleting and was is not None) or (not deleting and was is None):
            return _row_to_comment(row)
        with conn.transaction():
            # Whether it is sent is read under the locks that sending takes, in its order (the
            # thread of a question or an answer, then the comment): one sent a moment ago is
            # told to the agent, and an answer sent a moment ago stays.
            if row[18] is not None or row[19] is not None:
                _lock_thread(conn, row[3])
            held = bool(
                conn.execute(
                    "select held from comment where id = %s" + conn.for_update(),  # noqa: S608 -- fixed clause
                    (comment_id,),
                ).fetchone()[0]
            )
            row = (*row[:13], held, *row[14:])
            _keep_answered(conn, row, deleting)
            # A person's deletion of what the agent had is always told to it: with none told,
            # the agent never had these words.
            if (
                not (deleting or held or send)
                and author_kind == "human"
                and not conn.execute(
                    "select 1 from event where artifact_id = %s"
                    " and kind = 'comment_deleted' and ref_id = %s limit 1",
                    (row[1], comment_id),
                ).fetchone()
            ):
                raise NeverSent()
            if deleting:
                conn.execute(
                    "update comment set deleted_at = %s, deleted_by = %s"
                    " where id = %s and deleted_at is null",
                    (datetime.now(UTC), author, comment_id),
                )
            else:
                conn.execute(
                    "update comment set deleted_at = null, deleted_by = null"
                    " where id = %s",
                    (comment_id,),
                )
            if author != owning_agent and not held:
                carried = {
                    "summary": _deleted_summary(
                        "deleted" if deleting else "restored", row[5]
                    ),
                    "data": {"title": title},
                }
                if not deleting:
                    carried = _event_words(
                        carried["summary"],
                        _event_note(row[12], row[8]),
                        author_kind=author_kind,
                        anchor=row[4],
                        quote=row[5],
                        thread_root=row[3],
                        person_id=person_id,
                        data={
                            "title": title,
                            "nudge_note": "",
                            **_app_marker(conn, author_kind, author),
                        },
                    )
                emission = events.emit(
                    conn,
                    events.Event(
                        kind="comment_deleted" if deleting else "comment_restored",
                        artifact_id=row[1],
                        agent=owning_agent,
                        actor=author,
                        ref_id=comment_id,
                        session=page_session,
                        **carried,
                    ),
                )
        row = conn.execute(
            f"select {_COLUMNS} from comment where comment.id = %s",  # noqa: S608 -- fixed constant, not caller input
            (comment_id,),
        ).fetchone()
        if emission is not None:
            emission.fire()
    return _row_to_comment(row)


def delete(
    db: Database, comment_id: str, *, author_kind: str, author: str
) -> CommentRow:
    """Delete a comment its author wrote, softly. See `_set_deleted`."""
    return _set_deleted(
        db, comment_id, author_kind=author_kind, author=author, deleting=True
    )


def restore(
    db: Database,
    comment_id: str,
    *,
    author_kind: str,
    author: str,
    send: bool = False,
    person_id: str | None = None,
) -> CommentRow:
    """Take back a deletion within `RESTORE_WINDOW`. See `_set_deleted`. Where that would send
    words nobody but their writer has read, `NeverSent` is raised unless `send` says so."""
    return _set_deleted(
        db,
        comment_id,
        author_kind=author_kind,
        author=author,
        deleting=False,
        send=send,
        person_id=person_id,
    )


# `withdrawn_kind` of a comment hidden while a `block` plug-in scanner is failing: the
# same hidden state every reader already excludes, but nothing is blanked and a later
# clean scan lifts it (a finding still withdraws it for good).
_SCAN_HOLD = "scan_blocked"


def _hide_pending_scan(db: Database, comment_id: str) -> None:
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "update comment set withdrawn_at = %s, withdrawn_kind = %s"
            " where id = %s and withdrawn_at is null and gg_scanned_at is null",
            (datetime.now(UTC), _SCAN_HOLD, comment_id),
        )


def _lift_scan_hold(db: Database, comment_id: str, *, stamp: bool = False) -> None:
    """Show a held comment again. With `stamp` the clean scan is recorded in the same
    transaction, so a late failing scan cannot hide it between the lift and the stamp
    (`_hide_pending_scan` refuses a stamped comment)."""
    with db.connect() as conn, conn.transaction():
        conn.execute(
            "update comment set withdrawn_at = null, withdrawn_kind = null"
            " where id = %s and withdrawn_kind = %s",
            (comment_id, _SCAN_HOLD),
        )
        if stamp:
            conn.execute(
                "update comment set gg_scanned_at = %s where id = %s"
                " and gg_scanned_at is null",
                (datetime.now(UTC), comment_id),
            )


def withdraw(db: Database, comment_id: str, *, kind: str) -> bool:
    """Take a comment GitGuardian flagged out of every read, and blank its text so
    the secret does not sit in the database. `kind` names the shape (e.g.
    `ggshield_slack_bot_token`), never the value. Row, event and log line are one
    transaction. False if the comment is missing or already withdrawn."""
    with db.connect() as conn, conn.transaction():
        row = conn.execute(
            "update comment set withdrawn_at = %s, withdrawn_kind = %s,"
            " body = '', quote = '', options = null, changed = null, edits = null,"
            " edit_held = null"
            " where id = %s and (withdrawn_at is null or withdrawn_kind = %s)"
            " returning artifact_id",
            (datetime.now(UTC), kind, comment_id, _SCAN_HOLD),
        ).fetchone()
        if row is None:
            return False
        artifact_id = row[0]
        # A reply stores its root's quote as its own.
        conn.execute(
            "update comment set quote = '' where thread_root = %s", (comment_id,)
        )
        # The text may also sit in events that quoted it (a resolved thread).
        conn.execute(
            "update event set summary = %s, note = ''"
            " where kind <> 'comment_withdrawn' and ref_id in"
            " (select id from comment where id = %s or thread_root = %s)",
            (f"Withdrawn: it looked like a {kind}.", comment_id, comment_id),
        )
        owner = conn.execute(
            "select agent, session from artifact where id = %s", (artifact_id,)
        ).fetchone()
        agent = owner[0]
        events.append(
            conn,
            artifact_id=artifact_id,
            agent=agent,
            actor="artifacts",
            kind="comment_withdrawn",
            summary=(
                f"Your comment was withdrawn: it looked like a {kind}. "
                "Nothing of it was kept visible."
            ),
            ref_id=comment_id,
            session=owner[1],
        )
        _log.warning(
            "comment withdrawn: agent=%s artifact=%s comment=%s reason=%s",
            agent,
            artifact_id,
            comment_id,
            kind,
        )
    return True


def second_scan(db: Database, comment_id: str) -> str:
    """The background job after an agent's comment is saved: the second opinion on the
    saved body, from the scanners a plug-in registered (scanners.py), GitGuardian's
    ggshield being the one named `gitguardian`. A finding withdraws the comment; no
    opinion from `gitguardian` (it raised or timed out) leaves it up on the built-in
    scan, unstamped, for the sweeper to ask again (`scanners` counts and logs the failure).
    Never raises -- a background task's exception is lost, so it is logged and swallowed.

    Returns "scanned", "withdrawn", "unavailable" (no second opinion was had) or "gone"
    (nothing to scan, or the scan itself failed)."""
    try:
        with db.connect() as conn:
            row = conn.execute(
                "select body, quote, options, edits from comment"
                " where id = %s and (withdrawn_at is null or withdrawn_kind = %s)"
                " and author_kind = 'agent'",
                (comment_id, _SCAN_HOLD),
            ).fetchone()
        if row is None:
            return "gone"
        body, quote = _with_labels(row[0], row[2]), row[1]
        with db.connect() as conn:
            conn.execute(
                "update comment set gg_attempted_at = %s where id = %s",
                (datetime.now(UTC), comment_id),
            )
        # The quote was only ever built-in scanned; the scanners see it too.
        # So are the texts before an edit, which readers can still open.
        earlier = [e["body"] for e in row[3] or []]
        scanned_text = "\n".join([body, quote, *earlier])
        # A `block` scanner that fails leaves the comment unscanned for the sweeper to
        # retry (an outage must not wipe comments); a publish under `block` still fails
        # closed. Until it is cleared the comment is hidden (reversibly), not shown
        # unscanned.
        found: list | None = None
        try:
            extra, answered = scanners.run_named(scanned_text)
        except scanners.ScannerBlocked as exc:
            _log.error(
                "comment left unscanned: scanner blocked: plugin=%s scanner=%s"
                " comment=%s",
                exc.plugin,
                exc.name,
                comment_id,
            )
            _hide_pending_scan(db, comment_id)
            return "unavailable"
        if extra:
            found = extra
        elif scanners.SECOND_OPINION in answered:
            # The `gitguardian` scanner looked and said clean.
            found = []
        elif answered and scanners.SECOND_OPINION not in scanners.registered():
            # No `gitguardian` scanner at all: another plug-in scanner's real clean answer
            # is the second opinion. While one is registered and gave no answer (it raised
            # or timed out), the comment stays unscanned so the sweeper asks it again; no
            # other scanner's clean answer stands in for it.
            found = []
        if found is None and not scanners.registered():
            # Nothing can ever clear a hold now (the blocking plug-in is gone and no
            # scanner is left): show the comment, unscanned, as without the hold.
            _lift_scan_hold(db, comment_id)
        if found is None:
            return "unavailable"
        if found:
            withdraw(db, comment_id, kind=found[0].shape)
            with db.connect() as conn:
                conn.execute(
                    "update comment set gg_scanned_at = %s where id = %s",
                    (datetime.now(UTC), comment_id),
                )
        else:
            _lift_scan_hold(db, comment_id, stamp=True)
        return "withdrawn" if found else "scanned"
    except Exception:  # noqa: BLE001 -- a background task's exception is lost
        _log.error("comment second scan failed: comment=%s", comment_id, exc_info=True)
        return "gone"


def sweep_unscanned(db: Database, *, limit: int = 200) -> int:
    """Scan agent comments the background task never got to (a restart killed it),
    oldest first, at most `limit` per pass. Stops after two consecutive comments no
    second opinion could be had for (the `gitguardian` scanner is down).
    Returns how many were actually checked."""
    with db.connect() as conn:
        ids = [
            r[0]
            for r in conn.execute(
                "select id from comment where author_kind = 'agent'"
                " and (withdrawn_at is null or withdrawn_kind = %s)"
                " and gg_scanned_at is null and created_at < %s"
                " order by gg_attempted_at asc nulls first, created_at asc, id asc"
                " limit %s",
                (_SCAN_HOLD, datetime.now(UTC) - timedelta(seconds=30), limit),
            ).fetchall()
        ]
    checked = 0
    unavailable = 0
    for comment_id in ids:
        status = second_scan(db, comment_id)
        # One refusal may be this comment's alone; two in a row mean the scanner
        # is down and the rest would each wait out a timeout.
        unavailable = unavailable + 1 if status == "unavailable" else 0
        if unavailable >= 2:
            break
        if status in ("scanned", "withdrawn"):
            checked += 1
    return checked


SWEEP_EVERY_SECONDS = 600


_sweeper: threading.Thread | None = None
_sweeper_stop: threading.Event | None = None
_sweeper_lock = threading.Lock()


def start_sweeper(db: Database) -> threading.Thread:
    """One daemon thread: a pass at startup, then one every ten minutes. It never
    blocks startup and never dies of an exception. Idempotent: while a sweeper is
    running, a second call returns it and starts nothing. Each sweeper has its own
    stop flag, so a restart can never revive one that was told to stop."""
    global _sweeper, _sweeper_stop
    with _sweeper_lock:
        if (
            _sweeper is not None
            and _sweeper.is_alive()
            and _sweeper_stop is not None
            and not _sweeper_stop.is_set()
        ):
            return _sweeper
        stop_flag = threading.Event()

        def loop() -> None:
            while not stop_flag.is_set():
                try:
                    sweep_unscanned(db)
                except Exception:  # noqa: BLE001 -- the loop must outlive one bad pass
                    _log.error("comment sweep failed", exc_info=True)
                memtrim.trim()  # idle: hand freed heap back
                stop_flag.wait(SWEEP_EVERY_SECONDS)

        thread = threading.Thread(target=loop, name="comment-sweep", daemon=True)
        _sweeper_stop, _sweeper = stop_flag, thread
        thread.start()
        return thread


def stop_sweeper(timeout: float = 5.0) -> None:
    """Ask the sweeper to stop and wait briefly for it (a pass in flight finishes
    first, so it may outlast `timeout`). Safe when none was started; idempotent."""
    global _sweeper, _sweeper_stop
    with _sweeper_lock:
        thread, flag = _sweeper, _sweeper_stop
        if flag is not None:
            flag.set()
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout)
    with _sweeper_lock:
        if _sweeper is thread and (thread is None or not thread.is_alive()):
            _sweeper = None
            _sweeper_stop = None
