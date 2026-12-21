"""Filters, ordering and cursors over the documents of a page's database.

Pure: no I/O, no import of the database or the app. The caller reads rows in bounded chunks
(SQL does only the collection match and paging by path) and hands them here, because Postgres
jsonb and SQLite `json_extract` disagree on type order and booleans: one evaluator, in Python,
behaves the same on both.

A filter is `[field, op, value]`, ops `== != < <= > >= in contains`, at most 10, the field
dotted for nested keys. Values are compared only with values of the same JSON type (null,
bool, number, string, array, object; a bool is not a number), so a comparison across types
matches nothing, `!=` included, and a missing field never matches. `<` `<=` `>` `>=` compare
bools, numbers and strings. `in` asks whether the field's value equals one of a list;
`contains` asks whether a string field holds a string, or an array field holds a value.

One order key (`-` in front for descending), the path as tie-break (ascending either way),
type order null < bool < number < string. A document without the order field, or with an
array or an object there, is left out. A cursor is base64url of `{"after", "q"}`, `q` a hash
of the query (and of a scope the caller names, such as the collection), so a cursor used
with another query is refused.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cmp_to_key

MAX_FILTERS = 10
MAX_FIELD_CHARS = 256
MAX_FIELD_DEPTH = 32
MAX_CURSOR_CHARS = 4096
# A filtered query is evaluated in Python over the whole collection, so a filter's own size
# multiplies the cost: an `in` list of 20,000 over 25,000 documents is minutes of CPU.
MAX_IN_ITEMS = 30
MAX_VALUE_CHARS = 4096
OPS = ("==", "!=", "<", "<=", ">", ">=", "in", "contains")

_MISSING = object()


class QueryError(ValueError):
    """A filter, an order or a cursor that is not acceptable; `detail` never holds a document's text."""

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class Filter:
    field: tuple[str, ...]
    op: str
    value: object


@dataclass(frozen=True)
class Order:
    field: tuple[str, ...]
    descending: bool = False


@dataclass(frozen=True)
class Query:
    filters: tuple[Filter, ...] = ()
    order: Order | None = None


def _field(raw: object, what: str) -> tuple[str, ...]:
    if not isinstance(raw, str) or not raw:
        raise QueryError(f"{what}: the field must be a non-empty string")
    if len(raw) > MAX_FIELD_CHARS:
        raise QueryError(
            f"{what}: the field is longer than {MAX_FIELD_CHARS} characters"
        )
    parts = tuple(raw.split("."))
    if len(parts) > MAX_FIELD_DEPTH or any(p == "" for p in parts):
        raise QueryError(f"{what}: the field is not a dotted path of keys")
    return parts


