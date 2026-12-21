# Live pages, slice 1: a database behind a page, and its agent's side

Tracker: runcove-5t3oj.211 (epic), this slice runcove-5t3oj.211.2. The proposal the owner answered is
Ream page `i3kmjyujv234f6zgfwmhpxpjds` (10 Dec 2026). The owner's four answers (21 Dec 2026) are in
`docs/decisions.md`, "Live pages". This spec covers slice 1 only: the store and the agent's side. No
page runtime, no reader writes, no share links yet.

## What it does

A page may declare a database when it is published. The page's own agent then reads and writes JSON
documents at slash paths, in all-or-nothing batches that are refused when they rest on a stale copy.
Other agents that may read the page read the documents the page's rules allow at `view`. A data write
never makes a page version, never offers "a newer version", never reaches watchers and never touches
the wall.

The grammar, levels, limits and batch semantics copy claude.ai's artifact runtime (0.2.109), so a
page's rules move between the two unchanged.

## Modules

| Module | Holds | I/O |
|---|---|---|
| `src/ream/dbrules.py` | the rule grammar and evaluator | none (pure; the deep reviewer's area) |
| `src/ream/dbquery.py` | filters, ordering, cursors | none (pure) |
| `src/ream/pagedb.py` | documents, journal, rules lookup, levels, secret scan, batch | the database |

`api.py`, `mcp_tools.py`, `client.py` and `cli.py` stay thin over `pagedb`.

## Schema

At the end of `schema.sql` and as SQLite step 46, all `if not exists`:

```
page_db_rules(artifact_id text not null references artifact(id) on delete cascade,
              version_n integer not null, rules jsonb,      -- null: declaration removed
              primary key (artifact_id, version_n))
page_doc(artifact_id text not null references artifact(id) on delete cascade,
         path text not null, collection text not null, body text not null,
         bytes integer not null, version bigint not null,
         updated_at timestamptz not null, updated_by text not null,
         primary key (artifact_id, path))
index page_doc_collection on page_doc (artifact_id, collection, path)
page_doc_change(artifact_id text not null references artifact(id) on delete cascade,
                seq bigint not null, path text not null, version bigint not null,
                deleted boolean not null, primary key (artifact_id, seq))
```

- **Rules in force** are the newest `page_db_rules` row at or below `artifact.current_version`. A row
  is written only when a version declares or changes the rules, so a section update, an edit, a
  restore and an older image's update all carry the rules forward with no code. Restore keeps the
  live rules (the safe way round). Not a column on `version`: on SQLite the live version's row holds
  the whole page inline, and a column behind it costs a read of the body (the reason `wall_tile`
  exists).
- **Bodies are canonical JSON text** (keys sorted, compact), not jsonb: the same bytes on both
  databases, exact size checks, trivial migrate checksums. `bytes` is stored so caps never read bodies.
- **`page_doc.version` is the `seq` of the change that wrote it**; `seq` is `max(seq)+1` under the
  page row lock. A deleted and recreated document never repeats a version, so a stale `if_version`
  cannot match by accident.
- The journal is pruned in each batch's transaction to the newest 50,000 rows per page; the newest
  row is never pruned. The journal is what live reads and events follow in later slices.

## Rules (`dbrules`)

```python
LEVELS = ("view", "interact", "admin", "owner")   # plus "self"
DEFAULT = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
MAX_RULES = 64; RULES_JSON_MAX = 32 * 1024
class RulesError(ValueError): index: int | None; detail: str
@dataclass(frozen=True) class Rule: segments: tuple[str, ...]; read: str; write: str
@dataclass(frozen=True) class Caller: level: str; self_id: str | None = None   # None in slice 1
def parse(declared: object) -> tuple[Rule, ...]      # {} -> DEFAULT, stored expanded
def to_json(rules) -> dict
def governing(rules, segments) -> Rule | None
def allows(rules, segments, action: Literal["read", "write"], caller: Caller) -> bool
def effective(held: str, as_: str | None) -> str     # min(held, as_); can only lower
```

- Grammar: only the keys `path`, `read`, `write`; a segment is `[A-Za-z0-9_.-]{1,100}` or `{self}`;
  at most one `{self}`, 16 segments, 256 characters; the level `self` needs a `{self}` segment; a
  duplicate path is refused; at most 64 rules. A malformed declaration is a 422 naming the rule index
  and the problem.
- A rule matches when its segments are a prefix of the target's. The deepest match wins; at equal
  depth the first differing segment from the left decides, a literal beating `{self}`. No match:
  denied to all but the owner.
- **The level `self` is met by no key in slice 1, the publisher included** (Decision B below). A
  `{self}` rule with another level (`read: view`) applies that level to every user's subtree, as written. For
  choosing a rule `{self}` matches any segment, so a `data/users/{self}` rule always governs its
  subtree; its `self` level is met only by a caller whose `self_id` equals that segment, or the owner.
  No key has a `self_id` yet. The rejected alternative, "`{self}` matches nothing for non-owners",
  hands the subtree to its parent rule and opens a private subtree to every viewer.

## Levels

`pagedb.held_level(conn, artifact_id, agent)`: the page's own agent (the write scope `update_page`
uses, `store._owned`) holds `admin`; an agent that may read the page (`_owned(as_reader=True)`, the
one read predicate `access.agent_reads_sql`) holds `view`; anything else is a missing page. Personal
keys and signed-in apps follow from the same scopes. Agents named as editors are a later step; this
function is the seam. `?as=view|interact` on every call can only lower the level.

