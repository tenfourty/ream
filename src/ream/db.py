import json
import re
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

SCHEMA_VERSION = 1

# An arbitrary, fixed bigint naming this migration's advisory lock -- distinct from any
# other advisory lock this service might one day take. pg_advisory_xact_lock is
# per-database and released automatically when the transaction ends (commit or
# rollback), so a crash mid-migration can never leave it held.
_MIGRATE_LOCK_KEY = 0x61727466_61637473  # "artfacts" in hex-ish, just needs to be fixed


# A connect that can block forever turns a bounded wait into an unbounded one.
# `events.wait_for_agent` opens one of these per look, twice a second, per
# waiter; with no timeout a single slow connect -- a Postgres failover, a
# cluster switchover, a deploy -- parks the loop past a deadline it has already
# agreed with the caller. Five seconds is far longer than a local-network connect and far
# shorter than any hold, so it bounds the pathological case without touching the
# ordinary one. Only applied when the DSN does not already say otherwise.
_CONNECT_TIMEOUT_SECONDS = 5


def _with_connect_timeout(dsn: str) -> str:
    if "connect_timeout" in dsn:
        return dsn
    sep = "&" if "?" in dsn else "?"
    return f"{dsn}{sep}connect_timeout={_CONNECT_TIMEOUT_SECONDS}"


# The errors callers catch, named here so no module outside this one imports a
# driver (the SQLite switch, slice 3). Tuples, so slice 5 can add sqlite3's.
#   TRANSIENT: the database could not be reached or dropped the connection.
#   DUPLICATE_KEY: an insert collided with a primary key or unique index.
#   INTEGRITY: any constraint refused a write (tests name it; code catches
#   DUPLICATE_KEY).


class DuplicateKey(Exception):
    """SQLite's primary-key or unique clash, told apart from its other
    constraint errors by the error name (a foreign key or check is not one)."""


TRANSIENT: tuple[type[Exception], ...] = (
    psycopg.OperationalError,
    sqlite3.OperationalError,
)
DUPLICATE_KEY: tuple[type[Exception], ...] = (UniqueViolation, DuplicateKey)
INTEGRITY: tuple[type[Exception], ...] = (
    psycopg.IntegrityError,
    sqlite3.IntegrityError,
    DuplicateKey,
)


class DataError(ValueError):
    """A parameter no database column can hold: a NUL character, or a lone
    surrogate (half of a UTF-16 pair, which JSON can deliver). Refused here,
    before the statement is sent, for every string and every JSON value, so
    the refusal is the same whichever database is underneath. `kind` is `"nul"`
    or `"surrogate"`; `unstorable_detail(kind)` is the words the apps give for
    it (a 422, `code: "unstorable_text"`, and an MCP tool error), never the
    value. A caller that lets it through gets that answer from the apps'
    handler (`app._refuse_unstorable_text`)."""

    def __init__(self, kind: str) -> None:
        if kind not in _UNSTORABLE_KINDS:
            raise ValueError(f"unknown kind of unstorable text: {kind!r}")
        super().__init__(f"{_UNSTORABLE_KINDS[kind][0]} cannot be stored")
        self.kind = kind


UNSTORABLE_CODE = "unstorable_text"

# kind -> (what it is, in the words of a refusal; what it is in the words of a sentence)
_UNSTORABLE_KINDS = {
    "nul": ("a NUL character", "a NUL character"),
    "surrogate": (
        "a lone surrogate",
        "a lone surrogate (half of a UTF-16 pair)",
    ),
}


def unstorable_detail(kind: str) -> str:
    """What an agent is told when its request held text that cannot be stored: the
    kind of character and the way out, never the text."""
    return (
        f"the request holds {_UNSTORABLE_KINDS[kind][1]}, which cannot be stored; "
        "remove it and send again"
    )


def refuse_unstorable(value: str) -> None:
    if "\x00" in value:
        raise DataError("nul")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise DataError("surrogate") from None


