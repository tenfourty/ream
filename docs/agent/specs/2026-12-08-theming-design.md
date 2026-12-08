# Theming: an install gives Ream its own look (design, 8 Dec 2026)

Tracker: runcove-5t3oj.89. Status: design; slices 1 to 5 built; questions 1, 2 and 4 answered (a). Lines marked
*unverified* were not read when this was written.

## Decision

A theme is a **data file, not a plug-in**. `REAM_THEME_FILE` names a TOML file that overrides a
fixed subset of the named design values (light and dark colours, font stacks, optionally the mark).
It is parsed and validated once at start-up; a bad theme stops start-up. It is applied as one extra
`:root{...}` token block after the standard one, so every existing `var(--name)` rule follows it and
no rule or layout can change. The block reaches the gallery's stylesheet, `/_shared.css` (and the
templates built from it), and a read-only `GET /api/v1/theme`, the agents' twin.

## Hooks it relies on

- `design.VALUES` (`src/ream/design.py:31-163`) names every colour, shadow, font and size;
  `ROOT_CSS` (`:181-187`) is the generated `:root` block. `gallery._CSS = design.ROOT_CSS + _RULES`
  (`gallery.py:1281`), pinned by `tests/test_design_values.py`, which also refuses raw colours, raw
  font stacks and `--x:` definitions in rules.
- Radius is not a token (literals in the rules); spacing is (`--space-*`).
- Pages have their own token block: `templates/_shared.css:4-28`, with values that differ from the
  gallery's (`--paper`, `--muted`) and page-only names (`--wait`, `--bar`, `--bar-soft`, `--rule`);
  three places hard-code a font stack (`:32`, `:78`, `:113`).
- `/_shared.css` is served from the content origin (`content.py:1113-1128`), built by
  `templates.shared_css()` (`templates.py:93-113`), ETag a content hash, `max-age=300`. Templates
  splice the same CSS between sentinels (`scripts/sync-templates.py`). Markdown pages inline the
  shared sheet at publish (`markdown.py:20-24`).
- CSP needs no change: gallery `style-src 'self' 'unsafe-inline'`, no `font-src`
  (`gallery.py:98-138`); content origin `style-src 'self' 'unsafe-inline'; font-src 'self' data:`
  (`content.py:36-41`).
- Settings: a `Settings` field, an `_ENV` entry, `problems()`, `validate_for_serve` collecting every
  problem at once (`settings.py`). `REAM_SINKS_FILE` is the TOML-file precedent.
- Not a plug-in: a plug-in may not supply gallery pages, plug-in failures are isolated while a
  theme must fail loudly, and core runs with `REAM_PLUGINS=none` (`docs/plugins.md`).
- The renderer reads no theme (`RENDERER_SETTINGS`, `settings.py:834`); renders show it only when
  the page's HTML carries it.

## What a theme may and may not change

**May (v1):** colour tokens, each with a light and a dark value: `paper ink muted card well line
line-hover accent accent-soft accent-ink on-accent on-chosen chip chip-hover mark-ink mark-lift`;
the page chart hue `bar` (`bar-soft`, `rule` derived); fonts `sans` (sets `--sans`, `--sans-system`,
`--sans-short`), `display`, `mono` (sets `--mono`, `--mono-short`), installed fonts only; the mark
and favicon (slice 5).

**May not:** rules, selectors or layout (tokens only, so the via line, agent attribution, pins and
the waiting badge cannot be hidden or moved); status colours (`ok now now-solid on-now danger
danger-soft on-danger connect-err connect-ok backdrop pin-fill wait`: a theme must not make
"destructive" look benign or "waiting" look quiet; sign-in and consent screens inherit that);
shadows, type sizes, spacing (v1); origins, CSP, sandbox; the product name (stays `REAM_PRODUCT`).

A new `Value.kind` column (`colour | font | locked`, default `locked`) makes the allowlist data;
`docs/brand.md`'s table gains a "Themable" column, kept equal by the existing test.

## File and validation

```toml
schema = 1
name = "acme"               # a label for logs and GET /theme; never shown
[light]
accent = "#0a5cc2"
[dark]
accent = "#7fb2f5"
[fonts]
sans = 'Inter, system-ui, sans-serif'
[mark]
file = "acme-mark.svg"      # relative to this file
```

New `src/ream/theme.py`: parse, checks, `css()`; loaded once, held as module state;
`theme.override()` for tests. Refusals, listed all at once:

- An unknown or locked key (naming the nearest known name).
- A bad value. **This grammar is the security core**: values are interpolated into CSS inside a
  `<style>`. Colours: `#rgb`, `#rrggbb`, `#rrggbbaa`, or `rgb()`/`rgba()` with numeric arguments,
  nothing else. Font stacks: at most 200 characters of comma-separated generic keywords or family
  names matching `[A-Za-z0-9 _-]`, optionally quoted. Anything with `; { } ( ) \ / < > @ :`, `url`,
  `import` or a newline is refused.
- A file over 32 KiB.
- Contrast (WCAG AA) on the effective values per scheme, alpha composited over the surface: 4.5:1
  for `ink` and `muted` on `paper`/`card`, `accent-ink` on `paper`/`card`, `on-accent` and
  `on-chosen` on `accent`; 3:1 for `accent` on `paper` and `bar` on `paper`/`card`. A test asserts
  the standard look passes its own floors (the standard `muted` was about 3.5:1 on `paper`, so
  question 1 (a) raised it to 4.5:1, and the floor with it).

