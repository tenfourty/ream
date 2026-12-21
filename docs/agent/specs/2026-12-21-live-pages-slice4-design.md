# Live pages, slice 4: share links that follow live, and contributor links that write

Tracker: runcove-5t3oj.211.5 (epic runcove-5t3oj.211). Builds on slices 1-3
(`2026-12-21-live-pages-*design.md`). The owner's answers B (a) and C (a) are in `docs/decisions.md`,
"Live pages". This slice also covers what slice 3 called slice 5 (contributor links).

## What it does

A room screen opens a link to a page that declares a database:

- With a share link, the board redraws as data changes, reading only what the rules give `view`.
- With a contributor link, the room can also write at `interact` wherever the rules allow. For
  example, a ✕ that sets `hidden: true` on a question under `questions: {read: view, write:
  interact}`.

Withdrawing either link stops its reads, live reads and writes at their next check.

## 1. Where a link's page lives

**Decision: a parent page on its own host.**

`REAM_LINK_HOST` (also `ARTIFACTS_LINK_HOST`) names the host. Start-up refuses a value equal to:

- the gallery host, `REAM_API_HOST` or `REAM_FORMER_HOST`;
- the content host itself;
- a page origin (`hosts.artifact_id`).

When it is unset, nothing changes: share links serve today's inert copy, and contributor links cannot
be minted (409 `link_host_unset`).

A link's address is `https://<link host>/l/<page id>#<token>`. A new app, `src/ream/linkview.py`,
holds no other app (as `internal_port.py` does). `hosts.is_link` and the router send the host to it:

| Route | Does |
|---|---|
| `GET /l/{id}` | A constant page, with script only from `/l.js`. Policy `default-src 'none'; script-src 'self'; connect-src 'self'; frame-src https://<id>.<content host>; frame-ancestors 'none'`, plus `Referrer-Policy: no-referrer`, `noindex`, `no-store`. It holds no secret. |
| `POST /l/{id}/pass` | Takes header `X-Ream-Link: <token>`. Answers `{frame, level}`, where `frame` is `<page origin>/p/<pass>/`. |
| `POST /l/{id}/db/batch` | Contributor links only (section 4). |

What `/l.js` does:

1. Reads `location.hash`, then clears it with `history.replaceState`.
2. Asks for a pass.
3. Creates the iframe itself, so a reload never restores a spent frame address. The iframe has the
   gallery frame's sandbox without top navigation, plus `referrerpolicy="no-referrer"`.
4. Answers `artifact-view-renew` and `artifact-db-write`, with the gallery's three checks: source,
   origin and `data-runtime`.
5. For a share link, answers writes 403 locally, so slice 3's decision I holds.

On the page origin:

- `/s/<token>/` answers a 303 to the link address when the link host is set and the page declares a
  database. Otherwise it serves the inert copy as before.
- `_serve` takes a link pass:
  - `frame-ancestors` is the link origin only;
  - no viewer report, page theme, comments or questions;
  - `cfg.g` is the link origin, and `cfg.user` is `{id: null, owner: false, write}`;
  - the token comes from `viewtoken.mint_from_link_pass` only, never `mint_from_pass`, and that
    call asks `links.level_now` again, so a link withdrawn while its pass sat unspent (up to 120 s)
    serves the expired page;
  - with the link host unset (`settings.link_host`, read through `envnames` as
    `REAM_LINK_HOST`/`ARTIFACTS_LINK_HOST`, no start-up checks until step 3) a link pass is refused
    with the expired page.
- `expired_page` takes the parent origin; a link view's gets the link origin, and no link to the gallery.
- `write` is True for a contributor (`interact`) link when `dbrules.may_write_somewhere(rules,
  Caller("interact", self_id=None))`, False for a share link; `POST /_db/token` answers the same value.

Rejected:

- **Runtime in `/s/` directly.** Page script reads `location`, so a contributor link could be replayed
  off the page until it is withdrawn.
- **The gallery origin.** It sits behind sign-in and the proxy.
- **The API host.** It serves agents only, by design (`hosts.py`).
- **A sandbox without `allow-same-origin` on the page origin.** It breaks `connect-src 'self'`,
  same-origin resources and storage.