def _refuse_in_json(value) -> None:
    if isinstance(value, str):
        refuse_unstorable(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                refuse_unstorable(key)
            _refuse_in_json(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _refuse_in_json(item)


class Rollback(Exception):
    """Raised inside `conn.transaction()` to undo it: the innermost transaction
    rolls back and the exception goes no further."""


class TransactionLost(Exception):
    """The outer transaction ended under a savepoint (a statement such as `rollback`,
    `commit` or SQLite's `or rollback` ran inside it). Nothing more may be written on
    the connection as if the transaction were open, so this always propagates and the
    whole action fails; it is never swallowed as a nested failure."""


class PluginTableError(Exception):
    """The database refused one of a plug-in's schema statements. Carries the
    plug-in's name and the error's type only, never the statement or its text."""

    def __init__(self, plugin: str, kind: str) -> None:
        super().__init__(f"plug-in {plugin!r}: schema could not be created: {kind}")
        self.plugin = plugin
        self.kind = kind


class Json:
    """A JSON parameter, encoded by whichever backend runs the statement."""

    __slots__ = ("value",)

    def __init__(self, value) -> None:
        self.value = value


def jsonb(value) -> Json:
    """A JSON parameter: a dict or list stored in a JSON column. Every string
    in it, keys included, is checked as a plain string parameter is."""
    _refuse_in_json(value)
    return Json(value)


class Result:
    """A statement's rows, fetched before `execute` returns, and its row count.
    Eager, so no open cursor ever outlives its statement (on SQLite an
    unfinished `update ... returning` would hold the write lock)."""

    __slots__ = ("_next", "_rows", "rowcount")

    def __init__(self, rows: list, rowcount: int) -> None:
        self._rows = rows
        self._next = 0
        self.rowcount = rowcount

    def fetchone(self):
        if self._next >= len(self._rows):
            return None
        self._next += 1
        return self._rows[self._next - 1]

    def fetchall(self) -> list:
        rest = self._rows[self._next :]
        self._next = len(self._rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


class Connection:
    """One connection, in autocommit until `transaction()`. The only object
    the rest of the service talks to the database through."""

    def __init__(self, raw: psycopg.Connection) -> None:
        self._raw = raw

    def execute(self, query: str, params=None) -> Result:
        for value in params or ():
            if isinstance(value, str):
                refuse_unstorable(value)
        if params:
            params = [Jsonb(v.value) if isinstance(v, Json) else v for v in params]
        cur = self._raw.execute(query, params)
        rows = cur.fetchall() if cur.description is not None else []
        return Result(rows, cur.rowcount)

    @contextmanager
    def transaction(self) -> Iterator["Connection"]:
        """A transaction, or a savepoint when one is already open. `Rollback`
        raised inside undoes it and is swallowed; any other exception undoes
        it and propagates."""
        with self._raw.transaction() as tx:
            try:
                yield self
            except Rollback:
                raise psycopg.Rollback(tx) from None

    def for_update(self, suffix: str = "") -> str:
        """A row-lock clause for a select inside a transaction, such as
        `for update of decision`. SQLite will need none: its transactions
        take the write lock up front."""
        return f" for update{suffix}"

    def for_share(self) -> str:
        """A shared row lock: other readers proceed, a writer of the row waits
        for this transaction. None on SQLite, as with `for_update`."""
        return " for share"

    def advisory_lock(self, key: int) -> None:
        """Serialise this transaction against any other taking the same key;
        released when the transaction ends."""
        self._raw.execute("select pg_advisory_xact_lock(%s)", (key,))

    def in_transaction(self) -> bool:
        """Whether the server still has a transaction open on this connection (an
        aborted one counts: it is still open until rolled back)."""
        status = self._raw.info.transaction_status
        return status in (
            psycopg.pq.TransactionStatus.INTRANS,
            psycopg.pq.TransactionStatus.INERROR,
            psycopg.pq.TransactionStatus.ACTIVE,
        )

    def catalog(self) -> tuple[set[str], set[str], set[str]]:
        """The names in the current schema, lower-case: ordinary tables, indexes, and
        every other relation that shares the table name space (sequences, views,
        materialized views, foreign and partitioned tables). A plug-in creates only
        ordinary tables and indexes, so a name in the third set is never its own."""
        rows = self.execute(
            "select lower(c.relname), c.relkind from pg_class c"
            " join pg_namespace n on n.oid = c.relnamespace"
            " where n.nspname = current_schema()"
        ).fetchall()
        tables = {name for name, kind in rows if kind == "r"}
        indexes = {name for name, kind in rows if kind in ("i", "I")}
        others = {name for name, kind in rows if kind not in ("r", "i", "I")}
        return tables, indexes, others

    def byte_length(self, column: str) -> str:
        """The size in bytes of a text column, not its length in characters."""
        return f"octet_length({column})"


# --- SQLite -----------------------------------------------------------------
#
# One format for every stored time, so comparing and ordering them as text is
# correct: UTC, six fractional digits even when zero. A naive datetime is UTC
# (`said_at` arrives from callers that way).
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S.%f+00:00"


def _time_text(value: datetime) -> str:
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value.strftime(_TIME_FORMAT)


sqlite3.register_adapter(datetime, _time_text)
sqlite3.register_adapter(Json, lambda j: json.dumps(j.value, ensure_ascii=False))
sqlite3.register_converter("TIMESTAMPTZ", lambda b: datetime.fromisoformat(b.decode()))
sqlite3.register_converter("BOOLEAN", lambda b: b not in (b"0", b""))
sqlite3.register_converter("JSONB", lambda b: json.loads(b))

_DUPLICATE_NAMES = {"SQLITE_CONSTRAINT_PRIMARYKEY", "SQLITE_CONSTRAINT_UNIQUE"}


class SqliteConnection(Connection):
    """The same contract on SQLite: autocommit until `transaction()`, which
    opens BEGIN IMMEDIATE (one writer at a time, taken before the first read,
    so every read-then-write path is serialised); a nested one is a
    savepoint."""

    def __init__(self, raw: sqlite3.Connection) -> None:
        self._raw = raw
        self._depth = 0

    def execute(self, query: str, params=None) -> Result:
        for value in params or ():
            if isinstance(value, str):
                refuse_unstorable(value)
        try:
            cur = self._raw.execute(query.replace("%s", "?"), tuple(params or ()))
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorname in _DUPLICATE_NAMES:
                raise DuplicateKey(str(exc)) from exc
            raise
        rows = cur.fetchall() if cur.description is not None else []
        return Result(rows, cur.rowcount)

    @contextmanager
    def transaction(self) -> Iterator["Connection"]:
        depth = self._depth
        savepoint = f"sp{depth}"
        self._raw.execute("begin immediate" if depth == 0 else f"savepoint {savepoint}")
        self._depth += 1
        try:
            yield self
        except BaseException as exc:
            self._depth = depth
            if not self._raw.in_transaction:
                # Something inside ended the whole transaction (a `rollback`, or an
                # `or rollback` conflict): there is no savepoint to go back to, and a
                # nested caller must not carry on writing in autocommit.
                if depth == 0:
                    if isinstance(exc, Rollback):
                        return
                    raise
                if not isinstance(exc, Exception) or isinstance(exc, TransactionLost):
                    raise
                raise TransactionLost(
                    "the transaction ended inside a savepoint"
                ) from exc
            if depth == 0:
                self._raw.execute("rollback")
            else:
                self._raw.execute(f"rollback to {savepoint}")
                self._raw.execute(f"release {savepoint}")
            if isinstance(exc, Rollback):
                return
            raise
        self._depth = depth
        if not self._raw.in_transaction:
            raise TransactionLost("the transaction ended before its commit")
        self._raw.execute("commit" if depth == 0 else f"release {savepoint}")

    def in_transaction(self) -> bool:
        return self._raw.in_transaction

    def catalog(self) -> tuple[set[str], set[str], set[str]]:
        rows = self.execute(
            "select lower(type), lower(name) from sqlite_master"
            " where type in ('table', 'view', 'index')"
        ).fetchall()
        tables = {name for kind, name in rows if kind == "table"}
        indexes = {name for kind, name in rows if kind == "index"}
        return tables, indexes, {name for kind, name in rows if kind == "view"}

    def for_update(self, suffix: str = "") -> str:
        return ""

    def for_share(self) -> str:
        return ""

    def advisory_lock(self, key: int) -> None:
        return None

    def byte_length(self, column: str) -> str:
        return f"length(cast({column} as blob))"


def _sqlite_path(dsn: str) -> str:
    """`sqlite:///relative.db` or `sqlite:////absolute/path.db`."""
    return dsn.removeprefix("sqlite:///")


def _statements(script: str) -> list[str]:
    """A schema file's statements, one by one: comments dropped, split at a
    semicolon that ends a line (no statement in our schema has one inside)."""
    lines = [line for line in script.splitlines() if not line.lstrip().startswith("--")]
    return [
        part.strip()
        for part in re.split(r";\s*$", "\n".join(lines), flags=re.MULTILINE)
        if part.strip()
    ]


def _widen_answer_sources(conn) -> None:
    """Step 6: add 'slack' to the answer_source CHECK by editing the stored
    table text (SQLite cannot alter a CHECK). Runs inside the migration's
    transaction and checks its own work: if the stored SQL does not contain the
    widened list afterwards (different whitespace, a hand-edited schema) it
    raises, the transaction rolls back and user_version stays where it was, so
    start-up fails loudly instead of marking a no-op as done. The pragma is
    always switched off again. No integrity_check: the database is large."""
    old = "'in-person', 'other')"
    new = "'in-person', 'other', 'slack')"
    conn.execute("pragma writable_schema = on")
    try:
        conn.execute(
            "update sqlite_master set sql = replace(sql, "  # noqa: S608 -- fixed text
            + _sql_text(old)
            + ", "
            + _sql_text(new)
            + ") where type = 'table' and name = 'decision'"
        )
    finally:
        conn.execute("pragma writable_schema = off")
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'decision'"
    ).fetchone()
    if row is None or new not in row[0]:
        raise RuntimeError(
            "schema step 6 could not widen decision.answer_source's CHECK to "
            "include 'slack': the stored table text is not the expected shape"
        )


def _widen_decision_kinds(conn) -> None:
    """Step 11: add 'form' to the decision.kind CHECK, in place as step 6 does, and
    prove it: the stored table text must contain the widened list afterwards or the
    migration rolls back and fails start-up loudly."""
    old = "'question', 'review')"
    new = "'question', 'review', 'form')"
    conn.execute("pragma writable_schema = on")
    try:
        conn.execute(
            "update sqlite_master set sql = replace(sql, "  # noqa: S608 -- fixed text
            + _sql_text(old)
            + ", "
            + _sql_text(new)
            + ") where type = 'table' and name = 'decision'"
        )
        # The step's own `alter table` leaves this connection's parsed schema
        # unchanged by the edit above, so it would keep enforcing the old CHECK
        # until the file's schema cookie moves: bump it to force a re-read.
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'decision'"
    ).fetchone()
    if row is None or new not in row[0]:
        raise RuntimeError(
            "schema step 11 could not widen decision.kind's CHECK to include "
            "'form': the stored table text is not the expected shape"
        )


def _widen_event_kinds(conn) -> None:
    """Step 12: add 'decision_set_aside' and 'decision_reopened' to the event.kind
    CHECK, in place as steps 6 and 11 do, and prove it: the stored table text must
    contain the widened list afterwards or the migration rolls back and fails
    start-up loudly. A fresh file already has the widened list (step 1), where the
    replace finds nothing and the proof still holds."""
    old = "'decision_shelved', 'comment_withdrawn')"
    new = (
        "'decision_shelved', 'comment_withdrawn',"
        " 'decision_set_aside', 'decision_reopened')"
    )
    conn.execute("pragma writable_schema = on")
    try:
        conn.execute(
            "update sqlite_master set sql = replace(sql, "  # noqa: S608 -- fixed text
            + _sql_text(old)
            + ", "
            + _sql_text(new)
            + ") where type = 'table' and name = 'event'"
        )
        # Bump the schema cookie so this connection re-reads the edited CHECK (see
        # `_widen_decision_kinds`).
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'event'"
    ).fetchone()
    if row is None or "'decision_set_aside'" not in row[0]:
        raise RuntimeError(
            "schema step 12 could not widen event.kind's CHECK to include "
            "'decision_set_aside' and 'decision_reopened': the stored table text is "
            "not the expected shape"
        )


