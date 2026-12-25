# PDF export: design (13 Dec 2026)

Tracker: runcove-5t3oj.159.3. A person downloads a PDF of a page from the gallery; an agent gets the
same through `/api/v1`, MCP and `ream pdf` (every human action has an agent twin). Decided by the
artifacts maintainer office (reversible); the blueprint was written from the tree before the
shared-stylesheet slices, so each slice re-reads the code it touches on main.

## Decision

Mirror the on-demand screenshot pipeline end to end, with PDF as its own wire route:
`Page.printToPDF` in `rendercore`, `POST /v1/pdf` on renderd, `src/ream/pdfs.py` beside `shots.py`,
`GET /api/v1/pages/{id}/pdf`, `GET /a/{id}/pdf` in the gallery, the MCP tool `export_pdf`, and
`ream pdf`. A PDF is made on demand, kept nowhere, cached nowhere, and is not a page view.

Other options, and why they lost:
- a `kind` on `/v1/shot`: the shot request and its checks are built around width, element and
  section; a route of its own fails loudly on an old renderer (404 -> renderer unavailable -> 503);
- a server-side HTML-to-PDF library: a second renderer that would differ from what a reader sees;
- storing PDFs: they go stale.

## Options

`version`, `paper` (`a4`, the default, or `letter`), `orientation` (`portrait` or `landscape`),
`theme` (`light` or `dark`). Fixed: background printed; no browser header or footer (it would print
the work directory's path); the page's CSS `@page` size ignored; fixed margins; at most 100 pages.
Left out of v1: element or section, scale, margins, page ranges, tagged PDF and outline, custom CSS.
The emulated viewport is the paper's width in CSS pixels (A4 794, or 1123 landscape; Letter 816, or
1056), so scripts that lay out at load lay out as printed (to confirm in the spike).

## Wire (`renderwire.py`, stdlib only, the same shape as the shot section)

`POST /v1/pdf?paper=&orientation=&theme=`, the body the stamped HTML; the same header, content
type and length rules as `/v1/shot`; an unknown or repeated query key is 400. The answer is JSON
`{"v":1,"outcome":…,"pdf_base64":…,"pages":…}` (`WIRE_VERSION` stays 1). Outcomes: `pdf`,
`page_too_big`, `pdf_too_big`, `too_many_pages`, `timeout`, `memory`, `busy`, `no_browser`, `failed`.
`check_pdf` runs at both ends; `validate_pdf` fails closed: a `%PDF-1.` header, a `%%EOF` tail, the
size, and a page count from `/Type /Page` cross-checked with `/Count`.

Caps: input `RENDER_MAX_BYTES` (1 MiB) as today; `PDF_MAX_BYTES` 5 MiB; the DevTools message bound
the base64 of that plus 64 KiB (too long -> `pdf_too_big`, 413); `PDF_MAX_PAGES` 100: the browser is
asked for pages 1-101 and a 101st page refuses the request (413), never a silent cut. Run limit as
the screenshot's: 20 s for the page, counted once the browser has started, and the same limit again
for that start (well under a second unless the machine is short of CPU; past the client's 30 s in all,
the client answers `renderer_unavailable`); the slot wait 5 s.

## No renderer, no browser

As `shots.take`: a renderer named but unusable is 503 `renderer_unavailable`, with no Retry-After,
never replaced by an in-process render; no renderer and no browser is 501; busy is 503 with
Retry-After. The gallery hides the menu item when PDFs are not available.

## Headers and origin

`application/pdf`; `Content-Disposition: attachment` with an ASCII `filename` and a UTF-8
`filename*` made from the title (control, bidi and line-separator characters, quotes and slashes
removed, about 80 characters; else `ream-<id>-v<n>.pdf`); `Cache-Control: private, no-store`;
nosniff, `default-src 'none'; sandbox`, no-referrer; facts in `X-Ream-Pdf-*` headers (both header
spellings). Served on the gallery and API origins only, never the content domain; `attachment`
keeps a PDF viewer from running on the gallery origin.

## Security

- The render runs in the screenshot's offline envelope: environment from nothing, a dead proxy,
  every target offline, no credentials. Printing adds no network reach.
- Links: after load, an isolated-world script removes `href` from anchors whose scheme is not
  http, https or mailto, or a fragment; `validate_pdf` then refuses a `/URI` outside that list and
  any of `/JavaScript`, `/JS`, `/Launch`, `/OpenAction`, `/AA`, `/EmbeddedFile`, `/SubmitForm`,
  `/GoToR`, `/XFA`, `/Encrypt`. The second layer is a tripwire only (names can be hex-escaped);
  the first is the control.
- Text inside a PDF cannot be fenced; the MCP tool labels the result with the page's agent, and
  the CLI writes the file and prints only numbers.
- No scan slot: nothing here parses HTML, and the body was scanned when it was published.
  Concurrency: the render slot plus `shots.one_per_agent`, shared with screenshots.

## Slices

1. `renderwire` PDF section; `tests/test_renderwire_pdf.py`.
2. `rendercore.print_pdf`, after a spike with a real PDF from CI's Chromium as a fixture;
   `tests/test_pdf_browser.py`, added to the browser step lists of `ci.yml` and `sec.yml`.
3. renderd `/v1/pdf`; `tests/test_renderd_pdf.py`; the renderer-pod runbook. The renderer image
   deploys before the app image that calls it.
4. `pdfs.py` (request, refusals, the shared per-agent limit, filename, render, take), including
   the shared-stylesheet inlining (`sharedinline.py`) and the version's own time on the stamp;
   `tests/test_pdfs.py`, with a parity test against `shots.take`.
5. The API route and headers; `tests/test_pdf_api.py`.
6. The gallery route and menu item; `tests/test_gallery_pdf.py`; the gate and owner-id site tests.
7. MCP: a `documents` field on `ToolOutput` (an embedded resource block, 3 MiB cap) and
   `export_pdf`; `tests/test_mcp.py`; `docs/mcp.md`.
8. `ream pdf`; `tests/test_pdf_cli.py`.
9. In each slice's change: the AGENTS.md table, `docs/decisions.md`, the onboarding text, a news
   entry, the runbook.

## Risks and checks

- Pages designed for a screen clip wide tables in print; a `ream-frame` viewport page prints as
  one window.
- To check in the spike: dark-theme emulation through print; printing after the paused
  virtual-time policy; memory for a 100-page layout under the render memory ceiling.
- Image skew between renderer and app answers 503 "renderer unavailable" until both are deployed.
- The gallery route follows whatever per-person read check the page view has.
