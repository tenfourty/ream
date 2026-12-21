"""A page's database: JSON documents at slash paths, written in all-or-nothing batches.

Design: docs/agent/specs/2026-12-21-live-pages-design.md ("Store and batch", "Secret scan").
The grammar and levels are `dbrules`, filters and cursors are `dbquery` (both pure); this module
is the part that touches the database.

A data write never makes a page version, never touches `wall_tile` and writes no event: it writes
`page_doc` and `page_doc_change` only. A page with no declaration, a page the caller may not
read and a missing page all answer the same (`NotFound` / None), and so does a document the
caller may not read.

The order of a batch is `check_ops` -> `prepare` -> `scan_writes` -> `apply`; the scan happens
outside any transaction, so it never holds SQLite's write lock.
"""

from __future__ import annotations

import html
import json
import logging
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ream import dbquery, dbrules, scanslots, store
from ream.db import Database, in_list

MAX_DOC_BYTES = 256 * 1024
MAX_DOCS = 25_000
MAX_OPS = 50
MAX_BATCH_BYTES = 4 * 1024 * 1024
MAX_PAGE_BYTES = 64 * 1024 * 1024
SCAN_UNIT_MAX = 64 * 1024
SCAN_WINDOW = 56 * 1024
SCAN_OVERLAP = 8 * 1024
JOURNAL_KEEP = 50_000
MAX_DEPTH = 32
MAX_KEY_CHARS = 256
MAX_FIELD_CHARS = 1024
MAX_SCAN_TEXT = 4 * MAX_BATCH_BYTES
MAX_INT = 2**53 - 1
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_LIST_BYTES = 4 * 1024 * 1024
_CHUNK = 200
DELETE_KEY = "__delete__"
KINDS = ("set", "merge", "update", "delete")
_OP_KEYS = frozenset({"op", "path", "data", "if_version"})
_ASCII_SEGMENT = dbrules._SEGMENT


@dataclass(frozen=True)
class Limits:
    """The size caps of one kind of writer. `AGENT` is slice 1's numbers; `READER` (a signed-in
    person writing through the gallery) is smaller, and leaves the agent headroom on the page."""

    doc_bytes: int
    max_ops: int
    batch_bytes: int
    page_bytes: int
    max_docs: int


AGENT = Limits(MAX_DOC_BYTES, MAX_OPS, MAX_BATCH_BYTES, MAX_PAGE_BYTES, MAX_DOCS)


def _limits(limits: Limits | None) -> Limits:
    """`limits`, or the agent's, read from the module constants at call time (as slice 1's
    checks always did, so a test may lower one)."""
    if limits is not None:
        return limits
    return Limits(MAX_DOC_BYTES, MAX_OPS, MAX_BATCH_BYTES, MAX_PAGE_BYTES, MAX_DOCS)


READER = Limits(16 * 1024, 20, 64 * 1024, 48 * 1024 * 1024, 20_000)

_log = logging.getLogger("ream.refusals")


# --- refusals ---------------------------------------------------------------------------------


class PageDbError(Exception):
    """Base of what this module refuses; none carries document text."""


class NotFound(PageDbError):
    """No such page, no database declared on it, or no read of it: all one answer (404)."""


class Forbidden(PageDbError):
    """The caller's level does not allow writing this path (403)."""

    def __init__(self, op: int, path: str) -> None:
        self.op, self.path = op, path
        super().__init__(f"op {op}: not allowed to write {path}")


class BadOps(PageDbError):
    """A malformed call (422); `op` is the batch index it is about, None for the call as a whole."""

    def __init__(self, op: int | None, detail: str, path: str | None = None) -> None:
        self.op, self.detail, self.path = op, detail, path
        super().__init__(detail if op is None else f"op {op}: {detail}")


class Refused(PageDbError):
    """A cap (413): `code` is one of doc_too_large, batch_too_large (also a batch whose scan text passes
    `MAX_SCAN_TEXT`), too_many_docs, page_full."""

    def __init__(
        self, code: str, detail: str, op: int | None = None, path: str | None = None
    ) -> None:
        self.code, self.detail, self.op, self.path = code, detail, op, path
        super().__init__(detail)


class Conflict(PageDbError):
    """A stale `if_version` (409); `current_version` is None when the document is absent or the
    caller may not read it."""

    def __init__(self, op: int, path: str, current_version: int | None) -> None:
        self.op, self.path, self.current_version = op, path, current_version
        super().__init__(f"op {op}: {path} is not at the version you read")


class Missing(PageDbError):
    """An `update` of a document that does not exist (404 naming the op)."""

    def __init__(self, op: int, path: str) -> None:
        self.op, self.path = op, path
        super().__init__(f"op {op}: no document at {path}")


class SecretInData(PageDbError):
    """A document to be written holds a secret. Names the op and the segment or leaf index, never
    any text (a key or a path segment can be the secret)."""

    def __init__(
        self,
        op: int,
        where: str,
        index: int | None,
        shapes: list[str],
    ) -> None:
        """`where` is "path" (`index` the segment, None if it spans segments) or "data" (`index`
        the leaf, in document order). Never a path, a key or a value: either may be the secret."""
        self.op, self.where, self.index, self.shapes = op, where, index, shapes
        at = "the path" if where == "path" else "the data"
        super().__init__(
            f"op {op}: a secret in {at}" + ("" if index is None else f" (item {index})")
        )


# --- ops (pure) -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Op:
    index: int
    kind: str
    path: str
    segments: tuple[str, ...]
    data: dict | None
    has_version: bool = False
    if_version: int | None = None


@dataclass(frozen=True)
class Prepared:
    ops: tuple[Op, ...]
    level: str
    total_bytes: int