def _widen_event_kinds_receipt(conn) -> None:
    """Step 16: add 'receipt_set' to the event.kind CHECK, in place as step 12 does,
    and prove it. Matches the list's tail alone, since a file made by step 1 has the
    list spread over lines and one migrated by step 12 has it on one."""
    old = "'decision_reopened')"
    new = "'decision_reopened', 'receipt_set')"
    conn.execute("pragma writable_schema = on")
    try:
        conn.execute(
            "update sqlite_master set sql = replace(sql, "  # noqa: S608 -- fixed text
            + _sql_text(old)
            + ", "
            + _sql_text(new)
            + ") where type = 'table' and name = 'event'"
        )
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'event'"
    ).fetchone()
    if row is None or "'receipt_set'" not in row[0]:
        raise RuntimeError(
            "schema step 16 could not widen event.kind's CHECK to include "
            "'receipt_set': the stored table text is not the expected shape"
        )


def _widen_event_kinds_reopened(conn) -> None:
    """Step 18: add 'thread_reopened' to the event.kind CHECK, in place as step 16
    does, and prove it. Matches the list's tail, which step 16 left as `'receipt_set')`."""
    old = "'receipt_set')"
    new = "'receipt_set', 'thread_reopened')"
    conn.execute("pragma writable_schema = on")
    try:
        conn.execute(
            "update sqlite_master set sql = replace(sql, "  # noqa: S608 -- fixed text
            + _sql_text(old)
            + ", "
            + _sql_text(new)
            + ") where type = 'table' and name = 'event'"
        )
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'event'"
    ).fetchone()
    if row is None or "'thread_reopened'" not in row[0]:
        raise RuntimeError(
            "schema step 18 could not widen event.kind's CHECK to include "
            "'thread_reopened': the stored table text is not the expected shape"
        )


def _drop_house_checks(conn) -> None:
    """Step 21: remove the two CHECKs that name house values, `decision.answer_source`
    and `event.kind` (core-and-plugins design, section 5). The values are validated in
    code now (`events.append`, `decisions.require_stored_source`), so a plug-in can add
    one without a migration. Edits the stored table text as steps 6 to 18 do, but takes
    the clause out instead of widening it, in one pass over both tables so `event` is
    rewritten once. Self-proving: if either clause is still in the stored SQL afterwards
    the step raises, the transaction rolls back and user_version stays. Idempotent: a
    table without the clause is left as it is. The match tolerates any whitespace and
    case, because step 1 spread these lists over lines and steps 6 to 18 put them on one."""
    targets = {
        "decision": re.compile(
            r"\s*\bcheck\s*\(\s*answer_source\s+in\s*\([^()]*\)\s*\)", re.IGNORECASE
        ),
        "event": re.compile(
            r"\s*\bcheck\s*\(\s*kind\s+in\s*\([^()]*\)\s*\)", re.IGNORECASE
        ),
    }
    conn.execute("pragma writable_schema = on")
    try:
        for table, pattern in targets.items():
            row = conn.execute(
                "select sql from sqlite_master where type = 'table' and name = %s",
                (table,),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"schema step 21: table {table} is missing")
            stripped = pattern.sub("", row[0])
            if stripped != row[0]:
                conn.execute(
                    "update sqlite_master set sql = "  # noqa: S608 -- stored text
                    + _sql_text(stripped)
                    + " where type = 'table' and name = '"
                    + table
                    + "'"
                )
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    for table, column in (("decision", "answer_source"), ("event", "kind")):
        (sql,) = conn.execute(
            "select sql from sqlite_master where type = 'table' and name = %s",
            (table,),
        ).fetchone()
        # Any `<column> in` left means a CHECK of a shape the pattern did not know.
        if re.search(rf"\b{column}\s+in\b", sql, re.IGNORECASE):
            raise RuntimeError(
                f"schema step 21 could not remove {table}.{column}'s CHECK: the "
                "stored table text is not the expected shape"
            )


def _drop_comment_kind_check(conn) -> None:
    """Step 28: remove the CHECK on `comment.kind` (explain, shorten and fix join
    comment, remove and looks_good; the values are validated in code, `comments.KINDS`,
    so the next kind needs no migration). Same method as step 21: edit the stored table
    text, bump the schema cookie, prove the clause is gone or raise. Idempotent."""
    pattern = re.compile(
        r"\s*\bcheck\s*\(\s*kind\s+in\s*\([^()]*\)\s*\)", re.IGNORECASE
    )
    conn.execute("pragma writable_schema = on")
    try:
        row = conn.execute(
            "select sql from sqlite_master where type = 'table' and name = 'comment'"
        ).fetchone()
        if row is None:
            raise RuntimeError("schema step 28: table comment is missing")
        stripped = pattern.sub("", row[0])
        if stripped != row[0]:
            conn.execute(
                "update sqlite_master set sql = "  # noqa: S608 -- stored text
                + _sql_text(stripped)
                + " where type = 'table' and name = 'comment'"
            )
        (cookie,) = conn.execute("pragma schema_version").fetchone()
        conn.execute(f"pragma schema_version = {cookie + 1}")
    finally:
        conn.execute("pragma writable_schema = off")
    (sql,) = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = 'comment'"
    ).fetchone()
    if re.search(r"\bkind\s+in\b", sql, re.IGNORECASE):
        raise RuntimeError(
            "schema step 28 could not remove comment.kind's CHECK: the stored "
            "table text is not the expected shape"
        )


def _sql_text(text: str) -> str:
    """`text` as an SQL string literal (fixed text only, never caller input)."""
    return "'" + text.replace("'", "''") + "'"


def _people_slice_2(conn) -> None:
    """SQLite schema step 37 (people design, slice 2); schema.sql does the same on Postgres.

    `page_read` (person, artifact_id) and `human_pref` (person, key) are rebuilt, `page_pin`
    (made by the statement before this function in step 37) is filled from `artifact.pinned_at` (kept only as a record, no longer read or written), and
    `frame_pass` gains `person` (its rows do not count toward the owner refusal, as on
    Postgres). Every migrated row takes the owner id recorded in
    `service_meta`; a database that holds such rows and records none is refused, because
    rows given a guessed owner would be read as a stranger's."""
    owner = conn.execute(
        "select value from service_meta where key = 'owner_id'"
    ).fetchone()
    owner = owner[0] if owner else None
    held = sum(
        conn.execute(f"select count(*) from {table}{where}").fetchone()[0]  # noqa: S608 -- fixed names
        for table, where in (
            ("page_read", ""),
            ("human_pref", ""),
            ("artifact", " where pinned_at is not null"),
        )
    )
    if held and owner is None:
        raise RuntimeError(
            "schema step 37 found per-person rows but service_meta records no owner id:"
            " start the service once on the previous version, or record it"
        )
    conn.execute(
        "create table page_read_new ("
        " person text not null,"
        " artifact_id text not null references artifact(id) on delete cascade,"
        " read_version integer not null,"
        " read_at timestamptz not null default (artifacts_now()),"
        " primary key (person, artifact_id))"
    )
    conn.execute(
        "insert into page_read_new (person, artifact_id, read_version, read_at)"
        " select %s, artifact_id, read_version, read_at from page_read",
        (owner,),
    )
    conn.execute("drop table page_read")
    conn.execute("alter table page_read_new rename to page_read")
    conn.execute(
        "create table human_pref_new ("
        " person text not null,"
        " key text not null,"
        " value text not null,"
        " updated_at timestamptz not null default (artifacts_now()),"
        " primary key (person, key))"
    )
    conn.execute(
        "insert into human_pref_new (person, key, value, updated_at)"
        " select %s, key, value, updated_at from human_pref",
        (owner,),
    )
    conn.execute("drop table human_pref")
    conn.execute("alter table human_pref_new rename to human_pref")
    conn.execute(
        "insert into page_pin (person, artifact_id, pinned_at)"
        " select %s, id, pinned_at from artifact where pinned_at is not null",
        (owner,),
    )
    conn.execute("alter table frame_pass add column person text")
    conn.execute("update frame_pass set person = %s", (owner,))


