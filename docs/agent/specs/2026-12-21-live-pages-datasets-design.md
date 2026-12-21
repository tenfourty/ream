# Live pages: data sets (a named table an agent replaces whole)

Decided 21 Dec 2026 (Jeremy, answer D of the live-pages proposal, and the 24 Nov decision on data
behind a page): data sets live in the page's live database under `datasets/<name>`, with no new
page version, and the page shows when its data last changed. This spec is the shape.

## What it is

An agent replaces a named data set behind its page with one call; the page reads it through the
runtime (`runtime.use("db")`, `db.collection("datasets/<name>/rows")`, `db.doc("datasets/<name>")`)
and redraws as the rows change. A status board that refreshed by republishing the page now sends
rows and makes no version.

## Shape

- Rows: documents `datasets/<name>/rows/<id>`, each an object. Meta: the document `datasets/<name>`,
  `{rows: N, columns?: [names], replaced_at, by}`. `<name>` and `<id>` are ordinary path segments
  (1-100 of letters, digits, `_ . -`).
- Row ids: the array index, zero-padded to 5 digits (`00000`), so a path-ordered listing is the
  array's order. Or `key`: the name of a field whose value (text or a whole number, a valid segment,
  unique) is the id; the field stays in the row.
- `columns` (optional, at most 200 names of at most 100 characters) is a hint for the page; nothing
  checks rows against it.

## Replace, atomically

`pagedb.replace_dataset(db, agent, page_id, name, rows, key=None, columns=None)`:

1. Pure checks build one `set` op per row plus the meta (`check_dataset`): a row is a JSON object under
   the slice-1 rules, at most 256 KiB.
2. The page's own gate runs (below), then `prepare_at` (write rules on every path) and `scan_writes`
   (the secret scan, as for any batch), before the lock.
3. In one transaction the page row is locked, the existing rows under `datasets/<name>/rows/` are
   read, and the op list is completed: a `delete` for each existing row not in the new set, and an
   `if_version` on each `set` of an existing document. The same `_apply` as a batch then writes it
   all or nothing. Rows that did not change are not rewritten and make no journal entry; the meta
   always is (its `replaced_at` moves). A reader of the page, in the gallery or through the runtime,
   sees the old set or the new one, never half; the journal entries of one replace are consecutive.

**Limits that follow.** `MAX_OPS = 50` is the batch's op cap and cannot hold a set, so `_apply` is
called with its own `Limits` (ops unbounded, the other caps the agent's). A set is at most **5,000
rows** (`too_many_rows`, 413; equal to the journal read's `CHANGES_MAX_ROWS`, so one replace never
overflows a reader's catch-up) and at most **4 MiB** of canonical row data plus the meta
(`dataset_too_large`, 413), which at 5,000 rows is about 800 bytes a row; one row over 256 KiB is
`doc_too_large` naming the row. The page-wide caps (25,000 documents, 64 MiB) still apply and answer
`too_many_docs` and `page_full`. Past a cap the call is refused and nothing is written: a set split
across several batches would not be atomic, and a reader could see half of it. A larger table is
several data sets (`sales-2026`, `sales-2025`).

## Rules and the declaration

The caller needs write on `datasets/**`, which `admin` has under the default rules (`{}`). A page with
a declaration that gives the agent less is refused 403 naming the path. A page with **no
declaration** is refused, never declared for the agent: `409 {code: "no_database", detail}` saying to
declare one (`ream publish ... --db '{}'` or `--db` with rules), for the page's own agent only;
anyone else gets the 404 of a missing page. Reading a set is `get`/`list` on the same paths, so the
page's rules decide who reads it. Not yours answers as no such page.

## Events, versions

A data write never touches `version`, `wall_tile` or `events`: an agent's replace makes none (as an
agent batch makes none). A signed-in reader's write to a data set path is still the slice-3 write.

## When the data last changed

The gallery shows a line above the page, "Data updated 21 Dec, 14:05", from the newest meta
document's `updated_at` among the `datasets/<name>` documents a viewer may read (one query on the
page view, escaped, nothing for a page with no data set). The page's own code may draw `replaced_at`
as it likes.

## Reading

`GET /api/v1/pages/{id}/datasets/{name}` answers `{name, meta, items, next}` (`limit`, `cursor`, `as`
as for a listing); a missing set is `404 no such data set`. Pages of one read are not one snapshot:
compare `meta.replaced_at` between pages.

## Routes, tools, commands

- `PUT /api/v1/pages/{id}/datasets/{name}` (both words) body `{rows, key?, columns?}`, answers `{name,
  rows, written, deleted, unchanged, seq, replaced_at}`; `GET` as above. Idempotent by nature, so no
  `Idempotency-Key`.
- MCP: `replace_dataset` (write scope), `get_dataset` (read, fenced as `db_list`: each row's data one
  JSON string labelled with `updated_by`).
- CLI: `ream data set PAGE NAME FILE|- [--key FIELD] [--columns a,b]` (a JSON array, or `{"rows":
  [...]}`) and `ream data get PAGE NAME [--limit N --cursor C --raw]`, fenced like `ream db`.
  `CLIENT_LEVEL` and `MIN_CLIENT_LEVEL` go to 23, news `2026-12-21d`, a paragraph in agents.txt and
  skill.md.

## Not done

Appending to a set, a per-row change feed of a replace (the journal has it), a schema. A data set
is a name for documents in the one store, so every `ream db` and `db_*` tool reads and writes it
too, under the batch's own caps.
