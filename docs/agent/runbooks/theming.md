# Giving an install its own look (REAM_THEME_FILE)

An install may change Ream's colours, fonts and mark with one TOML file. A theme is data, not a
plug-in: it is read once at start-up, a bad one stops the service, and it changes values, never
rules or layout. The design and the choices behind it are `docs/agent/specs/2026-12-08-theming-design.md`
and `docs/decisions.md` (8 Dec 2026); the named values and the mark's drawing rules are in
`docs/brand.md`. This page is the operator's side: what to write, how to check it, how to roll it
out and back.

## What a theme may and may not change

May:

- **Colours**, each with a light and a dark value: `paper ink muted card well line line-hover accent
  accent-soft accent-ink on-accent on-chosen chip chip-hover mark-ink mark-lift`, and `bar`, the one
  hue a chart on a page may use. (`bar-soft` and the page `rule` follow `bar` and `ink`; they cannot
  be set.)
- **Fonts**, as installed font names only: `sans`, `display`, `mono`. `sans` also sets the two shorter
  sans stacks and `mono` the shorter mono one.
- **The mark**: the logo in the gallery's bar and the browser-tab icon.

May not:

- **Rules, selectors or layout.** A theme is a block of `--name: value` lines placed after the
  standard ones, so everything that reads `var(--name)` follows it and nothing else moves. The via
  line, an agent's name on a page, pins and the waiting badge cannot be hidden or moved.
- **Status colours.** `ok now now-solid on-now danger danger-soft on-danger connect-err connect-ok
  backdrop pin-fill wait` are locked. A theme must not make a destructive button look harmless or a
  page waiting on the owner look quiet.
- Shadows, type sizes, spacing, radius, origins, content security policy, the sandbox, and the
  product name (that stays `REAM_PRODUCT`).

A key outside these lists is refused, with the nearest valid name when there is one, and a key that
is locked says so.

## The file

Plain TOML, UTF-8, at most 32 KiB. Top-level keys are `schema` (must be the whole number `1`),
`name`, and the tables `[light]`, `[dark]`, `[fonts]` and `[mark]`; anything else is refused. `name`
is optional, 1 to 64 characters of letters, digits, space, `.`, `_` and `-`; it labels logs and
`GET /api/v1/theme` and is never shown to a reader. Every table is optional, and a name you leave out
keeps the standard value. If you set a colour in one scheme only, the other scheme keeps the
standard value, so check both.

A minimal theme, one accent in each scheme:

```toml
schema = 1
name = "acme"

[light]
accent = "#0a5cc2"
accent-ink = "#084a9c"

[dark]
accent = "#7fb2f5"
accent-ink = "#b4d3fa"
```

Set `accent-ink` with `accent`: it is the colour of links and accent text, and the standard value is
teal, so a blue accent beside teal links looks like a mistake.

A fuller one, with fonts and a mark:

```toml
schema = 1
name = "acme"

[light]
paper = "#fbfbf9"
ink = "#14161a"
muted = "#5b5f66"
card = "#ffffff"
well = "#f2f3f0"
line = "rgba(20,22,26,.12)"
line-hover = "rgba(20,22,26,.30)"
accent = "#0a5cc2"
accent-soft = "rgba(10,92,194,.10)"
accent-ink = "#084a9c"
on-accent = "#ffffff"
on-chosen = "#ffffff"
chip = "#fdfdfc"
chip-hover = "#ffffff"
mark-ink = "#14161a"
mark-lift = "#0a5cc2"
bar = "#0a5cc2"

[dark]
paper = "#101318"
ink = "#e8eaee"
muted = "#9aa0aa"
card = "#181c22"
well = "#181c22"
line = "#2a2f38"
line-hover = "#586070"
accent = "#7fb2f5"
accent-soft = "rgba(127,178,245,.12)"
accent-ink = "#b4d3fa"
on-accent = "#0b1a2e"
on-chosen = "#0b1a2e"
chip = "#262b34"
chip-hover = "#2f3540"
mark-ink = "#e8eaee"
mark-lift = "#7fb2f5"
bar = "#5aa0f0"

[fonts]
sans = "Inter, system-ui, sans-serif"
display = "'Source Serif 4', Georgia, serif"
mono = "'JetBrains Mono', ui-monospace, monospace"

[mark]
file = "acme-mark.svg"
small = "acme-mark-small.svg"
```

### What a value may be

A value is put into CSS, so the grammar is narrow and a value outside it is refused whole.

- **Colours:** `#rgb`, `#rrggbb`, `#rrggbbaa`, or `rgb(r,g,b)` / `rgba(r,g,b,a)` with plain numbers
  (channels 0 to 255, alpha 0 to 1). No names (`teal`), `hsl()`, `var()`, `calc()` or `url()`.