def _people_slice_3(conn) -> None:
    """SQLite schema step 38 (people design, slice 3); schema.sql does the same on Postgres.

    Fills `form_answer` from each `decision.answer_record` (kept) and sets `receipt.person`,
    both to the owner id `service_meta` records; a database that holds such rows and records
    none is refused, because rows given a guessed owner would be read as a stranger's."""
    owner = conn.execute(
        "select value from service_meta where key = 'owner_id'"
    ).fetchone()
    owner = owner[0] if owner else None
    held = conn.execute("select count(*) from receipt").fetchone()[0]
    held += conn.execute(
        "select count(*) from decision where answer_record is not null"
    ).fetchone()[0]
    if held and owner is None:
        raise RuntimeError(
            "schema step 38 found receipts or form answers but service_meta records no"
            " owner id: start the service once on the previous version, or record it"
        )
    if owner is None:
        return
    conn.execute("update receipt set person = %s", (owner,))
    conn.execute(
        "insert into form_answer (decision_id, person, answer_record, answered_at)"
        " select id, %s, answer_record, coalesce(answered_at, created_at) from decision"
        " where answer_record is not null",
        (owner,),
    )


# Step 1 is `schema_sqlite.sql`, run whole on a fresh file. Every later change is
# a numbered step here, run statement by statement, never an edit to that file.
def _add_column_once(conn, table: str, column: str, kind: str) -> None:
    """`alter table add column` for a step that may run twice over a finished schema."""
    have = {row[1] for row in conn.execute(f"pragma table_info({table})").fetchall()}
    if column not in have:
        conn.execute(f"alter table {table} add column {column} {kind}")


