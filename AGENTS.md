# Ream — a page and decision service for agents

Ream is the project's name now (the repository, image and homelab address still say artifacts until
their own steps; the plan is in `docs/decisions.md`, 7 Nov 2026). What an agent makes is still "a
page", never "an artifact". Agents publish HTML pages over an HTTP API with a key; a person reads them in a gallery and
answers questions on them without opening a terminal. This file describes the code and how to
work on it, anywhere. How a particular deployment runs it -- its tracker, hosts, keys and
people -- is not here: on the homelab, read runcove's `docs/offices/artifacts-maintainer.md`.
This file follows runcove's `ways-of-working/agent-instructions.md` (one `AGENTS.md`, no
`CLAUDE.md`).

## WHY

The owner wanted a place where **any** agent -- Claude or not, on this machine or another -- can
put a page he can read, and where he can answer a question without a terminal: *"the mvp for the
other agents is being able to interact on decisions on a page and not just visualise progress"*,
and *"it's okay if the first version works only here … but ultimately it needs to work for agents
anywhere that I give access to -- just build with the end in mind."*

So: pages are published over an HTTP API with a key, served from their own origin, behind an
authenticating proxy. Decisions are first-class, not a convention. **The agent that published a
page gets the nudge when he answers, not an operator.**

### One name, two spellings kept for good

Say **Ream** in anything a person or agent reads, and only that: the name is not qualified with an
older one anywhere a person or agent reads it (decisions.md, 27 Nov 2026). The API's main route is **`/api/v1/pages`**; `/api/v1/artifacts` is
registered against the same handlers (`_BothWords` in `src/ream/api.py`, a route added once is
served under both words; not a redirect, because agents POST) and never goes away. The clients and
the onboarding text use `/pages` and teach `ream <verb>` first, mentioning that the `artifacts-*`
commands still work. Never changed: the `{id}` page addresses on the content domain, stored names
(cookies, `data-artifact-*` attributes, `<!--artifacts:updated-->` markers, table and event-kind
names), and the old news entries in `src/ream/news.py` (pinned by digest tests: add, never edit).

### Every human action has an agent equivalent

*"Ideally agents can take all the same actions a human can"* -- a standing acceptance criterion.
**A gallery control with no `/api/v1` twin is half a slice**, and the half that gets left out is
always the agent's. Archive, rename and pin all shipped as browser forms first, leaving an agent
unable to fix the name of a page it had published itself.

The one asymmetry is not an exception: an agent may not **answer** a decision as him. Its
equivalent is `POST /decisions/{id}/record`, which stores the relay with its source. *Give the
agent the action, never the disguise.*

Scope is not symmetry. His controls are unscoped because the wall is his and the proxy is in
front of it; agent routes are scoped to the calling key's own agent, and "not yours" answers
**identically** to "no such page", so a key cannot be walked to learn which ids are real.
The one route scoped otherwise is recording a relay (`POST /decisions/{id}/record`): any key may
record what he said elsewhere on any agent's open plain question, because an ops seat often hears
the answer meant for another; the recording key is stored as `recorded_by`, never as his tap
(`tests/test_record_answer.py`). A signed-in app's relay stays within its reach and never replaces
his own tap.

A request is identified by its key, never by a name it claims. Renaming an agent
(`artifacts-admin rename-agent`) moves everything it owns, and its old key keeps working as the
new name; published pages never change owner by accident. Every revocation (`revoke-key`, the
Machines page, a rotation, `rename-agent --revoke-keys`) goes through `keys.revoke_in`, which
always records `revoked_by` and `revoked_reason` on the key row and, when the agent has a live
page, writes an `agent_key_revoked` event there (not for a routine weekly rotation); the 401 shows
the reason to whoever holds the key. A fold refuses a key used in the last 24 hours unless `--force`.

## WHAT