## 2. Tokens for a reader with no person

- **Passes.** `frame_pass` gains `link_ref`: `share:<sha256 of token>` or `link:<id>`.
  `mint(link_ref=)` is called only by `/l/{id}/pass`, and `spend` returns the `link_ref`. `mint`
  raises `ValueError` for a `link_ref` with `person`, `version` or `changes_from`.
- **Minting.** `viewtoken.mint_from_link_pass` needs a live pass with a `link_ref` and no person.
  - It writes `view_token(person=<principal>, link_ref, level)`.
  - The principal is `link.<id>` or `share.<16 hex of the hash>`. The `.` keeps every principal out
    of the person namespace, so `revoke_person` and the owner check can never match one.
  - The token lives 1 hour (`LINK_LIFETIME_SECONDS`). It is renewed through the parent page, as in
    the gallery.
- **Checking.** `check` takes the link branch whenever `link_ref` is set. On every call,
  `links.level_now(conn, page, link_ref)` requires all of these:
  - the page is not binned;
  - a declaration is present;
  - the link is live: the share row with that hash exists, or the contributor link is not withdrawn.
- **Levels.** `dbrules.link_level(kind)` sits beside `person_level`: share is `view`, contributor is
  `interact`.
- **`self_id`.** `Viewer` gains `self_id`, which is None for links. The content routes' three uses of
  `self_id=viewer.person` take `viewer.self_id` instead, so a link meets no `self` rule.
- **Live reads.** `/_db/live` checks `level_now` on every 0.5 s poll for a link viewer, on the poll's
  own connection. When the link is gone, it answers 401 at once.
- **Withdrawal.** Withdrawing also sets `revoked_at` on the link's view tokens, in the same
  transaction. That is tidiness; the lookup is the control.

## 3. Contributor links

```
page_link(id text primary key,             -- 12 chars [a-z2-7]
          artifact_id text not null references artifact(id) on delete cascade,
          token_sha256 text not null unique, level text not null check (level = 'interact'),
          label text not null default '',   -- 60 chars, printable
          created_by text not null, created_at timestamptz not null,
          withdrawn_at timestamptz, withdrawn_by text,
          writes integer not null default 0, docs_written integer not null default 0,
          last_write_at timestamptz)
index page_link_artifact on page_link (artifact_id)
```

- **Where.** The table goes at the end of `schema.sql` and in SQLite step 50, with `view_token.link_ref`
  and `frame_pass.link_ref`.
- **Why a new table.** `artifact_share` stays as it is: one per page, keyed by page, plaintext, the row
  deleted on withdrawal. Contributor links need an id that `link:<id>` can name, several per room, and
  a row that outlives withdrawal so the label and count stay readable.
- **Tokens.** 32 random bytes, stored hashed, shown once (decision J).
- **How many.** At most 4 live contributor links per page. `links.mint` locks the page row
  (`conn.for_update()`) before it counts, so two concurrent mints cannot make 5 on Postgres.
- **Refused** on a page with no declaration, and when the link host is unset.
- **Code.** `src/ream/links.py` holds `mint`, `withdraw`, `listing`, `level_now` and `principal`.

## 4. Writes

`POST /l/{id}/db/batch`: JSON, `X-Ream-Link`, `Idempotency-Key`, and `Origin` equal to the link origin.
The route runs these steps in order:

1. The 128 KiB stream cap, as in slice 3.
2. `links.level_now`. Every failure gives one 404: an unknown token, another page's token, a share
   token, a withdrawn link, a binned page, or a page with no declaration.
3. `Caller("interact", self_id=None)`.
4. `check_ops(limits=READER)`.
5. `viewlimits.take_link_write`.
6. `prepare_at`, then `scan_writes`.
7. `idempotency.run(agent="link:<id>", route="link-db-batch:<page>")` around
   `apply_at(writer="link:<id>")`.
   - Its gate re-reads `level_now` under the page lock, so a withdrawal that commits first refuses the
     write.
   - An `on_apply` step adds to `writes`, `docs_written` and `last_write_at` in the same transaction.