_SQLITE_STEPS: dict[int, tuple[str, ...]] = {
    # 21 Oct 2026: the session label an agent's comment was written under.
    2: ("alter table comment add column session text",),
    # 21 Oct 2026: what a question carries (context, topic, depends_on,
    # replaces, urgency, the offices that also need the answer).
    3: (
        "alter table decision add column context text not null default ''",
        "alter table decision add column topic_id text",
        "alter table decision add column topic_title text",
        "alter table decision add column depends_on jsonb not null default '[]'",
        "alter table decision add column replaces text",
        "alter table decision add column replaced_by text",
        "alter table decision add column urgency text not null default 'when_you_can'",
        "alter table decision add column blocked_on text",
        "alter table decision add column needed_by timestamptz",
        "alter table decision add column for_offices jsonb not null default '[]'",
    ),
    # 21 Oct 2026: the partner outbox and the per-question event counter.
    4: (
        "alter table decision add column partner_version integer not null default 0",
        (
            "create table partner_outbox ("
            " event_id text primary key,"
            " decision_id text not null,"
            " version integer not null,"
            " kind text not null,"
            " body jsonb not null check (json_valid(body)),"
            " created_at timestamptz not null,"
            " attempts integer not null default 0,"
            " next_attempt_at timestamptz not null,"
            " claimed_until timestamptz,"
            " delivered_at timestamptz,"
            " last_error text,"
            " last_error_at timestamptz,"
            " unique (decision_id, version))"
        ),
        (
            "create index partner_outbox_due_idx on partner_outbox (next_attempt_at)"
            " where delivered_at is null"
        ),
    ),
    # 21 Oct 2026: a refusal retrying cannot change parks the outbox row.
    5: ("alter table partner_outbox add column parked_at timestamptz",),
    # 21 Oct 2026: the partner bridge, inbound. 'slack' joins the answer
    # sources (a CHECK cannot be altered in SQLite, so the stored table text is
    # widened in place, the documented way to relax a constraint), and the copy
    # of a partner-home question with the dedupe records.
    6: (
        _widen_answer_sources,
        (
            "create table partner_question ("
            " source text primary key,"
            " version integer not null,"
            " asking_office text not null,"
            " title text not null,"
            " options jsonb not null check (json_valid(options)),"
            " recommended text,"
            " context text not null default '',"
            " link text,"
            " topic_id text,"
            " topic_title text,"
            " depends_on jsonb not null default '[]',"
            " replaces text,"
            " replaced_by text,"
            " urgency text not null default 'when_you_can',"
            " blocked_on text,"
            " needed_by timestamptz,"
            " for_offices jsonb not null default '[]',"
            " state text not null default 'open'"
            " check (state in ('open', 'answered', 'withdrawn', 'replaced')),"
            " answer text,"
            " answer_note text not null default '',"
            " answered_by text,"
            " answered_at timestamptz,"
            " pending_answer text,"
            " pending_note text not null default '',"
            " pending_at timestamptz,"
            " out_version integer not null default 0,"
            " created_at timestamptz not null,"
            " updated_at timestamptz not null)"
        ),
        (
            "create table partner_version_seen ("
            " source text primary key,"
            " version integer not null,"
            " updated_at timestamptz not null)"
        ),
        (
            "create table partner_event_seen ("
            " event_id text primary key,"
            " source text not null,"
            " version integer not null,"
            " kind text not null,"
            " outcome text not null,"
            " detail jsonb,"
            " seen_at timestamptz not null)"
        ),
        "create index partner_event_seen_at_idx on partner_event_seen (seen_at)",
    ),
    # 26 Oct 2026: every version kept, stored as zstd deltas (see schema.sql).
    7: (
        "alter table version add column packed blob",
        "alter table version add column codec text",
        "alter table version add column base_n integer",
        "alter table version add column body_bytes integer",
        "alter table version add column body_sha256 text",
    ),
    # 29 Oct 2026: a session holding an /events wait right now (see schema.sql).
    8: ("alter table seat_read add column held_until timestamptz",),
    # 29 Oct 2026: an agent's own pickup line (see schema.sql).
    9: (
        (
            "create table agent_pickup ("
            " agent text primary key,"
            " pickup text not null,"
            " updated_at timestamptz not null)"
        ),
    ),
    # 29 Oct 2026: pictures on a comment, and the service's own named secrets
    # (see schema.sql).
    10: (
        (
            "create table comment_image ("
            " id text primary key,"
            " artifact_id text not null references artifact (id) on delete cascade,"
            " comment_id text references comment (id) on delete cascade,"
            " position integer check (position between 1 and 4),"
            " staged_by text,"
            " content_type text not null"
            " check (content_type in ('image/png', 'image/jpeg', 'image/webp')),"
            " width integer not null,"
            " height integer not null,"
            " byte_size integer not null,"
            " sha256 text not null,"
            " bytes blob not null,"
            " created_at timestamptz not null default (artifacts_now()),"
            " unique (comment_id, position))"
        ),
        "create index comment_image_artifact_idx on comment_image (artifact_id)",
        (
            "create index comment_image_staged_idx"
            " on comment_image (staged_by, created_at) where comment_id is null"
        ),
        (
            "create table server_secret ("
            " name text primary key,"
            " value text not null,"
            " created_at timestamptz not null default (artifacts_now()))"
        ),
    ),
    # 2 Nov 2026: form controls inside a page (see schema.sql): the 'form' decision
    # kind, the form's name, and the stored field lists.
    11: (
        "alter table decision add column form_name text",
        _widen_decision_kinds,
        (
            "create index decision_form_name_idx on decision (artifact_id, form_name)"
            " where kind = 'form'"
        ),
        (
            "create table decision_form ("
            " decision_id text not null references decision (id) on delete cascade,"
            " version_n integer not null,"
            " complete_all boolean not null default 0,"
            " position integer not null default 0,"
            " primary key (decision_id, version_n))"
        ),
        (
            "create table decision_field ("
            " decision_id text not null references decision (id) on delete cascade,"
            " version_n integer not null,"
            " position integer not null,"
            " name text not null,"
            " spec jsonb not null check (json_valid(spec)),"
            " primary key (decision_id, version_n, name))"
        ),
    ),
    # 2 Nov 2026: archiving sets a page's questions aside (see schema.sql): when it
    # comes back, `reopened_at`; and the two event kinds that say so.
    12: (
        "alter table decision add column reopened_at timestamptz",
        _widen_event_kinds,
    ),
    # 2 Nov 2026: a form's submitted answers (forms.submit), one merged record
    # per form decision; the submits themselves ride inside it as `history`.
    13: ("alter table decision add column answer_record jsonb",),
    # 2 Nov 2026: folders (see schema.sql): two tables and `artifact.folder_id`.
    14: (
        (
            "create table folder ("
            " id text primary key,"
            " owner text not null,"
            " slug text not null,"
            " title text not null,"
            " archived_at timestamptz,"
            " created_at timestamptz not null default (artifacts_now()),"
            " unique (owner, slug))"
        ),
        (
            "create table folder_alias ("
            " owner text not null,"
            " old_slug text not null,"
            " folder_id text not null references folder (id) on delete cascade,"
            " primary key (owner, old_slug))"
        ),
        "alter table artifact add column folder_id text references folder (id)",
        (
            "create index artifact_folder_idx on artifact (folder_id)"
            " where folder_id is not null"
        ),
    ),
    # 2 Nov 2026: the folder a page was archived through (folders slice 2; see schema.sql).
    15: (
        "alter table artifact add column archived_via_folder text",
        (
            "create index artifact_archived_via_folder_idx on artifact"
            " (archived_via_folder) where archived_via_folder is not null"
        ),
    ),
    # 4 Nov 2026: delivery receipts, slice 1 (see schema.sql): the `receipt` table,
    # the link on an outcome, and the event kind `receipt_set`.
    16: (
        (
            "create table receipt ("
            " id text primary key,"
            " subject_kind text not null check (subject_kind in ('decision', 'thread')),"
            " subject_id text not null,"
            " state text not null check (state in"
            " ('seen', 'working', 'blocked', 'wont_do', 'done')),"
            " note text not null default '',"
            " link text,"
            " agent text not null,"
            " session text,"
            " comment_id text,"
            " created_at timestamptz not null default (artifacts_now()),"
            " expires_at timestamptz,"
            " voided_at timestamptz)"
        ),
        (
            "create index receipt_subject_idx on receipt"
            " (subject_kind, subject_id, created_at)"
        ),
        "alter table decision_outcome add column link text",
        _widen_event_kinds_receipt,
    ),
    # 4 Nov 2026: generated pages (see schema.sql): a declared refresh interval and the last
    # check, four nullable shelf facts on `artifact`.
    17: (
        "alter table artifact add column refresh_every integer",
        "alter table artifact add column checked_at timestamptz",
        (
            "alter table artifact add column check_status text"
            " check (check_status in ('ok', 'failed'))"
        ),
        "alter table artifact add column check_note text",
    ),
    # 5 Nov 2026: the event kind `thread_reopened` (see schema.sql).
    18: (_widen_event_kinds_reopened,),
    # 5 Nov 2026: `service_meta`, the owner id a database was written for (see schema.sql).
    19: (
        (
            "create table service_meta ("
            " key text primary key,"
            " value text not null,"
            " updated_at timestamptz not null default (artifacts_now()))"
        ),
    ),
    # 6 Nov 2026: the core outbox, one row per sink per event (see schema.sql).
    20: (
        (
            "create table outbox ("
            " id text primary key,"
            " sink text not null,"
            " event_json jsonb not null check (json_valid(event_json)),"
            " created_at timestamptz not null,"
            " attempts integer not null default 0,"
            " next_at timestamptz not null,"
            " claimed_until timestamptz,"
            " delivered_at timestamptz,"
            " parked_at timestamptz,"
            " last_error text,"
            " last_error_at timestamptz)"
        ),
        (
            "create index outbox_due_idx on outbox (next_at)"
            " where delivered_at is null and parked_at is null"
        ),
    ),
    # 6 Nov 2026: the CHECKs naming house values go; code validates (see schema.sql).
    21: (_drop_house_checks,),
    # 8 Nov 2026: the shared circuit-breaker state and plug-in failure counts (schema.sql).
    22: (
        (
            "create table sink_breaker ("
            " sink text primary key,"
            " failures integer not null default 0,"
            " open_until timestamptz,"
            " failed_keys text not null default '',"
            " opened_at timestamptz)"
        ),
        (
            "create table plugin_failure ("
            " plugin text not null,"
            " interface text not null,"
            " failures integer not null default 0,"
            " primary key (plugin, interface))"
        ),
    ),
    # 9 Nov 2026: MCP's `whats_new` cursor for an agent key (see schema.sql).
    23: (
        (
            "create table mcp_events_seen ("
            " key_id text primary key,"
            " seq integer not null,"
            " updated_at timestamptz not null)"
        ),
    ),
    # 9 Nov 2026: the apps that may ask to connect over MCP (see schema.sql).
    24: (
        (
            "create table mcp_client ("
            " id text primary key,"
            " kind text not null,"
            " host text not null,"
            " name text not null default '',"
            " redirect_uris jsonb not null,"
            " created_at timestamptz not null default (artifacts_now()),"
            " fetched_at timestamptz,"
            " registered_from text,"
            " last_used_at timestamptz)"
        ),
        (
            "create index mcp_client_registered_idx"
            " on mcp_client (registered_from, created_at) where kind = 'registered'"
        ),
    ),
    # 9 Nov 2026: the person-and-app agents and the apps people let in over MCP (see
    # schema.sql).
    25: (
        (
            "create table mcp_agent ("
            " agent text primary key,"
            " person text not null,"
            " client_id text not null,"
            " host text not null,"
            " created_at timestamptz not null default (artifacts_now()))"
        ),
        "create unique index mcp_agent_pair on mcp_agent (person, client_id)",
        (
            "create table mcp_app ("
            " id text primary key,"
            " person text not null,"
            " client_id text not null,"
            " agent text not null,"
            " permissions jsonb not null,"
            " redirect_uri text not null,"
            " groups jsonb not null default '[]',"
            " created_at timestamptz not null default (artifacts_now()),"
            " last_used_at timestamptz,"
            " idle_expires_at timestamptz not null,"
            " expires_at timestamptz not null,"
            " revoked_at timestamptz,"
            " revoked_reason text,"
            " events_seen integer not null default 0)"
        ),
        (
            "create unique index mcp_app_live"
            " on mcp_app (person, client_id) where revoked_at is null"
        ),
    ),
    # 9 Nov 2026: sign-in tokens and sign-ins in flight (see schema.sql).
    26: (
        (
            "create table mcp_token ("
            " token_sha256 text primary key,"
            " app_id text not null references mcp_app(id) on delete cascade,"
            " kind text not null,"
            " created_at timestamptz not null default (artifacts_now()),"
            " expires_at timestamptz not null,"
            " used_at timestamptz)"
        ),
        "create index mcp_token_app on mcp_token (app_id)",
        (
            "create table mcp_signin ("
            " id text primary key,"
            " client_id text not null,"
            " redirect_uri text not null,"
            " code_challenge text not null,"
            " resource text not null,"
            " scope text not null default '',"
            " client_state text,"
            " oidc_state_sha256 text unique,"
            " browser_sha256 text,"
            " oidc_nonce text,"
            " oidc_verifier text,"
            " person text,"
            " groups jsonb not null default '[]',"
            " consent_sha256 text unique,"
            " code_sha256 text unique,"
            " code_expires_at timestamptz,"
            " app_id text,"
            " permissions jsonb not null default '[]',"
            " created_at timestamptz not null default (artifacts_now()),"
            " expires_at timestamptz not null,"
            " used_at timestamptz)"
        ),
    ),
    # 9 Nov 2026: who asked a question put on a page that is not the asker's (see schema.sql).
    27: ("alter table decision add column asked_by text",),
    # 9 Nov 2026: comment.kind takes explain, shorten and fix; its CHECK goes (see schema.sql).
    28: (_drop_comment_kind_check,),
    # 9 Nov 2026: whether commenting starts on or off on a page (see schema.sql).
    29: (
        (
            "alter table artifact add column comments_default text"
            " check (comments_default in ('on', 'off'))"
        ),
    ),
    # 9 Nov 2026: a comment its author deleted, soft (see schema.sql).
    30: (
        "alter table comment add column deleted_at timestamptz",
        "alter table comment add column deleted_by text",
    ),
    # 9 Nov 2026: moving an agent to a new machine (see schema.sql).
    31: (
        "alter table connect_request add column move text",
        "alter table agent_key add column retire_after text",
        "alter table connect_request add column origin_key text",
    ),
    # 10 Nov 2026: who revoked a key (see schema.sql).
    32: ("alter table agent_key add column revoked_by text",),
    # 10 Nov 2026: what the whole render check made of a version (see schema.sql).
    # Numbered 33: 32 is the key-revocation lane's (runcove-5t3oj.56, slice 1).
    33: (
        (
            "alter table version add column render_verdict text"
            " check (render_verdict in ('ok', 'broken', 'unchecked'))"
        ),
        (
            "alter table version add column render_findings jsonb"
            " check (render_findings is null or json_valid(render_findings))"
        ),
    ),
    # 10 Nov 2026: which parts a round changed (see schema.sql). Numbered 34: 32 is the
    # key-revocation lane's, 33 the render findings above (runcove-5t3oj.56, slice 2).
    34: ("alter table version add column part_changes jsonb",),
    # 22 Nov 2026: view counts per page, day and kind, and per viewer (see schema.sql).
    35: (
        (
            "create table page_view_day ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " day text not null,"
            " kind text not null,"
            " views integer not null default 0,"
            " primary key (artifact_id, day, kind))"
        ),
        (
            "create table page_viewer ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " kind text not null,"
            " viewer text not null,"
            " views integer not null default 0,"
            " last_at timestamptz not null,"
            " counted_at timestamptz not null,"
            " primary key (artifact_id, kind, viewer))"
        ),
    ),
    # 24 Nov 2026: the person table, people design slice 1 (see schema.sql). `owner.check`
    # seeds person #1; nothing reads it yet.
    36: (
        (
            "create table person ("
            " id text primary key,"
            " issuer text,"
            " subject text,"
            " email text,"
            " name text,"
            " created_at timestamptz not null default (artifacts_now()),"
            " last_seen_at timestamptz,"
            " disabled_at timestamptz,"
            " unique (issuer, subject))"
        ),
    ),
    # 24 Nov 2026: per-person state, people design slice 2 (see schema.sql): read marks and
    # preferences rebuilt with the person in their key, pins in their own table, and the person
    # a frame pass was minted for. Rows that exist take the owner id `service_meta` records.
    # `page_pin` is created by the plain statement first (so the table lists find it), then the
    # function rebuilds the rest and fills it.
    37: (
        (
            "create table page_pin ("
            " person text not null,"
            " artifact_id text not null references artifact(id) on delete cascade,"
            " pinned_at timestamptz not null,"
            " primary key (person, artifact_id))"
        ),
        _people_slice_2,
    ),
    # 24 Nov 2026: per-person answers and receipts, people design slice 3 (see schema.sql).
    # `form_answer` is created by the plain statement (so the table lists find it); the
    # function fills it and `receipt.person` from what `service_meta` records.
    38: (
        "alter table decision add column addressed_to text",
        (
            "create table form_answer ("
            " decision_id text not null references decision(id) on delete cascade,"
            " person text not null,"
            " answer_record jsonb not null,"
            " answered_at timestamptz not null,"
            " primary key (decision_id, person))"
        ),
        "alter table receipt add column person text",
        _people_slice_3,
    ),
    # 25 Nov 2026: when the agent acknowledged each person's answer, people design slice 3b
    # (see schema.sql). An older image ignores the column.
    39: ("alter table form_answer add column seen_at timestamptz",),
    # 26 Nov 2026: gallery sign-in's two tables, people design slice 4 (see schema.sql).
    # Nothing reads them until REAM_GALLERY_SIGN_IN is on.
    40: (
        (
            "create table person_signin ("
            " id text primary key,"
            " state_sha256 text unique,"
            " browser_sha256 text not null,"
            " oidc_nonce text not null,"
            " oidc_verifier text not null,"
            " next_path text not null default '/',"
            " created_at timestamptz not null default (artifacts_now()),"
            " expires_at timestamptz not null)"
        ),
        (
            "create table person_session ("
            " token_sha256 text primary key,"
            " person text not null,"
            " created_at timestamptz not null default (artifacts_now()),"
            " expires_at timestamptz not null,"
            " last_seen_at timestamptz)"
        ),
        "create index person_session_person on person_session (person)",
    ),
    # 26 Nov 2026: watching, agents design slice 3 (see schema.sql). An older image ignores
    # the table, so watches go silent.
    41: (
        (
            "create table page_watch ("
            " agent text not null,"
            " artifact_id text not null references artifact(id) on delete cascade,"
            " created_at timestamptz not null default (artifacts_now()),"
            " session text,"
            " changed_notified_at timestamptz,"
            " primary key (agent, artifact_id))"
        ),
        "create index page_watch_artifact on page_watch (artifact_id)",
    ),
    # 26 Nov 2026: personal machines, agents design slice 4 (see schema.sql). An older image
    # ignores the table, so a personal key narrows back to a key's reach (fails closed).
    42: (
        (
            "create table agent_person ("
            " agent text primary key,"
            " person text not null,"
            " set_at timestamptz not null default (artifacts_now()),"
            " set_by text)"
        ),
        "create index agent_person_person on agent_person (person)",
    ),
    # 27 Nov 2026: the machines page's sessions query reads only these columns of `version`;
    # without a covering index it scanned every wide row (body, thumbnail, blobs inline).
    43: (
        (
            "create index if not exists version_session_idx"
            " on version (artifact_id, session, created_at) where session is not null"
        ),
    ),
    # 30 Nov 2026: named readers of a page closed to agents (see schema.sql). An older image
    # ignores the table, so a named reader is refused again (fails closed).
    44: (
        (
            "create table if not exists page_reader ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " agent text not null,"
            " granted_at timestamptz not null default (artifacts_now()),"
            " granted_by text,"
            " primary key (artifact_id, agent))"
        ),
        "create index if not exists page_reader_agent on page_reader (agent)",
    ),
    # 9 Dec 2026: the wall's narrow copy of the live version's head, session and thumbnail flag
    # (see schema.sql and `walltile`), backfilled once here. An older image ignores the table, but
    # then writes versions without a tile: the next image's `walltile.ensure` rebuilds those.
    45: (
        (
            "create table if not exists wall_tile ("
            " artifact_id text primary key references artifact(id) on delete cascade,"
            " version_n integer not null,"
            " head text not null,"
            " session text,"
            " section text,"
            " notify boolean not null default 0,"
            " has_thumb boolean not null default 0)"
        ),
        (
            "insert or ignore into wall_tile (artifact_id, version_n, head, session, section,"
            "  notify, has_thumb)"
            " select a.id, a.current_version, substr(v.body, 1, 40000), v.session,"
            "        v.section, v.notify, v.thumbnail is not null"
            "   from artifact a join version v"
            "     on v.artifact_id = a.id and v.n = a.current_version"
        ),
    ),
    # 21 Dec 2026: a page's database (see schema.sql and docs/agent/specs/2026-12-21-live-pages-design.md).
    # An older image ignores the tables.
    46: (
        (
            "create table if not exists page_db_rules ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " version_n integer not null,"
            " rules jsonb check (rules is null or json_valid(rules)),"
            " primary key (artifact_id, version_n))"
        ),
        (
            "create table if not exists page_doc ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " path text not null,"
            " collection text not null,"
            " body text not null,"
            " bytes integer not null,"
            " version bigint not null,"
            " updated_at timestamptz not null,"
            " updated_by text not null,"
            " primary key (artifact_id, path))"
        ),
        (
            "create index if not exists page_doc_collection"
            " on page_doc (artifact_id, collection, path)"
        ),
        (
            "create table if not exists page_doc_change ("
            " artifact_id text not null references artifact(id) on delete cascade,"
            " seq bigint not null,"
            " path text not null,"
            " version bigint not null,"
            " deleted boolean not null,"
            " primary key (artifact_id, seq))"
        ),
    ),
    # 21 Dec 2026: a live page's read token (see schema.sql and
    # docs/agent/specs/2026-12-21-live-pages-slice2-design.md). An older image ignores the table.
    47: (
        (
            "create table if not exists view_token ("
            " token_sha256 text primary key,"
            " artifact_id text not null references artifact(id) on delete cascade,"
            " person text not null,"
            " level text not null,"
            " expires_at timestamptz not null,"
            " created_at timestamptz not null,"
            " revoked_at timestamptz)"
        ),
        "create index if not exists view_token_person on view_token (person)",
        # the pruned-gap check and the snapshot cursor's fallback read page_doc by version
        "create index if not exists page_doc_version on page_doc (artifact_id, version)",
    ),
    # 21 Dec 2026: when the person last signed out (frame_pass.spend, viewtoken.mint_from_pass).
    # Its own step: step 47 landed on main (98adfb19) before this column existed.
    48: (
        lambda conn: _add_column_once(conn, "person", "signed_out_at", "timestamptz"),
    ),
    # 21 Dec 2026 (live pages slice 3): who wrote a journal row, and when a watcher was last told
    # of data changes.
    49: (
        lambda conn: _add_column_once(conn, "page_doc_change", "by", "text"),
        lambda conn: _add_column_once(
            conn, "page_watch", "data_notified_at", "timestamptz"
        ),
    ),
    # 21 Dec 2026 (live pages slice 4): contributor links, and the link a view token or a frame
    # pass was made for (`links.py`, `viewtoken.mint_from_link_pass`).
    50: (
        (
            "create table if not exists page_link ("
            " id text primary key,"
            " artifact_id text not null references artifact(id) on delete cascade,"
            " token_sha256 text not null unique,"
            " level text not null check (level = 'interact'),"
            " label text not null default '',"
            " created_by text not null,"
            " created_at timestamptz not null,"
            " withdrawn_at timestamptz,"
            " withdrawn_by text,"
            " writes integer not null default 0,"
            " docs_written integer not null default 0,"
            " last_write_at timestamptz)"
        ),
        "create index if not exists page_link_artifact on page_link (artifact_id)",
        lambda conn: _add_column_once(conn, "view_token", "link_ref", "text"),
        lambda conn: _add_column_once(conn, "frame_pass", "link_ref", "text"),
    ),
    # 25 Dec 2026: the page's version that was live when a thread was settled (`comments.resolve`).
    # Not worked out for threads settled before: that would read every version row at start-up.
    51: (
        lambda conn: _add_column_once(conn, "comment", "resolved_version", "integer"),
    ),
    # 25 Dec 2026: options inside a comment reply, and the version that answers a comment.
    52: (
        lambda conn: _add_column_once(conn, "comment", "options", "jsonb"),
        lambda conn: _add_column_once(conn, "comment", "answer_to", "text"),
        lambda conn: _add_column_once(conn, "comment", "answer", "text"),
        lambda conn: _add_column_once(conn, "comment", "changed", "jsonb"),
    ),
    # 25 Dec 2026: a partner's question that stands on a page (`hubpage.py`).
    53: (
        lambda conn: _add_column_once(conn, "partner_question", "page_id", "text"),
        lambda conn: _add_column_once(conn, "partner_question", "place", "text"),
        lambda conn: _add_column_once(
            conn, "partner_question", "remarks", "jsonb not null default '[]'"
        ),
        lambda conn: _add_column_once(
            conn, "partner_question", "answer_source", "text"
        ),
        lambda conn: _add_column_once(
            conn, "partner_question", "reason", "text not null default ''"
        ),
        (
            "create index if not exists partner_question_page"
            " on partner_question (page_id) where page_id is not null"
        ),
    ),
    # 26 Dec 2026: a comment its writer edited (`comments.edit`).
    54: (
        lambda conn: _add_column_once(conn, "comment", "edits", "jsonb"),
        lambda conn: _add_column_once(conn, "comment", "edited_at", "timestamptz"),
        lambda conn: _add_column_once(conn, "comment", "edit_held", "jsonb"),
    ),
    # 1 Jan 2027: a page's own icon, and the icons drawn so far (`icons.py`).
    55: (
        lambda conn: _add_column_once(conn, "artifact", "icon", "text"),
        lambda conn: _add_column_once(conn, "artifact", "icon_colour", "text"),
        (
            "create table if not exists icon_image ("
            " look text primary key,"
            " png_180 blob not null,"
            " png_192 blob not null,"
            " png_512 blob not null)"
        ),
    ),
    # 2 Jan 2027: the picture an agent uploaded as its page's icon (`icons.py`).
    56: (
        (
            "create table if not exists icon_picture ("
            " artifact_id text primary key references artifact(id) on delete cascade,"
            " sha256 text not null,"
            " png blob not null)"
        ),
    ),
}
SQLITE_SCHEMA_VERSION = max(_SQLITE_STEPS)

