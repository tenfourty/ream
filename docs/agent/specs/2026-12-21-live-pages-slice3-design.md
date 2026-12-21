# Live pages, slice 3: readers write from the page, and the page's agent hears of it

Tracker: runcove-5t3oj.211.4 (epic runcove-5t3oj.211). Builds on slice 1
(`2026-12-21-live-pages-design.md`) and slice 2 (`2026-12-21-live-pages-slice2-design.md`). The
owner's answers are in `docs/decisions.md`, "Live pages".

## What it does

A signed-in person reading a page that declares a database can `set`, `update`, `delete` and `add`
documents from the page's runtime, wherever the page's rules allow. The reader sees their own writes
at once. Each write is capped and scanned, stored as written by that person through the page, and
the page's agent hears of it.

## 1. Write authority: the gallery relays, the frame holds nothing

**Decision.** The frame never holds anything that can write.

- The shim posts each batch to its parent: `{type: "artifact-db-write", id, ops, key}`, targetOrigin
  `C.g`.
- The gallery page's script accepts it only when all three hold: `event.source ===
  iframe.contentWindow`, `event.origin === contentOrigin`, and the iframe carries `data-runtime="1"`.
  These are the same checks renewal makes.
- It forwards the batch to `POST /a/{id}/db/batch` on the gallery origin (credentials
  `same-origin`), then posts `{type: "artifact-db-result", id, status, body}` back to that frame
  alone.
- The route authenticates by the gallery session, or by the proxy when sign-in is off. It ignores
  `Authorization`, so the view token can never write.

### Threat model

| Threat | Outcome |
|---|---|
| A malicious page agent (its script runs in the frame) | It writes as the viewer only while the gallery tab is open, only on this page, and only where the rules allow at the viewer's runtime level. The owner's runtime level is capped at `admin` (decision B), so page code can write nothing the agent could not already write, except the viewer's own `{self}` subtree. Stored as `person:<id>` ("page code in that person's session"), always fenced, never presented as the person's answer. *Give the agent the action, never the disguise.* |
| A leaked or lifted view token (page script, XSS through another reader's data, an extension) | It reads for 12 h at most, as in slice 2, and can never write: the write route takes no bearer token. |
| CSRF from another origin (another page's content origin, or any site) | Blocked on three counts: it needs the host-only `__Host-ream_session` cookie, an `Origin` equal to the gallery origin (`_same_origin_write`), and `Content-Type: application/json` (a cross-origin call is preflighted and refused). SameSite is not relied on, since a content domain may share a site with the gallery. Another frame or a popup cannot use this page's relay, because the source check compares against this iframe's window. The frame's CSP (`connect-src 'self'`, `form-action 'none'`) also blocks a direct call. |
| XSS on the gallery origin | Out of scope: it already holds everything. |

### Rejected

- **A short-lived write token.** It is still a bearer token in page script: XSS planted in reader
  data could lift the owner's token through a popup and write as the owner off the page until it
  expires. It would also be a second token kind to revoke.
- **A fresh pass per write.** The same gallery round trip plus a spend on the content origin, and the
  pass is visible to page script.
- **Levels on the token.** That decides who may write, not how the authority is held. A level minted
  at view time also goes stale when the rules change.

Cost: writes need the gallery page around the frame. A content origin opened on its own reads but
cannot write. Contributor links (slice 5) reuse the relay, with the link's own page as the parent.

## 2. Route and payload

`POST /a/{id}/db/batch` (gallery app, gated). Body `{ops}`, header `Idempotency-Key` (the shim always
sends one). The route runs these steps in order:

1. `people.CURRENT` and `_same_origin_write`. A `Content-Length` over 128 KiB is a 413, unread.
2. `access.require_page_read`. A missing page, an unreadable one and one with no declaration all get
   the same 404.
3. The level: the owner holds `admin` (capped from `owner`); another signed-in reader holds
   `interact` (decision H). The caller is `Caller(level, self_id=person.id)`.
4. `pagedb.check_ops(ops, limits=READER)`.
5. `viewlimits.take_write(person, page, bytes)`.
6. `pagedb.prepare_at`, then `scan_writes`.
7. `idempotency.run(db, agent=f"person:{id}", route=f"gallery-db-batch:{page}", ...)` around
   `pagedb.apply_at(..., writer=f"person:{id}")`.

`pagedb` gains a `Limits` value. `AGENT` keeps slice 1's numbers. `READER` is:

| Limit | Value |
|---|---|
| `doc_bytes` | 16 KiB, judged on the document after the merge, so a reader cannot grow an agent's large document |
| `max_ops` | 20 |
| `batch_bytes` | 64 KiB |
| Page cap | 48 MiB of the 64 MiB and 20,000 of the 25,000 documents. The agent keeps 16 MiB and 5,000 documents of headroom that readers cannot take. |

`apply_at` and `prepare_at` take `(rules, caller)` from the caller, as slice 2's `get_at` does.
`apply_at` re-resolves the person's level under the page lock through a function it is passed. The
existing `apply` keeps its signature and wraps them for agents.

`viewlimits` limits writes in-process, keyed by a hash of person and page:

- `WRITES_PER_MINUTE = 30` batches and `WRITE_BYTES_PER_MINUTE = 256 KiB`, per (person, page);
- `WRITES_PER_PERSON_MINUTE = 120`, per person;
- over a limit: 429 `resource_exhausted` with `Retry-After`.

The success answer is 200 with `{results: [{op, path, changed, deleted, version}], seq}`, slice 1's
shape. The shim moves its pending ops into its confirmed cache at these versions.

Errors are JSON `{code, op?, path?, current_version?, reason?}`, never with text:

| Status | When |
|---|---|
| 403 | the rules refuse the write |
| 409 | a stale version |
| 404 `{op, path}` | an update of a missing document |
| 413 | the size codes |
| 422 | `secret_in_data` (with slice 1's indices), and bad ops |
| 401 | the session has ended |
| 503 | the scan is busy |

## 3. Who the writer is

- **`page_doc.updated_by` = `person:<id>`** (later `link:<id>`). It says what it is in every listing.
  It never matches `keys.AGENT_NAME`, so every existing reader (MCP's `_agent_name`, the CLI fence,
  `rename._PLAIN`) treats it as not an agent. A person has no data write path except the runtime, so
  the prefix always means "through the page".
- **Journal:** add `page_doc_change.by text` (null on older rows). It holds the same text for a
  person's write, and the agent's name for an agent's write.
- **`change-owner`** rewrites `person:<old>` in both columns, and deletes `idempotency` rows whose
  agent starts with `person:`.
- **Readers** never see `updated_by` or `by`. The `/_db/*` answers stay as they are.
- **MCP:** `Fences.writer` labels a `person:` writer as "page code, signed in as <id>", fenced. It is
  never `OWNER`, the owner's own writes included: page code wrote them, not him. Answers add a
  derived `updated_by_kind`: `agent`, `person` or `link`.
- **CLI:** `ream db` already fences any writer other than the calling agent, so it is fail-safe. `by`
  is printed only after a regex check.
- **`{self}`:** a person's caller has `self_id = person.id`, for writes and for slice 2's token reads
  alike, so `data/users/{self}` with `read: self, write: self` works and `user.id()` matches it.
  Agents still have no `self_id`: slice 1's decision B stands for keys. A later non-person `self_id`
  must contain a character that person ids cannot (`link.<id>`), so it can never meet a person's
  subtree.

## 4. Events

### `page_data_changed`

- It is in `events.KINDS` and the **default feed**, not in `WATCHED_KINDS`: reader input on the
  agent's own page, like `comment_added`, so it wakes `ream wait`. Only a page that declared a
  database gets it.
- One event per batch, appended in `apply_at`'s transaction and fired after commit.
- Fields: `agent` is the page's agent; `actor` is `person:<id>`; `ref_id` is the batch's `seq`;
  `summary` is "<name> changed N documents" plus the page title; `note` is empty. Sinks get
  `Event.data = {seq, count, by}`.
- **No time coalescing.** Events are append-only and there is no timer, so a leading-edge window would
  leave the tail of a burst unannounced for good. The batch is the unit, and the write limits bound
  the volume.
- **No path and no body in the event**, a departure from the work item, which put the path in. The
  reasons:
  - the feed is printed unfenced, and both are text the reader chose (a prompt-injection channel);
  - a body can run to 16 KiB per document;
  - the rules can change between the write and the read.

  The agent follows up with `GET /db/changes?since=` (section 6), where paths come back fenced and
  filtered by its level.
- Paths the page's agent cannot read (`read: owner`) are filtered out. If none are left, there is no
  event.

### `watched_data_changed`

- Reserved in the watching design. It joins `WATCHED_KINDS` and `fan_out`'s allowed kinds, with a
  new `page_watch.data_notified_at` on the existing 10-minute `WINDOW` claim.
- Sent only to a watcher that may read at least one written path at `view`. Same `actor` and
  `ref_id` as `page_data_changed`.

### Agent writes

**Agent writes notify no one,** neither the agent itself nor watchers. This keeps slice 1's promise
that dashboards fed by an agent can write continuously.

## 5. The shim

```js
const db = await runtime.use("db");
db.doc(p).set(data, {merge}) ; db.doc(p).update(data) ; db.doc(p).delete()
db.collection(c).add(data)        // id: 20 chars [A-Za-z0-9] from crypto.getRandomValues; a set that must not exist
db.collection(c).doc()            // a new auto-id ref
db.batch().set/update/delete(...).commit()   // all or nothing, at most 20 ops
db.deleteField()                  // {"__delete__": true} in merge/update
```

**Sending.**

- Each call returns a Promise and sends one batch.
- Batches go **one at a time per page**, from a queue of up to 32; past that, `resource_exhausted`.
- `if_version` is filled at send time from the confirmed cache, so a write follows the result of the
  one before it. A path with nothing cached is read first through `/_db/doc`.

**The local view.** It is the confirmed cache plus the pending batches, in order.

- Document listeners fire at once with `metadata.hasPendingWrites: true`.
- Query listeners are patched locally through a JS copy of `dbquery`'s filter and order, then
  refetched as in slice 2.
- A live change at or below a cached version is ignored.

**Failures.**

- A failure drops its own batch, refires the listeners and refetches the paths it named.
- A timeout (15 s) retries once with the same key, then rejects with `unavailable`. A write that
  landed anyway arrives through `/_db/live`.

**`canEdit()` and `can("data.write")`** return `write`, from `POST /_db/token` and `C.user.write`:
whether any rule's write is met by this caller.

**Error codes.** Every error carries `.code`, plus `.op`, `.path` and `.reason` where they apply,
never text.

| Code | Meaning |
|---|---|
| `invalid_argument` | `.reason` is `level` (a 403, the work item's code), `secret`, `too_large` or `ops` |
| `aborted` | a 409, with `.currentVersion` |
| `not_found` | an update of a missing document |
| `resource_exhausted` | a 429 or a full page; surfaced, never retried by the shim |
| `unavailable` | the timeout retry also failed |
| `revoked` | a 401, or a 404 for the page |

`RUNTIME_MAX_BYTES` goes from 6,500 to 12,000.

## 6. The agent's side

Already in place: `/db/batch`, `db_write`, `ream db`. Added in this slice:

- `GET /api/v1/pages/{id}/db/changes?since=SEQ&limit=` (both words, `as`). It answers `{changes:
  [{seq, path, version, deleted, by}], seq, reset}`, built on slice 2's `changes_since` and filtered
  by the caller's level. `by` goes only to the page's own agent; others get null.
- The MCP `db_changes` tool (read scope; paths fenced, labelled by `by`).
- `ream db changes PAGE --since N`.
- `updated_by_kind` on document answers.

There is no agent route to write as a person, and there will be none.

`CLIENT_LEVEL` and `MIN_CLIENT_LEVEL` go to 21, with a news entry and a paragraph in agents.txt and
skill.md.

## 7. Out of slice 3

- **Slice 4, share links:** they read at view and never write (decision I).
- **Slice 5, contributor links:** they write at interact as `link:<id>`, through the same relay from
  the link's page.
- **Data sets** (`datasets/<name>`).
- `self_id` for keys, named editors, transactions that read, plug-in scanners, offline writes.

## Office decisions (reversible)

- **A.** Writes go through the gallery relay. There is no write token.
- **B.** The owner's runtime writes at `admin`, not `owner`.
- **C.** A person's writes are stored as `person:<id>`, and the journal gets `by`.
- **D.** `page_data_changed`: one per batch, in the default feed, with no path or body.
- **E.** Agent writes notify no one.
- **F.** The reader caps and limits in section 2.
- **G.** `{self}` is met by a person's own id, for reads and writes.
- **H.** Signed-in readers other than the owner hold `interact`, the level of a contributor link,
  which they outrank. They write wherever a rule says `write: interact` or `write: view`, and read
  `read: interact` paths. On the homelab only the owner signs in, so this is inert here until people
  sign in on another install. Undo: change the level `gate_level` gives a non-owner person; nothing
  stored depends on it.
- **I.** A share link never writes, whatever the rules say. Writing needs a sign-in or a contributor
  link. This is the plain reading of the owner's answers B (a share link shows the data live, at view
  level) and C (writing goes through a separate contributor link). Undo: let a share link's caller
  meet `write: view`.

## Build order

Each step lands alone, with its docs and the AGENTS.md row in the same change.

1. **`pagedb`.** `Limits`, `prepare_at`, `apply_at(writer=)`, `Caller.self_id` threaded through;
   schema `page_doc_change.by` and `page_watch.data_notified_at` (end of `schema.sql`, SQLite step
   49); `change-owner`. Tests: `tests/test_pagedb.py`, new `tests/test_pagedb_reader.py`,
   `tests/test_pagedb_migration.py`, `tests/test_migrate.py`. On a `ci/` branch first (scan code).
2. **Events.** `page_data_changed` and `watched_data_changed`, `fan_out`, the path filter. Tests: new
   `tests/test_page_data_events.py`, `tests/test_watch.py`, `tests/test_watch_events_opt_in.py`.
3. **The route.** `POST /a/{id}/db/batch`, `viewlimits.take_write`, the scan site. Tests: new
   `tests/test_gallery_db_write.py`, `tests/test_gallery_person_read.py`,
   `tests/test_gate_covers_every_route.py`, `tests/test_owner_id_sites.py`,
   `tests/test_scan_call_sites.py`. On a `ci/` branch first.
4. **The agent's side.** `/db/changes`, `db_changes`, `ream db changes`, the MCP labels, client level
   21. Tests: `tests/test_pagedb_api.py`, `tests/test_mcp_db.py`, `tests/test_db_cli.py`.
5. **The shim and the relay.** `RUNTIME_JS` writes, the pending layer, the evaluator, the gallery
   listener, `write` on the token answer, `self_id` in token reads. Tests: new
   `tests/test_runtime_write_browser.py` (in `browser-shards.sh`), with a case checking the JS
   evaluator agrees with `dbquery`; the runtime size test.

## Known limits

- **Silent writes.** Page code can write as the viewer, with no click, while the page is open, within
  the rules, the level and the caps. The label "page code, signed in as" is the guard, not a gesture.
- **Careless pages.** A page that renders reader data as HTML lets one reader's script run in
  another's frame. That script can write as that viewer while the tab is open (`admin` at most for
  the owner), and use their 12 h token for reads, which now covers their own `{self}` subtree.
- **Per-process limits.** Revisit with a second replica.
- **Watchers** may miss the tail of a burst inside the 10-minute window, as with
  `watched_page_changed`.
- **No per-person quota.** Readers can fill 48 MiB of a page, and the agent can delete.
- **Write-only paths.** One can be created once by `set`, and then answers 409 (as in slice 1).
- **Optimistic queries** can briefly disagree with the server until the refetch.
- **Last writer only.** `updated_by` names only the last writer; the journal keeps each change's
  writer for 50,000 rows.
