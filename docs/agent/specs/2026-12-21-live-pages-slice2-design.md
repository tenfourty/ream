# Live pages, slice 2: a page in the gallery reads its database and redraws live

Tracker: runcove-5t3oj.211.3. Builds on slice 1 (`docs/agent/specs/2026-12-21-live-pages-design.md`:
`pagedb`, `dbrules`, `dbquery`, the `page_doc_change` journal). The owner's answers of 21 Dec 2026
(`docs/decisions.md`, "Live pages") fix the global's name: `window.runtime`, with claude.ai's `use()`
shape. No writes from the page in this slice (slice 3), no share links (slice 4).

## What it does

A page that declares a database, opened live in the gallery, gets a runtime in its shim:
`runtime.use("db")` reads documents and queries and calls `onSnapshot` listeners as the data changes,
with no reload and no new page version. The "newer version" offer still covers layout versions only.
Everything is filtered on the server by the rules in force, for the person viewing.

## Levels in the gallery

The owner reading their gallery holds `owner`. Another signed-in person who may read the page
(`access.person_may_read`) holds `view`. Nobody else gets a token. The rules in force are the live
version's (`pagedb.rules_in_force`).

## The view token (`src/ream/viewtoken.py`, table `view_token`)

```
view_token(token_sha256 text primary key, artifact_id text not null references artifact(id) on delete cascade,
           person text not null, level text not null, expires_at timestamptz not null,
           created_at timestamptz not null, revoked_at timestamptz)
index view_token_person on view_token (person)
```

- A random 32-byte token, stored only as its sha256 (the shape of `frame_pass.py`), 12 hours at most.
  Minted only when the content origin spends a **live** frame pass (`version is None` and
  `changes_from is None`: a changes view is not live for this purpose) with a person, for a page with
  a database the person may read. Expired rows are swept as `frame_pass.mint` does.
- `check(db, token, artifact_id)` runs on **every** `/_db/*` call: the row by hash and page, expiry,
  revocation, then the level worked out again (owner check; `person_may_read` for `view`; page not
  binned) and the rules read fresh, with their version (`Viewer.rules_version`, read first on the same
  connection: a declaration changing between the two reads can only give an old version with new rules,
  which the next comparison turns into one spurious reset, never a missed one). Losing read, binning the page or removing the declaration stops the
  token at its next call.
- **Every failure is one answer**: 401 `{"code": "token_invalid"}`, byte-identical whether the token
  is unknown, for another page, expired, revoked, the reader lost read, or the declaration is gone.
- Renewal reuses the frame pass: on 401 the shim posts `{type: "artifact-view-renew"}` to the gallery
  (origin-checked both ways), the gallery answers `{type: "artifact-view-pass", pass}` with a fresh
  live pass, and the shim spends it at `POST /_db/token`. Spending a pass on the content origin stays
  the only way a token is made.
- Sign-out ends the session first (found by its row whatever its expiry), then records
  `person.signed_out_at`, later on the same clock than any pass minted before the session's delete,
  then spends the person's passes and revokes their tokens. The checks are inclusive (`>=`). `frame_pass.mint` (given the request's
  session) refuses inside its own transaction when that session has ended; `frame_pass.spend` refuses in
  its own statement a pass minted before the sign-out; `viewtoken.mint_from_pass` refuses likewise
  under the person's row lock. So no pass or token survives a sign-out that lands mid-request.
- Renewal is limited: the gallery answers `artifact-view-renew` only for a frame the server marked
  `data-runtime="1"` (the live page: no older version, no round or `?marks=`), one at a time and 3 a
  minute; `POST /a/{id}/view-pass` is 404 for a page with no database and 429 past 6 a minute per
  (person, page).
- Sign-out revokes the person's tokens (`viewtoken.revoke_person`). `change-owner` deletes all
  `view_token` rows (short-lived; moving them could make someone the owner).
- The token travels in `Authorization: Bearer`, never in a URL.

Decision 6 (office, 21 Dec): `use("user").id()` is the person id, and is given only on a page that
declares a database (and the person may read it); elsewhere `use("user")` resolves null.