## Store and batch (`pagedb`)

```python
MAX_DOC_BYTES = 256 * 1024; MAX_DOCS = 25_000; MAX_OPS = 50
MAX_BATCH_BYTES = 4 * 1024 * 1024; MAX_PAGE_BYTES = 64 * 1024 * 1024
SCAN_UNIT_MAX = 64 * 1024; JOURNAL_KEEP = 50_000
MAX_KEY_CHARS = 256; MAX_FIELD_CHARS = 1024; MAX_SCAN_TEXT = 4 * MAX_BATCH_BYTES; MAX_LIST_BYTES = 4 * 1024 * 1024
def held_level(conn, artifact_id, agent) -> str | None
def rules_in_force(conn, artifact_id) -> tuple[Rule, ...] | None
def check_ops(ops: list[dict]) -> list[Op]                 # pure
def prepare(db, agent, artifact_id, ops, as_) -> Prepared  # read only: 404 / 403 before any scan
def scan_writes(prepared, *, agent, artifact_id) -> None   # raises SecretInData(op, path, field, shapes)
def apply(db, conn | None, agent, artifact_id, ops, as_) -> dict
def get(db, agent, artifact_id, path, as_) -> dict | None
def list_or_query(db, agent, artifact_id, collection, as_, where, order, limit, cursor) -> dict
def info(db, agent, artifact_id) -> dict | None            # rules, docs, bytes, caller's level
```

- Paths: an even number of segments is a document, odd a collection. A body is a JSON object; NaN,
  Infinity, integers outside ±(2^53−1), nesting deeper than 32 and the key `__delete__` in stored data
  are refused.
- Ops: `set` replaces; `merge` deep-merges, creating if absent; `update` deep-merges and needs the
  document; `delete` removes. In merge and update `{"__delete__": true}` removes a field (in `set` it
  is a 422). Arrays replace whole. No two ops in a batch on one path.
- `if_version` is a compare-and-swap, and every op on an existing document needs it:
  - omitted or null: the document must not exist; an op on an existing one is a 409;
  - a number: the document must exist at exactly that version, else a 409 (also when it does not
    exist);
  - a `delete` of a missing document with no `if_version` is a no-op;
  - an `update` of a missing document with no `if_version` is a 404 `{op, path}`.

  Every version is checked before any write. A refusal refuses the whole call: 409
  `{op, path, current_version}`, `current_version` null when the caller may not read that path.
- `apply` locks the page row, re-resolves level and rules, checks versions, the 25,000-document cap
  and the page byte cap, writes documents and journal rows, prunes the journal, all in one
  transaction. It never touches `version`, `wall_tile` or `events`. `merge` and `update` on a path
  the caller may not read are a 403 (`prepare` and `apply` both), as a write the rules refuse is.