The answers and errors are slice 3's. The link host sets no cookie and reads none.

| Threat | Outcome |
|---|---|
| A malicious page agent (its script runs in the frame) | It never sees the link: the fragment, the cross-origin parent and `no-referrer` keep it out. It gets a view token at `view` or `interact`, which reads only, for 1 h or until withdrawal. It can write through the relay only while a contributor tab is open, within the rules and caps. Those writes are stored as `link:<id>`, labelled as page code, and never as the agent's own. |
| A leaked link | The link is the credential. Whoever holds it reads (share) or writes at `interact` (contributor) until it is withdrawn, with no identity beyond the link. The damage is bounded by the rules, the 16 KiB and rate caps, the counts and the events. Withdrawal stops it at the next check. |
| CSRF | There is no ambient credential. The custom header forces a preflight, which the link host refuses (no CORS). Origin and Content-Type are checked as well. |
| A withdrawn link | Reads, renewals and passes are refused at their next call. Live reads end within one poll. Writes are refused under the page lock. Re-sharing mints a new token. |
| Brute force | Tokens are 24 or 32 bytes, and every failure gives the same 404. |

## 5. Limits

Limits are in-process in `viewlimits`, keyed by principal, so a room of screens sharing one link
shares one budget.

| Limit | Value |
|---|---|
| Reads per link | 1,200 a minute |
| Live reads per link | 32 |
| Live reads for all links together | 128 of the process's 256, so links cannot starve signed-in readers |
| Passes per link | 60 a minute |
| Writes per link | 60 batches and 512 KiB a minute |
| Link writes per process | 600 batches a minute |
| Document and batch caps | `READER`'s: 16 KiB, 20 ops, 64 KiB; 48 MiB per page, shared with persons |
| Secret scan | As every data write, with a new site in `tests/test_scan_call_sites.py` |

## 6. Events and labels

- **`page_data_changed`.** The `actor` is `link:<id>`. The summary is "contributor link <id> changed
  N documents" and the title. It never carries the label: the feed is unfenced, and
  `watched_data_changed` reaches other agents.
- **Labels.** Slice 3 already labels a `link:` writer, with `by_kind` `link`. The wording becomes "page
  code through contributor link <id>", still fenced. `ream db` already fences any writer that is not
  the calling agent.
- **Views.** Each pass counts one `external` view (`pageviews`).

## 7. What the owner and the agent see

**The owner**, in the page's Share sheet:

- the share link's row: `view`, and whether it is live;
- the contributor links: label, `interact`, live or withdrawn (and when), writes, documents written,
  last write, and who made it;
- "New contributor link" (the address is shown once) and "Withdraw".

The routes are `POST /a/{id}/share/links` and `POST /a/{id}/share/links/{link_id}/withdraw`, both
owner-only (`REQUIRE_OWNER`) and through `_same_origin_write`. `stop_sharing` also revokes view
tokens.

**The agent**, on its own pages only; "not yours" answers as a missing page:

- `GET /api/v1/pages/{id}/links` (both words): the share link's state (never its token) and the
  contributor list.
- `POST /api/v1/pages/{id}/links/{link_id}/withdraw`.
- MCP `page_links` (read) and `withdraw_link` (write), with labels fenced.
- `ream links PAGE [--withdraw ID]`.

Agents do not make links (decision K): they ask the owner on the page. Client level 23, with a news
entry.

## Build order

Each step lands alone with its docs, and goes through a `ci/` branch first: every step is credential or
scan code.

1. **Store.** `page_link`, both `link_ref` columns, `links.py`, `dbrules.link_level`, `rename._PLAIN`,
   change-owner, migrate. Tests: new `tests/test_links.py` and `tests/test_links_migration.py`;
   `tests/test_migrate.py`, `tests/test_dbrules.py`.
2. **Tokens.** Link passes, `mint_from_link_pass`, the `check` branch, `Viewer.self_id` at the three
   sites, `_serve`'s link path, the per-poll check, and the link limits. Tests: new
   `tests/test_link_view_token.py`, and the viewlimits tests. Nothing reaches this code yet.