# NORMAL in service since 20 Oct 2026 (Jeremy's choice, runcove-5t3oj.34): in
# WAL mode a commit no longer waits for the disk. On this volume (DRBD protocol
# C, the pod's node diskless) FULL cost about 7 ms a commit, a network round
# trip each; NORMAL about 0.01 ms. The trade: a power cut or kernel panic on the
# node can lose the last few seconds of commits not yet checkpointed. A pod
# crash loses nothing, and the database is never corrupted (checkpoints still
# sync). The test suite turns it off for its throwaway files, as it turns fsync
# off for its throwaway Postgres (tests/conftest.py).
SQLITE_SYNCHRONOUS = "normal"
# Per connection: a 16 MiB page cache (SQLite's default is about 2 MiB) and up
# to 256 MiB of the file read through memory-mapping, which is the kernel's page
# cache, reclaimable, not the process's own memory. The file is 3.2 GB; the hot
# part (page lists, decisions, current versions) is far smaller. Sized against
# the pod's 1 GiB, which the thumbnail browser shares: the idle list is capped,
# but every in-flight request holds its own connection (the threadpool allows
# about 40), so 8 MiB keeps even that worst case near 320 MiB, and a cache only
# fills as pages are read.
SQLITE_CACHE_KIB = 8 * 1024
SQLITE_MMAP_BYTES = 256 * 1024 * 1024
# Idle connections kept for reuse. Opening one per request threw its cache
# away every time and re-ran its setup; reuse keeps both.
SQLITE_POOL_MAX = 4


