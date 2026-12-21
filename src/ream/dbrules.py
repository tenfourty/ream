"""The access rules of a page's database: the grammar, and who may read or write a path.

Pure: no I/O, no import of the database or the app (the deep reviewer's area). A page
declares `{"rules": [{"path": "data/users/{self}", "read": "view", "write": "self"}]}`
when it is published; `{}` stands for `DEFAULT`, and what is stored is always the
expanded form. The grammar, levels and limits copy claude.ai's artifact runtime
(0.2.109), so a page's rules move between the two unchanged.

A rule governs a path when its segments are a prefix of the path's. The deepest rule
wins; at equal depth the first differing segment from the left decides, a literal beating
`{self}`. No rule governing a path denies everyone but the owner.

`{self}` is closed to every key in this slice (docs/agent/specs/2026-12-21-live-pages-design.md,
decision B): for CHOOSING a rule it matches any segment, so a `data/users/{self}` rule always
governs its subtree, but its `self` level is met only by a caller whose `self_id` is that
segment, or the owner. No key has a `self_id` yet, so nobody but the owner meets it. The
alternative, `{self}` matching nothing for anyone else, would hand the subtree to its parent
rule and open a private subtree to every viewer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

LEVELS = (
    "view",
    "interact",
    "admin",
    "owner",
)  # plus "self", which is not in the order
SELF = "{self}"
DEFAULT: dict = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
MAX_RULES = 64
RULES_JSON_MAX = 32 * 1024
MAX_SEGMENTS = 16
MAX_PATH_CHARS = 256

_SEGMENT = re.compile(r"[A-Za-z0-9_.\-]{1,100}")
_KEYS = frozenset({"path", "read", "write"})


class RulesError(ValueError):
    """A malformed declaration. `index` is the rule it is about (None: the declaration as a whole)."""

    def __init__(self, index: int | None, detail: str) -> None:
        self.index = index
        self.detail = detail
        super().__init__(detail if index is None else f"rule {index}: {detail}")


@dataclass(frozen=True)
class Rule:
    segments: tuple[str, ...]
    read: str
    write: str


@dataclass(frozen=True)
class Caller:
    level: str
    self_id: str | None = None  # None for every key in slice 1

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"unknown level {self.level!r}")


def _level(value: object, key: str, index: int) -> str:
    if not isinstance(value, str):
        raise RulesError(index, f"{key!r} must be a string")
    if value != "self" and value not in LEVELS:
        raise RulesError(
            index, f"{key!r} is not a level (one of {', '.join(LEVELS)}, self)"
        )
    return value


def _segments(path: object, index: int) -> tuple[str, ...]:
    if not isinstance(path, str):
        raise RulesError(index, "'path' must be a string")
    if len(path) > MAX_PATH_CHARS:
        raise RulesError(index, f"'path' is longer than {MAX_PATH_CHARS} characters")
    if path == "":
        return ()
    parts = tuple(path.split("/"))
    if len(parts) > MAX_SEGMENTS:
        raise RulesError(index, f"'path' has more than {MAX_SEGMENTS} segments")
    for part in parts:
        if part in (".", "..") or (part != SELF and not _SEGMENT.fullmatch(part)):
            raise RulesError(
                index,
                "a path segment is 1 to 100 of letters, digits, _ . - or {self}, and not . or ..",
            )
    if parts.count(SELF) > 1:
        raise RulesError(index, "'path' has more than one {self}")
    return parts


def parse(declared: object) -> tuple[Rule, ...]:
    """The rules a declaration says, or a `RulesError` naming the rule and the problem."""
    if not isinstance(declared, dict):
        raise RulesError(None, "the declaration must be an object")
    if declared == {}:
        declared = DEFAULT
    extra = set(declared) - {"rules"}
    if extra:
        raise RulesError(None, "the only key of a declaration is 'rules'")
    raw = declared.get("rules")
    if not isinstance(raw, list):
        raise RulesError(None, "'rules' must be a list")
    rules: list[Rule] = []
    seen: set[tuple[str, ...]] = set()
    for index, item in enumerate(raw):
        if index >= MAX_RULES:
            raise RulesError(index, f"more than {MAX_RULES} rules")
        if not isinstance(item, dict):
            raise RulesError(index, "a rule must be an object")
        if set(item) != _KEYS:
            raise RulesError(
                index, "a rule has exactly the keys 'path', 'read' and 'write'"
            )
        segments = _segments(item["path"], index)
        read = _level(item["read"], "read", index)
        write = _level(item["write"], "write", index)
        if "self" in (read, write) and SELF not in segments:
            raise RulesError(
                index, "the level 'self' needs a {self} segment in the path"
            )
        if segments in seen:
            raise RulesError(index, "a path already has a rule")
        seen.add(segments)
        rules.append(Rule(segments, read, write))
    return tuple(rules)


def to_json(rules: Sequence[Rule]) -> dict:
    """The stored, expanded form of rules; `parse(to_json(x)) == x`."""
    return {
        "rules": [
            {"path": "/".join(r.segments), "read": r.read, "write": r.write}
            for r in rules
        ]
    }


def _covers(rule: Rule, segments: Sequence[str]) -> bool:
    n = len(rule.segments)
    if n > len(segments):
        return False
    return all(
        r == SELF or r == s for r, s in zip(rule.segments, segments, strict=False)
    )


def governing(rules: Sequence[Rule], segments: Sequence[str]) -> Rule | None:
    """The deepest rule whose segments are a prefix of `segments`; a literal beats {self} on a tie."""
    best: Rule | None = None
    best_key: tuple[int, tuple[bool, ...]] | None = None
    for rule in rules:
        if not _covers(rule, segments):
            continue
        key = (len(rule.segments), tuple(s != SELF for s in rule.segments))
        if best_key is None or key > best_key:
            best, best_key = rule, key
    return best


def _rank(level: str) -> int:
    return LEVELS.index(level)


def allows(
    rules: Sequence[Rule],
    segments: Sequence[str],
    action: Literal["read", "write"],
    caller: Caller,
) -> bool:
    """May `caller` read or write the path. The owner may always; no governing rule: only the owner."""
    if caller.level == "owner":
        return True
    if action not in ("read", "write"):
        raise ValueError(f"unknown action {action!r}")
    rule = governing(rules, segments)
    if rule is None:
        return False
    needed = rule.read if action == "read" else rule.write
    if needed == "self":
        if caller.self_id is None:
            return False
        at = rule.segments.index(SELF)
        return segments[at] == caller.self_id
    return _rank(caller.level) >= _rank(needed)


def effective(held: str, as_: str | None) -> str:
    """The level a call acts at: `as_` can only lower what the key holds, never raise it."""
    if held not in LEVELS:
        raise ValueError(f"unknown level {held!r}")
    if as_ is None:
        return held
    if as_ not in LEVELS:
        raise ValueError(f"unknown level {as_!r}")
    return as_ if _rank(as_) < _rank(held) else held


def person_level(is_owner: bool, *, read: bool = False) -> str:
    """The level a signed-in person holds on a live page, for the view token's reads (`read`) and
    the gallery relay's writes: the owner `owner` to read and `admin` to write (capped), anyone
    else `interact` for both (slice 3, decision H). The one place, so the two cannot drift."""
    if is_owner:
        return "owner" if read else "admin"
    return "interact"


def link_level(kind: str) -> str:
    """The level a link holds on a live page (slice 4): a share link `view`, a contributor link
    `interact`. Beside `person_level`, so the two cannot drift."""
    if kind == "share":
        return "view"
    if kind == "contributor":
        return "interact"
    raise ValueError(kind)


def may_write_somewhere(rules: Sequence[Rule], caller: Caller) -> bool:
    """Whether any rule's write is met by `caller` (the runtime's `canEdit`): a `self` write
    counts when the caller has a `self_id`, any other level when the caller holds it."""
    for rule in rules:
        if rule.write == "self":
            if caller.self_id is not None:
                return True
        elif _rank(caller.level) >= _rank(rule.write):
            return True
    return False