Decision 1 (office, 21 Dec): a stored token, not a signed one: one row, revocable by person and later
by link (slice 4's "withdrawing stops at once" needs a lookup anyway), no key to rotate.

## Reads by level (`pagedb`)

Refactor with no change for agents: `gate_level(conn, artifact_id, held, as_)`, `get_at`,
`query_at`; `get` and `list_or_query` become `held_level` then the `_at` functions. New:

- `snapshot_cursor(conn, artifact_id, rules, caller)`: reads the journal head **before** the
  documents are read, and answers the newest **visible** journal seq at or below it, scanning down
  from the head in chunks and stopping at the first visible row. No visible journal row: the newest
  visible document older than the retained journal, else 0. It is a function of what the caller may
  read only (never `min(seq) - 1`, which would show how far hidden writes moved the journal).
- `changes_since(conn, artifact_id, rules, caller, cursor, *, scanned_from=None, gap_from=None,
  max_rows=None, max_bytes=None) -> Changes(items, cursor, scanned_to, reset, gap_to)` (the two limits
  default to the module's `CHANGES_MAX_ROWS` = 5000 and 1 MiB, read at call time; `gap_to` is how far
  the pruned-gap check has looked, passed back as `gap_from` so a hold checks it once): `reset` is decided from what the
  caller may **read** and the journal's oldest retained seq (Decision 2; the one thing a hidden write
  moves, see Known limits): when rows were pruned past the
  cursor (`min(seq) > cursor + 1`) AND a document the caller may read still stands with a version in
  that pruned span (`page_doc.version` is the seq of its last write, so its change is gone from the
  journal). Pruning that took only hidden or since-overwritten rows is no reset, and a cursor above
  the newest visible change (the head included) answers exactly as any quiet cursor, until a visible
  change exists; otherwise journal rows above
  `max(cursor, scanned_from)` in seq order, kept only where the caller may read the path, merged per
  path to the newest, joined to the current `page_doc` rows. Each item `{path, exists, version,
  data?, updated_at?, updated_by?}` (a delete carries its journal seq as version). At least one item,
  stops at `max_bytes`. **The answer's `cursor` is the seq of the last visible row included, never
  `scanned_to`** (Decision 2: the cursor never moves for a write the viewer may not read).

## Content-origin routes (`src/ream/content.py`)

On the page's own content host, which the frame's sandbox (`allow-same-origin`) and CSP
`connect-src 'self'` (live pages only) already allow:

| Route | Answers |
|---|---|
| `GET /_db/doc?path=` | `{exists, path, version, data?, cursor, rv}` |
| `GET /_db/query?c=&where=<json>&order=&limit=` | `{items, cursor, rv}`, first page only, `limit` at most 100 |
| `POST /_db/token` with `{pass}` | `{token, expires_in, level}` |
| `GET /_db/live?cursor=&wait=25&rv=` | `{changes, cursor}` or `{reset: true, rv}` |

- `/_db/live` is `async def`: it checks the token in the thread pool, takes the person's one hold on
  the page and a process slot, then every 0.5 s `await asyncio.sleep(0.5)`, checks `events.shutting_down()` and
  `request.is_disconnected()`, and runs `changes_since` in the thread pool (carrying `scanned_to`
  within the hold). It answers only on a visible change, on `reset`, when the rules version in force
  differs from the baseline (answered as `reset`), or at the deadline with the **same** cursor and no
  changes. **The baseline is `Viewer.rules_version` from the token check that filters the read**,
  whether or not the client sent `rv`; a sent `rv` that differs answers `reset` at once. The `reset`
  answer is `{reset: true, rv}` and `/_db/doc` and `/_db/query` carry `rv` too, all the rules version in
  force, so the shim renews its `rv` from any of them and the next `/_db/live` holds normally.
  **Before any non-empty `changes` or a `reset` is returned the token is checked again** and what is
  returned is worked out with the fresh level and rules: a revoked token, a reader who lost read, a
  binned page or a removed declaration gets the 401 instead (deadline and empty answers need no
  re-check).
  Decision 5: an async hold, up to 256 per process; past that it answers at once (polling), as the
  gallery's own hold does past its cap.
- Errors: `BadOps`/`QueryError` 400 `invalid_argument`; over a limit 429 `resource_exhausted` with
  `Retry-After`; busy 503 `unavailable`; a bad token 401 `token_invalid`.

## Limits (`src/ream/viewlimits.py`, in-process, like `ratelimit.py`)

`CALLS_PER_MINUTE = 240` per (person, page) (reads, renewals, one per hold opened), each (person, page)
its own budget; up to `MAX_HOLDS_PER_PAGE = 4` held reads per (person, page) (a second window or tab),
the fifth gets 429; `MAX_HOLDS_PER_PERSON = 16` held reads across pages; `MAX_LIVE_HOLDS = 256` per process. The key is
a hash of person and page, never the token, so minting tokens buys nothing. Per process, as `ratelimit` already accepts; revisit with a
second replica.

## The runtime shim

`runtime_shim(cfg)`: a `<script>` with the config from `_script_json`, then a constant runtime of at
most about 6.5 KB. `cfg = {t?, exp?, rv?, user: {id, owner}}`; `t` only when a token was minted.