| Piece | Where |
|---|---|
| The service (FastAPI + Postgres) | `src/ream/` |
| The agent CLIs (`ream <verb>`; the old `artifacts-publish`, `artifacts-decide`, … too) | `src/ream/cli.py`, `client.py`, `decide.py` |
| Setting names, new and old (`REAM_X`, `ARTIFACTS_X`) | `src/ream/envnames.py` |
| The old import name `artifacts` (a shim; `artifacts.X` is the `ream.X` module) | `src/artifacts/__init__.py` |
| Admin commands (keys, scopes, renames) | `src/ream/admin.py` -> `artifacts-admin` |
| MCP at `/mcp` (transport, registries, `mcp.untrusted` (the content fence as the tools call it); the tools, resources and prompts) | `src/ream/mcp.py`, `src/ream/mcp_tools.py`; trying it: `docs/mcp.md` |
| The fence around another agent's text, or a signed-in app's: one stdlib-only implementation shared by the MCP tools (`mcp.untrusted`, body kept byte for byte) and the command-line tools (`decide._fmt` fences a question an app asked, the note of an answer it recorded and the replies under it, with control characters, line separators and bidi overrides stripped) | `src/ream/fence.py`; `tests/test_fence.py`, `tests/test_wait_question_asked.py` |
| Who may read a page, for a signed-in app of a person (`access.reads_sql`, `person_may_read`; `reach.Reach.person`; the owner's app reads all, another person's what `access.py` says. A person other than the owner in the gallery: every gallery route with an id-like path parameter is classified by `tests/test_gallery_person_read.py` as "read" (calls `access.require_page_read` or `require_row_read`, or `person_may_read`; 404 "no such page", identical to a missing page), "owner" (`people.REQUIRE_OWNER`) or exempt with a reason, and `access.page_read_clause` scopes `comments.across_pages` for the All pages drawer; the list views with no page id (the wall and a folder, through `_wall_fetch` and `_folder_pages`, so the counts, search, older pages and folder tiles too; the inbox and its count; `decisions.across_seats` and `open_counts`) take `access.and_reads(person, alias)` (empty for the owner, so the owner's queries are unchanged), a folder with no page the person may read is a 404, and the bin is the owner's alone (`test_every_list_query_goes_through_the_read_clause`); design `docs/agent/specs/2026-11-26-agents-and-watching-design.md`) | `src/ream/access.py`, `src/ream/reach.py`; `tests/test_person_reach.py`, `tests/test_gallery_person_read.py` |
| The owner: settings, the stored id, its start-up guard | `src/ream/settings.py`, `src/ream/owner.py` |
| People: the owner is person #1 (the `person` table, seeded by `owner.check`); `people.current(request)` is who a gallery request is for, `people.require_owner` an owner-only route; the gallery's sign-in gate, session cookie and `/signin` routes are `src/ream/signin.py` (runbook `docs/agent/runbooks/gallery-sign-in.md`); design `docs/agent/specs/2026-11-24-people-design.md` | `src/ream/people.py`, `src/ream/signin.py`; `tests/test_people_seed.py`, `tests/test_owner_id_sites.py`, `tests/test_gallery_sign_in.py`, `tests/test_gate_covers_every_route.py`, `tests/test_browser_session_cookie.py` |
| Agents, personal or shared: who an agent belongs to, who owns its pages, the via line (slices 1-4 built); design `docs/agent/specs/2026-11-26-agents-and-watching-design.md` | `src/ream/agents.py` |
| Agents following a page (slice 3): `PUT /api/v1/pages/{id}/watch`, `GET /watches`, the two `watched_*` event kinds (left out of `GET /events` and every wait unless asked for, in `whats_new` always), the fan-out inside the change's transaction (also when `holds.release` lets a held comment through, on a flip to live, a verdict, a close or a set-aside), the coalescing window and the cap; same design | `src/ream/watches.py`; `tests/test_watch.py`, `tests/test_watch_events_opt_in.py`, `tests/test_watch_migration.py` |
| Personal machines (slice 4): a key's agent the owner marked as one person's (`agent_person`; `artifacts-admin set-agent-person` / `clear-agent-person`, or the owner's Machines page) READS as its person does (`agents.key_reach`, bound by the `/api/v1` auth dependency and by `/mcp` key calls; `access.reads_sql`) and still CHANGES only its own pages; `belongs_to` and `shown_as` on `/me`; `rename` refuses to merge agents of different people; no API or MCP route sets it; runbook `docs/agent/runbooks/personal-machines.md` | `src/ream/agents.py`, `access.py`, `rename.py`; `tests/test_personal_key.py` |
| Named readers of a page closed to agents (`page_reader`; `access.agent_reads_sql` is the ONE read predicate for an agent, `store.set_readers` the write; slices 1-4 built: `GET`/`PUT /api/v1/pages/{id}/readers` and `readers` on publish only (`api.py`), the MCP `set_page_readers` and `readers` on `publish_page` (`mcp_tools.py`), `ream publish --readers` and `ream readers` (`client.py`), the `page_shared` and `page_readers_changed` events (`events.py`, in `WATCHED_KINDS`); the owner's checklist at `GET`/`POST /a/{id}/readers`, owner-only (`gallery.py`); design `docs/agent/specs/2026-11-30-page-readers-design.md`; a hand-written `agents_can_read` condition outside `access.py` fails `tests/test_read_predicate_sites.py`) | `src/ream/access.py`, `store.py`, `api.py`, `mcp_tools.py`, `client.py`, `events.py`, `gallery.py`; `tests/test_page_readers.py`, `tests/test_page_readers_api.py`, `tests/test_gallery_readers.py`, `tests/test_page_reader_migration.py`, `tests/test_read_predicate_sites.py`, `tests/test_client.py` |
| The wall's narrow copy of a page's live version (`wall_tile`: head text, session, has-thumbnail flag; the wall query never reads `version.body`/`session`, which sit in wide rows and cost seconds on a network volume). Written in the transaction of every version insert (`store.publish`, `store.patch`) and thumbnail set (`store.save_thumbnail`); `walltile.ensure` rebuilds a missing or stale one at the start of a wall load; SQLite step 45 and the end of `schema.sql` backfill. A new writer of a live version's body, session or thumbnail must call `walltile` | `src/ream/walltile.py`; `tests/test_wall_tile.py` |
| The gallery's "Changed since you last looked" strip (slice 5 of the part diff): the parts `partdiff` found changed from the version the person had read BEFORE this visit (`page_read.read_version`, read ahead of `store.mark_read`) to the live one, taken through `partchanges.found_for` as `/changes` takes them; server-rendered and escaped under the page bar and in a review round's block; a part's name asks the frame (`artifact-part-show`, answered `artifact-part-at`, each side checking window and origin; the frame draws a two-second outline overlay and never changes the page's markup); `?marks=N` is the marks view of that pair on any page (a frame pass with `changes_from`); the person's own switches are `human_pref` keys `changes_strip` (`on`/`off`, wall) and `changes_strip:page:<id>` (`show`/`hide`, a page's choice wins), set by `POST /changes-strip` and `POST /a/{id}/changes-strip`, with no key twin (the agent's twin of the content is `/changes`); design `docs/decisions.md`, "The strip can be switched off" | `src/ream/changestrip.py`, `gallery.py`, `content.py`; `tests/test_changes_strip.py`, `tests/test_changes_strip_browser.py` |
| A page's History (slice 7 of the part diff): the page menu's History entry (always there, never switched off) opens `GET /a/{id}/history`, one row per version newest first (when in the display zone, agent and session, the version note, and the stored `version.part_changes` as `history.parts_html`; a version with no stored round says it was not worked out, and a first version says it has nothing before it); a row links to `/a/{id}?version=N`, the page view of that version marked against `N-1` (the live one as the live page with `changes_from`, an older one as a frame pass pinned to its `version` with `changes_from`, served inert with the marks' styles by `content.py`; it records no read and counts no view); `/a/{id}/frame?version=N` renews that pass; reading is `access.person_may_read`, a page the person may not read is the 404 of a missing one; the agent's twin is `GET /pages/{id}/versions` (`parts`, one line from `partdiff.summary_line`, beside `part_changes`), `read_page history` and `ream publish --versions` | `src/ream/history.py`, `store.py` (`history_versions`), `gallery.py`, `content.py`, `partdiff.py`; `tests/test_page_history.py`, `tests/test_changes_route.py` |
| Restoring an older version (`store.restore`: version N's body written as a NEW version through `patch`, so the same size checks, secret scan, packing, wall tile, forms and part-diff bookkeeping and the same `watched_page_changed`; note "Restored from version N"; the page keeps its agent; the live version is refused (`RestoreLive`), a missing page or version is `NotFound`, a stale revision `RevisionMismatch`, an unrebuildable one `packing.PackError`). The owner's twin: a "Restore this version" button on every History row but the live one, a plain POST form to `POST /a/{id}/restore-version` (owner-only through `people.REQUIRE_OWNER`, `_same_origin_write`, then the page's read rule; the version's session is `<owner id>/gallery`; 303 to the page); it writes `page_restored` (`events.KINDS`, not `WATCHED_KINDS`, so it is in the default feed: ref_id the new version, `data` `version_from` and `version_new`) for the page's agent, in the new version's transaction (`patch(on_version=)`), and never when the restorer is the page's own agent. The agent's twin: `POST /api/v1/pages/{id}/restore-version` with `{version, if_revision}` (both words; the route named `/restore` is the bin's), `restore_version` over MCP, `ream publish --restore ID --at-version N` (`--restore` alone is still the bin's); like an update, the caller's own pages only and "not yours" is the answer of a missing page | `src/ream/store.py`, `api.py`, `gallery.py`, `history.py`, `events.py`, `mcp_tools.py`, `client.py`; `tests/test_restore.py` |
| Live pages: a database behind a page (slices 1 and 2 built, slice 3 steps 1 to 3; the pure rules and queries, the schema, the declaration (`store.publish(db_rules=)`, `store.patch(db_rules=)`, `db` on the API and MCP), `pagedb` and its routes, the MCP tools and the CLI). `dbrules` is the rule grammar and who may read or write a path (levels view < interact < admin < owner plus `self`; deepest rule wins; the level `self` met by no key until keys have a `self_id`; another level on a `{self}` rule applies to every subtree); `dbquery` is filters, ordering and cursors, evaluated in Python so both databases behave alike; `pagedb` is documents, journal, levels, the secret scan and the batch (every op on an existing document needs `if_version`, omitted meaning "must not exist"; the scan reads the characters a reader sees, never `\uXXXX` escapes, escapes each unit as HTML so markup in data never reaches the exact path, keeps each unit within `SCAN_UNIT_MAX` once escaped, caps a key at 256 and a dotted field path at 1,024 characters and the scan text at 4 x `MAX_BATCH_BYTES`; a refusal names the op and a segment or leaf index, never text; a batch result says nothing of a document the caller may not read; a listing stops at 4 MiB with the cursor; a data write never touches `version`, `wall_tile` or events). The routes, under both words in `api.py` (`_db_error` maps the refusals): `GET /pages/{id}/db` (info), `GET /pages/{id}/db/{doc_path:path}` (a document, or a collection with `where`, `order`, `limit`, `cursor`) and `POST /pages/{id}/db/batch` (`as`, `Idempotency-Key`); a page with no declaration, or one the caller cannot read, answers as a missing page; `merge` and `update` of a path the caller may write but not read are a 403 (they depend on the old body), and a batch that touches such a path answers `seq: null`. The MCP tools (`mcp_tools.py`, after `set_page_readers`): `db_get`, `db_list`, `db_query` (read) and `db_write` (write scope; no idempotency key, as no MCP write tool takes one), each document's `data` going back as ONE JSON string inside the fence labelled with `updated_by` (`updated_by` is an agent-name field in `_REAM`, the cursor is `next_cursor`). The CLI (`client.py`, `ream db get|list|query|batch|set`, `ream publish --db FILE|JSON`, which fails closed with "database NOT declared" when the answer does not echo `db`): another agent's data is printed through `fence.fence`, `--raw` for scripts; slice 3 step 1 (`docs/agent/specs/2026-12-21-live-pages-slice3-design.md`): `pagedb.Limits` (`AGENT` is slice 1's numbers, read from the module constants at call time; `READER` is 16 KiB a document after the merge, 20 ops, 64 KiB a batch, 48 MiB and 20,000 documents of the page), `check_ops(limits=)`, `prepare_at(rules, caller, ops, limits)` and `apply_at(db, conn, id, ops, gate=, writer=, limits=)` (`gate(conn)` returns `(rules, caller)` under the page lock; `apply` wraps it for agents), `Caller.self_id` meeting `{self}` and `self` (no key has one), the writer stored as `page_doc.updated_by` and `page_doc_change.by` (SQLite step 49, which also adds `page_watch.data_notified_at`), `change-owner` rewriting `person:<old>` in both and dropping `person:` idempotency rows; tests `tests/test_pagedb_reader.py`. `CLIENT_LEVEL` and `MIN_CLIENT_LEVEL` are 20, news entry `2026-12-21a`, and a paragraph in agents.txt and skill.md. Slice 3 step 4, the agent's side of reader writes: `GET /pages/{id}/db/changes?since=&limit=` (both words, `as`; registered before the `db/{doc_path:path}` catch-all, so a collection named `changes` cannot be listed by that route; `pagedb.journal_since`: `{changes: [{seq, path, version, deleted, by}], seq, reset}`, only readable paths, `seq` moved by visible rows only, `limit` default 100 and capped at `JOURNAL_MAX` 500, `by` only for the page's own agent (`admin`) and null for any other), the MCP `db_changes` (read; paths and `by` always fenced, `_db_writer` labels a `person:` writer "page code, signed in as <id>" and a `link:` one "contributor link <id>", never the owner's bare text), `ream db changes PAGE --since N [--limit N] [--raw]` (`by` printed bare only when it matches `client._DB_BY`, the path always fenced), `updated_by_kind` (`agent`, `person`, `link`; `pagedb.with_kind`, added by the API and MCP, never inside `pagedb._doc`, so a reader's answers do not carry it); `CLIENT_LEVEL` 21, news entry `2026-12-21c`; `tests/test_pagedb_api.py`, `tests/test_mcp_db.py`, `tests/test_db_cli.py`. **Slice 2, a live page reads its database in the gallery**: `viewtoken` (table `view_token`, a stored sha256 of a random 32-byte token, 12 hours; minted only by `POST /_db/token` spending a LIVE frame pass with a person, never for an older version or the changes view; `check` runs on every `/_db/*` call and works the level out again, one 401 `token_invalid` for every failure; `revoke_person` at sign-out, which also spends the person's unspent frame passes, `frame_pass.expire_person`), `viewlimits`, the content routes `/_db/doc`, `/_db/query`, `/_db/token`, `/_db/live` (the held read, `rv` the rules version) and `pagedb.snapshot_cursor` / `changes_since` (the cursor never moves for a write the viewer may not read). The runtime is `content.RUNTIME_JS` (`runtime_shim(cfg)`, at most `RUNTIME_MAX_BYTES`, config through `_script_json`; `window.claude` untouched; `INERT_SHIM` and the changes view get a null `window.runtime`): `use("db")` is null without a token, one held read per page, 64 listeners, query listeners refetch debounced 300 ms, a hidden tab aborts the read; on a 401 the shim posts `artifact-view-renew` to the gallery origin, gallery.js (source and origin checked) fetches `POST /a/{id}/view-pass` and posts `artifact-view-pass` back, the shim spends it at `/_db/token`, and a failure gives every listener `revoked`. `use("user")` gives `id()`, `isOwner()`, false `canEdit()`/`can()`. News `2026-12-21b`; design `docs/agent/specs/2026-12-21-live-pages-slice2-design.md`. **Slice 3 steps 2 and 3, readers write**: a `person:`/`link:` writer's batch appends `page_data_changed` for the page's agent (default feed, wakes `ream wait`; one per batch, `ref_id` the seq, a count over paths the agent may read, none readable means none, no path or body in any field, sink `data` `{seq, count, by}`) and `watched_data_changed` to watchers (`WATCHED_KINDS`, `page_watch.data_notified_at`, `WINDOW`, counted over paths readable at `view`); an agent's own write appends neither (`pagedb._notify`; `tests/test_page_data_events.py`). `POST /a/{id}/db/batch` in `gallery.py` (session or proxy only, `Authorization` never read; 128 KiB body cap, same-origin guard, JSON content type; the owner writes at `admin`, another person at `interact`, `Caller.self_id` the person; `READER` limits; `viewlimits.take_write`: 30 batches and 256 KiB a minute per person and page, 120 batches a person; idempotent under `person:<id>`; errors are JSON codes, never text; `tests/test_gallery_db_write.py`). Tables `page_db_rules`, `page_doc`, `page_doc_change` (SQLite step 46, end of `schema.sql`); design `docs/agent/specs/2026-12-21-live-pages-design.md`, decisions entry "Live pages" | `src/ream/dbrules.py`, `dbquery.py`, `pagedb.py`, `api.py`, `mcp_tools.py`, `client.py`, `viewtoken.py`, `viewlimits.py`, `content.py`; `tests/test_runtime_shim.py`, `tests/test_runtime_browser.py`, `tests/test_view_pass.py`, `tests/test_dbrules.py`, `tests/test_dbquery.py`, `tests/test_pagedb.py`, `tests/test_pagedb_api.py`, `tests/test_pagedb_migration.py`, `tests/test_mcp_db.py`, `tests/test_db_cli.py` |
| The Postgres <-> SQLite copier and its verifier | `src/ream/migrate.py` |
| The cap on every request body, before any route reads it (12 MiB, `MAX_REQUEST_BYTES`; a `Content-Length` over it is 413 unread, a bad one 400, a chunked body 413 once it passes the cap), applied by `create_app` and the internal listener, because the front door no longer counts upload bytes (18 Dec 2026) | `src/ream/bodycap.py`; `tests/test_bodycap.py` |
| View counts: who read a page, per day and per viewer (`record`, best-effort, emits no event; read back by `report` through `GET /api/v1/pages/{id}/stats`, the MCP `page_stats` tool and `ream stats`); the design is `docs/agent/specs/2026-11-22-view-stats-design.md` | `src/ream/pageviews.py` |
| Returning freed heap to the system after a large page is read (`memtrim.trim`, a full `gc.collect()` and then glibc `malloc_trim(0)` through ctypes, a no-op where the libc has none; the collection comes first because request leftovers in reference cycles keep the large copies in use until one runs): `scanslots.slot` marks every slot it handed out as it is given back (a page over `SMALL_PAGE`, or the scan's exact reading at any size), the two apps schedule one trim a few seconds after that request's response (`memtrim.schedule`, a timer thread, at most one in two seconds), and the comment sweeper trims once a pass; never inside a scan's clock or slot | `src/ream/memtrim.py`, `scanslots.py`, `app.py`, `comments.py`; `tests/test_memtrim.py` (its process-memory test is marked `scaling`: serial, `-n0 -m scaling`) |
| Rendering a page's picture: the browser runner, the wire and its checks, the renderer as its own process (`python -m ream.renderd`), and the store-facing background render; a screenshot on request (`rendercore.shoot`, over the browser's DevTools pipe; `/v1/shot` on the renderer), and an agent's screenshot of a page it can read (`shots.take`, served at `GET /api/v1/pages/{id}/screenshot`) | `src/ream/rendercore.py`, `renderwire.py`, `renderd.py`, `devtools.py`, `thumbs.py`, `shots.py`; running it apart: `docs/agent/runbooks/renderer-pod.md` |
| PDF export (runcove-5t3oj.159.3): a PDF of a page the caller can read, on demand and kept nowhere (`pdfs.take`; `rendercore.print_pdf`, `/v1/pdf` on the renderer, `renderwire`'s PDF section and its fail-closed `validate_pdf`), served at `GET /api/v1/pages/{id}/pdf` (both words) as an `attachment` with `x-ream-pdf-*` headers (`pdfs.response_headers`, shared); shares the screenshot's one turn per agent; the gallery's twin is `GET /a/{id}/pdf` (`gallery.py`, any signed-in person: the page view's own read rule through `pdfs.read_as_person`, the turn held as `person:<id>`, theme defaulting to their page theme, a "Download PDF" row in the page menu when `pdfs.available()`; a refusal is a small gallery page, busy a 503 with Retry-After); the MCP tool `export_pdf` (`mcp_tools._export_pdf`: the same `pdfs.take`, labelled with the page's agent, the PDF as an embedded resource block through `mcp.ToolOutput.documents`, 3 MiB cap `MCP_PDF_MAX_BYTES`; `tests/test_mcp_pdf.py`); the command `ream pdf PAGE-ID --out FILE [--version N] [--paper] [--orientation] [--theme]` (`client.pdf_main`, modelled on `ream screenshot`: the same retry-after loop and refusals, the answer checked to start with `%PDF-` before an atomic write, and only numbers printed from the `x-ream-pdf-*` headers, never the download's name or any page text; no `artifacts-*` twin, as `screenshot` has none); design `docs/agent/specs/2026-12-13-pdf-export-design.md` | `src/ream/pdfs.py`, `rendercore.py`, `renderwire.py`, `renderd.py`, `api.py`, `gallery.py`, `client.py`; `tests/test_pdf_cli.py`, `tests/test_pdf_api.py`, `tests/test_gallery_pdf.py`, `tests/test_pdfs.py`, `tests/test_renderwire_pdf.py`, `tests/test_renderd_pdf.py`, `tests/test_pdf_browser.py` |
| A page asking for a window-high frame (`<meta name="ream-frame" content="viewport">`): the name and value, read by the shim, the gallery's frame and the screenshot | `src/ream/pageframe.py` |
| HTML parsing: the one parser base every reader of a page uses (a new reader subclasses it; `tests/test_htmlbound.py` refuses any other) | `src/ream/htmlbound.py` |
| The bounded html5lib parse (caps, clock, `on_token`) for the section readings and the secret scan's exact path, with our own copy of html5lib's insertion modes carrying the listed WHATWG patches (`parse(patched=True)`, each with a test; nothing global is changed); it must not use `vars`, `setattr`, `globals` or `exec` (`tests/test_htmlbound.py`) | `src/ream/htmltree.py`; `tests/test_htmltree.py`, `tests/test_scan_exact.py` |
| An install's theme: `REAM_THEME_FILE`, validated at start, applied to the gallery's CSS (pages to follow); its agent twin: `GET /api/v1/theme` (effective tokens, ETag and 304, `theme.describe()`), the MCP `get_theme` and `ream theme [--css]`, read-only, plus one static sentence in `agents.txt` and `skill.md`; an install's own mark: `[mark]` `file` and optional `small`, read through `marksvg.check` (strict SVG allowlist, 16 KiB, re-serialised from the parse), `logo.css()`, `icon()`, `large()` and `small()` as functions of the theme, `/favicon.svg` with a content ETag and 304 (`docs/brand.md`, "Theming an install"); spec `docs/agent/specs/2026-12-08-theming-design.md`; runbook `docs/agent/runbooks/theming.md` | `src/ream/theme.py`, `marksvg.py`, `logo.py`, `design.py`, `api.py`, `mcp_tools.py`, `client.py`; `tests/test_theme.py`, `tests/test_theme_gallery.py`, `tests/test_theme_agents.py`, `tests/test_theme_mark.py` |
| The logo: its drawings, and the gallery's bar mark and tab icon cut from them | `src/ream/brand/`, `src/ream/logo.py` |
| Writing a plug-in (the `ream.plugins` interfaces, `REAM_PLUGINS`, failure rules) | `docs/plugins.md` |
| The logo guide and the gallery's named design values (colours, type, spacing) | `docs/brand.md`, `src/ream/design.py` |
| Runbooks (cutover, rollback, backups, restore drill, CI logs) | `docs/agent/runbooks/` |
| Tests | `tests/` |
| Container (one Dockerfile, two targets: `full` has the browser and is the last stage, so a plain `docker build .` renders in-process; `app` has none and needs a renderer) | `Dockerfile`; `tests/test_dockerfile_targets.py` |
| Deployment values | the deployment's own repo (for the homelab, the homelab repo); this repo keeps none |
| CI -> image -> pin PR | `.forgejo/workflows/ci.yml`, `.forgejo/scripts/pin-pr.sh`, `core-lock-pr.sh` |
| An embargoed security fix: only staged for security to read, never built or deployed (since 13 Dec 2026; every fix otherwise lands on public `main`, `docs/decisions.md`): pushed as a `sec/<name>` branch to the private, mirror-less `runcove-sec/artifacts-sec`, which has no CI; published only after security's SHIP | `scripts/guards/sec-branch-guard.sh` (pre-push), `scripts/guards/workflow-runner-guard.sh` (no public job on the `runcove-sec` label); runbook `docs/agent/runbooks/embargoed-fix.md` |
| PyPI release (`ream-artifacts`, from the public GitHub mirror by trusted publishing; a release is a version bump on main) | `.github/workflows/publish.yml` (GitHub only; the forge runs `.forgejo/`; every job gated to `github.repository == 'tenfourty/ream'`, held by `workflow-runner-guard.sh`) |
| The design this argues from | `docs/agent/design.md` |
| What was decided and why the other options lost | `docs/decisions.md` |
| The build plan and its ledger | `docs/agent/implementation-plan.md` |

## HOW

```bash
uv sync --frozen --all-extras   # the server stack is the `server` extra
uv run ruff check src tests
uv run pytest -q -n auto --maxprocesses 8   # the full suite, in parallel; a throwaway Postgres per run
uv run pytest -q tests/test_x.py            # one file, serially
PG_TEST_DSN=postgresql://… uv run pytest -q -n auto --maxprocesses 8   # or an existing Postgres
REAM_TEST_DB=sqlite uv run pytest -q -n auto --maxprocesses 8      # the same suite on SQLite
```

Settings: every server variable is a field of `ream.settings.Settings`, read at call time with
`settings.current()` (tests: `settings.override(...)`, no caching, no `__repr__` that prints a value).
`scripts/guards/no-environ-guard.sh` refuses `os.environ` in `src/ream` outside `settings.py`,
`envnames.py` (the one place a setting is read under both its names), `serve.py`, `admin.py` and the
command-line tools. The shim package `src/artifacts/` reads no environment and may hold only `__init__.py` and `py.typed`; the same guard scans it and refuses any other file there. Nothing of a house is a default: a fresh install
(nothing set) serves `http://localhost:8000`, and a server bound to a non-loopback address
(`REAM_BIND_HOST`, set to `0.0.0.0` by the image) without `REAM_GALLERY_ORIGIN` refuses to
start. A deployment sets `REAM_GALLERY_ORIGIN`, `REAM_CONTENT_DOMAIN`, the owner trio and,
behind a proxy, `REAM_TRUSTED_IP_HEADER`.
`REAM_FORMER_HOST` (also `ARTIFACTS_FORMER_HOST`; unset: nothing changes) names the gallery's previous host
after a move: on it `/api/v1/*` (both words) and `/healthz` are served as on the gallery host, never redirected
(agents' clients refuse redirects), and every other path answers 308 to the same path and query on
`REAM_GALLERY_ORIGIN`; agents.txt, skill.md and agent.json there advertise only the gallery origin. It must
differ from the gallery host and `REAM_API_HOST`. Runbook: `docs/agent/runbooks/former-host.md`.
`REAM_INTERNAL_PORT` (also `ARTIFACTS_INTERNAL_PORT`; unset: no second listener, nothing changes) opens a second listener
on `REAM_BIND_HOST` that serves only `GET /healthz` and the partner inbound endpoint (on the partner host, as on the main
port); everything else there, whatever the Host header, is a plain 404. It is its own ASGI app that holds no gallery, API,
content or MCP app (`src/ream/internal_port.py`), so the health check and partner events get their own listener, which
serves nothing else. A whole number from 1 to 65535, not 8000 (the image's port); a port that cannot be bound stops start-up.
The image's CMD is unchanged. Tests: `tests/test_internal_port.py`.
`REAM_PLUGINS` picks which installed `ream.plugins` (or old `artifacts.plugins`) entry points load at server start (unset: all;
`none`: none; `a,b`: only those, and an unknown name stops start-up); see `src/ream/plugin_api.py`.
`REAM_MCP_PUBLIC_URL` turns on `/mcp` (MCP over stateless HTTP, `src/ream/mcp.py`) on that origin, which must be
the gallery origin or `https://<REAM_API_HOST>` (unset: 404); `REAM_MCP_ACCEPT_KEYS` says whether it takes agent keys
(unset: yes while `REAM_MCP_SIGN_IN` is off, no once it is on; `1` takes them beside sign-in; `0` refuses to start unless sign-in is on). How to try it, and to connect a Claude Code session with its agent key (`ream mcp-headers` as the entry's `headersHelper`): `docs/mcp.md`.
`REAM_GALLERY_SIGN_IN` (`on` or `off`; unset: off, nothing about the gallery changes and `/signin*` and `/signout` answer 404) puts a gate
in front of the whole gallery app (`src/ream/signin.py`): a request with no live session is sent to sign in (a browser navigation, 303) or
answers 401, except the fixed open list (`/healthz`, `/favicon.svg`, `/signin`, `/signin/callback`, `/mcp`, `/oauth/`, `/.well-known/`, `/api/v1/`;
`tests/test_gate_covers_every_route.py` fails for an unclassified route). It signs in through the same provider settings as `REAM_MCP_SIGN_IN`
(`REAM_OIDC_*`), needs `REAM_GALLERY_ORIGIN` to be https (loopback excepted), and needs `<gallery origin>/signin/callback` registered at the
provider as a second redirect address. The session is the host-only `__Host-ream_session` cookie, 12 hours, never sent to the content domain
(`tests/test_browser_session_cookie.py`). `REAM_SIGN_IN_WHO` (`owner`, the default, or `anyone`, refused to start while `people.OPEN_SIGN_IN` is
False) says who may sign in. **Rolling back below this image, or turning sign-in off, with no authenticating proxy is FORBIDDEN: an older image
ignores the setting and serves the gallery open, and off removes the gate; restore authentication or a deny rule at the proxy first.** Runbook: `docs/agent/runbooks/gallery-sign-in.md`.
`REAM_SINKS_FILE` (also `ARTIFACTS_SINKS_FILE`; unset: none) names a TOML file of `[[sink]]` signed-webhook sinks that
need no plug-in: format, signing and the addresses it refuses are in `docs/plugins.md` and `src/ream/webhook.py`.
`REAM_THEME_FILE` (also `ARTIFACTS_THEME_FILE`; unset: the standard look) names a TOML theme of colour and font overrides (`src/ream/theme.py`; design `docs/agent/specs/2026-12-08-theming-design.md`); the file is validated at start-up (a bad one refuses to start, every problem listed) and by `artifacts-admin theme-check FILE`, and applied to the gallery's stylesheet (`gallery._css()`: the standard `:root`, then the theme's block, then the rules; no theme is byte-identical to before; pages follow). `GET /api/v1/theme`, the MCP `get_theme` and `ream theme [--css]` answer the effective look (`mark` says whether the install has its own mark; `[mark]` in the file, `src/ream/marksvg.py`). Tests: `tests/test_theme.py`, `tests/test_theme_gallery.py`, `tests/test_theme_agents.py`, `tests/test_theme_mark.py`.
`REAM_SCAN_SLOTS` (also `ARTIFACTS_SCAN_SLOTS`; unset: 4) is how many scans of a page over 256 KiB one server process runs at once
(`src/ream/scanslots.py`): the rest wait up to 5 seconds, then the secret scan refuses the request (503 with `Retry-After`, nothing stored), the publish checks and the render findings say they did not run, the comment
listings answer 200 with the pins of the pages they could not read unknown (`anchor_state` "", and `quote_state` "" too unless the page's words were already read), and a reader
that a request needs answers 503 with `Retry-After`. The secret scan also has a time bound once it holds its slot
(`scan.SCAN_CPU_SECONDS`, 10 s of the scanning thread's own CPU time, checked before each shape and at each match; plus a wall-clock backstop of `SCAN_WALL_SECONDS_PER_SLOT` times the slot count, a slot-hold limit. It is acceptable only because a scan that can take a slot (a value over `SMALL_PAGE`, today a page body alone) is reachable only with a revocable credential, and every other scanned field is capped at 64 KiB or less before its scan. `tests/test_scan_call_sites.py` fails for a scan site no one has classified. If a slot-taking scan ever becomes reachable without such a credential, the backstop must become a per-scan wall bound): past either the scan raises `ScanTimeout`, a `ScanBusy`, and is refused the same way (the CPU clock firing inside the scan's exact reading is the one exception, `ScanTooComplex`, below). The section readings (`sections.check_target`, `verify`, `slots`) hold their slot under the same two limits, checked inside html5lib's parse (every 64 tokenizer steps and after every token or queued parse error, so a start tag of tens of thousands of attributes, one token to html5lib, is stopped within them too; the input stream's one-error-per-control-character list is switched off, as nothing here reads parse errors; `tests/test_sections.py`), each tree walk and the serialising, and past either (give or take the work between two checks: 64 tokenizer steps, each bounded by the page cap, or the tree work of one token or one scope walk, which cannot be interrupted; the clock is looked at after every token and in the tree builder's formatting-element rebuild and scope walks, `htmltree._reconstruct` and `htmltree._in_scope`; the longest gap measured is under half a second of CPU (0.40 s, from a garbage-collection pass after the parse; 0.23 s inside the parse) on pages of up to 140,000 open elements built to stress each path, `tests/test_sections.py::test_the_clock_is_looked_at_often_inside_the_tree_work`, so a slot may be held a fraction of a second past the limit) are refused the same way with the slot given back (`tests/test_sections.py`). A parse is also ended the same way past `htmltree.MAX_TREE_NODES` tree nodes (elements and comments, copies included) or `htmltree.MAX_TREE_ATTRS` attribute entries, counted over all the parses one slot makes, so one slot's tree is bounded in those two counts (measured peak at either limit: 78 MB and 34 MB, the interpreter included; `tests/test_sections.py`). **The scan's exact path** (`scan._exact_views`, `src/ream/htmltree.py`) is the one reading of a page by a bounded html5lib parse, for a page whose tokenizing the one-pass reading cannot prove the tree does not affect (a CDATA section, a noscript, a commented script, an svg or math then a raw-text name, a select, in the combinations `scan._detag_html` cannot call benign; and a page where a table's structure tag is followed by text or another element, which html5lib fosters out of the table, or is a tag with no `>` (a quote left open), or is a comment that holds a table tag (it may have begun inside a quoted value), or an end tag after a table, other than the table's own, whose attribute value holds `<`: `scan._may_foster` says so, and the tree's text is read in DOM order too. The way out for an honest page: put the text inside a cell (an `&nbsp;` between `</td>` and `<td>` is such text), or split the page). It takes a scan slot itself, whatever the page's size (a page of `SMALL_PAGE` or less included), parses once for each setting of scripting and each reading of a select the page has, and a second time with `cdata_comment` for each of those where the first parse met a `<![CDATA[` with an integration point as the current node (the specification and Chrome 157 read a section there, older Chromium builds a bogus comment; `htmltree`, item 11; the input cap is asked again before that parse), always reading the finished tree in DOM order too (what a line end inside a tag, a table's fostering or a dropped line feed join), and, in the second reading of a page with a line feed a browser drops, only for a page with a `<table` or `<template` (the tree drops that line feed itself except after a tag in a table's cell or caption or fostered out of it, which html5lib keeps and a browser drops), and is capped at 1 MiB of parse input summed over all the parses of one reading (`scan.EXACT_INPUT_MAX`; the second reading of a page with a line feed a browser drops has its own count, so a page may be parsed up to twice that: sharing one count would refuse a 900 KiB page the first reading alone accepts; a MiB of parse input costs about 4.6 s and 94 MiB of memory, the parses one after another: the figure recorded with the section cap, `sections.SECTION_PAGE_MAX`, commit 57af038c, 11 Nov 2026, for one parse of attribute-heavy markup; its run is not kept and this path's own cost is not yet measured) and by the same CPU and wall clocks and node and attribute caps as the section readings. Past any of them, or on ANY html5lib exception, the page is refused: `scan.ScanTooComplex` (a `ScanBusy`) for the input cap, the node and attribute caps (`htmltree.TreeCapExceeded`, a `ScanTimeout` the section readings still answer as one, with `Retry-After`), the thread's CPU clock firing inside the exact reading (`scan.ScanCpuTimeout`, likewise a `ScanTimeout` for every other caller: the simple views and the section readings keep `Retry-After`; `scan._check_deadline` raises it for the CPU clock and a plain `ScanTimeout` for the wall backstop) and html5lib's own exceptions, `ScanTimeout` for the wall backstop only (it measures contention, so a retry may help); never read as clean, never judged by the simple views alone. `ScanTooComplex` carries no `retry_after`, so the 503 is answered with NO `Retry-After` header (`app._refuse_busy_scans`) and its message (`scan.TOO_COMPLEX`: the commonest cause first, the other kinds of markup, each way out; no page content) says retrying will not help: the page has to be made simpler; the 503 body carries `"code": "page_too_complex"`, which `client._exchange` reads so the tool does not wait out a "deploy" for it (`tests/test_publish.py`, `tests/test_mcp.py`, `tests/test_client.py`, `tests/test_scan_exact.py`). The guarantee (text a conforming parser puts in the DOM is found, or the page is refused), its named limits (text a script or a stylesheet assembles; CSS `content:`; foster parenting is read since runcove-0cn27.285, `scan._may_foster` and `_dom_texts`) and the tests that hold it (`tests/test_scan_chromium.py` in the browser step of CI on every change) are in `scan.py`'s docstring.
The image sets `MALLOC_ARENA_MAX=2` (Dockerfile, `base` stage): glibc gives each worker thread its own malloc arena and never returns it, and the threads that scan large pages held 638 MB in 21 arenas of one idle process.
`REAM_RENDERER_URL` (also `ARTIFACTS_RENDERER_URL`; unset: nothing changes, the browser runs in the
service's own process as on a fresh install, in an image that has one: `full`, a plain `docker build .`) names a renderer running as its own process or pod, for resource
isolation: `python -m ream.renderd --port 8091`, from a `full` image (`runcove/artifacts-renderer`; the deployed service's
`app` image has no browser, so renderd cannot run from it). It must be `http://host:port` with an explicit port and
nothing else (no path, query, fragment or credentials), on a host other than the gallery's, `REAM_API_HOST` and
`REAM_FORMER_HOST`, or start-up refuses. Set, `thumbs.render_report` sends the stamped page there through
`renderwire.call` and never starts a browser itself (`REAM_BROWSER` is not read); a renderer that gives no usable
answer (down, slow past 30 s, busy, or an answer failing `renderwire`'s checks) stores the verdict `unchecked` with
one finding saying so, and is never replaced by a render in the service's own process. Preview answers 200 as
before, with `reason: "renderer_unavailable"` then. renderd takes no key: who may call it is the deployment's
network policy. Runbook: `docs/agent/runbooks/renderer-pod.md`. With neither it nor a browser found (an `app` image, no renderer named), start-up logs one WARNING that thumbnails, render checks and screenshots are off (`serve._warn_renderer_off`).

Tools update themselves (`src/ream/clientlevel.py`, `selfupdate.py`; decisions.md, 9 Nov 2026): every call sends
`X-Ream-Client: <level>`, `/api/v1` answers `X-Ream-Client-Min` and, for an older
tool, `-Outdated: true` (the server names no ref; tools install `main` of their own source). **Bump `CLIENT_LEVEL` and `MIN_CLIENT_LEVEL` by hand** in a commit that needs new tools. The tool installs
only from its own `REAM_INSTALL_SOURCE`, never from the server (with none set, from what uv's
receipt records: a git address, or the tools index it was installed from, reinstalled with the same
`--no-index --find-links`, never a bare package name); plug-ins installed with it (`--with`,
`--with-executables-from`) are read from the same receipt and passed back, and if one's source
cannot be repeated safely the tool does not update itself and prints the manual line;
`REAM_NO_SELF_UPDATE=1` turns it off.

**The install name is `ream-artifacts`** (decisions.md, 10 Nov 2026; `ream` on public PyPI is a
stranger's package; the commands and import names are unchanged). A tool whose receipt says `ream`
or `artifacts` hops to it on its next update, and `selfupdate._retire_old_tools` uninstalls the old
one. **The tools index must also carry a wheel under the old name `ream`**: a tool installed before
the rename runs the old self-update, which asks the index for `ream`, and with only `ream_artifacts-*`
there every such tool would stay stale for good. So the Dockerfile builds the wheel twice (the second
with only the distribution name swapped to `ream`, same version and code), `onboarding.wheels()` lists
both, and `/api/v1/tools/` and `/api/v1/tools/<name>` serve both (`tests/test_tools.py`). The documents
and install lines name only `ream-artifacts`. Do not drop the `ream` wheel while a tool with `ream` in
its receipt may exist.

The service runs on Postgres or SQLite, chosen by `DATABASE_URL` (`postgresql://…` or
`sqlite:////data/artifacts.db`). Only `src/ream/db.py` talks to a driver; SQL elsewhere must
read the same on both (`docs/agent/specs/2026-10-09-sqlite-design.md`). CI runs the suite on both.

The browser tests (comments panel, hover cards, thumbnails, shim placement) need a headless
chromium: `REAM_BROWSER=<path>`, or `chromium`/`chrome-headless-shell` on PATH; without one they
skip (`-rs` names them). CI installs Debian's chromium and runs the browser test files (those listed in `.forgejo/scripts/browser-shards.sh`
for ci.yml) serially within a job: in ci.yml in seven `browser` jobs (shards
of that list, some files dealt out by test item; the `lint (rest)` job's `browser-shards.sh check` fails if a browser test is in no shard or two), with `REAM_REQUIRE_BROWSER=1` (the parallel runs hide the browser: `REAM_BROWSER=/nonexistent/browser`), which
makes a missing browser fail the run at start instead of skipping -- so a green run of the full suite means they ran (a main run that skipped the tests, below, vouches only through the `ci/` run it matched, which ran them).

**The CI job image** (runcove-5t3oj.208; `Dockerfile.ci`): `node:22-bookworm` (the image docker-light job containers run in; pinned by digest) plus Debian's chromium, `fonts-dejavu-core` and the pinned uv (the same release and sha256 as `workflow-runner-guard.sh --install-uv`; `Dockerfile.ci` repeats those three pins and `scripts/guards/ci-image-pins-check.sh`, run by `run-selftests.sh`, fails if they differ). No repo code, no secret. The `ci-image` job of ci.yml (`deploy-docker`, main only, never a `ci/` branch) builds it when `git.tenfourty.site/ream-ci/ream-ci:ci-<first 16 hex of sha256 of Dockerfile.ci>` is not in the registry and prints one line, `CI-IMAGE image=<ref>@sha256:<digest>`; a change to `Dockerfile.ci` lands first, then the digest is moved by hand to that line in every ci.yml job that names it. Those jobs (`lint`, `smoke`, `scaling`, `postgres`, `sqlite`, `browser`) run as `container: image: git.tenfourty.site/ream-ci/ream-ci@sha256:<digest>` and install neither uv nor chromium; the pull uses the job-level `credentials:` of `ream-ci-registry`, a read-only account in the org `ream-ci` (secret `REAM_CI_REGISTRY_READ_TOKEN`). `scripts/guards/ci-image-digest-check.py` (in `run-selftests.sh`) fails unless every ci.yml pin is `@sha256:<64 hex>`, all one digest and not all zeros, and no `runcove/ream-ci` reference is left. Runbook: `docs/agent/runbooks/ci-logs.md`.

**ci.yml's layout** (runcove-5t3oj.208; one serial pass took 78 min): `lint` x3, in parallel (`scripts/guards/run-selftests.sh --part`: `ggshield` is the ggshield-gate selftest, `runner-guard` the workflow-runner-guard selftest, `rest` is ruff, every other guard selftest and scan, the script selftests, the shard check and `run-selftests.sh --check-parts`, which fails if a guard check is in no part or two), the suite in three kinds of job, each cut by `.forgejo/scripts/suite-shards.sh` (which holds the counts and what a shard runs; the one `suite` job of four shards ran five steps in turn and took 16-21 min): `scaling` x3 (the timing tests, serial, dealt out by their seconds, longest first, `REAM_TEST_SHARD_BY=time`; about 400 s of test work each), `postgres` x3 (the suite on Postgres, once; about 450 s each quiet) and `sqlite` x3 (the suite on SQLite, no Postgres service, then again with `REAM_PLUGINS=none` and no plug-in installed, which proves core stands alone and was the `core-bare` job: that run is on SQLite only, since 9 Dec 2026, `docs/decisions.md`; about 450 s each); a `postgres` or `sqlite` shard keeps every n-th test of the sorted list (`REAM_TEST_SHARD=i/n`); `tests/conftest.py` `_select_shard`, proven a partition by `tests/test_shard.py`, and `suite-shards.sh check` (in `lint (rest)`) fails if collecting the suite errors, if a job's matrix is not the script's count, or if `shard_of` places a collected id in no shard or two of any kind; that the dealing is a partition of any list is `tests/test_shard.py`'s to prove, not the check's), `browser` x7 (about 470 s of test work each; the dealing and its estimated seconds are in `.forgejo/scripts/browser-shards.sh`), and `test`, a
gate that is green only when those are: `core-lock` needs `fast-gate` and `image`, not `test`, and `core-lock` is the check homelab's CI watcher
(`scripts/forge-ci-check.sh`) judges for this repo; the gate keeps the name `test` for continuity, and it stays a failing check on a main commit whose full suite is red. The fast gate (`fast-gate`, on `ci/` branches too, skipped with the suite when `prior-pass` says `true`; a `ci/` run must show `smoke` and `fast-gate` green for `prior-pass` to vouch for its tree; only `core-lock` is main-only) is green when `lint` and `smoke` are; `smoke` runs the few core files named in `.forgejo/scripts/smoke.sh` (publish, the secret scan, API keys, the gallery and its start-up) on SQLite on one slot, and `smoke.sh check`, in `lint (rest)`, fails if a named file is gone, `core-lock`'s `needs` drift, or its `if:` holds a status function (`always()` and the like would let it run past a red gate). Every pytest call prints `--durations=30`. To use more or fewer slots change the shard lists and the script's count together (`COUNT_<kind>` in `suite-shards.sh`, the browser `SHARDS`; the checks fail if they differ). A run holds 20 slots (lint 3, smoke 1, scaling 3, postgres 3, sqlite 3, browser 7), plus three for seconds (`prior-pass`, `test`, `fast-gate`), of the house's 20. A plug-in's breaker state and failure counts are shared
through the `sink_breaker` and `plugin_failure` tables (`sinks.bind`).

**A push to `main` skips the tests when a `ci/*` run already passed its exact tree** (runcove-5t3oj.208; docs/decisions.md,
8 Dec 2026): we land by fast-forward, so main's re-run proves nothing new. The `prior-pass` job
(`.forgejo/scripts/prior-pass.py`, selftest `--selftest`, also run in that job) asks the forge's API, with the job's own token (not read only: Forgejo's actions token may write; the script sends only GETs and refuses redirects),
for a successful `ci.yml` push run on a branch under `ci/` whose commit has the same git TREE as the pushed commit (a rebase
changes the sha, not the tree; the forge's `tree.sha` of a commit is the commit's own sha, so the tree id is computed from the root tree's entries and must equal `git rev-parse <sha>^{tree}` of the job's checkout, else the answer is "run") created within 7 days (a missing or unparseable date does not count) and whose jobs show `test` (the gate), `smoke`, `fast-gate`, every `lint` part, and every `scaling`, `postgres`, `sqlite` and `browser` shard `success`. A run on
`main` never counts. Only on a positive match is `skip=true`: every `lint` part, `smoke`, `scaling`, `postgres`, `sqlite` and `browser` then skip, `test` and `fast-gate` accept exactly that
(all of them skipped, `prior-pass` succeeded, `skip` true), and `image` and `core-lock` run as before. **Fail closed:** no token, a
network error, a timeout, an HTTP error, an answer of an unexpected shape, a run still going, anything else but a match gives
`skip=false` and the whole suite runs (a failed lookup of one candidate commit skips that candidate only); a ci/ branch, a manual dispatch and a [skip ci] commit never skip. Because the tree matches, that
run used this very workflow file and these very tests. If the `prior-pass` JOB itself fails (checkout, its timeout, its selftest), the test jobs are skipped and `test` goes red, on any ref, `ci/` branches included. A rebase or an edit to any file, a doc included, is a new tree and runs the suite.

**On the management machine, never run the test suite** (Jeremy, 13 Oct 2026: no test-suite runs there). A small
gallery or UI fix lands on `main` after lint and its named test file; `main`'s CI runs the full suite and a red
`main` is fixed forward by whoever landed it, however long that takes, never reverted (docs/decisions.md, 9 Dec 2026). Any other change, and always
security, secret-scan, CI-gate and release code, is pushed first to a `ci/<name>` branch: CI runs the full suite
on it and never builds an image or deploys from it. Land on `main` once that run is green, then delete the branch.
Reading a run's log without a browser, safely: `docs/agent/runbooks/ci-logs.md`.

**Old names work for good** (docs/decisions.md, "Ream inside the code too"). The package is `ream`;
`import artifacts` and `artifacts.<module>` give the same module objects as `ream.<module>` (the
shim in `src/artifacts/`). Every setting is `REAM_<NAME>`, and `ARTIFACTS_<NAME>` is read as well
(`envnames.py`): set to the same value is fine, set to different values refuses to start, naming both
variables and no value. The `artifacts-*` commands, the `X-Artifacts-*` headers (both sets are
sent) and the `artifacts.plugins` entry-point group stay. Never renamed, because stored or
published: the SQLite `artifacts_now()`, cookie names, `data-artifact-*` attributes,
`<!--artifacts:updated-->` markers, table and column names, `service_meta` keys, event kinds. The
`artifacts-key` wrapper reads only `ARTIFACTS_SEAT`.

**Declare which session you are on every publish.** A key may be shared by several sessions;
without a label a page says only which KEY published it. `REAM_SESSION="<agent>/<session
ref>"` rides on the page, version, decision and events. A page published without it stays
unattributed until its next real change -- an identical republish mints no version.

**A push to `main` asks to deploy.** CI runs the fast gate (`lint` and the smoke set; the full suite runs alongside and does not hold the deploy), builds the `app` image (no browser) and pushes it as
`runcove/artifacts-core:<sha12>`, and the `full` image (the browser) as `runcove/artifacts:<sha12>` and
`runcove/artifacts-renderer:<sha12>`, and each of the three is also pushed as `runcove/ream:<sha12>`, `runcove/ream-core:<sha12>`
and `runcove/ream-renderer:<sha12>` with the same digest (the job fails if a Ream name's digest differs; the old names stay what the job outputs
and `core-lock` reads, until the contract step); the core and renderer digests differ: CI refuses a core digest equal to the full (renderer) one, and
ream-homelab's pin (`pin-pr.sh --check-renderer-lock`) is to refuse a `renderer.lock` digest equal to `core.lock`'s (that check is
added in ream-homelab, separately from this repo's change). Then the `core-lock` job (`.forgejo/scripts/core-lock-pr.sh`, secret
`CORE_LOCK_TOKEN`) opens a PR on `runcove/ream-homelab` moving its `core.lock` to that image (and `renderer.lock` to `runcove/artifacts-renderer:<sha12>` when that image was published), set to merge when that
repo's checks succeed. ream-homelab builds the deployed image and its `flux tags` step pushes it as a `main-*` app and renderer pair to the
`ream-deploy` org; production follows those pairs through homelab's lander (it commits the image lines to homelab main, Flux deploys them), and a
rollback is homelab's hand pin (their rollback notes). There is no pin PR any more. Core's own `pin` job (`pin-pr.sh`) is off. How it flows, and rollback: `docs/agent/runbooks/image-from-ream-homelab.md`.

After changing a CLI, reinstall it where agents run it (`uv tool install <checkout> --force`).

**The owner is a setting** (`docs/agent/specs/2026-11-04-core-and-plugins-design.md`, 3.2). The one
person who reads the gallery is `REAM_OWNER_ID` (default `owner`; lower-case letters, digits,
hyphens), `REAM_OWNER_NAME` (default `the owner`) and `REAM_OWNER_PRONOUN` (`they`, `he` or
`she`; default `they`), read at call time through `settings.current()`; a test changes them with
`settings.override(...)`, and the suite runs as our deployment does (`jeremy`/`Jeremy`/`he`, set in
`tests/conftest.py`). The id is **stored** (`by`, `author`, `answered_by`, `actor`, a folder's owner),
so the first start records it in `service_meta` and every later start refuses a different one
(`owner.check`). A deployment whose rows say another id sets the variable to that id; to move a
database to a new one run `artifacts-admin change-owner <new-id> [--dry-run]`, then set the variable
and restart. The owner is **person #1**: `owner.check` seeds a `person` row with that id, and a gallery handler
that acts for "the request's person" takes `people.CURRENT` and uses `person.id` rather than
reading settings (values identical today; sign-in for other people comes later). Every remaining
read of the owner id (call, `.owner_id` attribute, import) is classified in `tests/test_owner_id_sites.py`:
a new one fails it until you say whether it is the request's person, the page owner or the deployment
seed. The same test fails for a gallery write route that does not depend on `people.current`.
Read marks, preferences and pins are per person (slice 2): `page_read` (person, artifact_id),
`human_pref` (person, key), `page_pin` (person, artifact_id, pinned_at; `artifact.pinned_at` is kept only as a
record and neither read nor written), `frame_pass.person`. **There is no image rollback for this schema change:**
an older image on a migrated database fails on every page open (its `mark_read` inserts into `page_read`
without `person`, and its `ON CONFLICT (artifact_id)` matches no unique key), and pins made meanwhile are lost
going forward. On SQLite, restore the newest nightly snapshot (`docs/agent/runbooks/sqlite.md`, § "A real restore (a
corrupt or lost database)"); writes since it are lost, so take a snapshot just before upgrading. On Postgres, restore the
deployment's own pg_dump backup (this repo has no runbook for that). Otherwise roll forward with a fix. The gallery passes the request's person
(`store.mark_read`, `store.set_pinned(person=)`, `holds.set_review_mode`, `inbox.gather(person=)`); agent
routes and MCP read and write the owner's (`folders.his()`), with no key twin for a person's own state.
`change-owner` moves their `person` columns too. SQLite step 37 and the end of `schema.sql` do the move.
`change-owner` refuses (`owner.Refused`, printed as `refused: ...`, nothing written, a dry run too) a new id that a `person` row,
an `mcp_agent.person`, an `mcp_app.person`, an `agent_person.person`, a `folder.owner` or a `folder_alias.owner` already holds: the move would collide with that row (`owner._HELD_BY`).

No agent may be named the owner id. Do not write the id as a literal in code: read
`settings.owner_id()` (SQL takes it as a bound parameter).

## Safety rules

### Secrets

- **Never read a credential file, sops file or token file into a transcript** -- no `cat`,
  `grep`, `-A/-B/-C`, `source`, `less` or `sops -d`, not even "to check the format". Extract ONE
  key into a variable *inside a script* and print counts, never content. Never put a secret on a
  command line.
- **Never write or create a credential file for a human to fill in.** A file an agent writes
  joins edit-tracking, and the human's next edit is injected into the transcript with no tool call
  at all. Give the path and key names in prose; the human creates the file.
- A value that reaches context survives compaction and is re-emitted in the summary.
- A secret in an image is a different question from one in a commit: the image is pushed to a
  registry.

### Changing live systems

- **Never gate a destructive step on an untested predicate.** A broken wait-loop returns empty and
  reads as "all clear". Assert positive counts, not the absence of bad output.
- **Prove each arm of a gate with the literal input the real call will pass.** A deploy waiter
  that proved both arms with a full image tag reported a false TIMEOUT on a real deploy because the
  real call passed a short hash.
- **An in-place edit kills every process still running the old bytes.** bash reads a script
  incrementally, so rewriting a running script makes it resume mid-token and die with a syntax
  error on a file that passes `bash -n`. Stage `<script>.new` on the same filesystem, validate it,
  then one atomic `mv`. **A syntax error in a script that passes `bash -n` means the file changed
  under a running process.**
- **`pkill -f <pattern>` matches the shell that is running it.** Kill by PID from `pgrep`,
  skipping `$$`, or keep the job id.
- **Test end-to-end, not just the port.** A function that returns the right string in the
  container is not the same claim as a reader seeing it on the page; say which one you checked.

### The guards this repo enforces

**They only protect a clone that has run `lefthook install`** -- do that first in any new
checkout; `scripts/guards/run-selftests.sh` tells you whether this one is protected.

| When | What is refused | Override |
|---|---|---|
| pre-commit | a secret in the staged change (ggshield), or a scan that could not run or did not provably finish (ggshield missing, no key, no network, a report that is not complete) | `GGSHIELD_SKIP=1` on your own machine (logged as nothing scanned); refused where `CI`, `FORGEJO_ACTIONS` or `GITHUB_ACTIONS` is set |
| pre-commit | a credential handed to a process as an argument | none — fix the call |
| pre-commit | ruff and shellcheck findings in staged files | none |
| prepare-commit-msg | `--amend` / `-c` / `-C` / `--fixup` / `--squash` | `AMEND_OVERRIDE=1` |
| prepare-commit-msg | …of a commit already on a remote | **also** `AMEND_PUSHED_OVERRIDE=1` |
| commit-msg | a non-conventional subject; a `Co-Authored-By` or "Generated with Claude Code" line | `COMMIT_MSG_OVERRIDE=1` |
| pre-push | an outgoing range that is not the count you announced | none: `PUSH_COUNT=N git push` |
| pre-push | a push of a `sec/*` branch or tag, or of the commits of a local one under any name (`HEAD~0`, `@{-1}`, a raw id, a merge), to any remote that is not exactly `runcove-sec/artifacts-sec` (the staging path for an embargoed fix, `docs/agent/runbooks/embargoed-fix.md`) | none |
| pre-push | ruff findings, or unformatted files, anywhere in `src`/`tests` | none — `uv run ruff format <files>` |
| CI selftest step (`run-selftests.sh`); run it by hand before pushing a workflow change | in `.forgejo/workflows`, any file's job (a `sec.yml` is a file like any other; none is special) without `github.repository == 'runcove/artifacts'` as the FIRST top-level `&&` conjunct of its `if:` (the `if:` is read exactly as written: a value with `${{` must be exactly `${{ ... }}` with nothing before or after it, a bare one has no leading or trailing whitespace, `[`, `]`, `{` or `}` outside a string literal is refused, `${{` and `}}` are refused even inside a string literal, and the whole `if:` must parse with the evaluator's lexer (only space, tab, newline and carriage return as whitespace outside a string literal; a word is letters, digits and `_ - . *`; a number is exactly the decimal form `-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE]-?(0|[1-9][0-9]*))?` or the hex form `-?0x(0|[1-9a-fA-F][0-9a-fA-F]*)`, an integer fits 32 bits and a float is finite; any control character in 0x00-0x1F or 0x7F (C1 controls are not checked, as the lexer accepts them) but tab, newline and carriage return is refused anywhere, a string literal included; more than 50 nested parentheses is refused) and grammar) (during the forge repo's rename to `runcove/ream`, step 2 of 9, the conjunct may also be `github.repository == 'runcove/ream'` or a parenthesised `||` of only those two equality tests, `FORGE_REPO` in the guard; contracted back to `runcove/ream` alone after) or whose `runs-on` names the `runcove-sec` label (or is an expression); in `.github/workflows` (absent is fine), any job without `github.repository == 'tenfourty/ream'` (the public GitHub mirror) as such a first conjunct, read the same way, or on `runcove-sec` (the private staging copy has no CI and its runners must never take a public job: `workflow-runner-guard.sh`) | none — fix the workflow; it fails closed, also on a missing `.forgejo/workflows` or PyYAML |

The secret scan is the exception to "degrade to a SKIP": it refuses when ggshield is missing or
cannot scan, and only `GGSHIELD_SKIP=1` lets that through, saying loudly that nothing was scanned; that switch is for a
person's own machine and is refused where `CI`, `FORGEJO_ACTIONS` or `GITHUB_ACTIONS` is set. A scan passes on its report, not on
ggshield's exit status alone (`scripts/guards/ggshield-judge.py`, run with `python3 -I`): exit 0, a JSON report that parses and holds
no errors entry, the scanned commit listed in it once, one file result for each document ggshield sends for it (the judge predicts those with git under the gate's pinned settings, and reads the `--config-path` file), and no error line in ggshield's other output; anything less refuses. Because
ggshield's pre-commit scan has no JSON report, the gate scans the staged change as one commit made from a copy of the index (no ref
moved, the index untouched). It
runs ggshield with `GITGUARDIAN_DONT_LOAD_ENV=1`, `--config-path` on an empty temporary file and `--instance` on the default dashboard, so the
scan uses only its own fixed settings. It skips only on exactly `GGSHIELD_SKIP=1`, and refuses a `ggshield`, `python3` or `git` that resolves inside the working tree. It is started as `/bin/bash -p`, and before it runs any helper it refuses a `PATH` entry that is empty, relative or inside the working tree (a missing one is read through its nearest existing parent, resolved physically; a dangling link in it refuses), a `GIT_DIR` or `GIT_WORK_TREE` that does not name the repository it runs in, and a control character (a newline) in the directory it runs in, in `PATH`, in `GIT_DIR`, in `GIT_WORK_TREE` or in the `.git` file; its own `git` calls and ggshield's run with `core.fsmonitor` off. ggshield reads the commit with `git show`, where textconv and the `diff` attribute apply, and the gate's own `write-tree` runs a filter driver, so before those it refuses any `diff.<driver>.textconv`, `.command` or `.binary`, `filter.<driver>.clean`, `.smudge` or `.process`, or `attr.tree`, read with `--includes` as its own git and as ggshield's git read them, whether or not an attribute uses it today (attributes can come from a staged `.gitattributes`, `info/attributes`, `core.attributesFile` or the XDG file; git-lfs's `filter.lfs.clean`, `.smudge`, `.process` and `.required` are accepted only at exactly their stock values (`git-lfs clean -- %f`, `git-lfs smudge -- %f`, `git-lfs filter-process`, `true`; an identical value repeated across files is fine, a differing one is refused); any other `filter.lfs.*` key or value, any `lfs.extension.*`, or any other filter driver is refused; because that driver is let through, a changed path with a `filter` attribute set to anything is refused, from any source, read from the working tree and from the index alone, and so is a changed path whose new blob is a git-lfs pointer (at most 1024 bytes), because the content behind a pointer never reaches the scan (read as git-lfs's decoder reads it: whitespace trimmed, CR at line ends cut off, the `git-lfs`, hawser or `git-media` version line first; `skip_lfs: true` in `lefthook.yml` is only the second wall, since a personal `lefthook-local.yml` can turn it off and a manual `git lfs push` uploads whatever `.git/lfs/objects` holds), and it refuses a changed file whose `diff` attribute is unset (`-diff`, `binary`). For ggshield's git it unsets `GG_GIT_CONFIG`, `GIT_ATTR_SOURCE`, `GIT_EXTERNAL_DIFF` and `GIT_DIFF_OPTS`, ignores replace refs, grafts, notes and the commit-graph, reads pathspecs literally, runs from the top of the tree (ggshield names paths from the top but runs git where it runs), and pins the settings measured to change its patch (`SCAN_PINS` in the script, `log.showRoot` among them); `GIT_CONFIG` and `GIT_SHALLOW_FILE` are dropped for every git call, and it refuses when the shallow list names the commit made for the scan or when that commit's stored object does not hash to its id (its id can be predicted), or when an object on HEAD's side of the change does not: HEAD's commit, its tree and every tree and blob the comparison reads on that side (git does not check those ids when it compares; a file added and a submodule's id have none to check, and the scanned commit's own tree and blobs are not hashed). For a scan that would pass, the settings, attributes, shallow list and those objects are read again after it and any change refuses (a change made and undone during the scan is not seen). Only the settings and variables measured are covered, not every one git has; the header lists them. It also trusts, as limits, `GIT_INDEX_FILE` (git exports it in a pre-commit hook) and a `core.worktree` in `.git/config`. What still runs before it, and is not checked, is lefthook's own `sh`, the interpreter path (`/bin/bash`) and the environment the gate inherits (it drops `BASH_ENV`, `ENV` and the `PYTHON*` start-up variables for ggshield, not the proxy or CA ones). It also refuses when the index cannot be found, or when the scanned tree is not exactly what is staged (an intent-to-add entry aside). It refuses, too, when one of git's listings of the change does not finish within 120 s; `GGSHIELD_LIST_TIMEOUT` can only lower that bound, never raise it. The other guards but `workflow-runner-guard.sh` (which fails closed) still degrade to a
clean SKIP when their tool is missing, saying so loudly. Each has a `--selftest`; CI runs all of them, plus the whole-tree scan for credentials on a command line, on every
push. CI does not run ggshield. lefthook's own skips (`LEFTHOOK=0`, `git commit --no-verify`) are outside the gate: nothing
in this repo stops them, so the secret scan runs only where the hook does.

What is NOT mechanical, and still yours to hold:

- Stage explicit paths; commit with a pathspec. `git commit -- <paths>` commits the **working
  tree** of those paths, so read `git status --porcelain -- <paths>` first.
- Never `git stash` in a tree another session might share.
- **`git reset --hard` discards uncommitted work in tracked files.** Prefer `git checkout <ref>`
  or reset a single path.
- Announce a push, with hashes, before making it, and verify what actually went out against the
  remote (`git merge-base --is-ancestor <hash> origin/main` after a fetch). `PUSH_COUNT`
  mechanises the count, not the hashes, and a rebase keeps the count and changes every hash.