- **Fonts:** up to 200 characters of comma-separated family names (letters, digits, space, `_` and
  `-`, optionally in quotes) and generic keywords such as `sans-serif`, `system-ui` and `monospace`.
  Anything else is refused: a semicolon, brace, bracket, backslash, slash, colon, `@`, `url`, `import`
  or a line break. A font is not loaded for you: the name works only where the reader's machine has it
  installed, and the generic keyword at the end is what shows otherwise.

### Contrast

The file is also refused if its effective colours (yours, else the standard ones) fall below WCAG AA
in either scheme, with a translucent colour laid over its surface first:

| Text | On | Ratio at least |
|---|---|---|
| `ink`, `accent-ink`, `muted` | `paper` and `card` | 4.5:1 |
| `on-accent`, `on-chosen` | `accent` | 4.5:1 |
| `accent` | `paper` | 3:1 |
| `bar` | `paper` and `card` | 3:1 |

A problem line names the scheme, the pair, the ratio and the floor, for example
`contrast: light muted on paper is 2.26:1, below the 4.5:1 floor`. This is why a theme cannot make
the page unreadable, and it also means a pale accent that looks right in a logo may need a darker
`accent-ink` beside it.

## Check it in the deployment's CI

```sh
artifacts-admin theme-check path/to/theme.toml      # also: ream admin theme-check ...
```

It needs no database and no running service, and reads the file the way start-up does, including the
mark files beside it. On a bad theme it prints every problem to standard error and exits 1. On a good
one it prints `theme <name>: ok` and a tab-separated table of every contrast pair, scheme by scheme,
with its ratio and floor. Problems name the key and the reason and never repeat the refused value, so
a CI log is safe to keep.

Run it on every change to the theme file and its drawings, in the deployment's repository, before the
change can merge. The service runs the same check at start-up, so a theme that passes here starts
there, provided the files it reads are the same ones.

## Turning it on

1. Put the file where the service can read it, with any drawings beside it (see the ConfigMap section).
2. Set `REAM_THEME_FILE` (also `ARTIFACTS_THEME_FILE`) to its path, and restart.
3. Open the gallery in a fresh tab, in both light and dark, and check `GET /api/v1/theme` answers the
   name you gave.

The file is read once, when the service starts. Editing it on disk changes nothing until the next
restart. A theme that fails the check **stops start-up** and the message lists every problem after
`REAM_THEME_FILE:`. There is no fallback to the standard look: a service that quietly ignored the
file would leave you believing the install was branded.

## Kubernetes: mounting the theme in a ConfigMap

Put the theme and its drawings in one ConfigMap and mount it as a directory, then point
`REAM_THEME_FILE` at the theme file inside it:

```yaml
volumes:
  - name: theme
    configMap:
      name: ream-theme          # keys: theme.toml, acme-mark.svg, acme-mark-small.svg
containers:
  - name: ream
    env:
      - {name: REAM_THEME_FILE, value: /etc/ream-theme/theme.toml}
    volumeMounts:
      - {name: theme, mountPath: /etc/ream-theme, readOnly: true}
```

A ConfigMap volume makes each file a link into a hidden `..data/` directory. A `[mark]` path is
followed through such a link when it resolves inside the theme file's directory, so this works. A
link that resolves outside that directory is refused, as is an absolute path or one containing `..`.
Do not mount a single key with `subPath`: Kubernetes does not update it in place, and the drawings
need to be beside the theme file.

A change to the ConfigMap does not reach the running service, because the file is read once. Roll
the deployment (change an annotation or run a rollout restart) after you change the ConfigMap.

## Making a mark

The mark replaces Ream's logo entirely, in the gallery's bar and the tab icon. The product name stays
what `REAM_PRODUCT` says.

```toml
[mark]
file = "acme-mark.svg"          # required: the drawing for 32 px and up
small = "acme-mark-small.svg"   # optional: the drawing for sizes below 32 px
```

`file` is required. `small` is optional; without it `file` is used at every size, so give one if the
large drawing turns to mush at 16 to 20 px. Both are paths relative to the theme file and inside its
directory.

A drawing is checked against an allowlist, never a blocklist, because it is put into every gallery
page:

- **At most 16 KiB**, well-formed UTF-8 XML, at most 400 elements and 24 levels deep.
- **Elements:** `svg g path rect circle ellipse line polyline polygon`. The root is an `svg` in the
  namespace `http://www.w3.org/2000/svg`, with a `viewBox` of four numbers and a positive size.