def in_list(values) -> str:
    """The `(%s, %s, …)` of an expanded `in`, one placeholder per value, for SQL
    that both Postgres and SQLite read (SQLite has no arrays, so no `= any(%s)`).
    An empty list gives `(null)`, which matches nothing, as `= any('{}')` did."""
    n = len(values)
    return "(" + ", ".join(["%s"] * n) + ")" if n else "(null)"


class Database:
    def __init__(self, dsn: str) -> None:
        self.sqlite = dsn.startswith("sqlite:")
        self.dsn = dsn if self.sqlite else _with_connect_timeout(dsn)
        # SQLite only: one idle connection held for the life of this object
        # (design doc, "Checkpoints"). When the LAST connection to a WAL database
        # closes, SQLite checkpoints the WAL into the file and deletes it, two
        # fsyncs; every request opens and closes its own short connections, so
        # without this every request paid them. Under disk pressure each took
        # seconds (runcove-5t3oj.20.10: a claim and a 1 s held poll both took
        # over 6 s in CI). Opened once the database is in WAL mode, and it reads
        # once so it holds the WAL index; it never runs a query after that.
        self._keeper: sqlite3.Connection | None = None
        self._keeper_lock = threading.Lock()
        # SQLite only: idle request connections, reused (runcove-5t3oj.34).
        self._idle: list[sqlite3.Connection] = []
        self._idle_lock = threading.Lock()
        self._closed = False

    def _keep_open(self, raw: sqlite3.Connection) -> None:
        if self._keeper is not None:
            return
        if raw.execute("pragma journal_mode").fetchone()[0] != "wal":
            return
        with self._keeper_lock:
            if self._keeper is None:
                keeper = sqlite3.connect(
                    _sqlite_path(self.dsn), check_same_thread=False
                )
                keeper.execute("pragma busy_timeout = 5000")
                keeper.execute("select 1 from sqlite_master limit 1").fetchall()
                self._keeper = keeper

    def _open_sqlite(self) -> sqlite3.Connection:
        raw = sqlite3.connect(
            _sqlite_path(self.dsn),
            isolation_level=None,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            check_same_thread=False,
        )
        raw.create_function("artifacts_now", 0, lambda: _time_text(datetime.now(UTC)))
        raw.execute("pragma busy_timeout = 5000")
        raw.execute(f"pragma synchronous = {SQLITE_SYNCHRONOUS}")
        raw.execute(f"pragma cache_size = -{SQLITE_CACHE_KIB}")
        raw.execute(f"pragma mmap_size = {SQLITE_MMAP_BYTES}")
        return raw

    def _checkout(self) -> sqlite3.Connection:
        with self._idle_lock:
            raw = self._idle.pop() if self._idle else None
        if raw is None:
            raw = self._open_sqlite()
        try:
            # Every checkout, not only the first: reset() and the migration
            # turn foreign keys off on the connection they use, and a reused
            # connection must not carry that into the next request.
            raw.execute("pragma foreign_keys = on")
            self._keep_open(raw)
        except BaseException:
            raw.close()
            raise
        return raw

    def _checkin(self, raw: sqlite3.Connection, broken: bool) -> None:
        """Back to the idle list, or closed: a connection that raised a database
        error, or is still inside a transaction, is never reused. An ordinary
        refusal (a 404 raised inside the `with`) keeps its connection."""
        if not broken and not raw.in_transaction:
            with self._idle_lock:
                if not self._closed and len(self._idle) < SQLITE_POOL_MAX:
                    self._idle.append(raw)
                    return
        try:
            if raw.in_transaction:
                raw.rollback()
        finally:
            raw.close()

    def close(self) -> None:
        """Close every idle connection (and the keeper). For tests and shutdown;
        a connection in use is closed when it is handed back."""
        with self._idle_lock:
            self._closed = True
            idle, self._idle = self._idle, []
        for raw in idle:
            raw.close()
        with self._keeper_lock:
            if self._keeper is not None:
                self._keeper.close()
                self._keeper = None

    def optimize(self) -> None:
        """Refresh the query planner's statistics (SQLite's own advice: run
        `pragma optimize` periodically). Cheap; a no-op on Postgres, whose
        autovacuum does this."""
        if self.sqlite:
            with self.connect() as conn:
                # Bounded: on a 3.2 GB file an unbounded ANALYZE could hold a
                # read snapshot for a long time. 400 rows a table is SQLite's
                # own suggestion; put back after, as the connection is reused.
                conn.execute("pragma analysis_limit = 400")
                try:
                    conn.execute("pragma optimize")
                finally:
                    conn.execute("pragma analysis_limit = 0")

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        if self.sqlite:
            raw = self._checkout()
            broken = False
            try:
                yield SqliteConnection(raw)
            except sqlite3.Error:
                broken = True
                raise
            except GeneratorExit:
                broken = True  # abandoned mid-use: its state is unknown
                raise
            finally:
                self._checkin(raw, broken)
            return
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            yield Connection(conn)

    def migrate(self) -> None:
        """Idempotent (re-running is a no-op) AND race-safe: two pods starting together
        both call this against a schema that has never been migrated. Without the
        advisory lock, `create table if not exists` and the `do $$ ... end $$` block's
        check-then-act (see schema.sql) are not atomic across two concurrent
        transactions -- both can pass their own check before either commits, and the
        loser then fails with a duplicate-object error instead of finding the object
        already there. Taking the lock inside one transaction, before touching the
        schema, serialises the two: the second migrate() blocks until the first
        commits and releases the lock, then runs against a schema that already has
        everything it was about to create."""
        if self.sqlite:
            self._migrate_sqlite()
            return
        sql = resources.files("ream").joinpath("schema.sql").read_text()
        with self.connect() as conn, conn.transaction():
            conn.advisory_lock(_MIGRATE_LOCK_KEY)
            conn.execute(sql)

    def ensure_plugin_tables(
        self,
        statements: list[tuple[str, str]],
        check: Callable[[set[str], set[str], set[str]], None] | None = None,
    ) -> None:
        """Run the plug-ins' `create ... if not exists` statements, `(plug-in,
        statement)` pairs already checked by `plugin_api.schema`, in one transaction,
        under the same lock `migrate` takes on Postgres so two pods starting together
        cannot race. Idempotent. `check(tables, indexes)` is first handed the catalog
        as it stands under the lock, and may raise to stop before anything runs. A
        statement the database refuses raises `PluginTableError` naming its plug-in and
        the error's type, never the text; the whole transaction is undone."""
        if not statements:
            return
        with self.connect() as conn, conn.transaction():
            conn.advisory_lock(_MIGRATE_LOCK_KEY)  # a no-op on SQLite (begin immediate)
            if check is not None:
                check(*conn.catalog())
            for plugin, statement in statements:
                try:
                    conn.execute(statement)
                except Exception as exc:  # noqa: BLE001 - reported by type, named
                    raise PluginTableError(plugin, type(exc).__name__) from None

    def _migrate_sqlite(self) -> None:
        """Numbered steps under PRAGMA user_version, each run statement by
        statement inside one BEGIN IMMEDIATE (never executescript, which
        commits on its own). Two starting processes serialise on the write
        lock, and the second finds the version already set."""
        with self.connect() as conn:
            conn._raw.execute("pragma journal_mode = wal")
            with conn.transaction():
                (version,) = conn.execute("pragma user_version").fetchone()
                if version >= SQLITE_SCHEMA_VERSION:
                    return
                if version < 1:
                    script = (
                        resources.files("ream")
                        .joinpath("schema_sqlite.sql")
                        .read_text()
                    )
                    for statement in _statements(script):
                        conn.execute(statement)
                    version = 1
                for number in sorted(_SQLITE_STEPS):
                    if number > version:
                        for statement in _SQLITE_STEPS[number]:
                            if callable(statement):
                                statement(conn)
                            else:
                                conn.execute(statement)
                conn.execute(f"pragma user_version = {SQLITE_SCHEMA_VERSION}")

    def reset(self) -> None:
        if self.sqlite:
            with self.connect() as conn:
                conn.execute("pragma foreign_keys = off")
                for (name,) in conn.execute(
                    "select name from sqlite_master where type = 'table'"
                    " and name not like 'sqlite_%'"
                ).fetchall():
                    conn.execute(f'drop table "{name}"')
                conn.execute("pragma user_version = 0")
            return
        with self.connect() as conn:
            conn.execute("drop schema public cascade; create schema public;")
        self.migrate()