- Results: one per op, `{op, path, changed, deleted, version}`; the answer is `{results, seq}`,
  `seq` the journal position after the batch, null when nothing was written or when any op touches
  a path the caller may not read. For such a path the result says nothing of the document: `changed`
  true, `deleted` only whether the op was a `delete`, `version` null, whether or not it existed, and
  an identical `set` is written like any other (no identical-write shortcut). Size caps are judged on
  the new body alone there.
- A document the caller may not read answers exactly like one that does not exist and is left out of
  lists. A page with no declaration answers byte-identically to a missing page. A listing stops
  adding documents at `MAX_LIST_BYTES` of answer (always at least one) and returns the cursor after
  the last one kept.

## Queries (`dbquery`)

In Python over rows read in bounded chunks; SQL does only the collection match and paging by path.
(Postgres jsonb and SQLite `json_extract` disagree on type order and booleans; one evaluator behaves
the same on both.) Filters `[field, op, value]`, ops `== != < <= > >= in contains`, at most 10, a
dotted field for nested keys; comparisons only between the same JSON type, a missing field never
matches. One order key (`-` for descending) with the path as tie-break; type order null < bool <
number < string; a document without the order field is left out. The cursor is base64url of
`{after, q}`, `q` a hash of the query, so a cursor reused with another query is a 422. A filtered or
ordered query reads the whole collection, bounded by the caps.

## Secret scan

Every written document is scanned, from any writer. Each op becomes lines: `"__path__": <path>`, then
one line per leaf (a string, number, boolean or null; each field dotted, list items by index) as
`json.dumps({field: value}, ensure_ascii=False)` without its braces. `ensure_ascii=False` means the
scan reads the characters a reader sees, never `\uXXXX` escapes. Lines are packed into units whose
HTML-escaped text, joined by newlines, is at most `SCAN_UNIT_MAX`. A string leaf whose value passes
`SCAN_WINDOW` (56 KiB), or whose escaped line would reach `SCAN_UNIT_MAX`, is cut into overlapping
windows (8 KiB overlap at most a quarter of the window); each window is narrowed (by a quarter at a
time, to one character at the least) until its escaped line fits. Escaping each unit as HTML keeps
markup in data off the scan's exact-reading path (a test proves the text view unescapes), and each
escaped unit goes to `store._check_secrets(unit, "db", ...)`.

Units and lines are built lazily, one at a time, never as a whole list. Caps, all refused before the
slot is taken (`check_ops`, 422, unless noted): an object key at most
`MAX_KEY_CHARS` (256), a dotted field path at most `MAX_FIELD_CHARS` (1,024) characters, so one
key cannot be repeated on every line; and the text the scan would read, counted lazily with escaping,
at most `MAX_SCAN_TEXT` (16 MiB, 4 x `MAX_BATCH_BYTES`), else 413 `batch_too_large`. `MAX_LIST_BYTES`
(4 MiB) caps a listing, not the scan.

The batch holds one `scanslots.slot(size=total)`. A refusal names only the op and either a path
segment index or a leaf index (`{code: secret_in_data, op, in: "path"|"data", segment|leaf, shapes}`),
never text, since a key or a path segment can itself be the secret; logs carry only the op index and
shapes. The order in a batch is `check_ops` → `prepare` → `scan_writes` →
`idempotency.run(...)` with `apply`, which keeps the scan out of any transaction and SQLite's write
lock.

## Declaring

- `store.publish(..., db_rules=None)`, `store.patch(..., db_rules=KEEP)` (None removes the
  declaration). `_db_rules_arg` parses, caps at `RULES_JSON_MAX`, scans and normalises. The rules row
  is written in the version's transaction. A changed declaration on an identical body still mints a
  version (the rules are part of the page). `duplicate` copies the rules as version 1 of the copy,
  not the data.
- API: `PublishBody.db`, `PatchBody.db` (omitted keeps, `{}` defaults, null removes; `db` with `edits`
  is a 422). The answer echoes `db` when sent, so a client can tell an older server that dropped it.
- Removing a declaration keeps the data, unreachable, until the database is declared again or the
  page is destroyed (Decision E).

## Routes, tools, commands