def _check_value(value: object, what: str, depth: int = 0) -> None:
    if depth > MAX_FIELD_DEPTH:
        raise QueryError(f"{what}: the value is nested too deep")
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise QueryError(f"{what}: the value is not a finite number")
        return
    if isinstance(value, list):
        for item in value:
            _check_value(item, what, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise QueryError(f"{what}: the value is not JSON")
            _check_value(item, what, depth + 1)
        return
    raise QueryError(f"{what}: the value is not JSON")


def parse_filters(raw: object) -> tuple[Filter, ...]:
    """`[[field, op, value], ...]` as a tuple of filters, or a `QueryError` naming the filter."""
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise QueryError("where must be a list of [field, op, value]")
    if len(raw) > MAX_FILTERS:
        raise QueryError(f"at most {MAX_FILTERS} filters")
    out: list[Filter] = []
    for i, item in enumerate(raw):
        what = f"filter {i}"
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise QueryError(f"{what}: must be [field, op, value]")
        field, op, value = item
        parts = _field(field, what)
        if not isinstance(op, str) or op not in OPS:
            raise QueryError(f"{what}: op must be one of {' '.join(OPS)}")
        _check_value(value, what)
        if op == "in" and not isinstance(value, list):
            raise QueryError(f"{what}: 'in' takes a list")
        if op == "in" and len(value) > MAX_IN_ITEMS:
            raise QueryError(f"{what}: 'in' takes at most {MAX_IN_ITEMS} values")
        if len(json.dumps(value, separators=(",", ":"))) > MAX_VALUE_CHARS:
            raise QueryError(
                f"{what}: the value is longer than {MAX_VALUE_CHARS} characters as JSON"
            )
        out.append(Filter(parts, op, value))
    return tuple(out)


def parse_order(raw: object) -> Order | None:
    """`"field"` or `"-field"`, or None."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise QueryError("order must be a string")
    descending = raw.startswith("-")
    return Order(_field(raw[1:] if descending else raw, "order"), descending)


def _lookup(doc: object, field: Sequence[str]) -> object:
    cur = doc
    for key in field:
        if not isinstance(cur, dict) or key not in cur:
            return _MISSING
        cur = cur[key]
    return cur


def _kind(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _same(a: object, b: object) -> bool:
    """JSON equality: the same type, and equal (so `True` is not `1`), all the way down."""
    ka = _kind(a)
    if ka != _kind(b):
        return False
    if ka == "array":
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))  # type: ignore[arg-type]
    if ka == "object":
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)  # type: ignore[attr-defined,index]
    return a == b


_ORDERED = ("bool", "number", "string")


def _holds(found: object, flt: Filter) -> bool:
    if found is _MISSING:
        return False
    op, want = flt.op, flt.value
    if op == "in":
        return any(_same(found, item) for item in want)  # type: ignore[attr-defined]
    if op == "contains":
        if isinstance(found, str):
            return isinstance(want, str) and want in found
        if isinstance(found, list):
            return any(_same(item, want) for item in found)
        return False
    if _kind(found) != _kind(want):
        return False
    if op == "==":
        return _same(found, want)
    if op == "!=":
        return not _same(found, want)
    if _kind(found) not in _ORDERED:
        return False
    if op == "<":
        return found < want  # type: ignore[operator]
    if op == "<=":
        return found <= want  # type: ignore[operator]
    if op == ">":
        return found > want  # type: ignore[operator]
    return found >= want  # type: ignore[operator]


def matches(doc: object, filters: Iterable[Filter]) -> bool:
    """Whether a document passes every filter."""
    return all(_holds(_lookup(doc, f.field), f) for f in filters)


_RANK = {"null": 0, "bool": 1, "number": 2, "string": 3}


def _order_key(value: object) -> tuple[int, object] | None:
    """The sort key of an order value, None for one that has no place in the order."""
    kind = _kind(value)
    if kind not in _RANK:
        return None
    if kind == "null":
        return (0, 0)
    if kind == "bool":
        return (1, int(value))  # type: ignore[call-overload]
    return (_RANK[kind], value)


def _cmp_values(a: tuple[int, object], b: tuple[int, object]) -> int:
    if a[0] != b[0]:
        return -1 if a[0] < b[0] else 1
    if a[1] == b[1]:
        return 0
    return -1 if a[1] < b[1] else 1  # type: ignore[operator]


def query_hash(query: Query, scope: str = "") -> str:
    """A hash of the query that a cursor carries, so another query cannot reuse it."""
    canon = {
        "s": scope,
        "f": [[".".join(f.field), f.op, f.value] for f in query.filters],
        "o": None
        if query.order is None
        else ("-" if query.order.descending else "") + ".".join(query.order.field),
    }
    text = json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:32]


def encode_cursor(after: object, query: Query, scope: str = "") -> str:
    """The cursor that resumes `query` after `after` (what `select` returned as `next_after`)."""
    text = json.dumps(
        {"after": after, "q": query_hash(query, scope)},
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return base64.urlsafe_b64encode(text.encode("ascii")).decode("ascii").rstrip("=")


def _no_constant(name: str) -> object:
    raise ValueError(f"{name} is not JSON")


def decode_cursor(token: str, query: Query, scope: str = "") -> object:
    """What the cursor resumes after, or a `QueryError` if it is not a cursor of this query."""
    if not isinstance(token, str) or not token or len(token) > MAX_CURSOR_CHARS:
        raise QueryError("bad cursor")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        body = json.loads(raw.decode("ascii"), parse_constant=_no_constant)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise QueryError("bad cursor") from None
    if not isinstance(body, dict) or set(body) != {"after", "q"}:
        raise QueryError("bad cursor")
    if body["q"] != query_hash(query, scope):
        raise QueryError("this cursor belongs to another query")
    after = body["after"]
    if query.order is None:
        if not isinstance(after, str):
            raise QueryError("bad cursor")
    else:
        if (
            not isinstance(after, list)
            or len(after) != 2
            or not isinstance(after[1], str)
            or _order_key(after[0]) is None
        ):
            raise QueryError("bad cursor")
    return after


def select(
    rows: Iterable[tuple[str, dict]],
    query: Query,
    limit: int,
    after: object = None,
) -> tuple[list[tuple[str, dict]], object | None]:
    """One page of the documents that pass the query: `(items, next_after)`.

    `rows` are `(path, document)` of one collection, in ascending path order when the query
    has no order (the caller's SQL pages by path); an ordered query reads them all. `after` is
    a decoded cursor; `next_after` is None on the last page, else the value for `encode_cursor`.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    passing = ((p, d) for p, d in rows if matches(d, query.filters))
    if query.order is None:
        out: list[tuple[str, dict]] = []
        for path, doc in passing:
            if after is not None and path <= after:  # type: ignore[operator]
                continue
            if len(out) == limit:
                return out, out[-1][0]
            out.append((path, doc))
        return out, None

    order = query.order
    keyed: list[tuple[tuple[int, object], str, dict]] = []
    for path, doc in passing:
        key = _order_key(_lookup(doc, order.field))
        if key is not None:
            keyed.append((key, path, doc))
    sign = -1 if order.descending else 1

    def compare(a: tuple, b: tuple) -> int:
        c = _cmp_values(a[0], b[0])
        if c:
            return c * sign
        return (a[1] > b[1]) - (a[1] < b[1])

    keyed.sort(key=cmp_to_key(compare))
    if after is not None:
        mark = (_order_key(after[0]), after[1])  # type: ignore[index]
        keyed = [k for k in keyed if compare((k[0], k[1]), mark) > 0]
    page = keyed[:limit]
    items = [(p, d) for _, p, d in page]
    if len(keyed) > limit:
        last = page[-1]
        return items, [_lookup(last[2], order.field), last[1]]
    return items, None
