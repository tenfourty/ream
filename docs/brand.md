# Ream's look: the logo and the gallery's design values

Ream ships one standard look. This guide says how to use the logo and
lists the named values the gallery is drawn with. Why it is this way: `docs/decisions.md`,
"The Ream logo" and "A standard look first" (8 Nov 2026).

## The logo

The mark is an R whose stem is a stack of sheets, the top sheet lifting away in the accent
colour. It is finished: do not redraw it. The drawings in `src/ream/brand/` are the only
geometry; the gallery's bar and its tab icon are cut from them (`src/ream/logo.py`).

### The six versions

| File | Drawing | Colours | Use it on |
|---|---|---|---|
| `rooted-lg-lt.svg` | large | ink `#191a17`, lifting sheet `#0f6f63` | a light background |
| `rooted-lg-dk.svg` | large | ink `#e9eae4`, lifting sheet `#5ec9b8` | a dark background |
| `rooted-lg-mono.svg` | large | one colour, `#191a17` | where only one ink is possible |
| `rooted-sm-lt.svg` | small | as the large light version | a light background |
| `rooted-sm-dk.svg` | small | as the large dark version | a dark background |
| `rooted-sm-mono.svg` | small | as the large one-colour version | where only one ink is possible |

Each is a 512-unit square. The one-colour version may be filled with another single colour
(white on a photo, for instance), as long as every part takes the same colour.

### The trail in a page's bar

A page that lives in a folder shows `Home > folder > page name` in the gallery's bar
(`gallery._crumbs`, one implementation; `<nav aria-label="Breadcrumb">` with an `<ol>`, the page
last with `aria-current="page"`). Home and each folder are links (`/` and `/f/<id>`); the page's own
title menu is the last item, so rename and the other page actions stay. More than three folder levels
fold the middle ones into a "…" menu. Colours are the named values (`--muted`, `--ink`,
`--accent-soft`); it shrinks to ellipses on a narrow screen and drops the Home word below 34rem.
An unfiled page has no trail. Folders are flat today, so the trail has one folder level.
The page's own sub-pages (share, who can read, move, move to a folder, readers) carry the same
trail with the page as a link to `/a/<id>` and the sub-page's name last (`gallery._crumbs(page=...)`),
also for an unfiled page, so the way back to the page is always in the bar.

### Sizes: which drawing, and how small

- **Small drawing:** drawn on a 16-unit grid, for 16 to 31 px. It is the browser-tab icon
  (`/favicon.svg`, 16 px) and the way back to the wall in the gallery's bar (about 20 px).
  Never smaller than 16 px.
- **Large drawing:** drawn on a 64-unit grid, with finer sheets; it needs about 32 px to
  read. Use it at 32 px and above: the wall shows it at 32 px beside its title. Never
  smaller than 32 px; below that, use the small drawing.
- The tab icon is one file that follows the reader's light or dark setting. Pages on the
  content origin never carry the mark.

### Clear space

The drawing fills its square almost to the edges: the lifting sheet reaches the top and the
letter's leg the bottom. Keep at least one eighth of the square's side clear on every side
of the square (4 px at 32 px), and never crop into the square.

### Don'ts

- Don't redraw, stretch, rotate or crop the mark, or set it in another letter.
- Don't recolour the two-colour versions, or swap the ink and the lifting sheet.
- Don't put the light version on a dark background, or the dark version on a light one.
- Don't scale the small drawing up past 31 px in place of the large one, or the large one
  below 32 px.
- Don't add shadows, outlines, gradients or a frame.

## The gallery's design values

Every colour, shadow, font stack, recurring type size and recurring spacing step the
gallery's stylesheet uses is named once in `src/ream/design.py`. The stylesheet starts from
the `:root` block that file produces, and a rule writes `var(--name)`, never the value.
Changing the look means changing that table; a test keeps it and this table equal, and
another refuses a raw colour or font stack in the gallery's rules.

- Colours and shadows have a light and a dark value; "same" means one value for both.
- Dark has two triggers: the device's setting (`prefers-color-scheme`, unless the reader chose light) and the reader's own choice (`:root[data-theme=dark]`, set by the page menu, see `docs/agent/runbooks/theming.md`). Both blocks are generated from the same table.
  Only a page linking `/_shared.css`, or made from a template after this release (it pins the new digest), follows the reader's choice; a page pinning an older sheet or inlining the look follows the device until republished.
- The three sans-serif stacks are kept apart, not merged, so that every element renders in
  the face it did before the values were named.
- Type sizes are the reference's pixel steps. Sizes off that scale (`.7rem`, `.74rem`,
  `.8rem`, `.82rem`, `.85rem`, `.9rem`, `.92rem` and others) are left as literals in their
  rules: folding them onto the scale would change the look.
- Spacing names count tenths of a rem (`--space-35` is `.35rem`, `--space-10` is `1rem`):
  the margin, padding and gap steps used ten times or more. Other spacings, positions,
  radii and line heights are left as literals.