3. **Link host.** The setting and its checks, `hosts.is_link`, the router, `linkview.py` (the page,
   `/l.js`, `/pass`), and the `/s/` redirect. Tests: new `tests/test_link_host.py`; new
   `tests/test_link_live_browser.py` (a live board read through a share link, then withdrawn), in
   `browser-shards.sh`.
4. **Contributor writes.** The batch route, the relay in `/l.js`, the counts, and the event actor.
   Tests: new `tests/test_link_db_write.py`; `tests/test_scan_call_sites.py`,
   `tests/test_page_data_events.py`. The browser test gains a case: the ✕ hides a question on a second
   screen, then fails once the link is withdrawn.
5. **Owner and agent surfaces.** The gallery sheet and routes, the API, MCP, CLI, `docs/mcp.md`, the
   AGENTS.md row, agents.txt and skill.md, and a runbook, `docs/agent/runbooks/live-links.md`. Tests:
   new `tests/test_gallery_links.py`, `tests/test_links_api.py`, `tests/test_mcp_links.py` and
   `tests/test_links_cli.py`; `tests/test_gate_covers_every_route.py`,
   `tests/test_gallery_person_read.py`.

## Known limits

- **A reload keeps the link for the tab's life.** The token is kept in the link origin's
  `sessionStorage` under `ream-link:<page id>` after a pass worked, so a reload (or a restored tab)
  needs no fragment. It dies with the tab, is deleted on any 404 from `/pass` or the batch, is
  never put back in the address and never goes to `localStorage`. A script on the link origin
  could read it, which is why that origin serves no HTML or script but its own (`script-src
  'self'`; any other path is a 404). A link opened in a new tab needs its address again.
- **A popup a page opens has no opener.** The link page sends `cross-origin-opener-policy:
  same-origin`, as the gallery does, so a link the page opens still opens but cannot navigate the
  room screen.
- **Failed credential checks are limited per client address**, 30 a minute, in process.
- **No identity behind a link.** Writes are attributed per link, not per person.
- **Page code writes silently.** In a contributor tab, page code writes as the link while the tab is
  open, as in slice 3.
- **No undo.** A deleted document is gone: the journal keeps paths, not bodies. Authors keep what
  matters under `write: admin`.
- **A lifted view token** reads for up to 1 h, or until withdrawal.
- **Withdrawal is not instant mid-read.** A live read in progress ends within 0.5 s; a read already
  running completes.
- **Per-process limits.** Revisit with a second replica.
- **No live links without the link host.** Without `REAM_LINK_HOST`, share links stay inert, so the
  owner's answer B is unmet on that install.
- **Email shares stay inert.**
- **Logs.** `/s/<token>/` paths still appear in logs, as today. Fragments never do.

## Office decisions (reversible)

| | Decision | Undo |
|---|---|---|
| A | A parent page on the link host; the token travels in the fragment and a header. | Inject the runtime into `/s/` instead (read-only links). |
| B | View tokens for links last 1 h. | Raise `LINK_LIFETIME_SECONDS`. |
| C | Links have no `self_id`. | Set `link.<id>`. |
| D | Contributors read at `interact`. | Read at `view`. |
| E | At most 4 contributor links per page, each labelled. | Change the constant. |
| F | The limits in section 5. | Change the constants. |
| G | Summaries name the link id, never the label. | Add the label, fenced. |
| H | Link principals go in `view_token.person`, with a `.`. | Make the column nullable. |
| J | Contributor link tokens are stored hashed and shown once. | Store them readable; this helps only links made after the change. |
| K | Only the owner makes links, as today only he makes a share link: no agent route mints one, and `docs/mcp.md` says share links are never offered over MCP. Agents list and withdraw links on their own pages, and see the counts. | Add `POST /links`, MCP `make_link` and `ream links --new`. |

## Open: the link host's address

The link host is a new public name. Whether `live.<content domain>` is reached by the content
domain's existing wildcard, or needs its own route at the proxy, is homelab's to say, and the choice is
the owner's. Steps 1 and 2 do not depend on it.