- **Attributes:** `d points x y cx cy r rx ry width height viewBox fill stroke stroke-width
  stroke-linecap stroke-linejoin transform class`. `viewBox` only on the root. On the root only
  `viewBox` and the paint attributes `fill`, `stroke`, `stroke-width`, `stroke-linecap` and
  `stroke-linejoin` are kept; its `width` and `height` are ignored, because the gallery sets the size.
- **Classes:** `class` may be exactly `mark-i` or `mark-l`. `mark-i` takes the theme's `mark-ink` as
  its fill and `mark-l` its `mark-lift` as its stroke, in the reader's light or dark setting, so a
  drawing that uses them follows the theme. A fixed `fill` or `stroke` colour stays as written in both
  settings.
- **Refused:** `style`, `script`, `foreignObject`, `use`, `image`, any `on...` attribute, any `href`,
  `id`, text, a DOCTYPE or entity declaration, a processing instruction, and any value with `url(` or
  a function other than a colour or a transform. Comments are dropped.

The drawing is parsed and written out again, so what is served is never the file's own bytes. A
minimal one:

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect class="mark-i" x="8" y="8" width="48" height="48" rx="10"/>
  <path class="mark-l" d="M20 44 L32 20 L44 44" fill="none" stroke-width="5"/>
</svg>
```

Run `theme-check` after each change: a refused drawing is listed with the element or attribute at
fault, under `[mark] file` or `[mark] small`. Pages on the content origin never carry the mark.

## What follows a change

After the restart:

| Where | When it changes |
|---|---|
| The gallery | At once; reload. |
| The tab icon (`/favicon.svg`) | The icon has a content-hash `ETag`, but a browser keeps it for up to a day before asking, so a tab may show the old one until then. |
| A published page that links `/_shared.css` | Within 5 minutes, the stylesheet's cache time, then by ETag. |
| A template an agent fetches to start a page from | At serve time, so a page started from it afterwards has the new look. |
| A page made from a template (it links the pinned `/_shared.<version>.css` and inlines the floor, the tokens and base, with the theme after it) | The linked sheet is served with the theme in force, so the page follows a theme change within the cache time; the inline floor keeps the theme it was made with, and shows only if the link fails. |
| A page already published with the shared styles inlined (a markdown page, an older template-made page) | **Never.** It keeps the look it had when it was made; only a new publish takes the new theme. |
| A page that hard-codes its own colours | Never. It is the agent's page, not the theme's. |
| Thumbnails and screenshots | Only what the page's HTML carries; the renderer reads no theme. |
| Mail and webhooks | Not themed. |

Do not promise anyone that old pages will change. If an old page must take the new look, the agent
that owns it republishes it.

## A reader's own light or dark

Separate from the deployment's theme: each person can choose light, dark or auto (the device's own, the default) from a row in the gallery's page menu (`POST /page-theme`, stored in `human_pref` as `page_theme`, per person; `src/ream/pagetheme.py`). The choice reaches a page with no cookie on the content origin: the frame's pass carries the person, the content app reads the choice when it serves the frame and adds a script that sets `data-theme="light|dark"` on the root element (auto adds nothing). `_shared.css` honours `:root[data-theme=dark]`, and its device-dark block is `:root:not([data-theme=light])`; a theme's `[dark]` values are written under both selectors (`Theme.css`), so a theme still wins in each. All of it sits inside the floor, so a template carries it inline. A page with its own hard-coded colours is unaffected. **Limit:** only a page that links `/_shared.css`, or was made from a template after this release (it pins the new digest), follows the choice. A page that pins an older `/_shared.<digest>.css` gets that old sheet, which has no `data-theme` blocks, and one with the look inlined keeps its own; both follow the device as before until they are republished. There is no agent twin: an agent's screenshot takes its own `theme`.

## How agents see the theme

An agent never sets the theme, and it cannot change it; it can read it:

- `GET /api/v1/theme` with any valid key: the effective light and dark colours, the font stacks, the
  stylesheet to link (`/_shared.css`), `name` (null with no theme), `mark` (a boolean: whether the
  install has its own mark; the drawing is not sent) and an `etag`. It answers `ETag` and `304`.
- The MCP tool `get_theme`, with the same answer.
- `ream theme` (the same JSON) and `ream theme --css` (a `:root` block it can paste into a page).

`agents.txt` and `skill.md` carry one sentence: link `/_shared.css` to take this deployment's look.
They hold no values, so they never go stale.

## Rolling back

Remove `REAM_THEME_FILE` (and `ARTIFACTS_THEME_FILE`, if it was set) and restart. With no theme the
gallery's stylesheet and `/_shared.css` are the standard look, byte for byte. The same follows apply
as above: linked pages return within 5 minutes, and pages that inlined the themed look keep it.

If a start-up fails on a theme, fix the file and restart, or unset the setting to bring the service up
at once with the standard look.