- Pages share the standard set. The pages' own token blocks (`src/ream/templates/_shared.css`,
  linked as `/_shared.css`; every template links the pinned copy and inlines only its floor, the
  tokens and base rules between the `floor: begin` and `floor: end` lines) take `--paper --ink --muted --card
  --line --accent --accent-soft --accent-ink --ok --now --shadow --display --sans --mono` from
  this table: `scripts/sync-templates.py` writes them in, and `tests/test_theme_pages.py` fails
  if the two disagree. `--wait`, `--bar`, `--bar-soft` and `--rule` are the pages' own. The
  standard `--muted` meets WCAG AA (4.5:1) on `--paper` and `--card` in both schemes.
- A page that pastes those tokens with its own values and links no shared sheet gets an advisory
  publish warning, `shared_look_drift` (`src/ream/sharedlook.py`, run from `traps.py`): three or more
  of the floor's token names declared on `:root` or `html` with a value that is neither the current
  light nor the current dark one. A page that links `/_shared.css` or any pinned
  `/_shared.<version>.css` never gets it, the check does not run in `ream publish --check`, and the
  warning echoes none of the page. Values are compared after lower-casing, whitespace and `!important`
  are dropped and a three-digit hex is written in six.
- "Themable" says what an install's theme file may set (`REAM_THEME_FILE`, slice 1 of
  `docs/agent/specs/2026-12-08-theming-design.md`: applied to the gallery and to pages): a `colour`
  in each scheme, a `font` stack, or `no`. `sans` also sets `--sans-system` and
  `--sans-short`, and `mono` also sets `--mono-short`.

| Name | Light | Dark | Use | Themable |
|---|---|---|---|---|
| `--paper` | `#fcfcfb` | `#141619` | the page behind everything | colour |
| `--ink` | `#0b0b0b` | `#e9eae4` | body text | colour |
| `--muted` | `#75736e` | `#989a90` | secondary text | colour |
| `--card` | `#fff` | `#1c1f23` | a card, panel or dialog | colour |
| `--well` | `#f5f5f4` | `#1c1f23` | a box set into the page | colour |
| `--line` | `rgba(11,11,11,.1)` | `#2b2e34` | hairlines and borders | colour |
| `--line-hover` | `rgba(11,11,11,.28)` | `#5a606a` | a border under the pointer | colour |
| `--accent` | `#0f6f63` | `#5ec9b8` | the homelab teal: links, focus, fills | colour |
| `--accent-soft` | `rgba(15,111,99,.10)` | `rgba(94,201,184,.12)` | an accent tint | colour |
| `--accent-ink` | `#0b4f46` | `#9fe3d7` | text in the accent colour | colour |
| `--on-accent` | `#fff` | `#0b2723` | text on a solid accent fill | colour |
| `--on-chosen` | `#fff` | `#10201d` | text on a chosen answer | colour |
| `--ok` | `#2f7a45` | `#6cc48a` | success | no |
| `--now` | `#b06a12` | `#e0a458` | waiting on the owner | no |
| `--now-solid` | `#9c5e10` | `#e0a458` | the waiting badge's fill | no |
| `--on-now` | `#fff` | `#2a1d0a` | text on the waiting badge | no |
| `--danger` | `#a8271b` | `#f08b7f` | destructive actions | no |
| `--danger-soft` | `rgba(168,39,27,.08)` | `rgba(240,139,127,.12)` | a danger tint | no |
| `--on-danger` | `#fff` | same | text on a solid danger fill | no |
| `--chip` | `#fcfcfb` | `#2b3038` | a control on a card | colour |
| `--chip-hover` | `#fff` | `#343a44` | that control under the pointer | colour |
| `--pin-fill` | `rgba(217,164,0,.12)` | same | the outline of a pinned spot | no |
| `--backdrop` | `rgba(11,11,11,.45)` | same | behind a dialog | no |
| `--connect-err` | `#b42318` | same | an error on the connect pages | no |
| `--connect-ok` | `#067647` | same | a success on the connect pages | no |
| `--mark-ink` | `#191a17` | `#e9eae4` | the logo's letter and sheets | colour |
| `--mark-lift` | `#0f6f63` | `#5ec9b8` | the logo's lifting sheet | colour |
| `--shadow` | `0 1px 2px rgba(20,20,15,.05), 0 8px 24px -16px rgba(20,20,15,.25)` | `0 1px 2px rgba(0,0,0,.4), 0 10px 30px -20px rgba(0,0,0,.8)` | a card at rest | no |
| `--shadow-menu` | `0 2px 6px rgba(20,20,15,.06),0 14px 34px -18px rgba(20,20,15,.45)` | same | an open menu | no |
| `--shadow-float` | `0 2px 8px rgba(0,0,0,.18)` | same | a button floating on a page | no |
| `--shadow-pin` | `0 1px 4px rgba(0,0,0,.3)` | same | a pin's numbered badge | no |
| `--shadow-chip` | `0 1px 3px rgba(20,20,15,.10)` | same | a tile's dots chip | no |
| `--shadow-chip-hover` | `0 2px 6px rgba(20,20,15,.16)` | same | that chip, raised | no |
| `--shadow-badge` | `0 1px 4px rgba(20,20,15,.28)` | same | a tile's waiting badge | no |
| `--shadow-dialog` | `0 12px 40px -12px rgba(11,11,11,.4)` | same | a dialog | no |
| `--shadow-toast` | `0 6px 24px rgba(0,0,0,.14)` | same | the newer-version notice | no |
| `--shadow-dock` | `0 -2px 10px rgba(20,20,15,.12)` | same | the bar docked at the foot | no |
| `--display` | `ui-serif,"Iowan Old Style",Georgia,"Times New Roman",serif` | same | the wall's title | font |
| `--sans` | `ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif` | same | body text, tile and page titles | font |
| `--sans-system` | `ui-sans-serif,system-ui,-apple-system,sans-serif` | same | the bar, badges, lists | no |
| `--sans-short` | `ui-sans-serif,system-ui,sans-serif` | same | comments, selection | no |
| `--mono` | `ui-monospace,SFMono-Regular,"SF Mono",Menlo,Consolas,monospace` | same | code, ids, labels | font |
| `--mono-short` | `ui-monospace,monospace` | same | the connect code | no |
| `--text-2xs` | `.6875rem` | same | 11px: badges | no |
| `--text-xs` | `.75rem` | same | 12px: small print | no |
| `--text-sm` | `.8125rem` | same | 13px: secondary text | no |
| `--text-md` | `.875rem` | same | 14px: titles in the chrome | no |
| `--space-2` | `.2rem` | same | spacing | no |
| `--space-3` | `.3rem` | same | spacing | no |
| `--space-35` | `.35rem` | same | spacing | no |
| `--space-4` | `.4rem` | same | spacing | no |
| `--space-45` | `.45rem` | same | spacing | no |
| `--space-5` | `.5rem` | same | spacing | no |
| `--space-6` | `.6rem` | same | spacing | no |
| `--space-7` | `.7rem` | same | spacing | no |
| `--space-75` | `.75rem` | same | spacing | no |
| `--space-10` | `1rem` | same | spacing | no |