**Failure rule:** a bad or unreadable theme stops start-up, naming keys and reasons. No fallback: a
silent fallback leaves the operator believing the install is branded. `artifacts-admin theme-check
FILE` prints the problems and a contrast table, for the deployment's CI. Changing the theme is
editing the file and restarting; ETags are content hashes, so pods agree.

## How it reaches each surface

- **Gallery:** `_CSS = design.ROOT_CSS + theme.css() + _RULES`; with no theme `theme.css()` is
  empty and the output byte-identical to today.
- **Pages that link `/_shared.css`:** `templates.shared_css()` appends the block (after `_shared.css`
  gains a `--sans` token used at its three hard-coded stacks); they follow a change within the
  300 s cache.
- **Templates and markdown pages:** `templates.body()` inserts the block at serve time (checked-in
  templates untouched; *unverified* against `tests/test_templates.py`); markdown pages are themed at
  publish, then frozen.
- **Pages already published:** untouched (question 2, answered a).
- **Agents:** `GET /api/v1/theme`, the MCP `get_theme` tool, `ream theme [--css]`; one static
  sentence in `agents.txt` and `skill.md` ("link `/_shared.css` to take this deployment's look;
  `GET /api/v1/theme` says what it is"), no values in the text.
- **Screenshots and thumbnails:** only what the page's HTML carries.
- **Mail and webhooks:** plain text and JSON, not themed. The content origin's email-confirm page
  (`content.py:1203-1225`) is out of v1.

## Agent equivalence

`GET /api/v1/theme`, any valid key: `schema`, `name`, effective light and dark tokens, font stacks,
`stylesheet: "/_shared.css"`, `mark` (whether the install has its own mark; the drawing is not sent), `etag`; `ETag` and `Cache-Control: private, max-age=300`. Read-only:
the theme is the operator's, as `agents.set_person` is; no agent sets it.

## Security notes

- CSS injection: held by the whitelist grammar and an injection corpus test (`;}`, `</style>`,
  `url(`, `@import`, backslash escapes, newline).
- No CSP header change; a test compares the headers with and without a theme.
- The mark (slice 5) is inlined into every gallery page, so a strict SVG allowlist: elements `svg g
  path rect circle ellipse line polyline polygon`; attributes `d points x y cx cy r rx ry width
  height viewBox fill stroke stroke-width stroke-linecap stroke-linejoin transform class`; `class`
  only `mark-i`/`mark-l`; 16 KiB cap; no `style`, `script`, `foreignObject`, `use`, `image`, `on*`
  or external `href`. `logo.CSS/ICON/LARGE/SMALL` become functions of the active theme; the
  favicon route (`gallery.favicon`) gets a content ETag.
- Agent pages that hard-code colours do not follow a theme: accepted.

## Build order (each slice lands alone)

1. **Plumbing, no visible change:** `design.py` (`kind`), `theme.py`, `settings.py`
   (`theme_file`), `admin.py` (`theme-check`); `tests/test_theme.py` (grammar, injection corpus,
   contrast, unknown and locked keys, standard look passes).
2. **Gallery:** `theme.css()` in `_CSS`, the start-up check (*unverified*: `serve.py`), tests that
   a theme appears and CSP is unchanged.
3. **Pages (built, with question 1 (a): the shared names in `_shared.css` are generated from `design.py`
   by `scripts/sync-templates.py`, `muted` raised to AA, the `muted` floor now 4.5:1; `--mono` also
   replaces the hard-coded code stack, `--sans` the two sans ones):** `--sans` in `_shared.css`, the block in `shared_css()` and `body()`, templates
   re-synced; a golden that no-theme `/_shared.css` is byte-identical; themed ETag and 304. If
   question 1 is (a), the shared names in `_shared.css` are generated from `design.py` here.
4. **Agent twin:** `GET /api/v1/theme`, `get_theme`, `ream theme`, the onboarding sentence.
5. **Mark and favicon (built):** the SVG validator (`marksvg.py`), `[mark]` in `theme.py`, `logo.py` as functions of the theme (`css()`, `icon()`, `large()`, `small()`), the favicon's content ETag and 304, `mark` in `describe()`; `docs/brand.md`, "Theming an install".
6. **Radius tokens**, only if question 3 says so.
7. **Docs (written)** in the same change as each slice: `brand.md` (Themable column, "Theming an install"),
   `docs/agent/runbooks/theming.md`, an `AGENTS.md` row, a `decisions.md` entry, one line in
   `plugins.md` that a theme is not a plug-in.

## The owner's choices

Answered by the owner 8 Dec 2026: 1 (a), 2 (a) and 4 (a) (`docs/decisions.md`, "Theming: one standard
colour set"). 3 (a) and 5 (a) decided by this office (reversible).

1. Standard values, gallery and pages: (a) one set from `design.py`, standard `muted` raised to AA
   4.5 (linked pages shift once); (b) two bases kept; (c) one set, `muted` unchanged.
2. Pages already published: (a) untouched (linked pages follow live; inlined and markdown pages keep
   the look of when they were made); (b) inject the theme into every stored page at serve time.
3. Radius and spacing: (a) not in v1; (b) radius now (about a hundred literals first).
4. Replacing the mark: (a) a themed install may replace it entirely; (b) it keeps a small Ream credit.
5. Mark drawings: (a) one required (32 px and up), an optional small one; (b) both required; (c) no
   custom mark in v1, recolour only.