def _canon(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _segments(path: object, op: int | None, *, want_even: bool) -> tuple[str, ...]:
    if not isinstance(path, str) or not path or len(path) > dbrules.MAX_PATH_CHARS:
        raise BadOps(op, "path must be 1 to 256 characters of slash-separated names")
    segs = tuple(path.split("/"))
    if len(segs) > dbrules.MAX_SEGMENTS:
        raise BadOps(op, f"path has more than {dbrules.MAX_SEGMENTS} segments")
    for seg in segs:
        if not _ASCII_SEGMENT.fullmatch(seg) or seg in (".", ".."):
            raise BadOps(
                op, "a path segment is 1 to 100 of letters, digits, _ . - (not . or ..)"
            )
    if want_even and len(segs) % 2:
        raise BadOps(
            op,
            "a document path has an even number of segments (collection/id, ...)",
            path,
        )
    if not want_even and len(segs) % 2 == 0:
        raise BadOps(
            op, "a collection path has an odd number of segments (collection, ...)"
        )
    return segs


def _is_marker(value: object) -> bool:
    return isinstance(value, dict) and value.get(DELETE_KEY) is True and len(value) == 1


def _check_field(length: int, op: int | None) -> None:
    if length > MAX_FIELD_CHARS:
        raise BadOps(op, f"a dotted field path is at most {MAX_FIELD_CHARS} characters")


def _validate(
    value: object, op: int | None, *, markers: bool, depth: int = 0, plen: int = -1
) -> None:
    """The stored shape of data: JSON types only, finite numbers, whole numbers within +-(2^53-1),
    nesting of at most `MAX_DEPTH`, strings that encode as UTF-8, no `__delete__` key but as the
    marker `{"__delete__": true}` as an object field's value (merge and update only); a key of at
    most `MAX_KEY_CHARS` and a dotted field path of at most `MAX_FIELD_CHARS` (`plen` is the
    length of the path so far, -1 at the top), so the scan's text stays near the stored bytes."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int):
        if abs(value) > MAX_INT:
            raise BadOps(op, "a whole number is within +-(2^53-1)")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise BadOps(op, "NaN and Infinity are not JSON")
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise BadOps(op, "text must be valid UTF-8") from None
        return
    if depth >= MAX_DEPTH:
        raise BadOps(op, f"data nests deeper than {MAX_DEPTH}")
    if isinstance(value, list):
        for i, item in enumerate(value):
            _check_field(plen + 1 + len(str(i)), op)
            _validate(
                item, op, markers=False, depth=depth + 1, plen=plen + 1 + len(str(i))
            )
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise BadOps(op, "object keys are text")
            try:
                key.encode("utf-8")
            except UnicodeEncodeError:
                raise BadOps(op, "text must be valid UTF-8") from None
            if len(key) > MAX_KEY_CHARS:
                raise BadOps(op, f"an object key is at most {MAX_KEY_CHARS} characters")
            if key == DELETE_KEY:
                raise BadOps(op, f"the key {DELETE_KEY} is not stored data")
            here = plen + 1 + len(key)
            _check_field(here, op)
            if _is_marker(item):
                if not markers:
                    raise BadOps(
                        op, f"{DELETE_KEY} removes a field in merge and update only"
                    )
                _check_field(here + 1 + len(DELETE_KEY), op)
                continue
            _validate(item, op, markers=markers, depth=depth + 1, plen=here)
        return
    raise BadOps(op, "data must be JSON")


def check_ops(ops: object, *, limits: Limits | None = None) -> list[Op]:
    """The batch's ops, checked and typed; pure. Each is `{op, path, data?, if_version?}`:
    `set` replaces, `merge` deep-merges (creating), `update` deep-merges and needs the document,
    `delete` removes. `if_version` left out or null: the document must not exist; a
    number: it must exist at that version. At most `MAX_OPS`, no path twice."""
    limits = _limits(limits)
    if not isinstance(ops, list) or not ops:
        raise BadOps(None, "ops must be a non-empty list")
    if len(ops) > limits.max_ops:
        raise BadOps(None, f"at most {limits.max_ops} ops in a batch")
    out: list[Op] = []
    seen: set[str] = set()
    total = 0
    for i, raw in enumerate(ops):
        if not isinstance(raw, dict):
            raise BadOps(i, "an op is an object")
        extra = set(raw) - _OP_KEYS
        if extra:
            raise BadOps(i, "an op has the keys op, path, data and if_version")
        kind = raw.get("op")
        if kind not in KINDS:
            raise BadOps(i, "op is one of set, merge, update, delete")
        segs = _segments(raw.get("path"), i, want_even=True)
        path = "/".join(segs)
        if path in seen:
            raise BadOps(i, "two ops on one path", path)
        seen.add(path)
        has_version = "if_version" in raw
        version = raw.get("if_version")
        if (
            has_version
            and version is not None
            and (
                isinstance(version, bool) or not isinstance(version, int) or version < 1
            )
        ):
            raise BadOps(i, "if_version is a whole number from 1, or null", path)
        data = None
        if kind == "delete":
            if "data" in raw:
                raise BadOps(i, "delete takes no data", path)
        else:
            data = raw.get("data")
            if not isinstance(data, dict):
                raise BadOps(i, "data must be an object", path)
            if kind == "set" and _contains_marker(data):
                raise BadOps(i, f"{DELETE_KEY} is not allowed in set", path)
            if _is_marker(data):
                raise BadOps(i, f"{DELETE_KEY} is not a document", path)
            _validate(data, i, markers=kind != "set")
            size = len(_canon(data).encode("utf-8"))
            if size > limits.doc_bytes:
                raise Refused(
                    "doc_too_large",
                    f"a document is at most {limits.doc_bytes} bytes",
                    i,
                    path,
                )
            total += size
            if total > limits.batch_bytes:
                raise Refused(
                    "batch_too_large",
                    f"a batch is at most {limits.batch_bytes} bytes of data",
                    i,
                    path,
                )
        out.append(Op(i, kind, path, segs, data, has_version, version))
    return out


def _contains_marker(value: object) -> bool:
    if _is_marker(value):
        return True
    if isinstance(value, dict):
        return any(_contains_marker(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_marker(v) for v in value)
    return False


def _strip_markers(value: object) -> object:
    if isinstance(value, dict):
        return {k: _strip_markers(v) for k, v in value.items() if not _is_marker(v)}
    return value


def _merge(old: dict, patch: dict) -> dict:
    """`patch` deep-merged into `old`: objects merge key by key, anything else (arrays too)
    replaces, `{"__delete__": true}` removes the field."""
    out = dict(old)
    for key, value in patch.items():
        if _is_marker(value):
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = _strip_markers(value)
    return out


# --- levels and rules -------------------------------------------------------------------------


def held_level(conn, artifact_id: str, agent: str) -> str | None:
    """`admin` for the agent that may change the page, `view` for one that may read it, else
    None (a missing page). Agents named as editors are a later step; this is the seam."""
    if store.owned(conn, artifact_id, agent) is not None:
        return "admin"
    if store.owned(conn, artifact_id, agent, as_reader=True) is not None:
        return "view"
    return None


def rules_in_force(conn, artifact_id: str) -> tuple[dbrules.Rule, ...] | None:
    row = conn.execute(
        "select current_version from artifact where id = %s", (artifact_id,)
    ).fetchone()
    if row is None:
        return None
    raw = store.rules_json_at(conn, artifact_id, row[0])
    return None if raw is None else dbrules.parse(raw)


def rules_version(conn, artifact_id: str) -> int:
    """The version number of the declaration in force (the newest `page_db_rules` row at or below
    the live version; a removal is a row too), 0 when none was ever declared. It changes exactly
    when the rules in force do, which is what a held read compares to end itself."""
    row = conn.execute(
        "select max(r.version_n) from page_db_rules r join artifact a on a.id = r.artifact_id"
        " where r.artifact_id = %s and r.version_n <= a.current_version",
        (artifact_id,),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _caller(level: str, as_: str | None, op: int | None = None) -> dbrules.Caller:
    try:
        return dbrules.Caller(level=dbrules.effective(level, as_))
    except ValueError:
        raise BadOps(op, "as is one of view, interact, admin") from None


def gate_level(conn, artifact_id: str, held: str | None, as_: str | None):
    """(rules, caller) for a level already worked out, or `NotFound`: no level, no declaration
    and a missing page are the same answer. The gallery's viewers come in here with their own
    level; an agent goes through `_gate`."""
    rules = None if held is None else rules_in_force(conn, artifact_id)
    if held is None or rules is None:
        raise NotFound()
    return rules, _caller(held, as_)


def _gate(conn, agent: str, artifact_id: str, as_: str | None):
    """(rules, caller) for an agent's call, or `NotFound`."""
    return gate_level(conn, artifact_id, held_level(conn, artifact_id, agent), as_)


# --- the scan ---------------------------------------------------------------------------------


def _leaves(value: object, prefix: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from _leaves(item, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list) and value:
        for i, item in enumerate(value):
            yield from _leaves(item, f"{prefix}.{i}" if prefix else str(i))
    else:
        yield prefix, value


def _esc(line: str) -> str:
    return html.escape(line, quote=False)


def _lines(op: Op) -> Iterator[tuple[int | None, str]]:
    """(leaf index or None for the path, line) for an op: its path, then each leaf as
    `json.dumps({field: value}, ensure_ascii=False)` without its braces (never `\\uXXXX`
    escapes: the scan must read the characters a reader sees). A string whose line is longer than `SCAN_WINDOW`, or whose HTML-escaped line would
    pass `SCAN_UNIT_MAX`, is cut into overlapping windows, each narrowed until its escaped line
    fits."""
    yield None, f'"__path__": {json.dumps(op.path, ensure_ascii=False)}'
    for leaf, (field, value) in enumerate(_leaves(op.data)):
        line = json.dumps({field: value}, ensure_ascii=False)[1:-1]
        if (
            not isinstance(value, str)
            or len(value) <= SCAN_WINDOW
            and len(_esc(line)) < SCAN_UNIT_MAX
        ):
            yield leaf, line
            continue
        start = 0
        while True:
            n = SCAN_WINDOW
            while True:
                line = json.dumps(
                    {field: value[start : start + n]}, ensure_ascii=False
                )[1:-1]
                if len(_esc(line)) < SCAN_UNIT_MAX or n <= 1:
                    break
                n = max(1, n * 3 // 4)
            yield leaf, line
            if start + n >= len(value):
                break
            start += max(1, n - min(SCAN_OVERLAP, n // 4))


def _units(prepared: Prepared) -> Iterator[list[tuple[Op, int | None, str]]]:
    """Groups of lines whose escaped text, joined by newlines, is at most `SCAN_UNIT_MAX`."""
    unit: list[tuple[Op, int | None, str]] = []
    size = 0
    for op in prepared.ops:
        if op.data is None:
            continue
        for leaf, line in _lines(op):
            cost = len(_esc(line)) + 1
            if unit and size + cost > SCAN_UNIT_MAX + 1:
                yield unit
                unit, size = [], 0
            unit.append((op, leaf, line))
            size += cost
    if unit:
        yield unit


def _scan_text(prepared: Prepared) -> int:
    """The characters the scan would read (escaped, newlines included), counted lazily; past
    `MAX_SCAN_TEXT` the batch is refused (413) before a slot is taken."""
    total = 0
    for op in prepared.ops:
        if op.data is None:
            continue
        for _, line in _lines(op):
            total += len(_esc(line)) + 1
            if total > MAX_SCAN_TEXT:
                raise Refused(
                    "batch_too_large",
                    "the batch's data is too fragmented to scan: fewer, larger values",
                    op.index,
                    op.path,
                )
    return total


def _segment_with_secret(op: Op, agent: str, artifact_id: str) -> int | None:
    """The index of the one path segment the scan flags on its own, else None (each segment is
    at most `dbrules.MAX_PATH_CHARS`)."""
    hits = []
    for i, seg in enumerate(op.segments):
        if len(seg) > dbrules.MAX_PATH_CHARS:
            return None
        try:
            store._check_secrets(seg, "db", agent=agent, artifact_id=artifact_id)
        except store.SecretFound:
            hits.append(i)
        except Exception:  # noqa: BLE001 -- only narrows the message; the refusal stands
            return None
    return hits[0] if len(hits) == 1 else None


def scan_writes(prepared: Prepared, *, agent: str, artifact_id: str) -> None:
    """Scan everything the batch would store, from any writer. Each unit is HTML-escaped before
    `store._check_secrets` so that markup in data never sends the scan down its exact-reading
    path (the text view unescapes: `tests/test_pagedb.py`). One scan slot for the batch.
    Raises `SecretInData` (op, where, index, shapes; never any text), `store.ScanBusy`-family
    errors as `store._check_secrets` does."""
    total = _scan_text(prepared)
    with scanslots.slot(size=total):
        for unit in _units(prepared):
            escaped = _esc("\n".join(line for _, _, line in unit))
            try:
                store._check_secrets(
                    escaped, "db", agent=agent, artifact_id=artifact_id
                )
            except store.SecretFound as found:
                at = min(
                    max(min((f.line for f in found.findings), default=1) - 1, 0),
                    len(unit) - 1,
                )
                op, leaf, _ = unit[at]
                shapes = sorted({f.shape for f in found.findings})
                _log.warning(
                    "db write refused: agent=%s artifact=%s op=%d shapes=%s",
                    agent,
                    artifact_id,
                    op.index,
                    shapes,
                )
                if leaf is None:
                    raise SecretInData(
                        op.index,
                        "path",
                        _segment_with_secret(op, agent, artifact_id),
                        shapes,
                    ) from None
                raise SecretInData(op.index, "data", leaf, shapes) from None


# --- writing ----------------------------------------------------------------------------------


def prepare(
    db: Database, agent: str, artifact_id: str, ops: list[Op], as_: str | None
) -> Prepared:
    """Read only: `NotFound` or `Forbidden` before any scan is spent on the batch."""
    with db.connect() as conn:
        rules, caller = _gate(conn, agent, artifact_id, as_)
    return prepare_at(rules, caller, ops)


def prepare_at(
    rules, caller: dbrules.Caller, ops: list[Op], limits: Limits | None = None
) -> Prepared:
    """`prepare` for rules and a caller worked out elsewhere (the gallery's reader): `Forbidden`
    before any scan is spent. Pure. Run `scan_writes` on the result, as for an agent."""
    limits = _limits(limits)
    if len(ops) > limits.max_ops:
        raise BadOps(None, f"at most {limits.max_ops} ops in a batch")
    for op in ops:
        if not dbrules.allows(rules, op.segments, "write", caller):
            raise Forbidden(op.index, op.path)
        if op.kind in ("merge", "update") and not dbrules.allows(
            rules, op.segments, "read", caller
        ):
            raise Forbidden(op.index, op.path)
    total = sum(len(_canon(op.data).encode()) for op in ops if op.data is not None)
    if total > limits.batch_bytes:
        raise Refused(
            "batch_too_large",
            f"a batch is at most {limits.batch_bytes} bytes of data",
        )
    return Prepared(tuple(ops), caller.level, total)


def _ts(value: object) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


def apply(
    db: Database,
    conn,
    agent: str,
    artifact_id: str,
    ops: list[Op],
    as_: str | None,
) -> dict:
    """The batch, in one transaction (the caller's `conn`, or its own): the page row is locked, the
    level and rules re-resolved, every `if_version` checked before any write, the caps checked,
    documents and journal rows written, the journal pruned to `JOURNAL_KEEP`. All or nothing.
    Never touches `version`, `wall_tile` or `events`."""
    if conn is None:
        with db.connect() as own:
            return apply(db, own, agent, artifact_id, ops, as_)
    with conn.transaction():  # inside the caller's transaction this is a savepoint
        return _apply(
            conn, lambda c: _gate(c, agent, artifact_id, as_), agent, artifact_id, ops
        )


def apply_at(
    db: Database,
    conn,
    artifact_id: str,
    ops: list[Op],
    *,
    gate,
    writer: str,
    limits: Limits | None = None,
    emissions: list | None = None,
) -> dict:
    """`apply` for a writer that is not an agent key. `gate(conn)` returns `(rules, caller)` and is
    called under the page lock, so the person's level is the one in force when the write lands
    (it raises `NotFound`/`Forbidden` itself when that level is gone). `writer` is stored as
    `page_doc.updated_by` and `page_doc_change.by`. The caps are `limits`'.

    A `person:` or `link:` writer also appends `page_data_changed` for the page's agent and
    fans `watched_data_changed` out to its watchers, in this transaction (section 4 of the slice
    3 design). The emissions go on `emissions` when the caller passes a list, for it to `fire()`
    after its own commit; with none given, this call fires them once its own transaction ends."""
    if conn is None:
        with db.connect() as own:
            return apply_at(
                db,
                own,
                artifact_id,
                ops,
                gate=gate,
                writer=writer,
                limits=limits,
                emissions=emissions,
            )
    mine = emissions if emissions is not None else []
    with conn.transaction():
        out = _apply(conn, gate, writer, artifact_id, ops, limits, mine)
    if emissions is None:
        for emission in mine:
            emission.fire()
    return out


NOTIFIED_WRITERS = ("person:", "link:")


def _who(writer: str) -> str:
    """The writer as an event's summary names it: a contributor link as such, with its id and never
    its label (the feed is unfenced)."""
    kind, _, rest = writer.partition(":")
    return f"contributor link {rest}" if kind == "link" else writer


def refusal(exc: Exception) -> tuple[int, dict] | None:
    """A refused reader or link write as `(status, JSON body)`: codes and positions, never a word of
    the batch's text (the answer reaches page script). None for an error that is not one of
    these; `NotFound` is the caller's own 404."""
    if isinstance(exc, Forbidden):
        return 403, {"code": "forbidden", "op": exc.op, "path": exc.path}
    if isinstance(exc, Conflict):
        return 409, {
            "code": "conflict",
            "op": exc.op,
            "path": exc.path,
            "current_version": exc.current_version,
        }
    if isinstance(exc, Missing):
        return 404, {"code": "missing", "op": exc.op, "path": exc.path}
    if isinstance(exc, Refused):
        return 413, {"code": exc.code, "op": exc.op, "path": exc.path}
    if isinstance(exc, SecretInData):
        return 422, {
            "code": "secret_in_data",
            "op": exc.op,
            "in": exc.where,
            ("segment" if exc.where == "path" else "leaf"): exc.index,
            "shapes": exc.shapes,
        }
    if isinstance(exc, BadOps):
        return 422, {"code": "bad_ops", "op": exc.op, "path": exc.path}
    return None


def _notify(
    conn,
    rules,
    page: tuple,
    writer: str,
    seq: int,
    paths: list[tuple[str, ...]],
) -> list:
    """`page_data_changed` for the page's agent and `watched_data_changed` for its watchers, for a
    batch a reader wrote. `page` is (id, agent, title, session); the session goes on the agent's event, so
    the office that made the page hears it when offices share a key. Only paths the agent may read at its own level
    count (rules met as the agent, who holds no `self`), none left means no event; a watcher hears
    only when it may read one of them at `view`. No path and no body is in any field."""
    from ream import events, watches

    agent_caller = dbrules.Caller(level="admin")
    count = sum(
        1 for segs in paths if dbrules.allows(rules, segs, "read", agent_caller)
    )
    if not count:
        return []
    artifact_id = page[0]
    noun = "document" if count == 1 else "documents"
    data = {"seq": seq, "count": count, "by": writer}
    out = [
        events.emit(
            conn,
            events.Event(
                kind="page_data_changed",
                artifact_id=artifact_id,
                agent=page[1],
                actor=writer,
                ref_id=str(seq),
                session=page[3],
                summary=f"{_who(writer)} changed {count} {noun}: {page[2]}",
                data=data,
            ),
        )
    ]
    # A watcher reads at `view`: its count is over the paths readable there, never the agent's
    # count, which includes paths a watcher may not read. None readable, no event.
    view = dbrules.Caller(level="view")
    seen = sum(1 for segs in paths if dbrules.allows(rules, segs, "read", view))
    if not seen:
        return out
    noun = "document" if seen == 1 else "documents"
    out += watches.fan_out(
        conn,
        (artifact_id, page[2], page[1]),
        "watched_data_changed",
        actor=writer,
        summary=f"{_who(writer)} changed {seen} {noun}: {page[2]}",
        ref_id=str(seq),
        data={"seq": seq, "count": seen, "by": writer},
    )
    return out


def _apply(
    conn,
    gate,
    agent: str,
    artifact_id: str,
    ops: list[Op],
    limits: Limits | None = None,
    emissions: list | None = None,
) -> dict:
    limits = _limits(limits)
    lock = (
        "select agent, title, session from artifact where id = %s and deleted_at is null"  # noqa: S608 -- clause from the db layer
        + conn.for_update()
    )
    locked = conn.execute(
        lock,
        (artifact_id,),
    ).fetchone()
    if locked is None:
        raise NotFound()
    rules, caller = gate(conn)
    for op in ops:
        if not dbrules.allows(rules, op.segments, "write", caller):
            raise Forbidden(op.index, op.path)
        # merge and update depend on the old body: on a path the caller may not read, their
        # size refusals and results would reveal it. Same answer as a write the rules refuse.
        if op.kind in ("merge", "update") and not dbrules.allows(
            rules, op.segments, "read", caller
        ):
            raise Forbidden(op.index, op.path)
    paths = [op.path for op in ops]
    have = {
        r[0]: (r[1], r[2], r[3])
        for r in conn.execute(
            "select path, body, bytes, version from page_doc"  # noqa: S608 -- placeholders only
            f" where artifact_id = %s and path in {in_list(paths)}",
            (artifact_id, *paths),
        ).fetchall()
    }
    # Every version check before any write.
    for op in ops:
        found = have.get(op.path)
        ok = (
            found is None
            if op.if_version is None
            else (found is not None and found[2] == op.if_version)
        )
        if not ok:
            readable = found is not None and dbrules.allows(
                rules, op.segments, "read", caller
            )
            raise Conflict(op.index, op.path, found[2] if readable else None)
        if op.kind == "update" and found is None:
            raise Missing(op.index, op.path)
    # The new state of each document.
    plan: list[
        tuple[Op, str | None, int]
    ] = []  # (op, new body or None to delete, bytes)
    delta_docs = delta_bytes = written = 0
    # A path the caller may not read reports nothing about the document (as `Conflict` does):
    # no identical-write shortcut, no version, and the same result whether or not it existed.
    seen = {op.index: dbrules.allows(rules, op.segments, "read", caller) for op in ops}

    def readable(op: Op) -> bool:
        return seen[op.index]

    for op in ops:
        found = have.get(op.path)
        if op.kind == "delete":
            if found is not None:
                plan.append((op, None, 0))
                delta_docs -= 1
                delta_bytes -= found[1]
            continue
        if op.kind == "set":
            new = _canon(op.data)
        else:
            old = json.loads(found[0]) if found is not None else {}
            merged = _merge(old, op.data)
            _validate(merged, op.index, markers=False)
            new = _canon(merged)
        size = len(new.encode("utf-8"))
        if size > limits.doc_bytes:
            raise Refused(
                "doc_too_large",
                f"a document is at most {limits.doc_bytes} bytes",
                op.index,
                op.path,
            )
        if found is not None and found[0] == new and readable(op):
            continue
        written += size
        if written > limits.batch_bytes:
            raise Refused(
                "batch_too_large",
                f"a batch is at most {limits.batch_bytes} bytes of data",
                op.index,
                op.path,
            )
        plan.append((op, new, size))
        delta_docs += 0 if found is not None else 1
        delta_bytes += size - (found[1] if found is not None else 0)
    totals = conn.execute(
        "select count(*), coalesce(sum(bytes), 0) from page_doc where artifact_id = %s",
        (artifact_id,),
    ).fetchone()
    if delta_docs > 0 and totals[0] + delta_docs > limits.max_docs:
        raise Refused(
            "too_many_docs", f"a page holds at most {limits.max_docs} documents"
        )
    if delta_bytes > 0 and totals[1] + delta_bytes > limits.page_bytes:
        raise Refused(
            "page_full", f"a page holds at most {limits.page_bytes} bytes of data"
        )
    seq = conn.execute(
        "select coalesce(max(seq), 0) from page_doc_change where artifact_id = %s",
        (artifact_id,),
    ).fetchone()[0]
    now = datetime.now(UTC)
    done: dict[int, dict] = {}
    for op, new, size in plan:
        seq += 1
        if new is None:
            conn.execute(
                "delete from page_doc where artifact_id = %s and path = %s",
                (artifact_id, op.path),
            )
        else:
            conn.execute(
                "insert into page_doc (artifact_id, path, collection, body, bytes,"
                " version, updated_at, updated_by) values (%s, %s, %s, %s, %s, %s, %s, %s)"
                " on conflict (artifact_id, path) do update set body = excluded.body,"
                " bytes = excluded.bytes, version = excluded.version,"
                " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                (
                    artifact_id,
                    op.path,
                    "/".join(op.segments[:-1]),
                    new,
                    size,
                    seq,
                    now,
                    agent,
                ),
            )
        conn.execute(
            "insert into page_doc_change (artifact_id, seq, path, version, deleted, by)"
            " values (%s, %s, %s, %s, %s, %s)",
            (artifact_id, seq, op.path, seq, new is None, agent),
        )
        done[op.index] = {
            "version": None if new is None else seq,
            "deleted": new is None,
        }
    if plan:
        conn.execute(
            "delete from page_doc_change where artifact_id = %s and seq <= %s",
            (artifact_id, seq - JOURNAL_KEEP),
        )
        if emissions is not None and agent.startswith(NOTIFIED_WRITERS):
            emissions += _notify(
                conn,
                rules,
                (artifact_id, *locked),
                agent,
                seq,
                [op.segments for op, _new, _size in plan],
            )
    results = []
    for op in ops:
        got = done.get(op.index)
        found = have.get(op.path)
        if not readable(op):
            results.append(
                {
                    "op": op.index,
                    "path": op.path,
                    "changed": True,
                    "deleted": op.kind == "delete",
                    "version": None,
                }
            )
            continue
        results.append(
            {
                "op": op.index,
                "path": op.path,
                "changed": got is not None,
                "deleted": got["deleted"]
                if got
                else (found is None and op.kind == "delete"),
                "version": got["version"] if got else (found[2] if found else None),
            }
        )
    # The journal position moves with every write, so a batch that touched a path the caller
    # may not read gives it no `seq` (it would give away that a hidden document changed).
    hidden = not all(seen.values())
    return {"results": results, "seq": seq if plan and not hidden else None}


# --- reading ----------------------------------------------------------------------------------


def _doc(row: tuple) -> dict:
    return {
        "path": row[0],
        "data": json.loads(row[1]),
        "version": row[2],
        "updated_at": _ts(row[3]),
        "updated_by": row[4],
    }


def get_at(
    conn, rules, caller: dbrules.Caller, artifact_id: str, path: str
) -> dict | None:
    """One document, or None: a document that does not exist and one the caller may not read
    are one answer. `BadOps` for a malformed path."""
    segs = _segments(path, None, want_even=True)
    if not dbrules.allows(rules, segs, "read", caller):
        return None
    row = conn.execute(
        "select path, body, version, updated_at, updated_by from page_doc"
        " where artifact_id = %s and path = %s",
        (artifact_id, "/".join(segs)),
    ).fetchone()
    return None if row is None else _doc(row)


def get(
    db: Database, agent: str, artifact_id: str, path: str, as_: str | None
) -> dict | None:
    """One document, or None: no such page, no declaration, a document that does not exist and
    one the caller may not read are one answer. `BadOps` for a malformed path or `as`, after
    the page's own gate."""
    with db.connect() as conn:
        try:
            rules, caller = _gate(conn, agent, artifact_id, as_)
        except NotFound:
            return None
        return get_at(conn, rules, caller, artifact_id, path)


def query_at(
    conn,
    rules,
    caller: dbrules.Caller,
    artifact_id: str,
    collection: str,
    where: object = None,
    order: object = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """One page of a collection's documents the caller may read, in path order or by `order`,
    filtered by `where` (`dbquery`). `dbquery.QueryError` for a bad filter, order or cursor,
    `BadOps` for a bad path or limit."""
    segs = _segments(collection, None, want_even=False)
    name = "/".join(segs)
    if limit is None:
        limit = DEFAULT_LIMIT
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not (1 <= limit <= MAX_LIMIT)
    ):
        raise BadOps(None, f"limit is a whole number from 1 to {MAX_LIMIT}")
    query = dbquery.Query(
        filters=dbquery.parse_filters(where or []),
        order=dbquery.parse_order(order) if order else None,
    )
    after = None if cursor is None else dbquery.decode_cursor(cursor, query, name)
    meta: dict[str, tuple] = {}

    def rows() -> Iterator[tuple[str, dict]]:
        last = ""
        while True:
            chunk = conn.execute(
                "select path, body, version, updated_at, updated_by from page_doc"
                " where artifact_id = %s and collection = %s and path > %s"
                " order by path limit %s",
                (artifact_id, name, last, _CHUNK),
            ).fetchall()
            for row in chunk:
                last = row[0]
                if dbrules.allows(rules, tuple(row[0].split("/")), "read", caller):
                    meta[row[0]] = row
                    yield row[0], json.loads(row[1])
            if len(chunk) < _CHUNK:
                return

    items, next_after = dbquery.select(rows(), query, limit, after)
    # Stop adding documents once the body would pass MAX_LIST_BYTES; always keep one, and
    # the cursor then points after the last kept one.
    out: list[dict] = []
    size = 0
    for path, _ in items:
        doc = _doc(meta[path])
        size += len(json.dumps(doc, separators=(",", ":"))) + 1
        if out and size > MAX_LIST_BYTES:
            kept = items[len(out) - 1]
            next_after = (
                kept[0]
                if query.order is None
                else [dbquery._lookup(kept[1], query.order.field), kept[0]]
            )
            break
        out.append(doc)
    return {
        "collection": name,
        "items": out,
        "next": None
        if next_after is None
        else dbquery.encode_cursor(next_after, query, name),
    }


def list_or_query(
    db: Database,
    agent: str,
    artifact_id: str,
    collection: str,
    as_: str | None,
    where: object = None,
    order: object = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict | None:
    """`query_at` for an agent. None when the page is not there for the caller."""
    with db.connect() as conn:
        try:
            rules, caller = _gate(conn, agent, artifact_id, as_)
        except NotFound:
            return None
        return query_at(
            conn, rules, caller, artifact_id, collection, where, order, limit, cursor
        )


# --- the journal, read for a viewer -------------------------------------------------------------

CHANGES_MAX_ROWS = 5000
CHANGES_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Changes:
    items: list[dict]
    cursor: int
    scanned_to: int
    reset: bool
    gap_to: int = (
        0  # versions below this were already checked for a pruned visible change
    )


def _journal_bounds(conn, artifact_id: str) -> tuple[int, int]:
    """(min seq, max seq) of the page's journal, (0, 0) when empty."""
    row = conn.execute(
        "select coalesce(min(seq), 0), coalesce(max(seq), 0) from page_doc_change"
        " where artifact_id = %s",
        (artifact_id,),
    ).fetchone()
    return int(row[0]), int(row[1])


def _visible(rules, caller: dbrules.Caller, path: str) -> bool:
    return dbrules.allows(rules, tuple(path.split("/")), "read", caller)


def _newest_visible_below(
    conn, artifact_id: str, rules, caller: dbrules.Caller, above: int, below: int
) -> int:
    """The newest `page_doc.version` the caller may read with `above < version < below`, 0 when
    none. The journal rows under `below` were pruned, so what changed there is known only from the
    documents still standing (a document's version is the seq of the write that made it)."""
    upper = below
    while upper > above + 1:
        rows = conn.execute(
            "select path, version from page_doc where artifact_id = %s"
            " and version > %s and version < %s order by version desc limit %s",
            (artifact_id, above, upper, _CHUNK),
        ).fetchall()
        if not rows:
            return 0
        for path, version in rows:
            if _visible(rules, caller, path):
                return int(version)
        upper = rows[-1][1]
    return 0


def snapshot_cursor(conn, artifact_id: str, rules, caller: dbrules.Caller) -> int:
    """The cursor to pair with documents read AFTER this call: the newest change the caller may
    read at or below the head read here, 0 when there is none. Reading the head first means a
    write that lands between this and the document reads has a higher seq than the cursor, so
    `changes_since` delivers it (a repeat is harmless: versions only go up). A function of what
    the caller may read only: it never shows where the journal starts or how far hidden writes
    have moved it. Scans down from the head in chunks and stops at the first visible row."""
    lo, head = _journal_bounds(conn, artifact_id)
    if head == 0:
        return 0
    upper = head + 1
    while True:
        rows = conn.execute(
            "select seq, path from page_doc_change where artifact_id = %s"
            " and seq < %s order by seq desc limit %s",
            (artifact_id, upper, _CHUNK),
        ).fetchall()
        if not rows:
            break
        for seq, path in rows:
            if _visible(rules, caller, path):
                return int(seq)
        upper = rows[-1][0]
    # nothing visible in the retained journal: a visible document older than it, if any
    return _newest_visible_below(conn, artifact_id, rules, caller, 0, lo)


def changes_since(
    conn,
    artifact_id: str,
    rules,
    caller: dbrules.Caller,
    cursor: int,
    *,
    scanned_from: int | None = None,
    gap_from: int | None = None,
    max_rows: int | None = None,
    max_bytes: int | None = None,
) -> Changes:
    """What the caller may read that changed after `cursor`. The answer's `cursor` is the seq of
    the last visible row included, so it never moves for a write the caller may not read;
    `scanned_to` is how far the journal was looked at (a caller holding a read may pass it back
    as `scanned_from` to skip rows already judged invisible, and `gap_to` as `gap_from` to skip
    the pruned-gap check already made below it; a rules change ends a hold before either could
    be stale). `max_rows` and `max_bytes` default to the module's limits read at call time.

    `reset` is decided from what the caller may READ and the journal's oldest retained seq (which
    hidden writes move: one bit per visible change at the `JOURNAL_KEEP` horizon, the same class
    as the page-wide version count): when journal rows past the cursor were pruned (`min(seq) > cursor + 1`) AND a document the
    caller may read still stands with a version in that pruned span (its change is gone from the
    journal). Pruning that took only hidden or since-overwritten rows is no reset, and a cursor
    above the newest visible change answers as any quiet cursor. Known limit: a delete pruned from
    the journal leaves no trace, so a viewer away for more than `JOURNAL_KEEP` writes is not told
    of it unless some other visible change in the span forces the reset."""
    max_rows = CHANGES_MAX_ROWS if max_rows is None else max_rows
    max_bytes = CHANGES_MAX_BYTES if max_bytes is None else max_bytes
    lo, head = _journal_bounds(conn, artifact_id)
    checked = max(cursor, gap_from or 0)
    if (
        head > 0
        and lo > checked + 1
        and _newest_visible_below(conn, artifact_id, rules, caller, checked, lo)
    ):
        return Changes([], cursor, cursor, True)
    start = max(cursor, scanned_from or 0)
    rows = conn.execute(
        "select seq, path, deleted from page_doc_change where artifact_id = %s"
        " and seq > %s order by seq limit %s",
        (artifact_id, start, max_rows),
    ).fetchall()
    scanned_to = rows[-1][0] if rows else start
    newest: dict[str, tuple[int, bool]] = {}
    for seq, path, deleted in rows:
        if _visible(rules, caller, path):
            newest.pop(path, None)
            newest[path] = (seq, bool(deleted))
    ordered = sorted(newest.items(), key=lambda kv: kv[1][0])
    items: list[dict] = []
    size = 0
    last_seq = cursor
    for path, (seq, deleted) in ordered:
        item: dict = {"path": path, "exists": False, "version": seq}
        if not deleted:
            row = conn.execute(
                "select path, body, version, updated_at, updated_by from page_doc"
                " where artifact_id = %s and path = %s",
                (artifact_id, path),
            ).fetchone()
            if row is not None:
                item = {"exists": True, **_doc(row)}
        size += len(json.dumps(item, separators=(",", ":"))) + 1
        if items and size > max_bytes:
            # stopped early: the cursor stays at the last item kept, and the rest is next call's
            scanned_to = min(scanned_to, last_seq)
            break
        items.append(item)
        last_seq = seq
    return Changes(items, last_seq, max(scanned_to, last_seq), False, max(lo, checked))


JOURNAL_DEFAULT = 100
JOURNAL_MAX = 500


def kind_of(by: str | None) -> str | None:
    """Who wrote, as a word: `person` and `link` for page code acting for someone signed in or
    holding a contributor link, `agent` for anything else, None for no writer on record."""
    if not by:
        return None
    if by.startswith("person:"):
        return "person"
    if by.startswith("link:"):
        return "link"
    return "agent"


def with_kind(doc: dict) -> dict:
    """A document as an agent is answered: `updated_by_kind` beside `updated_by`."""
    return {**doc, "updated_by_kind": kind_of(doc.get("updated_by"))}


def journal_since(
    db: Database,
    agent: str,
    artifact_id: str,
    since: int,
    limit: int | None,
    as_: str | None,
) -> dict | None:
    """The page's journal after `since`, for an agent, as `{changes: [{seq, path, version,
    deleted, by}], seq, reset}`: only paths the caller may read; `seq` is the last visible row
    returned (`since` when none, so a hidden write never moves it); `reset` as `changes_since`
    decides it. `by` only for the page's own agent (`admin`), null for any other. None when the
    page is not there for the caller; `BadOps` for a bad `since` or `limit`."""
    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
        raise BadOps(None, "since is a whole number, 0 or more")
    if limit is None:
        limit = JOURNAL_DEFAULT
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise BadOps(None, f"limit is a whole number from 1 to {JOURNAL_MAX}")
    limit = min(limit, JOURNAL_MAX)
    with db.connect() as conn:
        held = held_level(conn, artifact_id, agent)
        try:
            rules, caller = gate_level(conn, artifact_id, held, as_)
        except NotFound:
            return None
        lo, head = _journal_bounds(conn, artifact_id)
        if (
            head > 0
            and lo > since + 1
            and _newest_visible_below(conn, artifact_id, rules, caller, since, lo)
        ):
            return {"changes": [], "seq": since, "reset": True}
        out: list[dict] = []
        last = since
        scanned = since
        while len(out) < limit:
            rows = conn.execute(
                "select seq, path, version, deleted, by from page_doc_change"
                " where artifact_id = %s and seq > %s order by seq limit %s",
                (artifact_id, scanned, _CHUNK),
            ).fetchall()
            for seq, path, version, deleted, by in rows:
                scanned = seq
                if _visible(rules, caller, path):
                    out.append(
                        {
                            "seq": int(seq),
                            "path": path,
                            "version": int(version),
                            "deleted": bool(deleted),
                            "by": by if held == "admin" else None,
                        }
                    )
                    last = int(seq)
                    if len(out) >= limit:
                        break
            if len(rows) < _CHUNK:
                break
    return {"changes": out, "seq": last, "reset": False}


def info(db: Database, agent: str, artifact_id: str) -> dict | None:
    """The page's declaration, the caller's level and the limits; counts of documents and bytes
    only for `admin` (a reader is not told how much it cannot read). None as `get`."""
    with db.connect() as conn:
        try:
            _gate(conn, agent, artifact_id, None)
        except NotFound:
            return None
        held = held_level(conn, artifact_id, agent)
        row = conn.execute(
            "select current_version from artifact where id = %s", (artifact_id,)
        ).fetchone()
        rules = store.rules_json_at(conn, artifact_id, row[0])
        counts = (
            conn.execute(
                "select count(*), coalesce(sum(bytes), 0) from page_doc"
                " where artifact_id = %s",
                (artifact_id,),
            ).fetchone()
            if held == "admin"
            else (None, None)
        )
    return {
        "rules": rules,
        "level": held,
        "docs": counts[0],
        "bytes": counts[1],
        "limits": {
            "doc_bytes": MAX_DOC_BYTES,
            "docs": MAX_DOCS,
            "ops": MAX_OPS,
            "batch_bytes": MAX_BATCH_BYTES,
            "page_bytes": MAX_PAGE_BYTES,
        },
    }


# --- data sets (live pages: a named table an agent replaces whole) --------------------------------
# Design: docs/agent/specs/2026-12-21-live-pages-datasets-design.md. A data set is the documents
# `datasets/<name>/rows/<id>` and the meta document `datasets/<name>`, replaced in one `_apply`.

DATASETS = "datasets"
MAX_DATASET_ROWS = CHANGES_MAX_ROWS
MAX_DATASET_COLUMNS = 200
_PAD = 5  # row ids by position: zero-padded, so a path-ordered listing is the array's order


class NoDatabase(PageDbError):
    """The page is the caller's own and has no database declared (409): it must declare one."""


class NoDataset(PageDbError):
    """No such data set on a page the caller can read (404)."""


_DATASET_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}")


def _dataset_name(name: object) -> str:
    if not isinstance(name, str):
        raise BadOps(None, "a data set name is text")
    # exactly one segment: a name holding "/" would pass the even-segment check as a deeper path
    # (`a/b/c` -> datasets/a/b/c) while the meta op's segments said (datasets, "a/b/c")
    if not _DATASET_NAME_RE.fullmatch(name) or name in (".", ".."):
        raise BadOps(
            None, "a data set name is 1 to 100 letters, digits, _ . - (one segment)"
        )
    if _segments(f"{DATASETS}/{name}", None, want_even=True) != (DATASETS, name):
        raise BadOps(None, "a data set name is one segment")
    return name


def check_dataset(
    name: object,
    rows: object,
    key: object = None,
    columns: object = None,
    *,
    by: str,
    now: datetime | None = None,
) -> list[Op]:
    """The `set` ops of a replace: one per row, then the meta last. Pure. `BadOps` for a malformed
    set (never echoing a row's value), `Refused` past the row, document or byte caps."""
    name = _dataset_name(name)
    if not isinstance(rows, list):
        raise BadOps(None, "rows is a list of objects")
    if len(rows) > MAX_DATASET_ROWS:
        raise Refused(
            "too_many_rows", f"a data set holds at most {MAX_DATASET_ROWS} rows"
        )
    if key is not None and (not isinstance(key, str) or not key):
        raise BadOps(None, "key is the name of a field")
    if columns is not None and (
        not isinstance(columns, list)
        or len(columns) > MAX_DATASET_COLUMNS
        or not all(isinstance(c, str) and 1 <= len(c) <= 100 for c in columns)
    ):
        raise BadOps(
            None,
            f"columns is a list of at most {MAX_DATASET_COLUMNS} names of 1 to 100 characters",
        )
    base = f"{DATASETS}/{name}/rows"
    ops: list[Op] = []
    seen: set[str] = set()
    total = 0
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BadOps(i, "a row is an object")
        _validate(row, i, markers=False)
        if key is None:
            row_id = f"{i:0{_PAD}d}"
        else:
            value = row.get(key)
            if isinstance(value, bool) or not isinstance(value, str | int):
                raise BadOps(i, "a row's key field is text or a whole number")
            row_id = str(value)
            if not _ASCII_SEGMENT.fullmatch(row_id) or row_id in (".", ".."):
                raise BadOps(
                    i, "a key is 1 to 100 of letters, digits, _ . - (not . or ..)"
                )
            if row_id in seen:
                raise BadOps(i, "two rows have the same key")
            seen.add(row_id)
        path = f"{base}/{row_id}"
        size = len(_canon(row).encode("utf-8"))
        if size > MAX_DOC_BYTES:
            raise Refused(
                "doc_too_large",
                f"a row is at most {MAX_DOC_BYTES} bytes",
                i,
                path,
            )
        total += size
        if total > MAX_BATCH_BYTES:
            raise Refused(
                "dataset_too_large",
                f"a data set is at most {MAX_BATCH_BYTES} bytes of rows",
                i,
                path,
            )
        ops.append(Op(i, "set", path, tuple(path.split("/")), row))
    meta: dict = {
        "rows": len(rows),
        "replaced_at": (now or datetime.now(UTC)).isoformat(),
        "by": by,
    }
    if columns is not None:
        meta["columns"] = columns
    path = f"{DATASETS}/{name}"
    ops.append(Op(len(ops), "set", path, tuple(path.split("/")), meta))
    return ops


def _dataset_limits() -> Limits:
    return replace(_limits(None), max_ops=MAX_DATASET_ROWS + 1)


def replace_dataset(
    db: Database,
    agent: str,
    artifact_id: str,
    name: object,
    rows: object,
    key: object = None,
    columns: object = None,
) -> dict:
    """Replace data set `name` of the caller's page with `rows`, atomically: rows not in the new
    set are deleted, the rest set (an unchanged row is left alone), and the meta document is
    written, in one transaction under the page lock. Nothing is written past a cap. `NotFound`
    for a page that is not the caller's to see, `NoDatabase` when the caller's own page has no
    declaration, `Forbidden` when the rules give the caller no write on a path."""
    ops = check_dataset(name, rows, key, columns, by=agent)
    with db.connect() as conn:
        held = held_level(conn, artifact_id, agent)
        rules = None if held is None else rules_in_force(conn, artifact_id)
        if held is None or (rules is None and held != "admin"):
            raise NotFound()
        if rules is None:
            raise NoDatabase(
                "this page has no database: declare one with `ream publish FILE --db '{}'`"
            )
        rules, caller = gate_level(conn, artifact_id, held, None)
    prepared = prepare_at(rules, caller, ops, _dataset_limits())
    scan_writes(prepared, agent=agent, artifact_id=artifact_id)
    meta_op = ops[-1]
    base = f"{DATASETS}/{_dataset_name(name)}/rows/"
    with db.connect() as conn, conn.transaction():
        locked = conn.execute(
            "select 1 from artifact where id = %s and deleted_at is null"  # noqa: S608 -- clause from the db layer
            + conn.for_update(),
            (artifact_id,),
        ).fetchone()
        if locked is None:
            raise NotFound()
        current = {
            r[0]: r[1]
            for r in conn.execute(
                "select path, version from page_doc where artifact_id = %s"
                " and (collection = %s or path = %s)",
                (artifact_id, base.rstrip("/"), meta_op.path),
            ).fetchall()
        }
        new_paths = {op.path for op in ops}
        full: list[Op] = []
        for op in ops:
            old = current.get(op.path)
            full.append(
                replace(
                    op,
                    index=len(full),
                    has_version=old is not None,
                    if_version=old,
                )
            )
        for path in sorted(p for p in current if p not in new_paths):
            full.append(
                Op(
                    len(full),
                    "delete",
                    path,
                    tuple(path.split("/")),
                    None,
                    True,
                    current[path],
                )
            )
        # `_apply` gates again under the lock, so a level that changed since the check is caught.
        out = _apply(
            conn,
            lambda c: _gate(c, agent, artifact_id, None),
            agent,
            artifact_id,
            full,
            _dataset_limits(),
        )
    results = out["results"]
    row_results = results[: len(ops) - 1]
    return {
        "name": name,
        "rows": len(rows),  # type: ignore[arg-type]
        "written": sum(1 for r in row_results if r["changed"]),
        "unchanged": sum(1 for r in row_results if not r["changed"]),
        "deleted": sum(1 for r in results[len(ops) :] if r["changed"]),
        "seq": out["seq"],
        "replaced_at": meta_op.data["replaced_at"],  # type: ignore[index]
    }


def get_dataset(
    db: Database,
    agent: str,
    artifact_id: str,
    name: object,
    as_: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict | None:
    """The meta document and one page of rows of a data set the caller may read; None when the page
    is not there for the caller, `NoDataset` when the set is not (or its meta is unreadable)."""
    name = _dataset_name(name)
    with db.connect() as conn:
        try:
            rules, caller = _gate(conn, agent, artifact_id, as_)
        except NotFound:
            return None
        meta = get_at(conn, rules, caller, artifact_id, f"{DATASETS}/{name}")
        if meta is None:
            raise NoDataset()
        listing = query_at(
            conn,
            rules,
            caller,
            artifact_id,
            f"{DATASETS}/{name}/rows",
            limit=limit,
            cursor=cursor,
        )
    return {
        "name": name,
        "meta": meta,
        "items": listing["items"],
        "next": listing["next"],
    }


def datasets_changed(conn, artifact_id: str) -> str | None:
    """When a viewer of the page last saw its data sets change: the newest `updated_at` among the
    meta documents `datasets/<name>` that the view level may read. None when there is none."""
    rules = rules_in_force(conn, artifact_id)
    if rules is None:
        return None
    viewer = dbrules.Caller(level="view")
    newest = None
    for path, stamp in conn.execute(
        "select path, updated_at from page_doc where artifact_id = %s and collection = %s",
        (artifact_id, DATASETS),
    ).fetchall():
        if dbrules.allows(rules, tuple(path.split("/")), "read", viewer) and (
            newest is None or _ts(stamp) > newest
        ):
            newest = _ts(stamp)
    return newest