## Theming an install

An install may give Ream its own look with a theme file (`REAM_THEME_FILE`; design
`docs/agent/specs/2026-12-08-theming-design.md`). The colours and fonts are set in the tables
above; this part says how it may replace the mark. The product name is not part of a theme: it
stays `REAM_PRODUCT`'s.

### The mark

A theme may replace the Ream mark entirely (`docs/decisions.md`, 8 Dec 2026), in the gallery's
bar and in the browser-tab icon. It is a `[mark]` table in the theme file:

```toml
[mark]
file = "acme-mark.svg"          # required: the drawing for 32 px and up
small = "acme-mark-small.svg"   # optional: the drawing for sizes below 32 px
```

- Both are paths relative to the theme file, inside its directory (no absolute path, no `..`).
  A symbolic link is followed only where it resolves inside that directory (a Kubernetes
  ConfigMap mount, whose files link into `..data/`, works); one that resolves outside it is
  refused.
- Each file is checked at start-up and by `artifacts-admin theme-check FILE`, with every other
  problem of the theme listed together. A bad drawing stops start-up like any bad theme: there is
  no fallback to the Ream mark.
- **What an SVG may hold.** At most 16 KiB. Elements `svg g path rect circle ellipse line
  polyline polygon`. Attributes `d points x y cx cy r rx ry width height viewBox fill stroke
  stroke-width stroke-linecap stroke-linejoin transform class`, and the `xmlns` declaration on
  the root, which must be `http://www.w3.org/2000/svg`. The root needs a `viewBox` (allowed on
  no other element); its `width` and `height` are ignored (the gallery sizes the mark), and of
  the rest only `fill`, `stroke`, `stroke-width`, `stroke-linecap` and `stroke-linejoin` may
  stand on the root: any other attribute there, `class` and `transform` included, is refused. `class` may be exactly one of `mark-i` or
  `mark-l`: they take the theme's `mark-ink` fill and `mark-lift` stroke, in the reader's light
  or dark setting, which is how a drawing follows the theme; a fixed `fill` or `stroke` colour
  stays as written in both.
- **What it may not.** Anything else is refused, and the problem names the element or attribute:
  `style` (element or attribute), `script`, `foreignObject`, `use`, `image`, `on*` handlers, any
  `href` (`xlink:href` too), `url(` or any function but a colour or a transform in a value, text,
  a DOCTYPE or entity declaration, a processing instruction, an `id`. Comments are dropped.
- What is served is never the file's bytes: the drawing is parsed and written out again from
  what was read, then inlined in each gallery page and in `/favicon.svg`.
- `/favicon.svg` carries a content-hash `ETag` and answers `304` to a matching
  `If-None-Match`; a browser keeps the icon for a day. `GET /api/v1/theme` (and the MCP
  `get_theme`, `ream theme`) say `mark: true` when an install has its own mark; the drawing is
  not sent.
- Pages on the content origin never carry the mark, themed or not.