- `window.claude` stays the null stub it is today.
- `runtime.use("db")` resolves null without `t`, else `{doc, collection}`; documents and queries carry
  `get`, `where`, `orderBy`, `limit`, `onSnapshot` (returning an unsubscribe). Snapshots carry
  `exists`, `data()`, `metadata: {fromCache, hasPendingWrites: false}`. Errors are `Error`s with a
  `.code` (`invalid_argument`, `resource_exhausted`, `unavailable`, `revoked`).
- One held read per page. The shim refuses a 65th subscription with `resource_exhausted`
  (Decision 3: the server returns every visible change; the shim keeps the subscription count).
- A document listener takes its new body from the live answer; a query listener refetches its
  collection through `/_db/query`, debounced 300 ms (the query evaluator is not copied into JS).
  Changes apply only when their version is newer than the one held, so a repeat is harmless. `reset`
  refetches everything.
- Hidden tab: the held read is aborted; visible again: reopened from the last cursor.
- 401: renewal as above; if it fails, every listener gets `revoked`.
- `use("user")`: `id()` (the person id, Decision 6), `isOwner()`, `canEdit()` and
  `can("data.write")`, the last two false until page writes ship (Decision 4).
- `INERT_SHIM` (older versions, the changes view, share links) adds `window.runtime = {use: async
  () => null}`.

## Known limits

- `page_doc.version` equals the journal seq, so visible versions show the page-wide write count
  (accepted in slice 1). A `reset` implies a visible change older than the retained journal (more
  than 50,000 writes since), never a hidden one on its own: reset still depends on the journal's oldest retained seq, which hidden writes move, so it can reveal one bit per visible change at the 50,000-write horizon (the same class as the page-wide version count, accepted).
- A delete pruned from the journal leaves no trace, so a viewer away for more than `JOURNAL_KEEP`
  writes is not told of a document deleted in that gap unless another visible change in the span forces
  a `reset` (it clears at its next reload or renewal). Knowing it would need a per-path tombstone that
  outlives pruning; not built.
- A page script can leak what it reads, and `use("user").id()`, through a popup (the frame keeps
  `allow-popups-to-escape-sandbox`): the same class as any page content.
- Each new hold rescans hidden rows past the cursor, bounded by `JOURNAL_KEEP` and `max_rows`; within
  a hold the scan position and the gap check are carried (`scanned_from`, `gap_from`), and the
  re-poll before an answer starts from the same position as the poll that found the items, so more
  than `max_rows` hidden rows never stalls a hold.
- `snapshot_cursor` costs more the more hidden rows lie above the newest visible one (it scans down
  from the head in chunks); the pruned-gap read and its fallback use the `page_doc (artifact_id,
  version)` index.
- On a 429 from `/_db/live` the shim backs off by `Retry-After` and retries; it never surfaces the
  429 as an error to listeners.
- A page's own script can read its view token (it is in the inline script text; it can also wrap
  `fetch`) and use it off the page, by `Authorization: Bearer`, for up to 12 hours, at the viewer's
  level (read only today). Slice 3 must weigh this before any write ships: a token a page can lift
  must not carry write.
- Each visible tab costs two indexed `max(seq)` looks a second; hidden tabs cost nothing.

## Registries

Schema: end of `schema.sql` and SQLite step 47; `tests/test_migrate.py` seeds; `migrate.py` as it treats
`frame_pass`. `tests/test_owner_id_sites.py` (the owner comparison in `viewtoken`: the request's
person). `owner.py` `change-owner` deletes `view_token`. Content routes in whichever test lists them,
and the gate list if the gallery gains `POST /a/{id}/view-pass` (then also
`tests/test_gallery_person_read.py`, "read"). The browser test in `.forgejo/scripts/browser-shards.sh`.
No scan sites (no writes). Docs: the AGENTS.md row, page-author text in `agents.txt` and `skill.md`,
a news entry.

## Build order (each lands alone; steps 2-5 through a `ci/` branch)

1. This spec; the `pagedb` refactor, `snapshot_cursor`, `changes_since`, their tests.
2. `view_token` schema, `viewtoken.py`, `change-owner`, migrate.
3. `viewlimits.py` and `/_db/doc`, `/_db/query`, `/_db/token` (unreachable until a token is minted).
4. `/_db/live`.
5. `runtime_shim`, the mint in `_serve`, the `INERT_SHIM` stub, the browser test.
6. Gallery renewal (`artifact-view-renew`, plus `view-pass` if the existing renewal cannot hand back a
   bare pass), sign-out revocation, docs and news.

Deep review: the token mint and its check on every call; the live read's filtering (the cursor never
past hidden rows, nothing on a hidden write, reset rules, head read before documents on Postgres).