- `GET /api/v1/pages/{id}/db` (info), `GET /api/v1/pages/{id}/db/{doc_path:path}` (a document or a
  collection, with `where`, `order`, `limit`, `cursor`), `POST /api/v1/pages/{id}/db/batch` (with
  `Idempotency-Key`); both words; `as` on each. Errors (`api._db_error`), none carrying a document's
  text: 404 "no such page" for a missing page, one with no declaration or one the caller cannot
  read; 403 `{op, path}` for a write the rules refuse (and `merge`/`update` on an unreadable path);
  409 `{op, path, current_version}`; 404 `{op, path}` for an `update` of a missing document; 413
  `{code, detail, op, path}` for `doc_too_large`, `batch_too_large`, `too_many_docs`, `page_full`;
  422 for a secret (above), bad ops `{op, path, detail}` and a bad query `{detail}`.
- MCP: `db` on `publish_page` and `update_page`; `db_get`, `db_list`, `db_query` (read-only),
  `db_write` (write scope). Each document's `data` goes back as one JSON-encoded string inside the
  fence, labelled with `updated_by`, so document keys never pass unfenced.
- CLI: `ream db get|list|query|batch|set`, each with `--as` and `--idempotency-key`; `query` takes
  repeatable `--where FIELD OP JSON` and `--order`; `batch --ops FILE|-`; `set --data FILE|-
  [--if-version N] [--merge]`. Data another agent wrote is printed fenced, `--raw` for scripts
  (Decision C). `ream publish --db FILE|JSON` fails closed ("database NOT declared") when the answer
  does not echo `db`. `CLIENT_LEVEL` and `MIN_CLIENT_LEVEL` go to 20, with a news entry.

## Office decisions (21 Dec 2026, reversible, the office's own)

- **A.** Total caps: 64 MiB of documents a page, 4 MiB a batch (the 12 MiB request cap already rules
  out 50 × 256 KiB). Undo: raise the constants.
- **B.** The level `self` is met by no key in slice 1. Undo: give keys a `self_id`.
- **C.** `ream db` prints another agent's data fenced, `--raw` to turn it off.
- **D.** The built-in scan only on data writes in slice 1; plug-in scanners later, if asked.
- **E.** Removing a declaration keeps the data unreachable; destroying the page deletes it.

## Known limits

- A path writable but not readable (`read: admin, write: view`) shows only whether a document exists
  (409 against 200), never its size or version. `merge` and `update` there are a 403 (they depend on
  the old body, so their size refusals would measure it); `set` and `delete` stay allowed, their
  results carry `version: null`, and a batch that touches such a path answers `seq: null`.
- A filtered or ordered query reads the whole collection, so a filter is capped: at most 10, an `in`
  list of at most 30 values, a value of at most 4,096 characters as JSON.
- `{self}` is a wildcard when choosing the governing rule, so a deeper `{self}/x` rule at `view` governs
  `secret/x` under a shallower `secret` rule at `admin`. claude.ai's matching here is not verified;
  an author keeps private subtrees under a literal prefix.
- Path segments `.` and `..` are refused, since clients remove them from addresses.
- An old client drops `db` silently; the echo and the client failing closed cover it.

## Registries a change here must update

`tests/test_scan_call_sites.py` `SITES` (`pagedb.scan_writes`, `store._db_rules_arg`);
`tests/test_page_readers_api.py` `ROUTES` (the three routes, kept out of `READER_OK`);
`rename._PLAIN` (`page_doc.updated_by`); `tests/test_migrate.py` seeds; `docs/mcp.md`'s tool list.
No change: `events.KINDS`, `WATCHED_KINDS`, `packing`, `walltile`, `frame_pass`, the gate's route list
(`/api/v1/` is open), the owner-id sites.

## Build order (each lands alone)

1. `dbrules`, `dbquery` and their tests; this spec; the decisions entry; the AGENTS.md row.
2. Schema: `schema.sql`, step 46, migration and migrate tests, `_PLAIN`.
3. The declaration (store, api, MCP `db` argument) and its scan site.
4. `pagedb` and its scan site.
5. The routes and `ROUTES`.
6. The MCP tools and `docs/mcp.md`.
7. The CLI, client level 20, news, onboarding text.

Steps 3–5 touch secret-scan code: a `ci/` branch first.
