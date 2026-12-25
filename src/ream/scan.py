"""The local secret-shape scanner.

Runs against every body an agent asks to publish, and against every state
document read back (D12, D15) -- ggshield is the authoritative gate but only
runs where a plug-in registers the `gitguardian` scanner (scanners.py), so this is
the one scanner that always runs.

A `Finding` says which shape fired and on which line, never what matched: a
scanner that leaks the credential it caught is worse than no scanner. Do not
add a field, a log line, or an exception message anywhere in this module that
carries scanned text.

A placeholder excuses what it stands in for only as a whole (runcove-5t3oj.139): an assignment's value that is
`_PLACEHOLDER`'s form or exactly one word of the closed list `_PLACEHOLDER_WORD` (ASCII case folding only; the
`url_query_secret` shape is an assignment shape too), or a whole private-key block `_placeholder_block` reads
(`_BLOCK_SHAPES`: header, at most three lines holding one listed word, a footer with the same label, ASCII
hyphens only, with `_BlockContext` refusing every block excuse near a look-alike dash or a character
reference). The excuse is per match and per view; any refusing view refuses.

A refusal's 422 body also carries a `hint` (`refusal_hint`, from `EXCUSE_HINTS` and `NO_EXCUSE_HINT`): constant
text naming the placeholder forms this scanner accepts for the shapes found, or saying no placeholder excuses
them; it is built from the shape names alone and changes no verdict.

`scan()` checks two VIEWS of the body against every shape, once each (not
line by line): the raw body, and a tag-stripped, entity-unescaped, zero-
width-stripped TEXT view. In both views each other space character (a non-breaking
space, a tab, U+2003 and the like; never a line end) is read as one plain space, one
for one, because the shapes spell their words with one. The header shapes and the two key-field
shapes carry their own spacing: each writes `[ \n]*` between its words (and before the `=`), so a
run of spaces, a line break, or nothing at all (a `<br>` that `_detag` deleted) between them still
matches, over the same two views. The three password shapes take plain spaces before their `=`
(and `:=`), never a line break: see item 9 in `secret_shapes.txt`. No page-length copy is made for them.
Two more rewrites, one for one, in both views: a Unicode dash that draws as a hyphen is a `-`
(`_DASHES`), so the PKCS8 header's five dashes can not be swapped for look-alikes; and the text
view drops every invisible character (`_INVISIBLE_RE`: the format characters and the other
default-ignorable code points, not a short list).
The text view exists because the scanner's whole
input is HTML -- a credential sitting in `<td>AKIA...</td>`, split key-in-
one-cell/value-in-the-next across a table row, or split token-by-token by
syntax-highlighting spans (`<span>DB_PASSWORD</span><span>=</span>...`), is
still there once the markup is treated as what it is: nothing. `_detag()`
DELETES every tag, keeping only the newlines it contained (never more, never
fewer), so line numbers computed from a view's own newline offsets always
mean the same line in the raw body -- a tag can join or split text within a
line, but it never manufactures or deletes one. Deleting rather than
blanking with whitespace (an earlier version's approach) is deliberate:
padding with a space is exactly what let a syntax-highlighted key=value pair
split across three spans slip past every shape (fix round 3). The text view
is skipped entirely when it would be byte-identical to the raw view -- a
body with nothing to strip gains nothing from a second pass.

A tag is deleted whole, so an attribute value a browser shows (`<input value="-----BEGIN&#32;RSA
PRIVATE KEY-----">`) is not in the text view. A THIRD view holds those values, decoded as the text
view decodes, only for those the raw view does not already read as a browser does (a character
reference, a `<` or a non-ASCII character in them), each followed by U+001F, and a finding in it is
reported on the line of the tag the value was found in (`_AttributeValues`, `_ValueLines`). They are
kept out of the text view because a tag is deleted to glue the text either side of it
(`AKIA<b title="x">IOSFODNN7EXAMPLE` is one token); it costs about one byte of memory for each
character of such values (measured below the page's own size on an 8 MiB page of them), and nothing
on a page with none. Where a tag ends is read as a browser reads it, quoted attribute values and
comments included (`_HTML_TAG`).

THE GUARANTEE (runcove-0cn27.276, round 4): text a conforming HTML parser puts in the DOM of the
page is found by the scan, or the page is refused. "Text" is what a reader sees or copies and a
script reads: every text node in DOM order, joined across elements with nothing between them
(`AKIA<b>IOS</b>FODNN7EXAMPLE` is one key), the content of `title`, `textarea`, `select`, `script`,
`style`, `template` and `noscript` included, and each attribute value. Where a browser's
tokenizer state depends on the element it is in (foreign content, a select, a noscript, CDATA, a
commented script), the page is read once by HTML rules and classified (`_detag_html`): where that
reading provably equals the tree's, it is used; where the tree decides how the page tokenizes, the
page is read as a bounded html5lib parse reads it (`_exact_views`, `htmltree`), or refused with
`ScanTooComplex`. Every bound fails closed: past the parse cap, the node, attribute or CPU caps,
or on any html5lib exception, the page is refused, never read as clean and never judged by the
simple views alone. The guarantee is checked three ways: an independent reading against
html5lib's tokens (`tests/test_scan_classifier.py`), html5lib's text against the scan
(`tests/test_scan_oracle.py`), and Chromium's DOM against the scan with scripting on and off
(`tests/test_scan_chromium.py`, run in CI on every change).

NAMED LIMITS, what the guarantee does not reach:
  - foster parenting is read, not a limit: a page where a table's structure tag is followed by text
    or a start tag that is not the table's own, or a table tag has no `>`, or a comment after one
    holds a table tag (it may have begun inside a quoted value) (`_may_foster`), takes the
    exact path and is also read as html5lib's finished tree gives its text, in DOM order
    (`_dom_texts`), which is what a browser joins
    (`<table>AKIA<tr><td>x</td></tr>IOSFODNN7EXAMPLE</table>`; runcove-0cn27.285,
    `tests/test_scan_exact.py`, `tests/test_scan_chromium.py`);
  - a line feed a browser drops is read, not a limit: the one after the start tag of a `pre`, a
    `listing` or a `textarea` (`AKIA<textarea>\nIOSFODNN7EXAMPLE` is one key in the DOM; the line
    feed may be a carriage return or a reference). A page with one is read a second time with it
    taken out, by every reading that joins text across tags (`_marked_newlines`, `_unmarked`),
    with the first reading's line numbers. The tree drops that line feed only for a tag in the
    body: html5lib keeps it after a tag in a table's cell or caption, or one a table fosters
    (`AKIA<table><tr><td>x</td></tr><textarea>\nIOSFODNN7EXAMPLE`), so where the page has a table
    (`<table` or `<template`) and takes the exact path, its second reading takes it too, over the
    marked page, which has no line feed there to keep (runcove-0cn27.306);
  - a line end inside a tag is read, not a limit: `_detag` keeps a tag's line feeds so the line
    numbers hold, which split `AKIA<b\n>IOSFODNN7EXAMPLE`; each reading that keeps them is also
    made without them from the same pass (`_detag(marker=)`, `_two_readings`, `_joined`), with the
    first one's line numbers; on the exact path the finished tree is always read in DOM order too,
    since the token views are padded to the lines their text began on, which puts a tag's line feed
    back (`<style><!--</style><svg><style>AKIA<b a="<"\n>IOS...`; runcove-0cn27.306);
  - prose that names `<pre ` or `<textarea ` many times (about a dozen in 200 KiB) with a `>` far
    after them is refused (`ScanTooComplex`): each such mention is read as a tag and reads on to the
    `>`, and the total is bounded (`_marked_newlines`); with no `>` after them they cost nothing;
  - the line number of a key found by the joined readings is exact only where the reading's text
    differs from the page's by line feeds alone: where a reference or a rewrite across a tag's
    line feed changes more (`&not<b\n>in;`), the number is the reading's own and can be one line
    off the key's real line (the key is found and the page refused; runcove-0cn27.306); a page
    that holds the control character `\x02` itself (`_DROPPED_LF`) beside a line feed a browser
    drops is read as if its own `\x02` stood for one too: a line may be reported that holds no
    key (a false positive, never a miss);
  - the line counter of the dropped-line-feed reading counts a line feed written as a reference
    (`<pre>&#10;`) as one that stood in the page, though the page's own text holds none there, so a
    key found after it can be reported one line late (the key is found and the page refused);
  - where a table fosters text, the reading in DOM order (`_dom_texts`) counts its own line feeds
    alone, so each other line end before a key (a form feed, a vertical tab, U+2028 ...) puts it one
    line too early: a key only that reading joins is reported there alone (after
    `a\\f\\f<table>AKIA<tr>...`, on line 1 and not 3), and a key another reading finds is reported on
    its own line and on the early one (the key is found and the page refused);
  - a table page is parsed twice on the exact path (the tree as html5lib builds it and in DOM
    order) under the one CPU deadline, so an honest page of tables is refused `ScanTooComplex`
    about twice as soon as before (200 KB took 5.15 s; about
    450 KB and more are refused): it fails closed;
  - a NUL before the line feed after `<pre>` is not read as the line feed a browser drops: this
    cannot be reached while `db.refuse_unstorable` refuses a NUL (inferred from the call sites);
  - the dropped-line-feed reading costs CPU: 8 MiB of repeated `<pre>\n` took 7.2 to 9.5 s against
    3.6 s before it, and the longest gap between two clock checks was 0.58 s, in the decodes of
    `_two_readings` (it fails closed);
  - a CDATA section where the current node is an integration point (`<math><mtext>`, an SVG
    `desc`, `title` or `foreignObject`) is a section to the specification and to Chrome 157, and a
    bogus comment to older builds (Chromium 1217): a page on the exact path whose first parse met one is parsed both ways
    (`htmltree`, item 11, `cdata_probe`);
  - the hidden-element split: a key a hidden element (`<style>`, `<script>`, a `display:none`
    one) cuts in two (`-----BEGIN RSA <style>x</style>PRIVATE KEY-----`) is read as two runs on a
    page that needs neither the HTML pass nor the exact path, and joined only on one that does
    (the comment at `_NEVER_SHOWN`);
  - the HTML-only view's `srcdoc` collection is a deliberate over-read: it reads an iframe inside
    raw text a browser never shows (`<noembed>`, `<noframes>`, `<title><iframe srcdoc=...>`), so an
    honest page that holds iframe-like text there can be refused (never a miss: no real iframe
    needs it, `tests/test_scan_classifier.py`);
  - the look-ahead after a placeholder (`password=xxxxxxxx <key>`, `_Ahead`) misses: a base64url
    key (`-` or `_`); an unpadded run under 32 characters; a run with more than three `/`; a hex
    key after a digest word (`sha256`, `md5`, `hash`...); any key after a digest on the same line;
    a key in a later tag's attribute value (`password=xxxxxxxx <input value="K">`, `title`, `alt`,
    `href`); a key in a later attribute of the SAME tag after a `<letter` in the first value
    (`<p title="password=xxxxxxxx <b" data-x="K">`); a key in a comment or bogus comment after a
    `<letter` (`<!-- password=xxxxxxxx <b K -->`, `<?x password=xxxxxxxx <b K>`); and a key after
    a line end, which is any source `\n`, `\r`, `\f`, `\v`, `\x1c`, `\x1d`, `\x1e`, `\x85`,
    U+2028 or U+2029 (all of `_OTHER_LINE_ENDS`), even where a browser shows it on the same line.
    The look-ahead also costs CPU: a page dense with attribute values that hold a `<` takes
    1.5 to 4.5 times the CPU it did before (measured 4 Dec 2026), and the densest under the 8 MiB body cap are refused at the
    CPU limit (`ScanTimeout`, failing closed);
  - text a script assembles (`"AK" + "IA..."`, `String.fromCharCode`) once the page runs;
  - text a stylesheet assembles, and CSS `content:` (a pseudo-element shows text that is in no
    node of the DOM, and no scan of the page's text can see it).
The scan reads what is in the page, not what the page computes.

Findings are bounded: at most `_MAX_LINES_PER_SHAPE` distinct lines are kept
per shape and at most `_MAX_FINDINGS_TOTAL` overall, with (shape, line)
de-duplicated across both views. Before this bound existed, a single dense
1 MB body could produce on the order of 200k `Finding` objects -- Task 5's
422 echoes every shape name, so that became several MB of response body for
one publish. A shape whose matches keep landing on the same handful of lines
also stops scanning once `_MAX_RAW_MATCHES_PER_SHAPE` REAL (non-placeholder)
matches have been examined, not just once enough distinct lines are found,
because a body that repeats one match on a single line never grows past one
distinct line and would otherwise scan to the very end regardless of body
size. Placeholder matches never count toward that bound (fix round 3): a
body of 500 `DB_PASSWORD=${DB_PASSWORD}` lines followed by one real
`DB_PASSWORD=hunter2fake` line must still find the real one, and the
underlying `finditer` pass is already linear in the view regardless, so
letting placeholder matches run past the valve costs nothing extra that
Task 5's body-size cap does not already bound.
"""

import array
import bisect
import functools
import html
import io
import itertools
import operator
import re
import string
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from importlib import resources
from typing import Any

from ream import csp, scanslots, settings


@dataclass(frozen=True)
class Finding:
    shape: str
    line: int
    # NOT a field (the dataclass stays exactly `(shape, line)`, see
    # `test_a_finding_never_carries_the_matched_text`): for an assignment shape only, set by
    # `_collect` with `object.__setattr__`, the key AS WRITTEN with its operator (`Token=`), the
    # text the shape's own pattern matched, never anything around it and never the value
    near = ""  # unannotated on purpose: an annotation (a ClassVar too) would list it as a field


class ShapesError(Exception):
    """The shape patterns could not be loaded or parsed.

    Raised rather than falling back to fewer shapes, or none: a caller uses
    "no findings" as "safe to publish", so a scanner that quietly loses
    coverage is indistinguishable from one that found nothing. Failing to
    load must fail closed -- an exception the caller cannot mistake for a
    clean scan -- not silently shrink what gets checked.
    """


# \A/\Z anchor the whole body regardless of where a match starts scanning
# from, and mean something different from ^/$ under MULTILINE (per-line).
# Since scan() searches each view in one pass, a shape that reaches for one
# of these almost certainly means "start/end of a line" -- reject it at load
# time rather than let it silently mean "start/end of the body".
_FORBIDDEN_ANCHORS = ("\\A", "\\Z")

# Shapes whose own pattern ends exactly where a value begins: an assignment
# operator. Only these -- plus any shape whose regex captures the value
# directly via a named `value` group (url_inline_credentials) -- have a
# "value" to classify as a placeholder at all. Every other shape (a bare key
# name, a header, a format-strict value like an AWS key id or a PEM header)
# always fires once matched, full stop. Applying placeholder logic to those
# was fix round 1's regression: `</td>` sitting right after an AWS key id is
# not "the AWS key's value", it is markup that happens to follow it, and
# treating it as one hid the key in an HTML table cell.
_ASSIGNMENT_SHAPES = frozenset(
    {
        "password_assignment",
        "passwd_assignment",
        "pass_assignment",
        "token_assignment",
        "secret_assignment",
        "private_key_field",
        "preshared_key_field",
        "key_field_fullwidth_equals",
        # a URL query's `?token=VALUE`: the match ends at the `=`, so it has a value like the rest
        # (runcove-5t3oj.139, slice 3); `?token=VALUE&key=<real>` is two matches, the second refused
        "url_query_secret",
    }
)

# The shapes of a private-key block's header (`-----BEGIN <label>-----`): they have no value, but
# the block they open is excused when it is the whole block and its only content is one placeholder
# word (`_placeholder_block`, runcove-5t3oj.139 slice 4). Every other header shape (`age_encrypted_
# header`) is never excused.
_BLOCK_SHAPES = frozenset(
    {
        "pgp_private_key_header",
        "openssh_private_key_header",
        "rsa_private_key_header",
        "ec_private_key_header",
        "private_key_header",
    }
)

# Values that are plainly placeholders, not accidentally-included secrets:
# angle-bracket/shell/template fill-ins, redaction runs, and the handful of
# words people actually type in place of a real credential. Checked with
# `fullmatch`, never a prefix `match`: `changeme2026!Xq9` and `xxxYfakeZ` are
# real-looking values that merely start the way a placeholder does, and a
# prefix check excluded them wrongly (fix round 1's other defect). The
# angle-bracket form is deliberately narrow -- placeholder-style content
# only (letters, digits, `_ .-`) -- never an arbitrary HTML tag: `</td>` must
# not fullmatch this, or every value immediately followed by markup would be
# excluded. An UNESCAPED `password=<REDACTED>` with more text within three
# lines is still refused, on purpose (fix round 4): the text view deletes
# `<REDACTED>` exactly as it deletes `<br>`, and then reads the value from the
# next line. A browser hides an unescaped `<REDACTED>` as an unknown tag; a
# visible placeholder is `&lt;REDACTED&gt;`, which stays excluded. This is
# deliberately not entropy scoring -- the threat this
# guards against is an agent accidentally including a real secret, not an
# adversary evading a gate, and a real secret does not look like `${FOO}`.
# Also out of that threat model, so not read here: blank-looking letters that are not spaces,
# CSS that changes case or hides text (the text of a `<script>`, `<style>` or `<template>`
# element is hidden by the browser's own style sheet, and is read here like any other text:
# it is scanned, never excused), and lookalike letters from another script.
_PLACEHOLDER = re.compile(
    r"""(
        <[A-Za-z0-9_ .-]+>  # <YOUR_TOKEN>, <your-token-here>, <PASSWORD>
        |&lt;[A-Za-z0-9_ .-]+&gt;  # the same, HTML-escaped, as the raw view reads it
        |\$\{[^}\n]*\}      # ${VAR}
        |\{\{[^}\n]*\}\}    # {{ template }}
        |[*xX]{3,}          # ****, xxxxxxxx, XXXXXXXX (masked)
        |changeme
        |example
        |redacted
    )""",
    re.IGNORECASE | re.VERBOSE,
)

# The closed list of words a documentation page writes in place of a value (runcove-5t3oj.139,
# slice 2): the whole value is exactly one of these (or the word between backticks), never a prefix,
# suffix or inner run of a longer one (`value2`, `my-value`, `sk-live-...` and `ghp_abc…` are
# values). ASCII case folding ONLY (`re.ASCII`): under Unicode folding `maſked` and `hıdden` would
# read as the words, as would any look-alike letter; here they do not (Cyrillic and fullwidth
# letters never did). Angle brackets, escaped or not, are `_PLACEHOLDER`'s `<...>` form already.
_WORD_LIST = r"(?:value|string|removed|hidden|masked|omitted|\.\.\.|…)"
_PLACEHOLDER_WORD = re.compile(
    rf"{_WORD_LIST}|`{_WORD_LIST}`", re.ASCII | re.IGNORECASE
)
# The body of a placeholder block may carry the wrappers a reader sees as shown text.
_BLOCK_BODY_WORD = re.compile(
    rf"{_WORD_LIST}|<{_WORD_LIST}>|&lt;{_WORD_LIST}&gt;|\"{_WORD_LIST}\"|'{_WORD_LIST}'|`{_WORD_LIST}`",
    re.ASCII | re.IGNORECASE,
)


def _placeholder_value(value: str) -> bool:
    """Whether a whole value is a placeholder: one of `_PLACEHOLDER`'s forms or one listed word."""
    return (
        _PLACEHOLDER.fullmatch(value) is not None
        or _PLACEHOLDER_WORD.fullmatch(value) is not None
    )


# Words that say a setting is on, off or empty, not what a credential is (runcove-5t3oj.161.14:
# a table cell `flux_token=allowed` was refused). They excuse ONE shape, `token_assignment`, whose
# key `token=` also names settings (`flux_token=allowed`, `skip_token=false`); the other
# assignment shapes (`password=`, `secret=`, the key fields) keep the shorter list above. A
# whole-value `fullmatch` of a few fixed words, no entropy scoring: a real token (any digit, any
# length past these words, mixed case) is not one of them, and `allowed2026` or `allowedXq9`
# stay found. The same nothing-key-like-follows rule applies as for `_PLACEHOLDER`.
_TOKEN_SETTING_WORDS = re.compile(
    r"allowed|true|false|none|null|nil|placeholder", re.IGNORECASE
)

# What a refused agent is told about the honest way out (the 422's `hint`, `api._refused_detail`):
# constant text only, never page content, and it changes no verdict. It states only what
# `_PLACEHOLDER` and `_is_placeholder` accept today, so a change to either changes the words here
# (`tests/test_refusal_hint.py` pins the forms).
_EXCUSE_FORMS = (
    "If this is an example and not a real value, write a placeholder as the whole value: "
    "&lt;your-token&gt; (HTML-escaped; letters, digits, spaces and _ . - between the brackets), "
    "${VAR}, {{VAR}}, three or more x or * (xxxx, ****), or one of the words changeme, "
    "example or redacted, or one of the words value, string, removed, hidden, masked, omitted, "
    "... or \u2026 (the whole value, any case, or between backticks). An unescaped <redacted> is "
    "read as an HTML tag and hidden, so escape the angle brackets."
)
_EXCUSE_SAME_LINE = (
    "A key-shaped run after the placeholder on the same line is still refused."
)
_EXCUSE_SETTING_WORDS = (
    "For token= the words allowed, true, false, none, null, nil and placeholder also count as "
    "the value (a setting, not a credential)."
)
_EXCUSE_QUERY = (
    "In a URL query the placeholder is the whole value after the = (?token=VALUE); a second "
    "parameter after it is read on its own."
)
_EXCUSE_BLOCK = (
    "A private-key block is excused only when it is the whole block and holds one placeholder "
    "word: the header line -----BEGIN LABEL----- and, within at most three lines, the footer "
    "-----END LABEL----- with the same label (five plain ASCII hyphens each, capital letters and "
    "single spaces in the label), and between them only one of the words value, string, removed, "
    "hidden, masked, omitted, ... or \u2026 (any case; or in escaped angle brackets, quotes or "
    "backticks). Any other text there, an unescaped <tag> (it is hidden, leaving the block empty), "
    "a second BEGIN, a different footer label or a Unicode dash is refused, and so is a real block "
    "elsewhere on the page."
)
_EXCUSE_URL = (
    "In a URL the placeholder goes in the password part, between the colon and the @."
)
# One constant for every shape no placeholder excuses: a header, a key format, a bare key name.
NO_EXCUSE_HINT = (
    "No placeholder excuses this shape: describe the thing in words instead "
    "(say that a private key or an access key goes here) and leave out any real or sample "
    "key, header or credential-shaped text."
)

# shape name -> the named pieces of its hint, for the shapes a placeholder value can excuse: the
# forms first, then what is particular to the shape. `refusal_hint` says each piece once.
_EXCUSE_PIECES = {
    **{
        name: (_EXCUSE_FORMS, _EXCUSE_SAME_LINE)
        for name in sorted(
            _ASSIGNMENT_SHAPES - {"token_assignment", "url_query_secret"}
        )
    },
    "token_assignment": (_EXCUSE_FORMS, _EXCUSE_SAME_LINE, _EXCUSE_SETTING_WORDS),
    "url_query_secret": (_EXCUSE_FORMS, _EXCUSE_SAME_LINE, _EXCUSE_QUERY),
    **{name: (_EXCUSE_BLOCK,) for name in sorted(_BLOCK_SHAPES)},
    "password_colon_value": (_EXCUSE_FORMS,),
    "credential_field_value": (_EXCUSE_FORMS,),
    "credential_fullwidth_equals": (_EXCUSE_FORMS,),
    "url_inline_credentials": (_EXCUSE_FORMS, _EXCUSE_URL),
}

# shape name -> its one hint, for the shapes a placeholder value can excuse.
EXCUSE_HINTS = {name: " ".join(pieces) for name, pieces in _EXCUSE_PIECES.items()}

# The shapes no placeholder excuses (`key_field_secret` has only the public/peer exception; the five
# private-key headers are excused only as a whole placeholder block, `_BLOCK_SHAPES`).
# Every shape in `SHAPES` is in this set or in `EXCUSE_HINTS`; a new shape fails
# `tests/test_refusal_hint.py` until it is put in one.
NO_EXCUSE_SHAPES = frozenset(
    {
        "authorization_header",
        "bearer_token",
        "api_key_literal",
        "apikey_literal",
        "x_auth_token_header",
        "age_encrypted_header",
        "key_field_secret",
        "credential_set_literal",
        "aws_access_key_id",
        "mailgun_sending_key",
        "mailgun_private_key",
        "slack_token",
        "mcp_access_token",
        "mcp_refresh_token",
        "age_secret_key",
    }
)


def refusal_hint(shapes) -> str:
    """The hints for the shapes a refusal names, each distinct piece once, in the order of the
    shape list (not of the findings), joined by a space: the placeholder forms (`_EXCUSE_FORMS`)
    are said once however many excusable shapes fired, then each shape's own addition. A shape in
    neither table (a plug-in's) adds nothing. Constant text; nothing of the page."""
    found = set(shapes)
    parts: list[str] = []
    for name, _compiled in SHAPES:
        if name not in found:
            continue
        if name in _EXCUSE_PIECES:
            pieces = _EXCUSE_PIECES[name]
        elif name in NO_EXCUSE_SHAPES:
            pieces = (NO_EXCUSE_HINT,)
        else:
            pieces = ()
        parts.extend(piece for piece in pieces if piece not in parts)
    return " ".join(parts)


# A value that names WHERE a password is kept is not the password (runcove-5t3oj.196): after a
# bare colon, `password: op://Private/db-2/password` and `password: process.env.DB_PW2` are
# references, not leaked values. A URL scheme can ALSO carry a real credential
# (`https://user:pass@host`, `postgres://u:p@h`), so there is no exemption for "has a scheme":
# the only values excused are the three forms below, each of a grammar that cannot hold userinfo
# or any text but names, each ANCHORED TO THE WHOLE VALUE. The check (`_whole_reference`) runs
# in code on the ORIGINAL text, not in the shape, which is searched in a lowered copy and may
# not hold a negative look-ahead: so the scheme words are lowercase only (`OP://`, `Process.Env.`
# and a look-alike letter are not references).
#   op://  VAULT/ITEM[/SECTION]/FIELD   1Password: 3 or 4 names; a name is 1 to 64 of
#                                       A-Z a-z 0-9 _ . -  (no @ : % ? # and no space)
#   process.env.NAME                    one identifier of 1 to 64 of A-Z a-z 0-9 _, not
#                                       starting with a digit
#   vault: or vault://  PATH[#KEY[#N]]  PATH is 2 to 8 names joined by `/`, KEY a name, N a
#                                       version of 1 to 6 digits; no @ and no second colon, so
#                                       `vault://user:pw@host` and `vault:v1:<ciphertext>` fail
# The reference must be the WHOLE run the shape reads, and what may close it is fixed:
#   - a quoted value: the reference, then the closing quote, at once;
#   - an unquoted one: the reference, then any closing `)`, `]` or `}`, then at most one `,` or
#     `;`, and then the run must END (a space, a line end, a `<` or the end of the page). Any
#     other character glued on (`op://a/b/c)` and more text, `process.env.X,` and a second name and value)
#     keeps the value refused, and so does a name over 64 or a fourth name.
# After that: spaces, then the end of the line, a `<`, a `}`, a `]` or a `)`, or at least one
# space and a `#` comment; or, when a `,` or `;` was read, the NAME of the next field
# (`"user":`). Not `|| "x"` or `, "x"` (a hard-coded fallback is a password): that is refused,
# the reference included.
# In every view but the raw one the tags are deleted, which joins what they separated
# (`op://a/b/c</td><td>more` reads `op://a/b/cmore`, one longer name). So outside the raw
# view a reference is excused only if the very same reference, with a valid close, is also in the
# raw view (`_raw_references`, kept in the shape's `_ShapeResult` for the views after it): the
# joined string is not there. Past `_MAX_RAW_REFERENCES` the later views excuse none (they
# refuse: a false positive, never a pass).
# Every repeat is bounded and possessive, the names cannot run into the `/` or `#` that joins
# them, and each check is one anchored `match` of at most about 600 characters, so it is linear;
# the raw view's collection is one `finditer` over three literal prefixes.
# The names are not checked: `op://Xk9fakeNotReal1/a/b` is excused, the one doubt left
# (a secret dressed as a reference; the grammar cannot carry userinfo or a second field).
_REF_NAME = r"[A-Za-z0-9_.-]{1,64}+"
_REFERENCE = re.compile(
    rf"""(?:
        op://{_REF_NAME}(?:/{_REF_NAME}){{2,3}}+
        |process\.env\.[A-Za-z_][A-Za-z0-9_]{{0,63}}+
        |vault:(?://)?{_REF_NAME}(?:/{_REF_NAME}){{1,7}}+(?:\#{_REF_NAME}(?:\#[0-9]{{1,6}}+)?+)?+
    )""",
    re.VERBOSE | re.ASCII,
)
_REFERENCE_FIRST = ("op://", "process.env.", "vault:")
_AFTER_BARE_REFERENCE = re.compile(
    r"[)\]}]*+(?P<sep>[,;])?+(?=[ \t\r\n<]|$)", re.MULTILINE
)
_REFERENCE_TRAIL = re.compile(r"[ \t]*+(?:$|[\r<}\])])|[ \t]++\#", re.MULTILINE)
_NEXT_FIELD = re.compile(
    r"""[ \t]*+["']?+[A-Za-z_][A-Za-z0-9_.-]{0,63}+["']?+[ \t]*+:"""
)
_MAX_RAW_REFERENCES = 20000


def _whole_reference(text: str, start: int, quoted: bool) -> str | None:
    """The reference that is the whole value starting at `start` of `text` (the original view),
    closed as the grammar above says, or None."""
    found = _REFERENCE.match(text, start)
    if found is None:
        return None
    pos = found.end()
    if quoted:
        if not text.startswith(("'", '"'), pos):
            return None
        pos += 1
        comma = text.startswith((",", ";"), pos)
        pos += comma
    else:
        after = _AFTER_BARE_REFERENCE.match(text, pos)
        if after is None:
            return None
        pos, comma = after.end(), after.group("sep") is not None
    if _REFERENCE_TRAIL.match(text, pos) or (comma and _NEXT_FIELD.match(text, pos)):
        return found.group(0)
    return None


def _reference_of(match: re.Match, text: str) -> str | None:
    """The whole reference that is the value of a `password_colon_value` match, or None."""
    start = match.start("value")
    quoted = text.startswith(("'", '"'), start)
    return _whole_reference(text, start + quoted, quoted)


def _raw_references(view: str, deadline: "_Deadline | None" = None) -> set[str] | None:
    """Every reference with a valid close in the raw view, wherever it stands (None: more than
    `_MAX_RAW_REFERENCES` of them, so none is trusted in a later view)."""
    found: set[str] = set()
    if not any(first in view for first in _REFERENCE_FIRST):
        return found
    for count, each in enumerate(_REFERENCE.finditer(view)):
        if not count & 0xFF:
            _check_deadline(deadline)
        quoted = each.start() > 0 and view[each.start() - 1] in "'\""
        whole = _whole_reference(view, each.start(), quoted)
        if whole is not None:
            found.add(whole)
            if len(found) > _MAX_RAW_REFERENCES:
                return None
    return found


# Where a tag, a comment or a CDATA section ends is read the way the HTML tokenizer reads it, so
# what the text view deletes is what a browser does not show. This is the one place that decides
# it, and it is ONE LINEAR PASS: a regex whose every repeat is possessive (`*+`, `++`: no
# backtracking states, so a tag of millions of characters holds none, which keeps the memory of a
# tag-dense 8 MiB page where it was) and in which no alternative can fail after scanning ahead
# -- what could not close (a tag with no `>`, a quote that never ends, a comment with no `-->`)
# is matched, as a whole, to the end of the page as `rest`, so no later `<` ever scans that
# stretch again. The old `<[^>]*>` was quadratic on a page with a `<` and no later `>` (minified
# JS, `x <- 1`); a first version of this one (a quote opens a value anywhere after `=`) was
# quadratic on `<a="<a"="<a"...<`, and wrong too: it took a quote after any `=` for a value,
# so `<b a=x=">` swallowed the visible text after it. The states, from the WHATWG tokenizer:
#   - `<` + an ASCII letter, or `</` + an ASCII letter, opens a tag: its name runs to a space,
#     `/` or `>`; then attributes, each a name (any first character but a space, `/` or `>`,
#     so one may start with `=`; the rest up to a space, `/`, `>` or `=`), then optionally `=`,
#     spaces and a value: quoted `"..."` or `'...'`, or unquoted up to a space or `>`, quotes
#     and `=` and `<` included. A quote opens a value only straight after an attribute name's
#     `=` (spaces allowed). A `>` ends the tag; `/` and spaces between attributes are skipped.
#     `<` inside a tag is an ordinary character, as it is in a browser;
#   - `</>` is dropped; `</` + anything else, `<?` and `<!` + anything else are a bogus comment
#     that ends at the first `>`;
#   - `<!--` opens a comment that ends at `-->` or `--!>` (`<!-->` and `<!--->` are whole
#     comments), and a `>` inside it ends nothing;
#   - `<![CDATA[ ... ]]>` is TEXT in the text view: inside `<svg>` or `<math>` a browser shows
#     its content, in HTML proper it makes a bogus comment, and which one it is depends on an
#     element stack this scanner does not build. The markers go and the content stays, with the
#     tags in it deleted; the HTML-only view reads it as a bogus comment instead (below).
# What a browser does with `rest` is to hide it (a tag that never closes is dropped at the end of
# the page). Here it is read with the OLD rule (`_OLD_TAG`: `<` + a letter, `/`, `!` or `?`, up
# to the first `>`, no `<` inside), which is linear and never deletes more than before, so it hides
# nothing from the text view that the text view showed.
# Tags are read in `markup`, the page without the dash and space rewrites of the raw view, so
# `<!‐‐ x>` (look-alike dashes) is a bogus comment, not a comment, as in a browser.
# The content of `<script>`, `<style>`, `<textarea>`, `<title>` and the like is read as text up to
# its own end tag, but the states a browser adds to that (a script's double-escaped state, no raw
# text inside `<svg>`, `<math>`, `<select>`, CDATA only in foreign content, a noscript that is raw
# text only when scripts run) change with the ELEMENT the tokenizer is in. The tree affects
# tokenizing in two ways only: whether `<![CDATA[` is a section (only when the adjusted current
# node is foreign), and whether a raw-text start tag switches the tokenizer. So the page is read in
# several views, every one scanned, and each can only ADD a match to the others (`_views`;
# `tests/test_scan_browser.py` holds that against three earlier commits). What each GUARANTEES:
#   - the raw view (no tag deleted);
#   - the text view above (raw-text elements and CDATA sections honoured: right when no foreign
#     state is in play);
#   - the HTML-only view (`_detag(html_only=True)`): the same tag reader with NO raw-text
#     handling and `<![CDATA[` a bogus comment ending at the first `>`;
#   - the old-rule view (`_detag_old`: `_OLD_TAG` alone), decoded twice, once with only the SIX
#     invisible characters 51f8d54 knew (U+00AD, U+200B-U+200D, U+2060, U+FEFF) and once with the
#     full list: what that commit found on a page;
#   - the HTML-rules view (`_detag_html`), made only where `_html_pass_needed` says the page has a
#     CDATA opener, a noscript, a script with `<!--`, or an `<svg>`/`<math>`/`<select>` followed by
#     a raw-text name. One linear pass with the tokenizer's states (a script's by `_script_end`,
#     the spec's), in three modes: HTML (exact); an island, `<svg>` or `<math>` to the end tag that
#     closes it, which provably leaves HTML state untouched if it holds no CDATA, no raw-text name,
#     no integration point, no breakout or `<font>`, no `</br>`/`</p>` and no end tag that matches
#     no open island element; a `<select>` up to its first `</select>`, when every tag between is
#     an `option` or `optgroup` one and no `<template` is earlier (`_SELECT_CHILDREN`, with the
#     proof: HTML state again after it); and dependent, from the first island that breaks those
#     rules, or the first `<select>` that does not read that way, to the end of the page, where
#     every decision must be benign (a raw-text
#     element whose content has no `<` up to its end tag tokenizes the same either way). Anything
#     else is `needs_exact`;
#   - the exact views (`_exact_views`), for what the pass cannot decide: the character tokens and
#     the attribute values of a bounded html5lib parse (`htmltree`, with its listed spec patches),
#     once for each setting of scripting (when there is a `<noscript`) and each select reading
#     (when there is a `<select`). The path takes a scan slot itself, even for a page of
#     `SMALL_PAGE` or less. Its input is capped (`EXACT_INPUT_MAX`, 1 MiB across all the parses of one reading, and the second reading of a page with a line feed a browser drops counts its own);
#     over the cap, or past the clock or the node and attribute caps, or on any html5lib
#     exception, the page is refused (`ScanTooComplex`, `ScanTimeout`), never passed;
#   - the attribute values (`_attribute_view`), decoded as text is, from every reading above.
# Each view is built, scanned for every shape and freed before the next (`_scan`), so the peak
# memory is one view; the lines and the count of real matches of each shape carry across views in
# this order, and a view equal to one scanned is skipped. The decode set of each view is in
# `_views`: a pair of a reader and a decode set an earlier commit used is used still.
# LIMITS of all of this (the docstring): text a script or a stylesheet assembles, and CSS `content:`.
_NAME = r"/?[A-Za-z][^\t\n\f />]*+"
_ATTR_SRC = (
    r"[\t\n\f /]*+[^\t\n\f />][^\t\n\f />=]*+[\t\n\f ]*+"
    r"(?:=[\t\n\f ]*+(?:%s)|(?!=))"
)
_ATTR_PLAIN = _ATTR_SRC % r""""[^"]*+"|'[^']*+'|(?!["'])[^\t\n\f >]*+"""
_OLD_TAG = re.compile(r"<[A-Za-z/!?][^<>]*>")
_RAW_TEXT = (
    "script",
    "style",
    "textarea",
    "title",
    "xmp",
    "iframe",
    "noembed",
    "noframes",
    "noscript",
    "plaintext",
)


# A run of tags that are only a name (`<g>`, `</g>`, no attribute, no space) and not a raw-text
# element's: the regex engine passes a whole run as ONE match (group 1, `run`), where each tag
# would otherwise be a Python call. What `_detag` does with such a tag (the text before it is
# kept, the tag is dropped) is what a run is.
def _plain_run(excluded: "tuple[str, ...]") -> str:
    """A regex source for a run of tags that are only a name (`<g>`, `</g>`) and none of
    `excluded`: a group `run`, then `|`. The names are tried as a prefix tree, so most tags
    fail on their first letter."""

    def tree(names: "list[str]") -> str:
        if "" in names:
            rest = tree([n for n in names if n])
            return "(?:" + rest + ")?" if rest else ""
        heads: dict[str, list[str]] = {}
        for name in names:
            heads.setdefault(name[0], []).append(name[1:])
        return "|".join(
            re.escape(head) + (sub if len(sub := tree(rest)) < 2 else "(?:" + sub + ")")
            for head, rest in heads.items()
        )

    # the first `<` is outside the repeat, so the engine still knows every alternative of the
    # whole pattern starts with one and skips to the next with a search, not a try at each character
    one = (
        r"(?=/?[A-Za-z][A-Za-z0-9]*+>)(?!(?ai:/?(?:"
        + tree(sorted(excluded))
        + r")>))/?[A-Za-z][A-Za-z0-9]*+>"
    )
    return "(?P<run><" + one + "(?:<" + one + ")*+)|"


_PLAIN_RUN = _plain_run(_RAW_TEXT)
_HTML_TAG_SRC = (
    r"<!--(?:-?>|[\s\S]*?--!?>|(?P<rest>[\s\S]*))"
    r"|<!\[CDATA\[(?:(?P<cdata>[\s\S]*?)\]\]>|(?P<cdata_rest>[\s\S]*))"
    r"|<(?=/?[A-Za-z])(?:"
    + _NAME
    + "(?:>|(?:"
    + _ATTR_PLAIN
    + r")*+[\t\n\f /]*+>)|(?P<tag_rest>[\s\S]*))"
    r"|</>"
    r"|<(?:/[^A-Za-z>]|[!?])[^>]*+(?:>|\Z)"
)
_HTML_TAG_SRC_NO_CDATA = _HTML_TAG_SRC.replace(
    r"|<!\[CDATA\[(?:(?P<cdata>[\s\S]*?)\]\]>|(?P<cdata_rest>[\s\S]*))", ""
)
if _HTML_TAG_SRC_NO_CDATA == _HTML_TAG_SRC:  # the CDATA alternative was not found
    raise RuntimeError("scan: the tag reader has no CDATA alternative to drop")
_HTML_TAG = re.compile(_HTML_TAG_SRC)
# The same reading for the view that models no foreign content: `<![CDATA[` is not a section,
# it falls to the last alternative, a bogus comment that ends at the first `>`, as in HTML content.
_HTML_TAG_NO_CDATA = re.compile(_HTML_TAG_SRC_NO_CDATA)
# The same two with a run of plain tags as one match (group 1). A run costs the regex engine a
# failed try at every other tag, so a reader moves to these after `_RUN_AFTER` plain tags in a
# row and back at the first match that is not a run.
_HTML_TAG_RUNS = re.compile(_PLAIN_RUN + _HTML_TAG_SRC)
_HTML_TAG_NO_CDATA_RUNS = re.compile(_PLAIN_RUN + _HTML_TAG_SRC_NO_CDATA)
_RUN_AFTER = 16
# The same two readings with the tag's name in a group of its own (`name`, a leading `/` for an end
# tag), for `_detag_html`, which needs it for every tag: no second match to find it. Then
# `lastgroup` is `name` for a tag and None for `</>`, a comment and a bogus comment.
_NAMED_NAME = "(?P<name>" + _NAME + ")"
# In the plain state (mode 0 of `_detag_html`) a run of tags that are only a name and none of the
# names that raw text, a foreign root or a dependent root (`select`, `frameset`) would act on
# changes nothing: a start tag or an end tag of any other name is dropped. `_detag_html` reads
# with these patterns while in that state (group 1, `run`) and with the plain ones otherwise.
# In the state that never ends (mode 2) only a raw-text element's tag does anything.
_BROWSER_TAG = re.compile(_HTML_TAG_SRC.replace(_NAME, _NAMED_NAME, 1))
_BROWSER_TAG_NO_CDATA = re.compile(
    _HTML_TAG_SRC_NO_CDATA.replace(_NAME, _NAMED_NAME, 1)
)
# With runs of tags that change nothing in the plain state (mode 0 of `_detag_html`: not a raw-text
# element's, `svg`, `math`, `select` or `frameset`) and in the state that never ends (mode 2:
# not a raw-text element's), as one match (group 1).
_BROWSER_RUN0_TAG_NO_CDATA = re.compile(
    _plain_run((*_RAW_TEXT, "svg", "math", "select", "frameset"))
    + _HTML_TAG_SRC_NO_CDATA.replace(_NAME, _NAMED_NAME, 1)
)
_BROWSER_RUN2_TAG_NO_CDATA = re.compile(
    _plain_run(_RAW_TEXT) + _HTML_TAG_SRC_NO_CDATA.replace(_NAME, _NAMED_NAME, 1)
)
if (
    _NAMED_NAME not in _BROWSER_TAG.pattern
    or _NAMED_NAME not in _BROWSER_TAG_NO_CDATA.pattern
):
    raise RuntimeError("scan: the tag reader has no name to put in a group")
# The attributes of one tag, read from where its name ends, for their values: group 1 a
# double-quoted value, 2 a single-quoted one, 3 an unquoted one.
_TAG_NAME = re.compile(_NAME)
_ATTR_NAME = re.compile(r"[\t\n\f /]*+([^\t\n\f />=]*+)")
_SRCDOC_ATTR = re.compile(r"srcdoc", re.IGNORECASE | re.ASCII)
_SRCDOC_WORD = _SRCDOC_ATTR
_ATTR = re.compile(_ATTR_SRC % r""""([^"]*+)"|'([^']*+)'|(?!["'])([^\t\n\f >]*+)""")
# Elements whose content a browser reads as text, up to their own end tag: no tag in it, so a
# quote or `<!--` there opens nothing. `_RAW_FIRST` is the first letters, a quick test.
_RAW_OR_CDATA = re.compile(
    r"<!\[CDATA\[|<(?:" + "|".join(_RAW_TEXT) + ")", re.IGNORECASE | re.ASCII
)
_RAW_FIRST = frozenset("spxtinSPXTIN")
_RAW_TEXT_END = {
    name: re.compile(r"</" + name + r"(?=[\t\n\f />])", re.IGNORECASE | re.ASCII)
    for name in _RAW_TEXT
}
_RAW_TEXT_END["plaintext"] = re.compile(r"(?!)")  # never ends

# Characters a font draws nothing for, between or inside the words of a header or a token:
# the soft hyphen and the zero-width family a syntax highlighter or a line-wrap hint inserts
# (`AKIA<soft-hyphen>IOSFODNN7EXAMPLE`, `AKIA&shy;...` once unescaped), and the rest of
# what a browser leaves out or draws blank. The list is every format character (Unicode
# category Cf, so U+200E/U+200F, the bidi controls, U+2060-U+2064, U+FEFF, U+180E, the
# language tags) plus the other default-ignorable code points: U+034F, the variation
# selectors (U+180B-U+180D, U+180F, U+FE00-U+FE0F, U+E0100-U+E01EF), the Hangul and
# Khmer fillers (U+115F, U+1160, U+17B4, U+17B5, U+3164, U+FFA0). A list of
# the few seen in the wild is what let U+200E and U+034F through, and a category is one
# the next Unicode release can grow, so the ranges are written out and
# `tests/test_scan.py::test_every_format_character_is_stripped` compares them with the
# `unicodedata` of the running Python. Stripping a letter-less, space-less character can only
# add a match, never lose one, so the width of the list costs only a very rare false find in
# text that uses them (Arabic number signs, Indic and emoji joiners stay readable: only
# the matching is blind to them). Stripped from the text view only, after entities are decoded
# (an entity like `&shy;` or `&lrm;` decodes TO one of these, so stripping must happen after
# `html.unescape`, not before). Removed by one `re.sub` over a character class: str.translate is
# fast only on ASCII text, and one emoji anywhere in a 512 KiB page made it cost about 50 ms
# (fix round 5); and one `str.replace` for each of a hundred characters is a hundred passes.
_INVISIBLE_RANGES = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
_INVISIBLE_RE = re.compile(
    "[" + "".join(rf"\U{low:08x}-\U{high:08x}" for low, high in _INVISIBLE_RANGES) + "]"
)
# The BMP ones, one by one: where a character is skipped before a value (`_SKIPPABLE`).
_INVISIBLE = tuple(
    chr(code)
    for low, high in _INVISIBLE_RANGES
    if high <= 0xFFFF
    for code in range(low, high + 1)
)

# Dashes a browser draws as a hyphen-minus, or near enough to read as one: every character of
# Unicode category Pd (dash punctuation: the hyphen, the non-breaking hyphen, the figure, en and
# em dash and horizontal bar, the small and full-width forms, the wave dashes ...; written out,
# and `tests/test_scan.py` compares the list with the `unicodedata` of the running Python, as for
# the invisible characters) and the look-alikes that are not Pd: the minus sign, the super- and
# subscript minus, the heavy minus, the modifier letter minus, the hyphen bullet, the box-drawing
# light line and the prolonged sound mark. The PKCS8 header (`-----BEGIN PRIVATE KEY-----`) is the
# one shape that spells dashes, and a page that draws it with these reads as that header. Read as
# `-`, one for one, in both views (so `&hyphen;`, `&dash;` and `&minus;` are too, once
# unescaped), so no offset and no line number moves. It can only add a match: a hyphen in a
# shape's word (`xoxb-`, `key-`, `X-Auth-Token`) is now also matched drawn with one of these.
_PD = (0x058A, 0x05BE, 0x1400, 0x1806, 0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015)
_PD += (0x2E17, 0x2E1A, 0x2E3A, 0x2E3B, 0x2E40, 0x2E5D, 0x301C, 0x3030, 0x30A0, 0xFE31)
_PD += (0xFE32, 0xFE58, 0xFE63, 0xFF0D, 0x10D6E, 0x10EAD)
_DASH_LOOK_ALIKES = (0x02D7, 0x2043, 0x207B, 0x208B, 0x2212, 0x2500, 0x2796, 0x30FC)
_DASHES = tuple(chr(code) for code in _PD + _DASH_LOOK_ALIKES)

# ASCII-only, length-preserving lowercase: only A-Z is remapped, every other
# character, ASCII or not, passes through unchanged. str.lower() is never
# used on a view: U+0130 (LATIN CAPITAL LETTER I WITH DOT ABOVE) lowercases
# to TWO code points, which would shift every offset after it in a lowered
# copy, corrupting line numbers and placeholder value extraction; and the
# Kelvin sign lowercases to an ASCII `k`, which a negated class such as
# `[^A-Za-z]` then refuses although it matched the original (fix round 5).
# _lower_ascii applies this table through UTF-8 bytes; the result is the
# same as `view.translate(_ASCII_LOWER)`.
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_ASCII_LOWER_BYTES = bytes.maketrans(
    string.ascii_uppercase.encode("ascii"), string.ascii_lowercase.encode("ascii")
)


def _lower_ascii(view: str) -> str:
    """`view` with A-Z lowered and nothing else changed.

    str.translate has a fast path for ASCII text only: with a single
    character outside ASCII anywhere in a 512 KiB view it took about 50 ms
    against 1.4 ms (fix round 5). bytes.translate has no such cliff, and in
    UTF-8 the bytes 0x41-0x5A only ever encode A-Z -- every byte of a
    multi-byte character is 0x80 or above -- so translating the encoded view
    and decoding it lowers exactly A-Z. `surrogatepass` carries a lone
    surrogate (JSON can deliver one) through unchanged.
    """
    encoded = view.encode("utf-8", "surrogatepass")
    return encoded.translate(_ASCII_LOWER_BYTES).decode("utf-8", "surrogatepass")


# The grammar of a scoped case-insensitive group whose body is PLAIN LITERAL
# text, e.g. `(?i:password=)`, matched at a group's opening `(`: the body may
# hold no regex metacharacter at all, only escaped punctuation (`\.`, `\-`,
# `\)`). That is the only kind of group the fold keeps correct: lowercasing
# `\S` gives `\s`, `\x41` never matches a lowercased body, and a class,
# alternation, nested group or quantifier inside the group matches
# something else once lowered. The group's own closing `)` is where this
# grammar stops, never the first `)` in the text -- the body can hold `\)`.
_INLINE_CASE_INSENSITIVE = re.compile(
    r"\(\?i:((?:[^\\.^$*+?{}\[\]()|]|\\[^A-Za-z0-9])*)\)"
)

# A shape with a `(?i:...)` group is searched, in full, over an ASCII-
# lowercased copy of the body, with each group folded into a non-capturing
# group of its lowercased text (see _fast_pattern). parse_shapes refuses any
# such shape the lowered search would not match the same way (fix rounds 4
# and 5):
#   - any non-ASCII character: the copy lowers A-Z only, so `(?i:contraseña)`
#     folded to `contraseña` never meets the `Ñ` of `CONTRASEÑA`, and `İ`
#     lowercases to two code points;
#   - verbose mode (an inline flag set naming `x`) and `(?#...)` comments:
#     either can hide a quantifier from anything reading the pattern's text,
#     `(?x)x(?i:tok) ?` or `x(?i:tok)(?#c)?`;
#   - a `(?i:` that is not a real group -- inside a character class, or
#     straight after a backslash -- or whose body is not plain literal text;
#   - a quantifier straight after a group. Folding into `(?:...)` already
#     keeps such a quantifier on the whole group; refusing it as well means
#     neither safeguard is the only one;
#   - an uppercase letter outside a character class;
#   - a class naming an uppercase letter without its lowercase counterpart
#     (`[A-Z0-9]`, `[A-Za-f]`), since the lowered text only ever offers the
#     counterpart. A wider lowercase side is fine: `[0-9A-Fa-f]`, `[A-Fa-z]`.
#     For a NEGATED class the same holds the other way round too: `[^a-z]`
#     matches `A` in the original and not the `a` it becomes, so a negated
#     class must name both cases of every letter it names, or neither;
#   - any escape outside the case-neutral set below: `\x41`, `\u0041`,
#     `\N{...}` and numeric escapes can name an uppercase letter unseen.
# The pattern is read token by token, the way `re` reads it -- escapes and
# classes skipped whole -- never searched as text: `\(?P<Abc>` is a literal
# paren followed by the text `P<Abc>`, not a group name, and `[(?i:=)]` is
# a class, not a group.
_CASE_NEUTRAL_ESCAPES = frozenset("sSdDwWbBtnrfv")
_VERBOSE_OR_COMMENT = re.compile(r"\(\?(?:[A-Za-z-]*x|#)")
# At a `(` outside a class: syntax whose letters are not matched text -- a
# group name, a named backreference, an inline flag set.
_GROUP_SYNTAX = re.compile(r"\(\?(?:P<[^>]*>|P=[^)]*\)|[aiLmsux]*(?:-[imsx]*)?[:)])")


def _case_insensitive_groups(pattern: str) -> list[tuple[int, int]] | None:
    """The `(start, end)` span of every `(?i:...)` group in `pattern`, found
    by reading the pattern as `re` does, or None if any `(?i:` in it is not
    a real, plain-literal, unquantified group (see above)."""
    groups: list[tuple[int, int]] = []
    in_class = False
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            i += 2
            continue
        if in_class:
            in_class = char != "]"
            i += 1
            continue
        if char == "[":
            i += 1
            if pattern.startswith("^", i):
                i += 1
            if pattern.startswith("]", i):  # a leading `]` is a literal
                i += 1
            in_class = True
            continue
        if pattern.startswith("(?i:", i):
            group = _INLINE_CASE_INSENSITIVE.match(pattern, i)
            if group is None or (i and pattern[i - 1] == "\\"):
                return None
            if pattern[group.end() : group.end() + 1] in ("?", "*", "+", "{"):
                return None
            groups.append(group.span())
            i = group.end()
            continue
        i += 1
    # Any `(?i:` not counted above sits in a class or an escape.
    return groups if len(groups) == pattern.count("(?i:") else None


@functools.cache
def _fold(source: str) -> str | None:
    """`source` with each `(?i:...)` group replaced by a non-capturing group
    of its lowercased text, or None if it has a `(?i:` that is not a real
    plain-literal group. A non-capturing group, never bare text: bare text
    re-attaches whatever follows -- `(?i:tok=)?` would become `tok=?`, and
    `x{1,(?i:2)}` the quantifier `x{1,2}`."""
    groups = _case_insensitive_groups(source)
    if groups is None:
        return None
    parts = []
    last = 0
    for start, end in groups:
        parts += [source[last:start], "(?:", source[start + 4 : end - 1].lower(), ")"]
        last = end
    parts.append(source[last:])
    return "".join(parts)


def _class_survives_lowering(text: str) -> bool:
    """Whether the character class `text` matches, on the lowercased copy,
    everything it matches on the original. Its letters are read by
    compiling the class itself, not by parsing its ranges by hand."""
    try:
        admits = re.compile(text).fullmatch
    except re.error:
        return False
    negated = text.startswith("[^")
    named = {c for c in string.ascii_letters if bool(admits(c)) != negated}
    for upper, lower in zip(
        string.ascii_uppercase, string.ascii_lowercase, strict=True
    ):
        if upper in named and lower not in named:
            return False
        if negated and lower in named and upper not in named:
            return False
    return True


def _survives_lowering(folded: str) -> str | None:
    """Why a search for `folded` over the lowercased copy would not find
    everything the shape finds on the original (see above), or None if it
    would."""
    class_start = None
    i = 0
    while i < len(folded):
        char = folded[i]
        if char == "\\":
            escaped = folded[i + 1 : i + 2]
            if not escaped or (
                escaped.isalnum() and escaped not in _CASE_NEUTRAL_ESCAPES
            ):
                return f"the escape \\{escaped} can name an uppercase letter"
            i += 2
            continue
        if class_start is not None:
            if char == "]":
                if not _class_survives_lowering(folded[class_start : i + 1]):
                    return "a character class names a letter in one case only"
                class_start = None
            i += 1
            continue
        if char == "[":
            class_start = i
            i += 1
            if folded.startswith("^", i):
                i += 1
            if folded.startswith("]", i):  # a leading `]` is a literal
                i += 1
            continue
        if char == "(":
            syntax = _GROUP_SYNTAX.match(folded, i)
            if syntax:
                i = syntax.end()
                continue
            if folded.startswith("(?!", i) or folded.startswith("(?<!", i):
                # A negative lookaround says what must NOT be there, so
                # lowering, which can only ever match MORE, takes real
                # matches away rather than adding spurious ones:
                # `(?i:password=)(?!changeme)\S+` lets
                # `PASSWORD=Changeme2026!Xq9fake` through on the original and
                # excludes it on the lowered copy. No packaged shape uses one.
                return "a negative lookaround excludes more text once lowered"
        if char in string.ascii_uppercase:
            return "an uppercase letter outside a character class"
        i += 1
    return None if class_start is None else "an unclosed character class"


# What ends a value once it has started: whitespace, a quote, `&`, `;`, `,`,
# or a whole HTML tag (fix round 5). A tag is markup, not value text: read
# as value text, `</code>` in the raw view turned `<code>API_TOKEN=&lt;your-
# token&gt;</code>` -- the visible way to write a placeholder in HTML -- into
# a value that is no placeholder. Only a whole tag counts, the same shape
# `_OLD_TAG` reads; the text view has those deleted already, and glues
# the pieces either side of one back together, so a value split by markup
# is still read whole there.
_VALUE_BOUNDARY = re.compile(r"""[\s"'&;,]|<[A-Za-z/!?][^<>]*>""")

# Where an assignment's value starts. Skipped first: whatever sits between
# the operator and the value without being part of it -- whitespace of any
# kind, quotes (`password = "x"`), the invisible characters the text view
# strips, and every way of writing one of those as an HTML character
# reference, which is how the raw view meets them: `&nbsp;`, `&ensp;`,
# `&#32;`, `&Tab;`, `&quot;`, `&#x27;`. The escaped forms are derived from
# html.entities.html5 and from the code points themselves rather than
# listed, so no form is missed (fix round 5: `&ensp;` and friends made a
# placeholder read as a value, and the page was refused).
#
# Line breaks are skipped like any other whitespace, so a value below its
# key is found however far down it sits: what ends the search is the first
# line with something on it, not a count of lines (fix round 5 -- a count
# could not work, because deleting a tag leaves the blank line it stood on,
# and `<td>DB_PASSWORD=</td>` followed by three opening tags on their own
# lines already spends three). Landing on the end of the text means the
# value is genuinely empty. The runs skipped hold nothing but those
# characters, so no two matches' runs overlap and the total work over a
# view stays linear however far a value sits from its key.
_SKIPPABLE = frozenset(
    {chr(code) for code in range(0x3001) if chr(code).isspace()}
    | set("'\"")
    | set(_INVISIBLE)
)


def _reference_forms(characters: frozenset) -> str:
    """A regex alternation of every way to write one of `characters` as an
    HTML character reference: the html5 named forms (with and without their
    semicolon, both of which html.unescape reads) and the numeric forms."""
    forms = [
        re.escape(name)
        for name, text in html.entities.html5.items()
        if text and all(char in characters for char in text)
    ]
    forms += [rf"#0*{ord(char)};?" for char in characters]
    forms += [
        "#[xX]0*"
        + "".join(
            f"[{digit}{digit.upper()}]" if digit.isalpha() else digit
            for digit in f"{ord(char):x}"
        )
        + ";?"
        for char in characters
    ]
    # Longest first: `nbsp;` must win over `nbsp`, as html.unescape's own
    # longest-match rule has it.
    return "|".join(sorted(forms, key=len, reverse=True))


_SKIPPED_BEFORE_VALUE = (
    f"(?:[{''.join(sorted(re.escape(char) for char in _SKIPPABLE))}]"
    f"|&(?:{_reference_forms(_SKIPPABLE)}))"
)
_VALUE_START = re.compile(f"{_SKIPPED_BEFORE_VALUE}*")

# A value that starts with `&`, `;` or `,` is a value -- a generated
# password starts with one of the three about once in 30 -- except where the
# character only closes an empty one (fix round 5): an `&` (or `&amp;`) that
# starts the next query parameter (`?password=&next=1`) or has nothing after
# it, and a `;` or `,` with nothing after it (`pass=;`). "Nothing" is
# whitespace, a quote, a tag or the end of the text. Anywhere after the
# value's first character, `&`, `;` and `,` still end it (_VALUE_BOUNDARY).
_ENDS = r"""(?=[\s"'<]|\Z)"""
_EMPTY_BEFORE_AMPERSAND = re.compile(rf"&(?:amp;)?(?:[\w.~%\[\]-]+=|{_ENDS})")
_EMPTY_BEFORE_SEPARATOR = re.compile(rf"[;,]{_ENDS}")

# How much of a value token is read for classification, counted from where
# the token starts (not from the operator, so leading whitespace cannot push
# the value out of reach).
_VALUE_WINDOW = 200
# how far past the window a value that goes on is read
_VALUE_MORE = 4096

_MAX_LINES_PER_SHAPE = 5
_MAX_RAW_MATCHES_PER_SHAPE = 500
_MAX_FINDINGS_TOTAL = 50


def _check_case_insensitive(number: int, name: str, pattern: str) -> None:
    """Raise ShapesError unless a shape holding `(?i:` searches the same way
    folded, over the lowercased copy (see _INLINE_CASE_INSENSITIVE)."""
    where = f"secret shape line {number} ({name})"
    if not pattern.isascii():
        raise ShapesError(
            f"{where}: a shape with a (?i:...) group must be ASCII -- scan() lowers A-Z"
            " only, so a non-ASCII letter would never meet its other case"
        )
    if _VERBOSE_OR_COMMENT.search(pattern):
        raise ShapesError(
            f"{where}: a shape with a (?i:...) group may not use verbose mode or (?#...)"
            " comments -- either can hide what follows a group"
        )
    folded = _fold(pattern)
    if folded is None:
        raise ShapesError(
            f"{where}: every (?i: must open a group of plain literal text, outside any"
            " class, not after a backslash, and with no quantifier after it -- scan()"
            " lowercases the group and searches a lowercased copy of the body, which is"
            " only the same search for such a group"
        )
    reason = _survives_lowering(folded)
    if reason is not None:
        raise ShapesError(
            f"{where}: {reason} -- searched over a lowercased copy of the body, this"
            " shape would not match what it matches on the original"
        )


def parse_shapes(text: str) -> list[tuple[str, re.Pattern]]:
    """Parse `name<TAB>pattern` lines (blank lines and `#` comments ignored).

    Every line must supply both a name and a non-empty pattern: a line with
    no tab, or an empty pattern either side of one, is rejected rather than
    silently becoming a shape whose regex is the empty string -- an empty
    pattern matches every line, so one malformed line would turn into a
    scanner that flags everything it is ever given. A pattern that matches
    the empty string once compiled is rejected for the same reason, a
    duplicate name is rejected because it would let one shape silently
    shadow another's identity in a Finding, and \\A/\\Z are rejected because
    scan() matches over a whole view, not per line (see module docstring).
    """
    shapes: list[tuple[str, re.Pattern]] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, pattern = line.partition("\t")
        if not sep:
            raise ShapesError(
                f"secret shape line {number}: no <TAB> between name and pattern"
            )
        name = name.strip()
        if not name or not pattern:
            raise ShapesError(f"secret shape line {number}: empty name or pattern")
        if name in seen:
            raise ShapesError(
                f"secret shape line {number}: duplicate shape name {name!r}"
            )
        if any(token in pattern for token in _FORBIDDEN_ANCHORS):
            raise ShapesError(
                f"secret shape line {number} ({name}): \\A/\\Z anchor the whole body -- use"
                " ^/$ with the (implicit) MULTILINE compile if a line boundary is meant"
            )
        if "(?i:" in pattern:
            _check_case_insensitive(number, name, pattern)
        try:
            compiled = re.compile(pattern, re.MULTILINE)
        except re.error as exc:
            raise ShapesError(
                f"secret shape line {number} ({name}): invalid pattern"
            ) from exc
        if compiled.search(""):
            raise ShapesError(
                f"secret shape line {number} ({name}): pattern matches the empty string --"
                " it would flag every line of every body"
            )
        shapes.append((name, compiled))
        seen.add(name)
    if not shapes:
        raise ShapesError(
            "no secret shapes parsed -- refusing to scan with zero shapes"
        )
    return shapes


def _load_shapes() -> list[tuple[str, re.Pattern]]:
    text = (
        resources.files("ream")
        .joinpath("secret_shapes.txt")
        .read_text(encoding="utf-8")
    )
    return parse_shapes(text)


SHAPES = _load_shapes()


def _fast_pattern(compiled: re.Pattern) -> tuple[re.Pattern, bool]:
    """A `(pattern, needs_lowered_view)` pair for fast matching.

    Python's `re` has no literal fast path for an inline scoped
    case-insensitive group: profiling a clean 1 MiB body showed the 13
    `(?i:...)` shapes here costing about 125 ms per view against ~12 ms for
    a same-length case-sensitive literal. Folding the `(?i:...)` group's
    literal content to lowercase and dropping the flag turns it into a
    plain literal search (a non-capturing group of literal text is searched
    as fast as the bare literal) against a pre-lowered copy of the view --
    every original-case form collapses to the same lowered text, so a
    case-sensitive search for the lowered literal against the lowered view
    finds exactly what the case-insensitive search against the original
    would have. Every other pattern (no inline flag) is returned unchanged,
    to search the view as-is: `needs_lowered=False`.

    Only the flagged literal is folded, not the whole pattern -- bearer_token
    is `(?i:bearer)\\s+[A-Za-z0-9._~+/-]{16,}`, where the value class outside
    the flagged group already matches lowercase characters, so it needs no
    change to keep working against a lowered body. parse_shapes refuses any
    shape where that would not hold (see _INLINE_CASE_INSENSITIVE). Four
    non-ASCII letters that `re` folds to an ASCII one (the Kelvin sign, long
    s, and dotted and dotless I) stay as they are in the lowered copy, so a
    folded group does not match them.

    A pattern whose groups cannot be folded -- never one parse_shapes has
    loaded -- is searched as it is, over the view as it is: slower, never
    wrong.
    """
    source = compiled.pattern
    if "(?i:" not in source:
        return compiled, False
    folded = _fold(source)
    if folded is None:
        return compiled, False
    return re.compile(folded, re.MULTILINE), True


class _AttributeValues:
    """The attribute values `_detag` found that need reading as a browser shows them, held
    compactly (one text with U+001F after each, and one line number each in an `array`) because
    a page may hold many hundreds of thousands: a list of strings and tuples cost several
    times the page in memory."""

    __slots__ = ("count", "docs", "lines", "seen", "text")

    def __init__(self, size: int = 0) -> None:
        self.text = io.StringIO()
        # the `srcdoc` values of the tags read, each distinct document once with the line it was first found on (document -> line), at most
        # `_SRCDOC_MAX` in all: past that the page is refused (`ScanTooComplex`)
        self.docs: dict[str, int] = {}
        self.lines = array.array("I")
        self.count = 0
        # one bit for each offset of the page (`size` of them; none: nothing is deduplicated):
        # the tags already read, so a tag that two readings of the page both read adds its
        # values once, not once for each reading
        self.seen = bytearray(size // 8 + 1) if size else bytearray()

    def first(self, at: int) -> bool:
        """True the first time it is asked about the tag that starts at offset `at`."""
        if not self.seen:
            return True
        byte, bit = at >> 3, 1 << (at & 7)
        if self.seen[byte] & bit:
            return False
        self.seen[byte] |= bit
        return True

    def add_doc(self, line: int, document: str) -> None:
        # one entry for each distinct document, on the line it was first found: the readings
        # record different lines for an iframe tag of several lines, and one document read twice
        # would be counted twice by the budget
        self.docs.setdefault(document, line)
        if len(self.docs) > _SRCDOC_MAX:
            raise ScanTooComplex

    def add(self, line: int, word: str, deadline: "_Deadline | None") -> None:
        # a literal separator is made a space, so the separator only ever ends a value
        self.text.write(word.replace("\x1f", " ") if "\x1f" in word else word)
        self.text.write("\x1f")
        self.lines.append(line)
        self.count += 1
        if not self.count & 0xFFF:
            _check_deadline(deadline)


class _TagReader:
    """Adds the attribute values of the tags a reading of the page reads to an
    `_AttributeValues`, with their lines (`read`), for `_detag`. Tags
    are given in increasing order of offset, so the lines are counted in one pass."""

    __slots__ = ("deadline", "line", "position", "text", "values")

    def __init__(
        self,
        text: str,
        values: "_AttributeValues | None",
        deadline: "_Deadline | None",
    ) -> None:
        # the `srcdoc` values are collected by every reading (the text view, the HTML-only view,
        # the HTML pass and the exact parse). The text view, the HTML pass and the exact parse
        # each have a real-iframe page only they read (mutant rows,
        # `tests/test_scan_classifier.py`). The HTML-only view has none: what only it reads is an
        # iframe inside raw text a browser never shows, so it can cause a refusal and never
        # prevents a miss: a deliberate over-read (NAMED LIMITS), pinned by
        # `test_the_html_only_view_is_a_deliberate_over_read_no_real_iframe_needs`.
        self.text = text
        self.values = values
        self.deadline = deadline
        self.position = (
            0  # `text` is counted up to here, and `line` is the line it is on
        )
        self.line = 1

    def read(
        self, raw: str, tag: str, offset: int, once: bool = False, marker: str = "\n"
    ) -> str:
        """The newlines `raw`, the text of the tag at `offset`, held, and its attribute values
        added to `values`."""
        text, values, deadline = self.text, self.values, self.deadline
        # An attribute value is read as the text view reads text, references unescaped, so a
        # value refused here (`href="/a?by=x&amp;key=y"`, `title="Bearer&nbsp;abc..."`) is one the
        # same words in a paragraph are refused for too (`tests/test_scan.py`): consistent, if
        # strict, never a rule only attributes meet.
        # `once`: a tag read by the tag reader itself (the same match from the same offset in
        # every reading); a tag read by the old rule inside what never closes is not
        if values is not None and (
            "&" in tag
            or not tag.isascii()
            or "<" in tag[1:]
            or _SRCDOC_WORD.search(tag)
        ):
            name = _TAG_NAME.match(tag, 1)
            if name and (not once or values.first(offset)):
                done = extra = (
                    0  # newlines in the tag are counted from the last value on
                )
                for value in _ATTR.finditer(tag, name.end()):
                    index = value.lastindex
                    if not index:
                        continue
                    start, end = value.span(index)
                    word = raw[start:end]
                    is_doc = bool(
                        word
                        and _SRCDOC_ATTR.fullmatch(
                            _ATTR_NAME.match(value.group()).group(1)
                        )
                    )
                    if word and (
                        is_doc or "&" in word or "<" in word or not word.isascii()
                    ):
                        self.line += text.count("\n", self.position, offset)
                        self.position = offset
                        extra += raw.count("\n", done, start)
                        done = start
                        if is_doc:
                            # from the markup slice, not the rewritten view: a no-break space,
                            # a vertical tab, U+2028 or a look-alike dash is itself in a
                            # nested document, as in the browser
                            values.add_doc(
                                self.line + extra, html.unescape(tag[start:end])
                            )
                        if "&" in word or "<" in word or not word.isascii():
                            values.add(self.line + extra, word, deadline)
        return marker * raw.count("\n")


def _detag(
    text: str,
    values: "_AttributeValues | None" = None,
    deadline: "_Deadline | None" = None,
    markup: "str | None" = None,
    html_only: bool = False,
    marker: str = "\n",
) -> str:
    """A tag-free view of `text`: every HTML tag is DELETED, keeping only the
    newlines it contained (never more, never fewer), so line numbers
    computed from this view's own newline offsets still mean the same line
    in the raw body.

    Deleting rather than replacing with whitespace (an earlier version's
    approach) is deliberate: padding a tag with a space splits any token
    whose markup runs through its MIDDLE, which is exactly the shape
    syntax-highlighted config output takes --
    `<span>DB_PASSWORD</span><span>=</span><span>hunter2fake</span>` -- and
    hid it from both views (fix round 3). Deleting glues the pieces back
    together instead, which can only ever add a match, never lose one.

    For the same reason an attribute value is never put back into the text
    (`AKIA<b title="x">IOSFODNN7EXAMPLE` must stay one token). With `values`, each
    attribute value that the raw view does not already read as the browser does -- one
    with a character reference, a non-ASCII character or a `<` in it -- is added to it, with its
    line, for `_attribute_view` to read as a view of its own.

    With a `marker` (`_TEXT_LF`), each line feed a TAG held is kept as the marker and the text's own
    stay line feeds: the reading with the tags' line feeds (`marker` as a line feed) and the one a
    DOM has, without them (`marker` removed), are made from one pass (`_two_readings`).
    """
    # `markup` is what tags are READ in: `text` with only the line ends and spaces an HTML
    # tokenizer knows (a carriage return, CRLF, a form feed, a tab, a space), the same length as
    # `text`, so a vertical tab, U+0085 or U+2028 that `text` shows as a line end is an
    # ordinary character in a tag, as in a browser. What is kept, and every newline counted,
    # is read from `text`; the two have the same offsets.
    if markup is None or len(markup) != len(text):
        markup = text
    ticks = 0
    _read_tag = _TagReader(text, values, deadline).read

    def _tag(raw: str, tag: str, offset: int, once: bool = False) -> str:
        return _read_tag(raw, tag, offset, once, marker)

    _srcdoc_word = _SRCDOC_WORD.search
    # `html_only`: no raw-text elements and no CDATA section, so the reading is the one a
    # browser has inside `<svg>`, `<math>` or `<select>` (and after a start tag it ignores)
    tag_pattern = base_pattern = _HTML_TAG_NO_CDATA if html_only else _HTML_TAG
    run_pattern = _HTML_TAG_NO_CDATA_RUNS if html_only else _HTML_TAG_RUNS
    plain = 0  # tags in a row that are only a name, dropped

    def _tick() -> None:
        nonlocal ticks
        ticks += 1
        if not ticks & 0x1FFF:
            _check_deadline(deadline)

    def _as_tag(found: re.Match) -> str:
        _tick()
        start, end = found.span()
        return _tag(text[start:end], found.group(), start)

    def _kept_lines(found: re.Match) -> str:
        _tick()
        return marker * text.count("\n", found.start(), found.end())

    def _old(start: int, end: int, read: "Callable[[re.Match], str]") -> str:
        # `text[start:end]` with each whole `_OLD_TAG` in it replaced by `read(it)`
        parts = []
        last = start
        for found in _OLD_TAG.finditer(markup, start, end):
            parts.append(text[last : found.start()])
            parts.append(read(found))
            last = found.end()
        parts.append(text[last:end])
        return "".join(parts)

    out = []
    copied = 0  # `text` is in `out` up to here
    at = 0
    restart = True
    while restart:
        restart = False
        for found in tag_pattern.finditer(markup, at):
            ticks += 1
            if not ticks & 0x1FFF:  # a page of very many tags is a Python call each
                _check_deadline(deadline)
            start, end = found.span()
            if tag_pattern is run_pattern:
                if found.lastindex == 1:  # a run of plain tags, dropped (ticked above)
                    if start > copied:
                        out.append(text[copied:start])
                    copied = end
                    continue
                # not a run: read from here with the plain pattern
                tag_pattern = base_pattern
                plain = 0
                at = start
                restart = True
                break
            if found.lastindex is None:
                tag = found.group()
                if start > copied:
                    out.append(text[copied:start])
                copied = end
                if "=" in tag:
                    plain = 0
                    if (
                        values is None
                        or not ("&" in tag or not tag.isascii() or "<" in tag[1:])
                        and not _srcdoc_word(tag)
                    ):
                        # nothing for the tag reader to add: only its newlines are kept
                        # (`_TagReader.read` returns the same for such a tag)
                        # (counted in `text`: `_one_line_ending` made line ends of more
                        # characters than `tag`, a slice of the markup view, shows)
                        lines = text.count("\n", start, end)
                        if lines:
                            out.append(marker * lines)
                    else:
                        out.append(_tag(text[start:end], tag, start, True))
                elif lines := text.count("\n", start, end):  # in `text`, as above
                    plain = 0
                    out.append(marker * lines)
                if not html_only and tag[1:2] in _RAW_FIRST:
                    name = _TAG_NAME.match(tag, 1)
                    raw_text = (
                        _RAW_TEXT_END.get(tag[1 : name.end()].lower()) if name else None
                    )
                    if raw_text is not None:
                        plain = 0
                        # its content is text to a browser, not markup, up to its own end
                        # tag: read with the old rule, so a quote or `<!--` in it runs nowhere
                        closing = raw_text.search(markup, end)
                        stop = closing.start() if closing else len(markup)
                        if markup.find("<", end, stop) < 0:
                            # no tag in it: `_old` would return the text unchanged, which the
                            # next copy from `copied` does; and every tag starts with a `<`,
                            # so the next match is at `stop` or after it already
                            copied = end
                            continue
                        out.append(_old(end, stop, _kept_lines))
                        copied = at = stop
                        restart = True
                        break
                plain += 1
                if plain >= _RUN_AFTER:
                    tag_pattern = run_pattern
                    at = end
                    restart = True
                    break
                continue
            plain = 0
            kind = found.lastgroup
            out.append(text[copied:start])
            copied = end
            if kind == "cdata":  # the markers go, the content stays
                out.append(_old(found.start("cdata"), found.end("cdata"), _kept_lines))
            elif kind == "cdata_rest":
                out.append(_old(start + 9, end, _kept_lines))
            else:
                # a tag, comment or bogus comment that never closes: read as plain tags
                out.append(_old(start, end, _as_tag))
    out.append(text[copied:])
    return "".join(out)


# `_OLD_TAG` split by whether the tag holds a line end: a tag without one is deleted whole by
# the regex engine, one with one (possessive, so linear) is read by a call that keeps its newlines.
# They are the same matches as `_OLD_TAG`'s, since a match has no `<` inside, so no attempt starts
# within another's text.
_OLD_TAG_FLAT = re.compile(r"<[A-Za-z/!?][^<>\n]*+>")
_OLD_TAG_LINES = re.compile(r"<[A-Za-z/!?][^<>\n]*+(?:\n[^<>\n]*+)++>")


def _detag_old(text: str, deadline: "_Deadline | None" = None) -> str:
    """`text` with each `_OLD_TAG` deleted, keeping its newlines: the only reading before the
    tokenizer-like one, linear. Read as a view of its own beside `_detag`'s."""
    ticks = 0

    def _kept(found: re.Match) -> str:
        nonlocal ticks
        ticks += 1
        if not ticks & 0x1FFF:
            _check_deadline(deadline)
        return "\n" * found.group().count("\n")

    # the tags with a line end become their newlines first: a `<` is left before them, and a
    # newline follows it at once, which no tag begins with, so the second pass reads no new tag
    text = _OLD_TAG_LINES.sub(_kept, text)
    _check_deadline(deadline)
    text = _OLD_TAG_FLAT.sub("", text)
    _check_deadline(deadline)
    return text


# The script data states of the HTML tokenizer (WHATWG 13.2.5.4, .15-.31), read from one forward pass
# over the four things that change them. The states are 0 plain, 1 escaped, 2 double-escaped;
# the delimiter after a tag name is a tab, line feed, form feed, space, `/` or `>`:
#   - `<!--`: from the plain state, the escaped state (the escape start states read `<!`, `-`, `-`);
#     where `>` follows it at once (`<!-->`), or only more `-` and then `>` (`<!--->`), the tokenizer
#     is in the escaped dash dash state and that `>` returns it to the plain state: no escape.
#     Read in the escaped or the double-escaped state, the same `-`, `-`, `>` end it too;
#   - `-->`, any number of `-` over one, then `>`: in either escaped state, the plain state;
#   - `<script` + a delimiter: from the escaped state, the double-escaped state (the double escape
#     start state needs the delimiter straight after the name; `<script1` is no start);
#   - `</script` + a delimiter: plain or escaped, the script ends there; double-escaped, the
#     escaped state again.
# The dash token starts only at the head of a run (`(?<!-)`) and is possessive: a run of n dashes
# with no `>` is one try, not n tries of up to n steps each (that was quadratic inside one C call,
# where no clock is read). A run that follows `<!--` is not a head, and needs no token: the `<!--`
# branch of `_script_end` reads the dashes and `>` itself.
_SCRIPT_TOKEN = re.compile(
    r"<!--|(?<!-)-{2,}+>|</?script(?=[\t\n\f />])", re.IGNORECASE | re.ASCII
)
_DASHES_THEN_GT = re.compile(r"-*>")


def _script_end(markup: str, start: int, deadline: "_Deadline | None" = None) -> int:
    """Where the script whose content starts at `start` ends in `markup`: the offset of its
    `</script`, or the end of the page, by the tokenizer's script states (see `_SCRIPT_TOKEN`).
    The clocks are read every 8192 tokens."""
    state = 0
    for ticks, found in enumerate(_SCRIPT_TOKEN.finditer(markup, start), 1):
        if not ticks & 0x1FFF:
            _check_deadline(deadline)
        piece = found[0]
        if piece == "<!--":
            if _DASHES_THEN_GT.match(markup, found.end()):
                state = 0
            elif state == 0:
                state = 1
        elif piece[0] == "-":
            state = 0
        elif piece[1] == "/":
            if state != 2:
                return found.start()
            state = 1
        elif state == 1:
            state = 2
    return len(markup)


def _self_closing(tag: str) -> bool:
    """Whether the start tag `tag` (as the tag reader read it) has the self-closing flag: a `/`
    after its name or after an attribute, straight before the `>`. A `/` that ends an unquoted
    value is part of the value."""
    if not tag.endswith("/>"):
        return False
    if "=" not in tag:  # no value, so no `/` that ends one
        return True
    name = _TAG_NAME.match(tag, 1)
    last = name.end() if name else 1
    for found in _ATTR.finditer(tag, last):
        last = found.end()
    return "/" in tag[last:-1]


# What the tree builder changes about HOW A PAGE IS TOKENIZED is two things: whether `<![CDATA[`
# is a section (only where the adjusted current node is foreign) and whether a raw-text start tag
# switches the tokenizer (`_RAW_TEXT`: not in foreign content, not in a select, not in a
# frameset; `noscript` only when scripts run). A raw-text element whose content holds no `<` up
# to its own end tag is tokenized the same whether it switches or not: it is BENIGN. Before the
# first `<svg>` or `<math>` every one of those decisions is fixed by the tag's name, so
# `_detag_html` reads the page once by HTML rules and keeps a mode:
#   - HTML (0): exact;
#   - ISLAND (1): from an `<svg>` or `<math>` to the end tag that closes it. While the island
#     holds only foreign elements it provably ends there and leaves the HTML state as it was.
#     It stops being provable (becomes DEPENDENT) at the first of: a raw-text name, an
#     integration point name (`_INTEGRATION_POINTS`), a name that breaks out of foreign content
#     (`_BREAKOUT`, WHATWG 13.2.6.5) or any `font`, `select` or `frameset`, `</br>` or `</p>`, an
#     end tag that matches no open island element, or `<![CDATA[`. The names are lower-cased as
#     the tokenizer does (ASCII only);
#   - SELECT (3): from a `<select>` met in HTML state to its first `</select>`, while every tag
#     is an `option` or `optgroup` one (`_SELECT_CHILDREN`, proof there); `</select>` gives HTML
#     state back, any other tag or a `<template` earlier makes it DEPENDENT;
#   - DEPENDENT (2): from there, or from a `<select>` that is not provable or a `<frameset>` (where
#     a raw-text start tag is ignored), to the end of the page. The page is read as HTML still, and every
#     raw-text start tag there must be benign, and no `<![CDATA[` may occur, or the page needs the
#     exact path (`needs_exact`: a real parse; until it is built, `_views` refuses the page).
_BREAKOUT = frozenset(
    [
        "b",
        "big",
        "blockquote",
        "body",
        "br",
        "center",
        "code",
        "dd",
        "div",
        "dl",
        "dt",
        "em",
        "embed",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "hr",
        "i",
        "img",
        "li",
        "listing",
        "menu",
        "meta",
        "nobr",
        "ol",
        "p",
        "pre",
        "ruby",
        "s",
        "small",
        "span",
        "strong",
        "strike",
        "sub",
        "sup",
        "table",
        "tt",
        "u",
        "ul",
        "var",
    ]
)
_INTEGRATION_POINTS = frozenset(
    [
        "foreignobject",
        "desc",
        "title",
        "annotation-xml",
        "mi",
        "mo",
        "mn",
        "ms",
        "mtext",
    ]
)
_ISLAND_BREAKS = (
    _BREAKOUT
    | _INTEGRATION_POINTS
    | frozenset(_RAW_TEXT)
    | {"font", "select", "frameset"}
)
_FOREIGN_ROOTS = frozenset(("svg", "math"))
# The select reading of `_detag_html` (mode 3). From a `<select` start tag met in HTML state to
# the first `</select>` end tag, every tag must be an `option` or `optgroup` tag (start or end);
# any other tag (a nested or second `select`, `input`, `keygen`, `textarea`, a `div`, a raw-text
# name, `template`, `svg`, `math`, a `frameset`, anything) ends the reading at once and the page
# is in the state that never ends (mode 2), as it was for every select before. Comments, bogus
# comments and `<![CDATA[` (which asks for the exact path, as in every non-HTML mode) are read by
# the same tag reader whatever the tree, so a `</select>` in a comment, an attribute, a script or
# a textarea is never seen as a close (a script or textarea is a tag that leaves the reading).
# Why `</select>` provably restores the state the other readings assume, under the legacy
# "in select" insertion mode and under the customizable-select parsing alike: (1) no tag in
# the reading is one a tokenizer reacts to (no raw-text start tag, no `svg`/`math`, and the
# tokenizer reads `<![CDATA[` as a bogus comment because the select, an HTML element, is the
# adjusted current node), so every parser tokenizes the whole run the same way, and the tag reader
# reads it as the HTML-state reader does; (2) both parsers treat `option`/`optgroup` start and
# end tags there as tree edits only, and both close the select at `</select>` (pop to the select,
# reset the insertion mode from the stack of open elements), leaving the stack as it was before
# the `<select>` (the select and the options it held are gone; formatting elements it
# reconstructed stay, and they are HTML elements that no tokenizer decision reads), so the
# insertion mode is the one before it; (3) the select start tag always opens a select where the
# state is HTML (not in a foreign island, which is mode 1 and breaks to mode 2 at a `select`;
# not in a frameset, which is mode 2 for good), so the `</select>` has one to close. A template
# before the select is the one tree state that reset reads other than by the open elements'
# names, so a page with one leaves the select to mode 2.
_SELECT_CHILDREN = frozenset(("option", "optgroup"))
_DEPENDENT_ROOTS = frozenset(("select", "frameset"))
_ISLAND_OPENER = re.compile(r"<(?:svg|math|select|frameset)", re.IGNORECASE | re.ASCII)
_NOSCRIPT_START = re.compile(r"<noscript", re.IGNORECASE | re.ASCII)
_SCRIPT_START = re.compile(r"<script", re.IGNORECASE | re.ASCII)


_TEMPLATE_START = re.compile(r"<template", re.IGNORECASE | re.ASCII)
_COL_START = re.compile(r"<col", re.IGNORECASE | re.ASCII)


def _template_then_col(markup: str) -> bool:
    """Whether the page has a `<template` and a `<col` after it: the page may sit in the "in
    column group" mode with a template current, which only a parse reads (`htmltree`'s item 8)."""
    template = _TEMPLATE_START.search(markup)
    return (
        template is not None and _COL_START.search(markup, template.end()) is not None
    )


def _html_pass_needed(markup: str) -> bool:
    """Whether the page has what the other readings cannot decide alone: a CDATA opener, a
    `<noscript`, a script and a `<!--` (the double-escaped state), or an `<svg>`, `<math>`,
    `<select>` or `<frameset>` with a raw-text start tag or a CDATA opener after it, or a
    `<template` with a `<col` after it (the one other mode that ignores a raw-text start tag)."""
    if "<![CDATA[" in markup or _NOSCRIPT_START.search(markup):
        return True
    if "<!--" in markup and _SCRIPT_START.search(markup):
        return True
    opener = _ISLAND_OPENER.search(markup)
    if opener is not None and _RAW_OR_CDATA.search(markup, opener.end()) is not None:
        return True
    # "in column group" with a template as the current node (`<template><col>`) ignores every
    # raw-text start tag (13.2.6.4.12), outside any svg, math, select or frameset
    return _template_then_col(markup)


def _detag_html(
    text: str,
    markup: "str | None",
    values: "_AttributeValues | None",
    deadline: "_Deadline | None",
    *,
    scripting: bool,
) -> "tuple[tuple[str, str, str], bool]":
    """`(views, needs_exact)`, `views` the three readings of `_raw_text_readings`: `text` read once by HTML rules (see the comment above): tags and
    comments deleted with their newlines kept, the content of a raw-text element kept as text,
    what never closes dropped to the end of the page, as a browser drops it. `scripting` is
    whether scripts run (it decides whether `<noscript>` is raw text). `needs_exact` True means
    the classifier cannot say the tree does not matter, and the view is empty: the caller must
    take the exact path or refuse the page, never read the view."""
    if markup is None or len(markup) != len(text):
        markup = text
    read = _TagReader(text, values, deadline).read
    _srcdoc_word = _SRCDOC_WORD.search
    lower = _ASCII_LOWER
    out: list = []
    raws: list = []  # (index in `out`, name, content) of each raw-text element's content
    copied = at = ticks = 0
    mode = 0
    stack: list[str] = []
    template_at = -1  # where the first `<template` is (read at the first select)
    restart = True
    pattern = _BROWSER_TAG_NO_CDATA
    runs = False  # read with the patterns that take a run of plain tags as one match
    streak = 0  # tags in a row that did nothing but be dropped
    while restart:
        restart = False
        for found in pattern.finditer(markup, at):
            ticks += 1
            if not ticks & 0x1FFF:
                _check_deadline(deadline)
            if streak >= _RUN_AFTER:
                runs = True
            wanted = (
                _BROWSER_TAG_NO_CDATA
                if mode & 1 or not runs  # 1 an island, 3 a select
                else _BROWSER_RUN0_TAG_NO_CDATA
                if mode == 0
                else _BROWSER_RUN2_TAG_NO_CDATA
            )
            if pattern is not wanted:
                # the state changed at the last tag: read from its end with the other pattern
                pattern = wanted
                at = copied
                restart = True
                break
            start, end = found.span()
            if pattern is not _BROWSER_TAG_NO_CDATA:
                if found.lastindex == 1:
                    # a run of tags that do nothing in this mode, dropped
                    _check_deadline(deadline)
                    if start > copied:
                        out.append(text[copied:start])
                    copied = end
                    continue
                # not a run: read from here with the plain pattern
                runs = False
                streak = 0
                pattern = _BROWSER_TAG_NO_CDATA
                at = start
                restart = True
                break
            if start > copied:
                out.append(text[copied:start])
            copied = end
            kind = found.lastgroup
            if kind != "name":
                streak = 0
                # a comment, a bogus comment, `</>`, or something that never closes: dropped
                # (`rest`, `tag_rest`: to the end of the page, which is where `end` is)
                # counted in `text`, not in `markup` (see `_detag`)
                lines = text.count("\n", start, end)
                if lines:
                    out.append("\n" * lines)
                if mode and markup.startswith("<![CDATA[", start):
                    return (
                        "",
                        "",
                        "",
                    ), True  # CDATA outside HTML content: never benign
                continue
            tag = found.group()
            name = found.group(found.lastindex)  # the `name` group closes last
            # counted in `text`, not in `tag` (see `_detag`)
            lines = text.count("\n", start, end)
            if "=" in tag or lines or mode & 1:
                streak = 0
            else:
                streak += 1
            if "=" in tag or lines:
                # this gate must stay in step with `_TagReader.read` and `_detag` (tests cover both)
                if values is None or not (
                    "&" in tag
                    or not tag.isascii()
                    or "<" in tag[1:]
                    or _srcdoc_word(tag)
                ):
                    # nothing for the tag reader to add: only its newlines are kept
                    if lines:
                        out.append("\n" * lines)
                else:
                    out.append(read(text[start:end], tag, start, True))
            if name[0] == "/":
                if mode == 1:
                    name = name[1:].translate(lower)
                    for depth in range(len(stack) - 1, -1, -1):
                        if stack[depth] == name:
                            del stack[depth:]
                            if not stack:
                                mode = 0
                            break
                    else:
                        mode = 2
                elif mode == 3:
                    # a select's close: the only end tag that ends the select reading; the
                    # end tags of its two kinds of children change nothing; any other
                    # end tag is where the reading stops being provable
                    name = name[1:].translate(lower)
                    if name == "select":
                        mode = 0
                    elif name not in _SELECT_CHILDREN:
                        mode = 2
                continue
            name = name.lower() if name.isascii() else name.translate(lower)
            if mode == 1 and name in _ISLAND_BREAKS:
                mode = 2
            if mode == 1:
                if not _self_closing(tag):
                    stack.append(name)
                continue
            if mode == 3:
                if name in _SELECT_CHILDREN:
                    continue  # no raw-text switch, no tree change a tokenizer reads
                mode = 2  # anything else: the parsers differ, so every decision must be benign
            raw = name in _RAW_TEXT and (scripting or name != "noscript")
            if mode == 0:
                if raw:
                    # its content is text to the tokenizer, up to its own end tag
                    if name == "script":
                        stop = _script_end(markup, end, deadline)
                    else:
                        closing = _RAW_TEXT_END[name].search(markup, end)
                        stop = closing.start() if closing else len(markup)
                    streak = 0
                    raws.append((len(out), name, text[end:stop]))
                    out.append("")
                    copied = at = stop
                    if markup.find("<", end, stop) < 0:
                        continue  # every tag starts with one: none to skip over
                    restart = True
                    break
                if name in _FOREIGN_ROOTS:
                    if not _self_closing(tag):
                        mode = 1
                        stack = [name]
                elif name == "select":
                    # Select reading (mode 3): holds only `option`/`optgroup` tags up to the
                    # first `</select>`, then HTML state again (see the comment at
                    # `_SELECT_CHILDREN`). A page with a `<template` before the select is
                    # not read that way.
                    if template_at < 0:
                        found_template = _TEMPLATE_START.search(markup)
                        template_at = (
                            found_template.start() if found_template else len(markup)
                        )
                    mode = 2 if template_at < start else 3
                elif name in _DEPENDENT_ROOTS:
                    mode = 2
            elif raw:
                # benign: no `<` before its own end tag (or the end of the page), so the
                # tokenizer reads the same text whether the start tag switches it or not
                following = markup.find("<", end)
                if following >= 0 and not (
                    name != "plaintext" and _RAW_TEXT_END[name].match(markup, following)
                ):
                    return ("", "", ""), True
                # no tag inside: its text, taken out of the run so a reading can leave it out
                stop = following if following >= 0 else len(markup)
                streak = 0
                raws.append((len(out), name, text[end:stop]))
                out.append("")
                copied = stop
                continue  # no `<` before `stop`, so no tag to skip over
    out.append(text[copied:])
    return _raw_text_readings(out, raws), False


def _raw_text_readings(out: list, raws: list) -> "tuple[str, str, str]":
    """The three readings of what `_detag_html` collected (`out`, strings, with an empty one
    where a raw-text element's content goes, and `raws`, `(index, name, content)` for those): all
    of it; without the content of the elements a browser never shows (`_NEVER_SHOWN`); and
    without every raw-text element's (`_SHOWN_RAW` too). What is left out keeps its newlines.
    The same string where nothing was left out."""
    if not raws:
        whole = "".join(out)
        return whole, whole, whole
    views = []
    for hidden in (frozenset(), _NEVER_SHOWN, _NEVER_SHOWN | _SHOWN_RAW):
        for index, name, content in raws:
            out[index] = content if name not in hidden else "\n" * content.count("\n")
        views.append("".join(out))
    return views[0], views[1], views[2]


# `html.unescape`'s own charref regex places no limit on how many decimal
# digits can follow `&#`, and CPython's int(str) conversion refuses one past
# a few thousand digits (its integer-string conversion limit) -- a numeric
# reference carrying an absurd digit run crashed here, at `html.unescape`
# itself, before this scanner ever saw a finding (task 5 fix round 2:
# `store.ScanFailed` answered 422, then 503; fix round 3 removed the crash).
#
# The invariant THIS MODULE runs on is newline preservation, not length
# preservation: `_detag` above already changes length wholesale -- it
# DELETES every tag, keeping only the newlines it contained, specifically
# so a line number computed from this view's own newline offsets still
# means the same line in the raw body -- and so does `html.unescape` on
# every ordinary reference (`&#65;` becomes one character). fix round 3's
# first attempt at this defanged every digit run past seven characters
# unconditionally, which also ate legitimate references padded with
# leading zeros (`&#00000065;` is `A`, and real content is encoded that
# way) -- 24 lost detections across 8 secret families, all through the one
# form a length-preserving substitution cannot touch. Leading zeros carry
# no information: stripping them is a pure string operation (the regexes
# `_HUGE_DECIMAL_CHARREF` and `_LEADING_ZEROS_CHARREF`, below), never an `int()`
# conversion, so it is exactly as cheap on a 4301-zero run
# as on none -- CPython's limit is on the conversion, not on counting
# characters, which is the trap in doing this any other way (`int(digits)`
# to normalise it would hit the very crash this function exists to avoid).
#
# So: strip leading zeros first. What is left is the reference's real
# magnitude in digits. At most seven of those can ever be a genuine
# reference, however much zero-padding surrounded it -- 0x10FFFF, the
# highest real code point, is `1114111`, seven digits -- so hand those
# straight to `html.unescape` exactly as `int()` would read them, and
# `&#00000065;` decodes precisely as `&#65;` does. More than seven
# significant digits is never a real code point at ANY padding: defang it
# rather than reach its `int()` call. The ≤7 branch only ever hands
# `int()` at most seven characters and the >7 branch hands it none, so
# nothing here ever reaches the actual limit regardless of how many digits
# -- leading zeros included -- the input held.
#
# The >7 branch's own replacement text must not itself become a new
# problem (fix round 4). Two inert fillers were tried and both failed for
# reasons specific to what THIS scanner does with the surrounding text, not
# to the replacement's content in the abstract: `&#` + a same-count run of
# `x` is still `&`-initial, and `url_query_secret`'s
# `[?&](api_)?(key|token|secret|password)=(?=[^&\s])` reads `&`-initial as
# "no value at all" and never fires; a fixed mixed-letter literal fixed
# that but was still an invented filler, one more thing to justify never
# colliding with a shape or the placeholder valve.
#
# The actual answer needs no invention: an out-of-range numeric character
# reference is not something real `html.unescape` refuses -- its own
# bounds check (`0xD800 <= num <= 0xDFFF or num > 0x10FFFF`) substitutes
# U+FFFD, the standard Unicode replacement character, and returns
# normally. Every number with more than seven significant decimal digits
# already exceeds 0x10FFFF (`1114111`) -- the smallest eight-digit number,
# 10,000,000, already clears it -- so it would always land in that branch
# if CPython's int(str) limit did not intervene first. Substituting U+FFFD
# directly does not approximate what `html.unescape` would have done: it
# IS what `html.unescape` would have done, for every possible input in
# this branch, without exception -- confirmed against `html.unescape` with
# the limit lifted (`sys.set_int_max_str_digits(0)`) over 6000 random
# bodies and a hand-picked set spanning `&#12345678` through
# `&#99999999999999999999;` and `&#`+4301 zeros+`7`: identical output
# every time. Both the `&`-initial problem and the placeholder-valve
# question (raised in the second failed attempt, above) disappear on
# their own: U+FFFD is not `&`, and it is not `x`, so it can neither read
# as "no value" nor `fullmatch` `_PLACEHOLDER`'s `[*xX]{3,}`, alone or
# concatenated with a real value either side of it.
#
# The whole reference is replaced, `&#` and a trailing `;` included --
# exactly what `html.unescape` itself consumes for one substitution -- so
# no stray digits or semicolon are left as literal text afterward. Length
# is not preserved (round 3 already established that length was never the
# actual invariant); newline count is, trivially, since neither the
# reference being removed nor the single replacement character it becomes
# contains one.
#
# Applied to the DETAGGED view, not the raw one: `&#1<b></b>1<b></b>1...`
# holds no long digit run until the tags between the digits are gone, so
# checking before `_detag` would walk straight past it.
_MAX_LEGIT_DECIMAL_CHARREF_DIGITS = 7
# Two template substitutions, no Python callback per reference (a callback cost 25 us a
# reference, so a page of millions of ordinary ones ran out the CPU limit). First a reference
# of more than 7 significant digits (leading zeros not counted, never gate on the raw digit
# count) becomes U+FFFD, semicolon included. Then leading zeros of every reference are cut,
# keeping the last digit, so `&#00000065;` still decodes to `A` and an all-zero run becomes
# `&#0`, which unescape reads as U+FFFD, exactly as before.
_HUGE_DECIMAL_CHARREF = re.compile(
    rf"&#0*[1-9][0-9]{{{_MAX_LEGIT_DECIMAL_CHARREF_DIGITS},}};?"
)
_LEADING_ZEROS_CHARREF = re.compile(r"&#0+(?=[0-9])")


def _defang_huge_decimal_charrefs(
    detagged: str, deadline: "_Deadline | None" = None
) -> str:
    _check_deadline(deadline)
    detagged = _HUGE_DECIMAL_CHARREF.sub("\ufffd", detagged)
    _check_deadline(deadline)
    return _LEADING_ZEROS_CHARREF.sub("&#", detagged)


# `&#10;`, `&#x0a;` (with or without the semicolon, but never the prefix of a
# longer number such as `&#100`) and the named `&NewLine;`.
_ENCODED_NEWLINE = re.compile(
    r"&#0*+10(?:;|(?![0-9]))|&#[xX]0*+[aA](?:;|(?![0-9a-fA-F]))|&NewLine;"
)


_INVISIBLE_OLD_RE = re.compile(
    "[\u00ad\u200b\u200c\u200d\u2060\ufeff]"
)  # 51f8d54's six


_UNESCAPE_CHUNK = 64 * 1024


def _unescape(text: str, deadline: "_Deadline | None") -> str:
    """`html.unescape`, with the clocks read between pieces of about 64 KiB. Each piece
    starts at an ampersand, so no reference is split and the result is the whole's."""
    if deadline is None or len(text) <= _UNESCAPE_CHUNK:
        out = html.unescape(text)
        _check_deadline(deadline)
        return out
    pieces = []
    start, end = 0, len(text)
    while start < end:
        stop = text.find("&", start + _UNESCAPE_CHUNK)
        if stop < 0:
            stop = end
        pieces.append(html.unescape(text[start:stop]))
        _check_deadline(deadline)
        start = stop
    return "".join(pieces)


def _decode(
    detagged: str,
    deadline: "_Deadline | None" = None,
    invisible: "re.Pattern" = _INVISIBLE_RE,
) -> str:
    """What a reader sees of tag-free text: references decoded, the invisible
    characters removed, other space characters and dashes read as the plain ones.
    The reading of the text view, and of an attribute value (`_attribute_view`)."""
    detagged = _defang_huge_decimal_charrefs(detagged, deadline)
    # An ENCODED line break becomes a space, not a line (homelab-ij8.8):
    # unescaped to a real "\n" it gave the text view a line the raw body does
    # not have, and every finding after it was reported one line too far down.
    # A space separates exactly as the newline would, so nothing hides behind it.
    detagged = _ENCODED_NEWLINE.sub(" ", detagged)
    text_view = _unescape(detagged, deadline)
    if not text_view.isascii():
        text_view = invisible.sub("", text_view)
    text_view = _other_spaces_as_space(text_view, deadline, _TEXT_VIEW_SPACES)
    return _dashes_as_hyphen(text_view, deadline)


_TABLE_START = re.compile(r"<(?:table|template)", re.IGNORECASE | re.ASCII)
_TAG_END = r"(?:>|(?:" + _ATTR_PLAIN + r")*+[\t\n\f /]*+>)"
_BREAK = r"(?=[\t\n\f\r />])"
# the same, for an end tag the skip passes over: a value (quoted or not) that holds a `<` is refused,
# so the skip stops before that end tag. A quoted value may run over real markup (`</x a="<tr>...">`
# where the page's table is inside the quotes), so the walk cannot tell where the tokenizer is
# after it: `_may_foster` answers True there (the HTML reading decides) and never resumes past
# that `<`; each refusal reads only to the first `<`
_ATTR_NO_LT = (
    _ATTR_SRC % r""""[^"<]*+"|'[^'<]*+'|(?!["'])(?![^\t\n\f ><]*+<)[^\t\n\f >]*+"""
)
_TAG_END_NO_LT = r"(?:>|(?:" + _ATTR_NO_LT + r")*+[\t\n\f /]*+>)"
# the tags after which text is fostered: those that open a table, a section, a row or a column
# (a caption holds its own text: only the tag that ends it is one), and those that end a cell, a row, a section, a column group or a caption (the `>` of a
# tag read as the tokenizer reads it, quoted values and all)
_TABLE_OPEN = re.compile(
    r"<(?:table|tbody|thead|tfoot|tr|colgroup|col)(?=[\t\n\f\r />])"
    r"|</(?:td|th|tr|tbody|thead|tfoot|colgroup|caption)(?=[\t\n\f\r />])",
    re.IGNORECASE | re.ASCII,
)
# the rest of such a tag, read from the end of its name. It is tried once for each tag, and a tag
# with no end is not searched past again (`_may_foster`): a failed try reads to the page's end
_TABLE_TAG_REST = re.compile(_TAG_END, re.IGNORECASE | re.ASCII)
# what a table's insertion modes ignore and so leave it where it is: white space and the end tags
# that are not a table's own (`</>` and `</` with no letter are comments). A table's own end tags
# are left for `_TABLE_OPEN` to find, which keeps the skip linear: no end tag is read twice
_AFTER_TABLE_TAG = re.compile(
    r"[ \t\n\f\r\x00]*+(?:</(?:(?!(?:table|td|th|tr|tbody|thead|tfoot|colgroup|caption)"
    + _BREAK
    + r")[A-Za-z][^\t\n\f />]*+"
    + _TAG_END_NO_LT
    + r"|[^A-Za-z>][^>]*+>|>)[ \t\n\f\r\x00]*+)*+",
    re.IGNORECASE | re.ASCII,
)
# a start tag that leaves the table where it is, or opens a cell, and so fosters nothing
_NOT_FOSTERED = re.compile(
    r"<(?:table|tbody|thead|tfoot|tr|td|th|colgroup|col|caption)" + _BREAK,
    re.IGNORECASE | re.ASCII,
)
_COMMENT_END = re.compile(r"--!?>")
# what `_AFTER_TABLE_TAG` leaves for the next search when it stops at a `</`: a table's own end tag
# (found by `_TABLE_OPEN`) and `</` with no letter (a comment). Any other end tag it stopped at was
# refused (a `<` in a value, or no `>`): the walk cannot tell where the tokenizer is after it
_OWN_END = re.compile(
    r"</(?:table|td|th|tr|tbody|thead|tfoot|colgroup|caption)"
    + _BREAK
    + r"|</[^A-Za-z]",
    re.IGNORECASE | re.ASCII,
)


def _may_foster(markup: str, deadline: "_Deadline | None") -> bool:
    """Whether a table on the page may move text (foster parenting): after a tag of a table's
    structure (the tag that opens a table, a section, a row, a column or a caption, or ends a
    cell, row, section or caption), the next thing that is not white space, a comment or an end
    tag is text, or a start tag that is not a table's own (a row, a cell, a section or a column's
    start tag leaves the table as it is; a script, a style and a template do not: they end back in it). It over-reads on purpose (a `</td>` outside a table
    is one too, and so is one in a comment). Text is fostered only while the insertion mode is a
    table's, and what leaves it there is such a tag, then white space, a comment or an ignored end
    tag. The `</table>` that ends a table is not one: what follows it is not the table's. One
    pass: a table's own end tags are not skipped, so no tag is read twice, and the end of a comment
    is looked for once for all the comments that begin before it ends; the clock is read every 256
    steps."""
    if _TABLE_START.search(markup) is None:
        return False
    skip = _AFTER_TABLE_TAG.match
    not_fostered = _NOT_FOSTERED.match
    length = len(markup)
    # the last comment end looked for: searched from `origin`, found at `start`..`end` (-1: none
    # to the page's end). It is the answer for any comment that begins between `origin` and `start`
    origin, start, end = length + 1, -1, -1  # nothing looked for yet
    ticks = 0
    tag_end = _TABLE_TAG_REST.match
    next_tag = _TABLE_OPEN.search
    pos = 0
    while True:
        ticks += 1
        if not ticks & 0xFF:
            _check_deadline(deadline)
        found = next_tag(markup, pos)
        if found is None:
            return False
        closed = tag_end(markup, found.end())
        if closed is None:
            # a tag with no `>` after it: the tokenizer reads it to the page's end, unless it
            # began inside a comment that ends first. Trying the next tag would read to the end
            # again for each one (quadratic), so read it as text: the exact path decides
            return True
        if "<" in markup[found.start() + 1 : closed.end()]:
            # a tag whose quoted value holds a `<` may be one that began inside a comment and runs
            # past its end, over the real tags there; matches do not overlap, so read it as text
            return True
        at = closed.end()
        # the next search starts where the skip stops, never inside what it skipped (`</p <tr>`:
        # a table name in an end tag's attributes is not a tag), so no text is read twice. The skip
        # does not pass an end tag whose value holds a `<` (`_TAG_END_NO_LT`): it stops before
        # it, and the loop below answers True for any such end tag other than a table's own (one
        # of `_OWN_END`), which it leaves to the next search
        pos = at
        while True:
            ticks += 1
            if not ticks & 0xFF:
                _check_deadline(deadline)
            at = skip(markup, at).end()
            if at >= length:
                pos = length
                break
            if markup[at] != "<":
                return True  # text
            following = markup[at + 1 : at + 2]
            if following == "/":
                if _OWN_END.match(markup, at) is None:
                    # an end tag the skip refused (`</x a="<">`, `</p title="a<b">`): its value
                    # may run over real markup, so the walk's place is not the tokenizer's. Read
                    # it as text, the exact path decides; stopping at once keeps the walk linear
                    return True
                pos = at  # a table's own end tag: left to the next match
                break
            if markup.startswith("!--", at + 1):
                if markup.startswith((">", "->"), at + 4):
                    at += 5 if markup[at + 4] == ">" else 6  # `<!-->` and `<!--->`
                    continue
                if not (origin <= at + 4 and (end == -1 or at + 4 <= start)):
                    found_end = _COMMENT_END.search(markup, at + 4)
                    origin = at + 4
                    start, end = (
                        (found_end.start(), found_end.end()) if found_end else (-1, -1)
                    )
                # a table tag inside the comment may be a real one, if the comment began where
                # no comment does (inside a quoted value): read it as text, the exact path decides.
                # The walk moves past the comment, so no tag is read twice
                if end == -1:
                    # a comment to the page's end, if it is one: search on inside it (each tag
                    # there reaches this same comment, which is cached, and stops)
                    pos = at + 4
                    break
                if next_tag(markup, at + 4, start) is not None:
                    return True
                at = end
                continue
            if following.isascii() and following.isalpha():
                if not_fostered(markup, at):
                    pos = at
                    break
                return True  # a start tag that is not the table's own
            return True  # `<` as text, or a `<!` or `<?` we do not read: over-read


def _decode_twice(
    detagged: str, deadline: "_Deadline | None", *invisibles: "re.Pattern"
):
    """`_decode(detagged, deadline, invisible)` for each of `invisibles`, with the defang
    and the unescape done once: they do not depend on which characters are stripped."""
    detagged = _defang_huge_decimal_charrefs(detagged, deadline)
    detagged = _ENCODED_NEWLINE.sub(" ", detagged)
    unescaped = _unescape(detagged, deadline)
    del detagged
    for invisible in invisibles:
        text_view = unescaped
        if not text_view.isascii():
            text_view = invisible.sub("", text_view)
        text_view = _other_spaces_as_space(text_view, deadline, _TEXT_VIEW_SPACES)
        yield _dashes_as_hyphen(text_view, deadline)


# a start tag after which the tokenizer drops the next line feed (13.2.6.4.7): `AKIA<textarea>\nIOS...`
# is one key in a browser's DOM. The line feed may be a reference (`&#10;`, `&#xA;`, `&NewLine;`);
# a carriage return is one in a page read as `_markup_view` reads it
_LF_START = re.compile(
    r"<(?:pre|listing|textarea)(?=[\t\n\f\r />])", re.IGNORECASE | re.ASCII
)
_LF_AFTER_SRC = r"\n|&(?:#0*+10(?![0-9]);?|#[xX]0*+[aA](?![0-9A-Fa-f]);?|NewLine;)"
# `_LF_START`, then (group 1) the rest of the tag, unset where it has no end: one match for each such
# tag. The line feed after the end is read once for each DISTINCT end (`_LF_AFTER`, below), because
# many tags can share one end and each read of a long run of zeros in a reference is a read of it again
_LF_TAG = re.compile(
    _LF_START.pattern + r"(?:(?=(" + _TAG_END + r")))?", re.IGNORECASE | re.ASCII
)
_LF_AFTER = re.compile(_LF_AFTER_SRC, re.ASCII)
# stands in the page for each line feed a browser drops, so a view of the page keeps where it was
# (`_unmarked`): a control character, which no rewrite of a view touches
_DROPPED_LF = "\x02"


def _marked_newlines(text: str, deadline: "_Deadline | None") -> "str | None":
    """`text` with a line feed that follows the start tag of a `pre`, a `listing` or a `textarea`
    (written, a carriage return, or a reference to one) made `_DROPPED_LF`; None if it has none.
    A browser drops that line feed, so the text on either side is joined, which no reading of the
    page as it is shows (`AKIA<textarea>\\nIOSFODNN7EXAMPLE`): `_views` reads the page again with it
    taken out. It over-reads, so that it never misses one: every `<pre`, `<listing` and
    `<textarea` that begins a tag is taken for one (inside a comment, a value or a script too), and
    the line feed after any is dropped whatever the tree builder makes of it. A tag with no `>` is
    one no text follows if it is a tag and nothing if it is not, so it is passed over (a mention
    after the page's last `>` is not even counted; one before it that finds no end reads to that
    `>` and is counted, so prose with many such mentions and a `>` far after them is refused); the total
    reading of tags is bounded (a quote opened in each of very many `<pre` tags and closed in the
    next makes every try read on, and a page that does that is refused), so no search is quadratic."""
    if "\r" in text:
        _check_deadline(deadline)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    size = len(text)
    spent, allowed = 0, 8 * size + 65536
    cuts: dict[int, int] = {}  # where a cut starts -> where it ends
    # tag ends whose line feed is read: the runs after distinct ends do not overlap
    seen: set[int] = set()
    # no tag that begins after the page's last `>` has an end, and none has a line feed after it:
    # they are not looked for, nor counted (honest prose that names `<pre ` or `<textarea ` and
    # has no `>` after it is not refused for it), and no tag reads past that `>` for an end
    limit = text.rfind(">") + 1
    for n, found in enumerate(_LF_TAG.finditer(text, 0, limit)):
        tag_end = found.regs[1][1]
        read = (tag_end if tag_end >= 0 else limit) - found.start()
        if tag_end >= 0 and tag_end not in seen:
            seen.add(tag_end)
            after = _LF_AFTER.match(text, tag_end)
            if after:
                cuts[tag_end] = after.end()
                read += after.end() - tag_end
        spent += read
        # the clock and the bound are asked after a match that read far (a tag with no end reads to
        # the page's end, so one match is a reading of the whole page) and after every 256th, so no
        # run of matches goes long unchecked and a page of a million short tags pays little for it
        if read > 4096 or not n & 255:
            _check_deadline(deadline)
            if spent > allowed:
                raise ScanTooComplex
    if spent > allowed:
        raise ScanTooComplex
    if not cuts:
        return None
    pieces: list[str] = []
    at = 0
    # a match's lookahead reaches past it, so the next match can begin inside the one before (a
    # `<pre` in a quoted value), and the cuts come in no order, some twice (one start has one
    # end). Sorted, they cannot overlap: a cut starts just after a tag's `>` and covers only a
    # line feed or a reference, and neither holds a `>`, so no cut starts inside another
    for n, (start, end) in enumerate(sorted(cuts.items())):
        if not n & 1023:
            _check_deadline(deadline)  # a page of a million line feeds is as many cuts
        pieces.append(text[at:start])
        pieces.append(_DROPPED_LF)
        at = end
    pieces.append(text[at:])
    return "".join(pieces)


def _unmarked(
    view: str, lines_of: "Callable[[str], Any]", deadline: "_Deadline | None" = None
):
    """`(view, line counter)` for a view of a page `_marked_newlines` made, the marks taken out:
    the line counter counts the line feeds that stood in their places (and those a reading left
    out of its tags, `_joined`: the offsets it holds are in the view with its marks, so they are
    moved to the one without)."""
    if _DROPPED_LF not in view:
        return view, lines_of
    pieces = view.split(_DROPPED_LF)
    _check_deadline(deadline)
    # in the view without them: the offset each stood before
    marks = list(itertools.accumulate(map(len, pieces[:-1])))
    # in the view with them
    marked = list(map(operator.add, marks, range(len(marks))))
    removed = marks
    offsets = getattr(lines_of, "removed", ())
    for at in range(0, len(offsets), 4096):
        _check_deadline(deadline)
        removed.extend(
            [
                offset - bisect.bisect_left(marked, offset)
                for offset in offsets[at : at + 4096]
            ]
        )
    removed.sort()
    return "".join(pieces), lambda t, r=removed: _JoinedLines(csp.Lines(t), r)


_SELECT_START = re.compile(r"<select", re.IGNORECASE | re.ASCII)
_FOREIGN_START = re.compile(r"<(?:svg|math)", re.IGNORECASE | re.ASCII)
# The exact path's input cap: the sum, over its parses, of the characters it hands html5lib. A
# parse reads about 4.6 s and 94 MiB per MiB (`sections.SECTION_PAGE_MAX`'s figure, for attribute-heavy
# markup, not yet re-measured for this path), and a page may need up
# to eight (scripts on and off, the legacy select and the current spec's, and each of those again
# with a CDATA opener read as Chromium does where the first parse met one in an integration point:
# `_exact_views` adds each parse's length as it is made and refuses past the cap, so that one is
# asked again before the second reading). The second reading of a page with a line feed a browser
# drops makes no exact parse of its own.
EXACT_INPUT_MAX = 1024 * 1024


def _post_decode(
    text: str, deadline: "_Deadline | None", invisible: "re.Pattern" = _INVISIBLE_RE
) -> str:
    """What `_decode` does after `html.unescape`: the tokenizer of the exact path has already
    decoded every reference, and a second unescape would read `&amp;#65;` as `A`."""
    if not text.isascii():
        text = invisible.sub("", text)
    text = _other_spaces_as_space(text, deadline, _TEXT_VIEW_SPACES)
    return _dashes_as_hyphen(text, deadline)


# What a browser does not show of the elements whose content is raw text or RCDATA, and what it
# shows as a control or as it is written (`_TokenViews`): the text of a page read three ways is
# found if it is found in any, so a key split by a hidden element (`AKIA<style>x</style>IOS...`)
# and one split by a shown one (`AKIA<textarea>x</textarea>IOS...`) are each joined ON A PAGE THAT
# TAKES THIS PATH. A page that does not need the HTML pass or the exact path is read by the
# simpler views, which do not join across a hidden element: a key split by one is a NAMED LIMIT
# (the same as a key a style sheet hides), caught only when the page needs the exact path anyway
# (`-----BEGIN RSA <style>x</style>PRIVATE KEY-----` alone is missed; with a `<noscript></noscript>`
# on the page it is caught).
_NEVER_SHOWN = frozenset(
    [
        "style",
        "script",
        "title",
        "noscript",
        "noembed",
        "noframes",
        "iframe",
        "template",
    ]
)
_SHOWN_RAW = frozenset(["textarea", "xmp", "plaintext"])
_NEVER_SHOWN_OR_RAW = _NEVER_SHOWN | _SHOWN_RAW


# How far past a piece of text html5lib's position may be when it hands the text over
# (`_TokenViews._marked`): 3 for `]]>`, up to 7 for what it gives back at the edge of a chunk.
_READ_PAST = 8


class _OtherLineEnds:
    """The line ends of a page only the raw view has (a form feed, a vertical tab, U+2028 ...:
    `_OTHER_LINE_ENDS`; `_markup_view` keeps each as it is), which html5lib's own line numbers do not
    count: where each stands, and where each line of `markup` html5lib counts begins. `marker` is a
    character the page does not hold, which `_TokenViews` writes for each."""

    __slots__ = ("ends", "marker", "markup", "starts")

    def __init__(self, markup: str, deadline: "_Deadline | None") -> None:
        self.markup = markup
        self.marker = _marker_for(markup)
        self.ends = array.array("I")
        self.starts = array.array("I", [0])
        for n, found in enumerate(_OTHER_LINE_END_RE.finditer(markup)):
            if not n & 0xFFF:
                _check_deadline(deadline)
            self.ends.append(found.start())
        if self.ends:
            for n, found in enumerate(_LINE_FEED_RE.finditer(markup)):
                if not n & 0xFFF:
                    _check_deadline(deadline)
                self.starts.append(found.end())

    def offset(self, position: "tuple[int, int]") -> int:
        """The offset in `markup` of a position html5lib gave (a line from 1, a column from 0)."""
        line, column = position
        return self.starts[min(line, len(self.starts)) - 1] + column

    def before(self, offset: int) -> int:
        """How many of them stand before `offset`."""
        return bisect.bisect_left(self.ends, offset)


class _TokenViews:
    """What html5lib's tokenizer made of a page, as views: the text of its character tokens
    joined in order and padded with newlines to the line each began on, three ways (all of it;
    without the content of the elements a browser never shows; without every raw-text
    element's), and the attribute values of its start tags (`htmltree.parse`'s `on_token`).
    The tokenizer has decoded the references. The line is read from the tokenizer's position, so
    a newline written as a reference (`&#10;`) can put later text a line or so down.

    html5lib counts line feeds alone. With `others` (a page that has other line ends), its marker is
    written for each of those the page has before a piece of text, so the text with the markers made
    line feeds has the lines of the page, and without them it is the text a browser reads, where a
    form feed is a space and not a line end (`_exact_views` reads both)."""

    __slots__ = ("chars", "marks", "newlines", "others", "seen", "values")

    def __init__(self, seen: set, others: "_OtherLineEnds | None" = None) -> None:
        self.others = others
        self.marks = [0, 0, 0]  # the markers written so far, one count for each way
        self.chars: list[list[str]] = [[], [], []]
        self.newlines = [0, 0, 0]
        self.values = _AttributeValues()
        self.seen = seen  # the values of every parse of the page, so each is held once

    def __call__(self, token: dict, tokenizer) -> None:
        kind = token["type"]
        if kind == 1 or kind == 2:  # Characters, SpaceCharacters
            data = token["data"]
            open_elements = tokenizer.parser.tree.openElements
            name = open_elements[-1].name if open_elements else ""
            keep = (
                True,
                name not in _NEVER_SHOWN,
                name not in _NEVER_SHOWN | _SHOWN_RAW,
            )
            position = tokenizer.stream.position()
            feeds = data.count("\n")
            start = position[0] - feeds
            others = self.others
            before = after = 0
            if others is not None:
                data, before, after = self._marked(data, others.offset(position))
            for index in range(3):
                if keep[index]:
                    pad = start - 1 - self.newlines[index]
                    if pad > 0:
                        self.chars[index].append("\n" * pad)
                        self.newlines[index] += pad
                    if others is not None:
                        # against both counts: a line feed from a reference before this text has
                        # already moved it down
                        pad = (
                            start
                            - 1
                            + before
                            - self.newlines[index]
                            - self.marks[index]
                        )
                        if pad > 0:
                            self.chars[index].append(others.marker * pad)
                            self.marks[index] += pad
                        self.marks[index] += after
                    self.chars[index].append(data)
                    self.newlines[index] += feeds
        elif kind == 3 and token["data"]:  # StartTag
            position = tokenizer.stream.position()
            line = position[0]
            if self.others is not None:
                line += self.others.before(self.others.offset(position))
            for name, value in token["data"].items():
                if name == "srcdoc" and value:
                    self.values.add_doc(line, value)
                if value and value not in self.seen:
                    self.seen.add(value)
                    self.values.add(line, value, None)

    def _marked(self, data: str, end: int) -> "tuple[str, int, int]":
        """`data`, which the tokenizer had read by offset `end`, with a marker before each other line
        end the page has in it, how many stand before it, and how many are in it."""
        others = self.others
        marker = others.marker
        if marker in data:  # from a reference (`&#1;`): not one of the markers
            data = data.replace(marker, "\x00")
        # the tokenizer may have read a little past the text: the `]]>` of a CDATA section, or
        # characters it gave back at the edge of one of html5lib's chunks
        begin = others.markup.rfind(data, max(end - len(data) - _READ_PAST, 0), end)
        if begin < 0 or "&" in others.markup[begin + len(data) : end]:
            # a reference: its text is not the page's
            return data, others.before(end), 0
        end = begin + len(data)
        first, last = others.before(begin), others.before(end)
        if first == last:
            return data, first, 0
        pieces, at = [], begin
        for offset in others.ends[first:last]:
            pieces.append(others.markup[at:offset])
            at = offset
        pieces.append(others.markup[at:end])
        return marker.join(pieces), first, last - first

    def texts(self) -> "list[str]":
        return ["".join(chars) for chars in self.chars]


def _dom_texts(root, deadline: "_Deadline | None") -> "list[str]":
    """The text of a finished tree in DOM order, as `_TokenViews` reads the tokens: three ways
    (all of it; without what a browser never shows; without every raw-text element's), a piece
    of text counted under the element it sits in. A comment's own text is not text; its tail is.
    The walk has no recursion (a page's depth is its own) and reads the clock as it goes. The
    lines of this text are its own, as a view's are (the newlines it holds)."""
    chars: list[list[str]] = [[], [], []]

    def add(owner: str, piece: "str | None") -> None:
        if piece:
            chars[0].append(piece)
            if owner not in _NEVER_SHOWN:
                chars[1].append(piece)
                if owner not in _NEVER_SHOWN_OR_RAW:
                    chars[2].append(piece)

    def name_of(element) -> str:
        tag = element.tag
        return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""

    add(name_of(root), root.text)
    stack = [(root, iter(root))]
    ticks = 0
    while stack:
        ticks += 1
        if not ticks & 0x1FFF:
            _check_deadline(deadline)
        element, children = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            if stack:  # the tail of an element just left is text of its parent
                add(name_of(stack[-1][0]), element.tail)
        elif isinstance(child.tag, str):
            add(name_of(child), child.text)
            stack.append((child, iter(child)))
        else:  # a comment or an instruction: only its tail
            add(name_of(element), child.tail)
    return ["".join(c) for c in chars]


def _exact_views(
    text: str,
    markup: str,
    deadline: "_Deadline | None",
    page_values: "_AttributeValues | None" = None,
    dom_order: bool = False,
) -> "list[tuple[str, Callable[[str], Any], bool]]":
    """The page as a bounded html5lib parse reads it (`htmltree`), for a page the one-pass reading
    cannot decide (`_detag_html`'s `needs_exact`): `(view, line counter, dedupe)` for the text of the
    character tokens (three ways, `_TokenViews`), for each way the page can be read (scripts on and off if it has a
    `<noscript`; `select` as html5lib reads it and as the current spec does, `htmltree`'s item 7,
    if it has a `<select`), and one for the attribute values of the start tags.

    The parse takes a scan slot itself, whatever the page's size: it is the one reading that costs
    seconds and tens of megabytes of a small page. It is refused, never skipped, past its bounds:
    over `EXACT_INPUT_MAX` characters in all the parses of one reading (the second reading, for a page with a line feed a browser drops, has its own count), past the node and attribute
    caps or the thread's CPU clock (`ScanTooComplex`: a page that can never fit, so no retry), past the
    wall backstop (`ScanTimeout`, which measures contention, so a retry may help), or if html5lib raises anything at all (`ScanTooComplex`). None is a
    pass, and the simple views alone are never taken for the answer.

    With `dom_order` (`_views` always asks: the page may foster text, `_may_foster`, or have a tag with
    a line end in it, and the token views are padded to the lines they began on)
    the text of the finished tree is read too, in DOM order and three ways as the tokens are
    (`_dom_texts`): the tokenizer meets text in source order and the views of its tokens are padded
    to the lines they began on, and a table's foster parenting moves text to before the table, so
    only the tree joins what a browser joins."""
    from ream import htmltree

    scripting_variants = (True, False) if _NOSCRIPT_START.search(markup) else (True,)
    select_variants = (False, True) if _SELECT_START.search(markup) else (False,)
    # a CDATA section where the current node is an integration point is a section to the
    # specification and a bogus comment to Chromium (`htmltree`, item 11): read both ways
    cdata_possible = "<![CDATA[" in markup and _FOREIGN_START.search(markup) is not None
    if len(markup) * len(scripting_variants) * len(select_variants) > EXACT_INPUT_MAX:
        raise ScanTooComplex
    spent = 0  # the characters handed to html5lib so far, for EXACT_INPUT_MAX
    if deadline is None:
        deadline = _Deadline(
            SCAN_CPU_SECONDS,
            SCAN_WALL_SECONDS_PER_SLOT * settings.current().scan_slot_count(),
        )
    views: list[tuple[str, Callable[[str], Any], bool]] = []
    seen: set[str] = set()
    values = _AttributeValues()
    others = None  # most pages have no line end but line feeds, and html5lib's lines are theirs
    try:
        if _OTHER_LINE_END_RE.search(markup) is not None:
            others = _OtherLineEnds(markup, deadline)
        with scanslots.slot(
            scanslots.SMALL_PAGE + 1
        ):  # ScanBusy goes up: a busy server
            for scripting in scripting_variants:
                for relaxed in select_variants:
                    # the first parse notes whether a CDATA opener met an integration point:
                    # only then is the second reading (`cdata_comment`) a different page
                    probe: list[bool] = []
                    for cdata in (False, True):
                        if cdata and not probe:
                            break
                        spent += len(markup)
                        if spent > EXACT_INPUT_MAX:
                            raise ScanTooComplex
                        reader = _TokenViews(seen, others)
                        try:
                            tree = htmltree.parse(
                                markup,
                                deadline,
                                scripting=scripting,
                                relaxed_select=relaxed,
                                on_token=reader,
                                patched=True,
                                cdata_comment=cdata,
                                cdata_probe=probe
                                if cdata_possible and not cdata
                                else None,
                            )
                        except htmltree.TreeCapExceeded:
                            # the node or attribute cap: the page cannot fit however often it is tried
                            raise ScanTooComplex from None
                        except scanslots.ScanBusy:
                            raise  # the clock, or a busy server: a refusal as it is
                        except ImportError as exc:
                            if (exc.name or "").split(".")[0] == "html5lib":
                                raise ExactPathUnavailable from None
                            raise ScanTooComplex from None
                        except Exception:  # noqa: BLE001  # html5lib's own: an AssertionError, a ValueError ...
                            raise ScanTooComplex from None
                        token_views = [
                            _post_decode(text_view, deadline)
                            for text_view in reader.texts()
                        ]
                        plain_views = list(token_views)
                        for index, marked in enumerate(token_views):
                            if others is None or others.marker not in marked:
                                views.append((marked, csp.Lines, True))
                                continue
                            # with the page's other line ends as line feeds, for the lines, and
                            # without them, as a browser reads the text
                            full = marked.replace(others.marker, "\n")
                            token_views[index] = full
                            views.append((full, csp.Lines, True))
                            _check_deadline(deadline)
                            pieces = marked.split(others.marker)
                            plain = plain_views[index] = "".join(pieces)
                            # where each marker stood is known, so it is not searched for
                            stood = itertools.accumulate(map(len, pieces[:-1]))
                            views.append((plain, _JoinedFactory(stood), True))
                            del pieces
                        if dom_order:
                            for token_view, plain, text_view in zip(
                                token_views,
                                plain_views,
                                _dom_texts(tree, deadline),
                                strict=True,
                            ):
                                if others is not None:  # as `_TokenViews._marked` does
                                    text_view = text_view.replace(others.marker, "\x00")
                                dom_view = _post_decode(text_view, deadline)
                                if dom_view == plain:
                                    continue  # that view is there, with its lines
                                # where the tree's text is the tokens' with line feeds left
                                # out, its lines are the tokens' (a table that fosters moves
                                # text, and then it has its own)
                                views.append(
                                    _joined(token_view, dom_view, deadline)
                                    or (dom_view, csp.Lines, True)
                                )
                        del tree
                        # one list of values for all the parses: a value is held once
                        values.text.write(reader.values.text.getvalue())
                        values.lines.extend(reader.values.lines)
                        values.count += reader.values.count
                        if page_values is not None:
                            for document, line in reader.values.docs.items():
                                page_values.add_doc(line, document)
        if values.count:
            views.append(
                (
                    _post_decode(values.text.getvalue(), deadline),
                    lambda text, lines=values.lines: _ValueLines(text, lines),
                    False,
                )
            )
    except ScanCpuTimeout:
        # the thread's CPU clock ran out in the exact reading: the page's own work, not a busy
        # server, so a retry takes as long again. (The wall backstop stays a `ScanTimeout`, which
        # a retry may help; the clock firing before the exact reading, in the simple views, too.)
        raise ScanTooComplex from None
    return views


def _text_view(
    raw_view: str,
    deadline: "_Deadline | None" = None,
    values: "_AttributeValues | None" = None,
    markup: "str | None" = None,
) -> str:
    """The raw view with tags deleted, entities unescaped, soft-hyphen/
    zero-width characters removed and other space characters (a carriage return
    from a reference included) made plain spaces --
    what exposes a credential that markup, an HTML entity, or an invisible
    line-wrap hint runs through. Entities
    are unescaped before the zero-width strip, not after, because an entity
    such as `&shy;` decodes TO a zero-width character in the first place.

    With a `deadline`, the clocks are read around the defang's two substitutions and after
    each piece of about 64 KiB of `html.unescape` (`_unescape`; each piece's own work is not
    interruptible), so a page of very many entities raises `ScanTimeout` here, not only at the
    first shape. A page up to the 8 MiB cap made mostly of numeric references can still run out
    the CPU limit (503, never stored): `html.unescape` costs a Python call per reference.
    With `values`, the attribute values the tags held are added to it (see `_detag`).
    """
    return _decode(_detag(raw_view, values, deadline, markup), deadline)


class _ValueLines:
    """Which line an offset of the attribute view is on: the line of the value it falls
    in (the value's number is how many separators lie before it), plus the newlines inside that
    value before it. The same `.of` as `csp.Lines`, and as it remembers where it last
    counted, so offsets asked in increasing order cost one pass over the view in all."""

    __slots__ = ("_at", "_index", "_lines", "_text")

    def __init__(self, text: str, lines: "array.array") -> None:
        self._text = text
        self._lines = lines
        self._at = 0
        self._index = 0

    def of(self, offset: int) -> int:
        offset = max(offset, 0)
        if offset >= self._at:
            self._index += self._text.count("\x1f", self._at, offset)
        else:
            self._index -= self._text.count("\x1f", offset, self._at)
        self._at = offset
        start = self._text.rfind("\x1f", 0, offset) + 1
        index = min(self._index, len(self._lines) - 1)
        return self._lines[index] + self._text.count("\n", start, offset + 1)


def _attribute_view(
    values: _AttributeValues, deadline: "_Deadline | None" = None
) -> "tuple[str, array.array] | None":
    """The attribute values a tag held, read as a browser shows them (`_decode`), for a
    view of their own: `(view, lines)`, or None when there are none. They are decoded in one
    pass, each followed by U+001F: a space character to the shapes, so it ends a value, and
    no shape reads a header across it. `lines` is the line of the tag each was found on.
    Decoding makes no U+001F and removes none (`html.unescape` turns `&#31;` into nothing),
    so the Nth value is the one after N of them."""
    if not values.count:
        return None
    return _decode(values.text.getvalue(), deadline), values.lines


def _value_span(text: str, start: int) -> "tuple[str, int]":
    """The value token following an assignment match that ends at `start`:
    bounded at the next whitespace, quote, `&`, `;`, `,`, whole HTML tag, or
    the end of a `_VALUE_WINDOW`-character window. For placeholder classification only --
    never returned, logged, or included in a `Finding`. Only ever called for
    a shape whose match already ends exactly at the assignment operator, so
    no separator needs stripping; `_VALUE_START` skips leading whitespace and
    quotes so the token itself, not its wrapper, gets classified.

    With nothing after the operator on its own line, the token is the first
    one on the next line that holds anything at all, however far down that
    is: `password=` with `hunter2` below it has a value, not "no value"
    (fix round 4 -- reading it as empty made it a placeholder, and the
    credential was dropped -- and fix round 5's final commit, which stopped
    counting the blank lines). With nothing below it either, the value is
    genuinely empty, and an empty value is a placeholder.

    A value's FIRST character is part of it even when it is `&`, `;` or `,`
    (fix round 5: `DB_PASSWORD=&k2...` was read as empty and dropped), unless
    it only closes an empty value (see _EMPTY_BEFORE_AMPERSAND). A whole
    HTML tag in first place that is not placeholder-shaped (`</td>`) is not
    a value either; a tag later on ends one (see _VALUE_BOUNDARY).

    Returns the token and the offset where it ends (`start` for an empty one).

    A `${...}`/`{{...}}`/`<...>`/`&lt;...&gt;` wrapper's OWN closing
    delimiter is found first, and the boundary search resumes only after
    it: `{{ vault_secret }}` has a plain space inside the braces that is not
    a value boundary, while `${PW}hunter2fake` has real content trailing the
    closing brace that very much is one. Skip only past a wrapper that
    actually closes; an unclosed one falls through to the plain boundary
    search unchanged.
    """
    # Everything below works on `text` in place, slicing out only the token
    # itself: this runs once per assignment match, and a placeholder flood
    # is one match every few characters. The skipping regex runs only when
    # the operator is followed by whitespace, a quote or an `&` at all.
    end = len(text)
    if start == end:
        return "", start
    first = text[start]
    pos = start
    if first in _SKIPPABLE or first == "&":
        pos = _VALUE_START.match(text, start).end()
        if pos == end:
            return "", start
        first = text[pos]
    limit = pos + _VALUE_WINDOW
    # Where the boundary search starts: past the first character when that
    # character is itself a boundary, so the value keeps it.
    skip = pos
    if first == "&":
        if _EMPTY_BEFORE_AMPERSAND.match(text, pos, limit):
            return "", start
        close = text.find("&gt;", pos, limit) if text.startswith("&lt;", pos) else -1
        skip = close + 4 if close != -1 else pos + 1
    elif first in ";,":
        if _EMPTY_BEFORE_SEPARATOR.match(text, pos):
            return "", start
        skip = pos + 1
    elif first == "$" and text.startswith("${", pos):
        close = text.find("}", pos, limit)
        skip = close + 1 if close != -1 else pos
    elif first == "{" and text.startswith("{{", pos):
        close = text.find("}}", pos, limit)
        skip = close + 2 if close != -1 else pos
    elif first == "<":
        close = text.find(">", pos, limit)
        # Markup, not a value (`<td>DB_PASSWORD=</td>`): the text view
        # deletes the tag and reads whatever follows it.
        if (
            close != -1
            and _PLACEHOLDER.fullmatch(text, pos, close + 1) is None
            and _OLD_TAG.fullmatch(text, pos, close + 1)
        ):
            return "", start
        skip = close + 1 if close != -1 else pos
    boundary = _VALUE_BOUNDARY.search(text, skip, limit)
    if boundary:
        end_of_token = boundary.start()
    elif limit < end:
        # cut by the window: the token goes on (`password=` + 200 `x` + a key is one token,
        # not a placeholder with a key after it). Read on, up to a bound; one longer than
        # that is never a placeholder to the caller's `fullmatch` of its first part.
        more = _VALUE_BOUNDARY.search(text, limit, limit + _VALUE_MORE)
        if more:
            end_of_token = more.start()
        elif limit + _VALUE_MORE < end:
            # no end within the bound: never a placeholder (a NUL cannot be in one)
            return text[pos : limit + _VALUE_MORE] + "\0", limit + _VALUE_MORE
        else:
            end_of_token = end
    else:
        end_of_token = end
    return text[pos:end_of_token], end_of_token


def _value_after(text: str, start: int) -> str:
    """The value token alone (see `_value_span`)."""
    return _value_span(text, start)[0]


# What a placeholder must not be followed by, on its own line, to excuse the field: a run that
# looks like a key (`_Ahead`), as `PrivateKey = xxxxxxxx <key>` or `password=REDACTED,<key>`
# has one. A line ends at `\n`; in the RAW view (the only one where a tag is still in the text,
# the others are read with tags deleted and entities decoded, so a `<` there is the page's own
# text, as `&lt;-` is) also at a `<` that OPENS MARKUP, one followed by a letter, `/`, `!` or `?`
# (the HTML tokenizer's tag-open rule in the data state; a `<` followed by anything else, as in
# `<- `, `< `, `<=` or `<3`, is shown as text and does not end it; a `<` inside a quoted attribute
# value is text too, and such a value is read whole in the attribute view, `_TagReader.read`); the text view deletes tags and glues the
# pieces, so a key split by one is read there. In the attribute view (and only there) U+001F
# also ends it, as it separates the attribute values there. A run is tried only where it
# starts (the look-behind), so a run is read once however it ends.
_KEY_RUN = r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{20,}={0,2}"
_KEY_AHEADS = {
    (tags, sep): re.compile(
        "\n|"
        + ("<(?=[A-Za-z/!?])|" if tags else "")
        + ("\x1f|" if sep else "")
        + _KEY_RUN
    )
    for tags in (False, True)
    for sep in (False, True)
}
_HEX = re.compile(r"[0-9A-Fa-f]+")
# The gap of a `key_field_secret` match ends in `public key` or `peer` (and nothing but
# punctuation after it): the value is the other side's public key. A name that only mentions
# a peer (`PrivateKey_peer1`, `PrivateKey (peer A)`, `for the public gateway`) is not that.
_PUBLIC_OR_PEER = re.compile(r"(?:\bpublic[ _-]?key\b|\bpeer\b)\W*\Z", re.IGNORECASE)
# A word that says the hex run after it is a digest, not a key.
_DIGEST_WORD = re.compile(
    r"\b(?:sha1|sha256|sha384|sha512|md5|digest|checksum|integrity|hash)\b",
    re.IGNORECASE,
)


class _Ahead:
    """Whether a key-like run follows an offset on its line, for the placeholders of ONE view.

    A key-like run is a padded run of 20 or more base64 characters, or an unpadded one of 32 or
    more that is not a path (more than three `/`) and not a digest (pure hex with a digest word
    between the placeholder and it: that run ends the search, answering "no"; a key after a
    digest on the same line is not read). A shorter unpadded run is skipped before anything
    else is done with it.

    `finditer` visits matches in increasing order, so the answer found is reused for every later
    start up to where it was decided (for a digest, up to its word, so a placeholder after the
    word reads it afresh), and a line of a placeholder flood is read once, not once per
    placeholder. Every search steps over text once (`position` only moves forward), and the
    loop looks at the clock."""

    __slots__ = ("deadline", "from_", "hit", "key", "last_word", "pattern")

    def __init__(
        self,
        deadline: "_Deadline | None" = None,
        tags: bool = False,
        separators: bool = False,
    ) -> None:
        self.deadline = deadline
        self.pattern = _KEY_AHEADS[(tags, separators)]
        self.from_ = 0
        self.hit = -1
        self.key = False
        # a hex run decided by its digest words: where the LAST word before it starts (-1: none)
        self.last_word = -1

    def key_after(self, text: str, start: int) -> bool:
        if self.from_ <= start <= self.hit:
            # past the last digest word before the run, a start reads the run as a key
            return self.key or (self.last_word >= 0 and self.last_word < start)
        position = start
        self.last_word = -1
        while True:
            _check_deadline(self.deadline)
            found = self.pattern.search(text, position)
            if found is None:
                self.hit, self.key = len(text), False
                break
            run = found.group()
            if run[0] in "\n<\x1f":  # a line end, a tag or a separator
                self.hit, self.key = found.start(), False
                break
            core = run.rstrip("=")
            if len(core) == len(run):  # unpadded
                if len(run) < 32 or run.count("/") > 3:
                    position = found.end()
                    continue
                if _HEX.fullmatch(run):
                    for word in _DIGEST_WORD.finditer(text, position, found.start()):
                        self.last_word = word.start()
                    if self.last_word >= 0:
                        # a digest for every start up to its last word, a key after it
                        self.hit, self.key = found.start(), False
                        break
            self.hit, self.key = found.start(), True
            break
        self.from_ = start
        return self.key or (self.last_word >= 0 and self.last_word < start)


# A placeholder BLOCK (runcove-5t3oj.139, slice 4): `-----BEGIN <label>-----`, one placeholder word,
# `-----END <label>-----`. Everything is exact and bounded: the label is capital letters with single
# spaces and at most `_BLOCK_LABEL_MAX` long, the five hyphens on each side are ASCII and no sixth
# one touches them, the footer's label is the header's byte for byte, the footer starts within
# `_BLOCK_WINDOW` characters of the header's end and at most `_BLOCK_NEWLINES` line ends after it
# (the header, at most three lines, the footer), and what lies between them, with spaces and line
# ends cut off both sides, is exactly one word of the closed list (`_BLOCK_BODY_WORD`). So a body
# with base64, `Proc-Type`, `DEK-Info`, a second word, a second BEGIN or any tag left in the view
# is not excused, and an unescaped `<value>` that the text view deleted leaves an empty body, which
# is not a word either. Each view is judged on its own and any refusing view refuses the page.
# The excuse is for the block it was read from: a real block elsewhere is its own match.
_BLOCK_LABEL_MAX = 60
_BLOCK_WINDOW = 160
_BLOCK_NEWLINES = 4
_BLOCK_HEADER = re.compile(r"-----BEGIN ([A-Z]+(?: [A-Z]+)*)-----")


class _BlockContext:
    """What a scan knows of the ORIGINAL page for the block excuse: whether any look-alike dash or
    character reference sits where a block's hyphens are. Every view rewrites a Unicode dash to a
    hyphen (`_DASHES`) and decodes references, so a view cannot tell `-----` from `\u2014-----`;
    this reads the page itself, once, and only when a block match asks. Fails closed: past
    `_MARKS_MAX` markers, or with a `&` or a dash character from 12 characters before a literal
    `BEGIN` or `END` (not before the start of its line) to the end of its line (`_BLOCK_LABEL_MAX` + 12 characters at most, so a longest label's trailing
    hyphens are read too), no block is excused. One
    forward pass, the clocks read at each marker."""

    __slots__ = ("_clean", "deadline", "text")

    _MARKS_MAX = 2000
    _MARK = re.compile(r"BEGIN|END")
    _SUSPECT = re.compile("[&" + "".join(re.escape(char) for char in _DASHES) + "]")

    def __init__(self, text: str, deadline: "_Deadline | None" = None) -> None:
        self.text = text
        self.deadline = deadline
        self._clean: bool | None = None

    def ascii_hyphens(self) -> bool:
        if self._clean is None:
            self._clean = self._read()
        return self._clean

    def _read(self) -> bool:
        text = self.text
        for count, mark in enumerate(self._MARK.finditer(text), 1):
            _check_deadline(self.deadline)
            if count > self._MARKS_MAX:
                return False
            low = max(text.rfind("\n", 0, mark.start()) + 1, mark.start() - 12)
            high = min(len(text), mark.end() + _BLOCK_LABEL_MAX + 12)
            stop = text.find("\n", mark.end(), high)
            if stop != -1:
                high = stop
            if self._SUSPECT.search(text, low, high):
                return False
        return True


def _placeholder_block(
    text: str, match: re.Match, context: "_BlockContext | None"
) -> bool:
    """Whether the header `match` opens a whole placeholder block (see above). Never reads past
    `_BLOCK_WINDOW` characters of `text` beyond the header."""
    if context is None or not context.ascii_hyphens():
        return False
    begin = text.find("BEGIN", match.start(), match.end())
    start = begin - 5
    if begin == -1 or start < 0 or (start > 0 and text[start - 1] == "-"):
        return False
    header = _BLOCK_HEADER.match(text, start, start + _BLOCK_LABEL_MAX + 20)
    if header is None or len(header.group(1)) > _BLOCK_LABEL_MAX:
        return False
    after = header.end()
    if after < len(text) and text[after] == "-":
        return False
    footer = f"-----END {header.group(1)}-----"
    at = text.find(footer, after, after + _BLOCK_WINDOW + len(footer))
    if at == -1:
        return False
    stop = at + len(footer)
    if stop < len(text) and text[stop] == "-":
        return False
    body = text[after:at]
    if body.count("\n") > _BLOCK_NEWLINES:
        return False
    return _BLOCK_BODY_WORD.fullmatch(body.strip(" \n")) is not None


def _is_placeholder(
    shape: str,
    match: re.Match,
    text: str,
    ahead: "_Ahead | None" = None,
    block: "_BlockContext | None" = None,
) -> bool:
    """Whether `match`'s value is plainly a placeholder. Scoped deliberately
    to shapes that actually have a value to classify (see
    `_ASSIGNMENT_SHAPES`); every other shape always returns False here --
    it always fires once matched.

    `text` must be the ORIGINAL (not lowered) view: `match`'s offsets are
    valid there regardless of which text the match itself was found
    against, because the fast-path lowering is length-preserving, but the
    VALUE read back for classification must keep its original case and
    content, not the lowered stand-in used only to locate it.
    """
    if shape in _BLOCK_SHAPES:
        return _placeholder_block(text, match, block)
    if shape == "key_field_secret":
        # the key after a gap that says `public` or `peer` is the other side's public key
        return _PUBLIC_OR_PEER.search(match.group("gap")) is not None
    named = match.groupdict().get("value")
    if named is not None:
        # the invisible characters the text view strips are not part of the value either
        # (`password=<U+200F>${VAR}` is the placeholder `${VAR}`, as the unspaced shapes read it)
        # and neither are the quotes and backslashes around it (`token = \\"<your-token>\\"` is the
        # placeholder `<your-token>`); this holds for every named value, url_inline_credentials's too
        value = _INVISIBLE_RE.sub("", named).strip(" \t\r\n'\"\\")
    elif shape in _ASSIGNMENT_SHAPES:
        # _value_after's token never starts or ends with whitespace or a
        # quote, so there is nothing to strip.
        value, end = _value_span(text, match.end())
        # A placeholder excuses the field only when nothing key-like follows it on its line:
        # `PrivateKey = xxxxxxxx <key>` and `password=REDACTED,<key>` are not placeholders.
        if (
            value
            and _placeholder_value(value)
            and (ahead if ahead is not None else _Ahead()).key_after(text, end)
        ):
            return False
    else:
        return False
    if (
        shape == "token_assignment"
        and _TOKEN_SETTING_WORDS.fullmatch(value) is not None
    ):
        # a bare word, not a credential, unless a key follows it on its line (`token=none,<key>`)
        return not (ahead if ahead is not None else _Ahead()).key_after(text, end)
    return not value or _placeholder_value(value)


# What `str.splitlines` ends a line at, other than "\n" and "\r\n" (which `replace`
# handles): each becomes "\n" in `_one_line_ending`.
_OTHER_LINE_ENDS = (
    "\r",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\x85",
    "\u2028",
    "\u2029",
)


# The same less the carriage return, which HTML makes a line feed (`_markup_view`): the line ends the
# raw view has and html5lib does not count (`_OtherLineEnds`).
_OTHER_LINE_END_RE = re.compile("[" + "".join(_OTHER_LINE_ENDS[1:]) + "]")
_LINE_FEED_RE = re.compile("\n")


def _one_line_ending(text: str, deadline: "_Deadline | None" = None) -> str:
    """`"\n".join(text.splitlines())` without the list of every line: each line
    end `splitlines` knows becomes "\n", and a last line end is dropped. Plain
    `replace` calls, each skipped when its character is absent: `str.translate`
    with a table is many times slower on a page holding any non-ASCII text.
    With a `deadline`, the clocks are read before each `replace` that runs."""
    if "\r\n" in text:
        _check_deadline(deadline)
    joined = text.replace("\r\n", "\n")
    for char in _OTHER_LINE_ENDS:
        if char in joined:
            _check_deadline(deadline)
            joined = joined.replace(char, "\n")
    if text and (text[-1] == "\n" or text[-1] in _OTHER_LINE_ENDS):
        return joined[:-1]
    return joined


# The characters other than a plain space that a reader sees as a space: a tab and every
# non-ASCII character `str.isspace` knows, less the line ends above (U+0085, U+2028 and
# U+2029 are in `_OTHER_LINE_ENDS`, and a line end stays one). The shapes spell their
# words with a plain space, so `_other_spaces_as_space` gives each of these one.
# `tests/test_scan.py` checks the list against `str.isspace` over every code point.
_OTHER_SPACES = (
    "\t",
    "\xa0",
    "\u1680",
    "\u2000",
    "\u2001",
    "\u2002",
    "\u2003",
    "\u2004",
    "\u2005",
    "\u2006",
    "\u2007",
    "\u2008",
    "\u2009",
    "\u200a",
    "\u202f",
    "\u205f",
    "\u3000",
)


# What the text view also reads as a space: a carriage return, a form feed, the other C0 line
# ends and U+2028/U+2029. The raw view never holds a carriage return or a form feed
# (`_one_line_ending` made each a line end), but `&#13;`, `&#x0d;` and `&#12;`, `&#x0c;`
# unescape to one in the text view, where a browser shows a carriage return as a space.
# CSS does not collapse a form feed to a space (only space, tab and segment breaks), and a
# browser draws it as a space-width mark: headless Chromium 158 renders `BEGIN&#12;RSA` at the
# same width as `BEGIN RSA` (86.4 px, against 76.8 px for `BEGINRSA`), so it reads as a space.
# `\x0b`, `\x1c`, `\x1d` and `\x1e` are UNREACHABLE today: a raw one is already a line end, and
# `html.unescape` turns `&#11;` and the like into nothing. They are kept as harmless insurance;
# only U+2028 and U+2029 (references to them) change what is matched.
# Each is one for one, and `csp.Lines` counts only "\n", so no line number moves.
_TEXT_VIEW_SPACES = _OTHER_SPACES + (
    "\r",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\u2028",
    "\u2029",
)


def _other_spaces_as_space(
    text: str,
    deadline: "_Deadline | None" = None,
    chars: tuple[str, ...] = _OTHER_SPACES,
) -> str:
    """`text` with each character of `chars` (`_OTHER_SPACES`, or `_TEXT_VIEW_SPACES` for the
    text view) made one plain space: one character for one, so no offset and no line number
    moves. Plain `replace` calls, each skipped when its character is absent (a table-driven
    `translate` is many times slower on a page holding any non-ASCII text), and the whole
    pass skipped for ASCII text holding none of the ASCII characters among `chars`. With a
    `deadline`, the clocks are read before each `replace` that runs."""
    if text.isascii() and not any(char in text for char in chars if char.isascii()):
        return text
    for char in chars:
        if char in text:
            _check_deadline(deadline)
            text = text.replace(char, " ")
    return text


def _dashes_as_hyphen(text: str, deadline: "_Deadline | None" = None) -> str:
    """`text` with each of `_DASHES` made a `-`: one character for one, so no offset and no
    line number moves. Skipped for ASCII text, as `_other_spaces_as_space` is."""
    if text.isascii():
        return text
    for char in _DASHES:
        if char in text:
            _check_deadline(deadline)
            text = text.replace(char, "-")
    return text


class _ShapeResult:
    """One shape's findings so far, carried across the views in the order they are scanned: the
    distinct lines (up to `_MAX_LINES_PER_SHAPE`) where it matched something that is not a
    placeholder, and how many REAL matches were examined (a placeholder match is never counted
    toward `_MAX_RAW_MATCHES_PER_SHAPE`, see the module docstring: a flood of them ahead of one
    real secret cannot let the real one through unexamined). `done` once either bound is
    reached, after which no further view is searched for this shape."""

    __slots__ = ("done", "lines", "near", "raw_references", "real_examined")

    def __init__(self) -> None:
        # the references of the raw view (`_raw_references`), for the views after it
        self.raw_references: set[str] | None = set()
        self.lines: dict[int, None] = {}
        self.near: dict[int, str] = {}
        self.real_examined = 0
        self.done = False


_NEAR_MAX = 48


def _near(view: str, match: re.Match) -> str:
    """The key of an assignment match as written (the RAW view's text at the match, not the
    lower-cased copy the pattern searched), with its operator: what the shape's own pattern
    matched, which ends where the value begins. Nothing around it is read: no prefix, so no
    neighbouring value, cell or glued letters can come back. Printable characters only."""
    key = view[match.start() : match.end()][:_NEAR_MAX]
    return "".join(c if c.isprintable() else " " for c in key).strip()


def _search_view(
    name: str,
    pattern: re.Pattern,
    needs_lowered: bool,
    view: str,
    lowered: str,
    lines_of: Callable[[str], Any],
    result: _ShapeResult,
    deadline: "_Deadline | None" = None,
    raw: bool = False,
    attributes: bool = False,
    block: "_BlockContext | None" = None,
) -> None:
    """Search one view for one shape, adding to `result`.

    `pattern` searches `lowered` when `needs_lowered` is true (the fast-path form for an
    originally case-insensitive shape), but every other function here -- line lookup,
    placeholder classification -- is always given `view`, the original, never `lowered`: the
    two are the same length, so a match offset found in one is valid in the other, but only
    `view` has the right case and content to classify or report.
    """
    # One counter per shape and view: `finditer` yields matches in increasing
    # offset order, so each counter makes one forward pass over its view.
    counter = lines_of(view)
    search_text = lowered if needs_lowered else view
    # a `<` ends the look-ahead only in the raw view, U+001F only in the attribute view
    ahead = _Ahead(deadline, raw, attributes)
    colon = name == "password_colon_value"
    if colon and raw:
        result.raw_references = _raw_references(view, deadline)
    for match in pattern.finditer(search_text):
        _check_deadline(deadline)
        if colon:
            whole = _reference_of(match, view)
            if whole is not None and (
                raw
                or (
                    result.raw_references is not None and whole in result.raw_references
                )
            ):
                continue
        if _is_placeholder(name, match, view, ahead, block):
            continue
        result.real_examined += 1
        line = counter.of(match.start())
        result.lines.setdefault(line, None)
        if name in _ASSIGNMENT_SHAPES and line not in result.near:
            result.near[line] = _near(view, match)
        if (
            len(result.lines) >= _MAX_LINES_PER_SHAPE
            or result.real_examined >= _MAX_RAW_MATCHES_PER_SHAPE
        ):
            result.done = True
            return


# The most CPU time one secret scan may use, however large the page: counted on the scanning
# thread's own clock (`time.thread_time()`), so scans that share the interpreter lock (the
# scan slots run them as threads of one process) are not charged for each other's turns.
# It is the same ten seconds as the other readers' backstop (`htmlbound.WALL_FACTOR` times
# `renderfind.SCAN_SECONDS`). It is checked before each shape and at each match, so one regex
# search already running is not cut short (each is linear in a page the size cap bounds); a
# scan past it raises `ScanTimeout`. A limit, not a guarantee: a hostile page that splits into several
# views is scanned once per view, so its cost can multiply past the bound (as before the spaced shapes);
# the deadline then refuses it.
SCAN_CPU_SECONDS = 10.0
# The wall-clock backstop: one scan may hold its slot for at most this many seconds per slot
# (`REAM_SCAN_SLOTS` of them, read at the scan), counted from taking the slot. A scan whose
# every turn at the lock is a share of the other slots' work finishes in about that many
# times its own CPU time, so the backstop is never reached by a legitimate page.
# THIS IS A SLOT-HOLD LIMIT, NOT A PER-SCAN WALL BOUND: a scan may now take far longer than
# ten seconds of wall time. That is acceptable only because a scan that can take a slot (a
# value over `scanslots.SMALL_PAGE`) is reachable only with a revocable credential. Today
# that is a page body alone, sent with a Ream key on /api/v1, or with a key or an owner-only
# app token on /mcp, or by the owner's own gallery session; every other scanned field is
# capped far below `SMALL_PAGE` (64 KiB or less) before its scan. `tests/test_scan_call_sites.py`
# holds that: a new place that starts a scan fails it until it is classified. If a
# slot-taking scan ever becomes reachable without such a credential, this must drop back
# to a per-scan wall bound (`SCAN_CPU_SECONDS` of wall clock, as before 20 Nov 2026).
SCAN_WALL_SECONDS_PER_SLOT = 10.0
# Measured in the pod on 20 Nov 2026 (image 1bdcba608c6a; no CPU limit, 50m request, 1Gi memory
# limit), for an 8 MiB page of the seven assignment shapes with placeholder values: one scan took
# 2.08 s with plain keys and 2.87 s with keys split by a tag. Four scans at once, in threads, all
# hit `ScanTimeout` at 10.0 s because they share the interpreter lock (a follow-up, runcove-5t3oj.161.1,
# was fixed by counting CPU time). Security measured 18.4 s client-side for an 8 MiB publish, upload included.


class ScanTimeout(scanslots.ScanBusy):
    """The scan ran past `SCAN_CPU_SECONDS` (or the wall backstop): the body was not fully scanned. A `ScanBusy`, so
    every caller refuses as for a busy server (503 with `Retry-After`, nothing stored), with
    its own words: the page took too long, not that the server is busy."""

    def __init__(self) -> None:
        super().__init__(scanslots.TIMED_OUT)


class ScanCpuTimeout(ScanTimeout):
    """The thread's CPU clock (`SCAN_CPU_SECONDS`) ran out, as opposed to the wall backstop: the
    work was the page's own, not contention. A `ScanTimeout` for every caller that does not tell it
    apart (the simple views, the section readings: 503 with `Retry-After`); `_exact_views` turns
    it into `ScanTooComplex`, since a page whose exact reading takes that long will take it again."""


# What the owner of a refused page reads (HTTP detail, `ream publish`, the MCP tools): why, that
# nothing was stored, that a retry changes nothing, and what to change. It names kinds of markup,
# never page content. The commonest cause comes first (all three production refusals of 2-3 Dec).
TOO_COMPLEX = (
    "this page is too complex to check for secrets, so it was NOT saved and nothing was "
    "stored; retrying will not help, the page has to be made simpler. "
    "Some markup can only be checked by reading the whole page as a browser would, and that "
    "reading is limited to about 1 MiB (half that if the page has a <select> or a <noscript>, "
    "a quarter if it has both), and a page that takes too long to check is refused too. The commonest cause: an inline <script> that contains a "
    "'<' (a comparison, an HTML string) placed after a <frameset>, after a <select> that holds "
    "anything but <option> and <optgroup> or is never closed, or after a <select> that comes "
    "after a <template>; a <style>, <title>, <textarea> or <iframe> with a '<' in it does the same. "
    "Others: an <svg> or <math> that contains a <title>, <desc>, <foreignObject>, <style>, "
    "<script>, <textarea>, <iframe>, <xmp>, <noembed>, <noframes>, <noscript> or <plaintext>, "
    "a MathML <mi>, <mo>, <mn>, <ms>, <mtext> or <annotation-xml>, a <font>, <select> or "
    "<frameset>, an HTML element such as <div>, <p>, <span>, <b>, <i> or <br>, or an "
    "end tag of an element not open inside it, anywhere before such a script or style; "
    "a CDATA section inside an <svg>, "
    "<math>, <select> or <frameset>; a <template> with a <col> anywhere after it; a <table> with "
    "text or another element directly between its rows or cells (an &nbsp; between </td> and "
    "<td>: put it inside a cell, or split the page), or a table tag with no '>' (a quote left "
    "open); more than "
    "128 iframe srcdocs, or srcdocs nested more than three deep. To fix it: move inline "
    "scripts above the first <select>, <frameset> or <template> (or load them as a separate file), or split the page "
    "into several smaller pages, or move large SVGs out of it, or drop the inline srcdoc and "
    "link the page instead."
)


class ScanTooComplex(scanslots.ScanBusy):
    """The page's markup is one the scan cannot read exactly within its bounds (a page that
    needs the exact path and is over its cap, or whose parse the bounds stopped): it was not
    fully scanned. A `ScanBusy`, so every caller refuses it as a scan that did not run (503,
    nothing stored), with its own words: retrying the same page will NOT help, however often. It
    must never be read as a pass. It has no `retry_after`: a caller answers 503 without a
    `Retry-After` (`app._refuse_busy_scans`), so no client retries it on its own."""

    retry_after = None
    code = "page_too_complex"  # in the 503's body, so a client knows not to retry it

    def __init__(self) -> None:
        super().__init__(TOO_COMPLEX)


class ExactPathUnavailable(ScanTooComplex):
    """html5lib is not installed (an agent tool without the `server` extra), so a page that needs
    the exact path cannot be read HERE. Not a verdict on the page: the server, which has html5lib,
    reads it. Still a `ScanTooComplex`, so a server that somehow lacks it refuses the page like
    any scan that did not run; only the command-line tool says it differently."""

    def __init__(self) -> None:
        Exception.__init__(
            self,
            "not checked here: this page needs the exact reading, which needs html5lib "
            "(the `server` extra), and the server reads it",
        )
        # what the simpler views found before the exact reading was needed (`_scan` sets it)
        self.findings: list[Finding] = []


class _Deadline:
    """The two limits of one scan: the scanning thread's CPU clock and, as a backstop, the
    wall clock. Made when the scan holds its slot (or has none, for a small page)."""

    __slots__ = ("attrs", "cpu_until", "nodes", "wall_until")

    def __init__(self, cpu_seconds: float, wall_seconds: float) -> None:
        self.cpu_until = time.thread_time() + cpu_seconds
        self.wall_until = time.monotonic() + wall_seconds
        # what the section readings have built under this deadline (`sections._counted`)
        self.nodes = 0
        self.attrs = 0


def _check_deadline(deadline: _Deadline | None) -> None:
    if deadline is None:
        return
    if time.thread_time() > deadline.cpu_until:
        raise ScanCpuTimeout  # the page's own work: `_exact_views` tells this one apart
    if time.monotonic() > deadline.wall_until:
        raise ScanTimeout  # the backstop, which measures contention: a retry may help


def scan(text: str) -> list[Finding]:
    """Return every (shape, line) a shape pattern matched in `text` -- across
    the raw body and (unless it would be identical) a tag-stripped, entity-
    unescaped, zero-width-stripped text view, both reading every other space character
    (a tab, a non-breaking space, U+2003 ...) as a plain space -- minus any match whose value
    is plainly a placeholder, bounded to at most `_MAX_LINES_PER_SHAPE`
    lines per shape and `_MAX_FINDINGS_TOTAL` overall.

    An empty list means clean. It never means "the scanner didn't run" --
    a failure to load shapes raises `ShapesError` at import time instead,
    so a caller checking `scan(body) == []` is never looking at a scanner
    that silently gave up.

    Line numbers are counted on demand (`csp.Lines`), one counter per shape and view, each
    one forward pass, and only if something in that view matches -- no list of every newline is made. `SHAPES` is re-read fresh on
    every call, not cached at import time, so a caller that swaps it out
    (only ever done in tests) is honoured rather than silently bypassed by a
    stale fast-path cache.

    A body over `scanslots.SMALL_PAGE` characters is scanned under a scan slot, as
    every other reader of a large page is: `scanslots.ScanBusy` when none comes free
    in time. It is never "no findings": a caller lets it go up, so a busy server is
    a refusal to try again, never a clean scan. A scan that runs past `SCAN_CPU_SECONDS` of its thread's CPU
    time (or the wall backstop) raises `ScanTimeout`, a `ScanBusy`, and is refused the same way.
    """
    with scanslots.slot(len(text)):  # ScanBusy goes up: a busy server, not this body
        wall = SCAN_WALL_SECONDS_PER_SLOT * settings.current().scan_slot_count()
        return _scan(text, _Deadline(SCAN_CPU_SECONDS, wall))


def _markup_view(text: str, deadline: "_Deadline | None" = None) -> str:
    """`text` as the tag reader needs it: the line ends of `_one_line_ending` made `\n` only
    where HTML makes them (CRLF, a carriage return), with no dash or space rewrite, the same
    length as `raw_view`, with the last line end dropped as there. So a vertical tab, U+0085 or
    U+2028 is an ordinary character in a tag, and a look-alike dash is not a `-`."""
    if "\r" in text:
        _check_deadline(deadline)
    view = text.replace("\r\n", "\n").replace("\r", "\n")
    if text and (text[-1] == "\n" or text[-1] in _OTHER_LINE_ENDS):
        view = view[:-1]
    return view


# An iframe's `srcdoc` value is a document of its own, rendered and read as a page: its tags split
# a header no reading of the outer page joins. The values are the attributes the tag readers
# found (`_TagReader`, in the two readings of `_detag`), never a search of the text: a
# `srcdoc="` in a title or in text is no attribute and must not shadow a real one. Each is
# decoded, and read by `_views` as a page, at most `_SRCDOC_DEPTH` documents deep (a deeper one is
# refused) and at most `_SRCDOC_MAX` documents in all (more is refused too, as are documents of more than `_SRCDOC_LENGTH_FACTOR` times the page's length together: each is a full set of
# views, so the count bounds what a page under `scanslots.SMALL_PAGE` may cost without a slot).
_SRCDOC_DEPTH = 3
_SRCDOC_MAX = 128
_SRCDOC_LENGTH_FACTOR = 4


class _Shifted:
    """`csp.Lines` of a nested document, its lines counted from the line its iframe is on."""

    __slots__ = ("base", "inner")

    def __init__(self, inner: "csp.Lines", base: int) -> None:
        self.inner = inner
        self.base = base

    def of(self, offset: int) -> int:
        return self.base + self.inner.of(offset) - 1


def _srcdocs(values: "_AttributeValues", depth: int, budget: list):
    """`(line, document)` for each `srcdoc` value found. A page nested deeper than
    `_SRCDOC_DEPTH`, or holding more than `_SRCDOC_MAX` documents, or documents of more than
    `_SRCDOC_LENGTH_FACTOR` times the page's length together, in all (`budget`: the count, the
    length so far and the length allowed, one for every level of a scan), refuses
    (`ScanTooComplex`): never read less."""
    for document, line in tuple(values.docs.items()):
        if depth >= _SRCDOC_DEPTH:
            raise ScanTooComplex
        budget[0] += 1
        budget[1] += len(document)
        if budget[0] > _SRCDOC_MAX or budget[1] > budget[2]:
            raise ScanTooComplex
        if document:
            yield line, document


# `_detag` keeps the line feeds a tag held, so a line number computed from a view means the same
# line in the page. A browser's DOM has none of them: `AKIA<b\n>IOSFODNN7EXAMPLE` is one key
# there and `AKIA`, a line feed and `IOS...` in the view. So each reading that keeps them is made
# a second time from the page with its own line feeds changed to `_TEXT_LF` (read in the same
# `markup`, so the tags are the same), which leaves a tag's line feeds out, and the line feeds
# are put back where the text had them. Where that differs from the first reading it is a view of
# its own, and its lines are the first reading's (`_removed_line_feeds`, `_JoinedLines`).
_TEXT_LF = "\x01"  # one byte, as the page is: no rewrite of a view touches it
_TEXT_LF_CHOICES = ("\x01", "\x03", "\x04", "\x05", "\x06", "\x07", "\x08")


def _removed_line_feeds(
    full: str, joined: str, deadline: "_Deadline | None" = None
) -> "list[int] | None":
    """Where `full` has a line feed that `joined` does not, as offsets in `joined` (the line feed
    was straight before that character): `joined` is `full` with some line feeds left out. None
    if it is not (a rewrite changed more than line feeds). Linear: the next line feed of each
    string is searched for again only once it has been passed, and the clock is asked every 4,096
    turns."""
    removed: list[int] = []
    i = j = 0
    size, length = len(full), len(joined)
    next_full = next_joined = -2  # -2: not searched for yet
    turns = 0
    while j < length:
        turns += 1
        if not turns & 0xFFF:
            _check_deadline(deadline)
        if next_full < i:
            next_full = full.find("\n", i)
            if next_full < 0:
                next_full = size
        if next_joined < j:
            next_joined = joined.find("\n", j)
            if next_joined < 0:
                next_joined = length
        run = min(next_full - i, next_joined - j)
        if full[i : i + run] != joined[j : j + run]:
            return None
        i, j = i + run, j + run
        if j >= length:
            break
        if full[i : i + 1] != "\n":
            return None  # `joined` has a line feed `full` has not
        if joined[j : j + 1] == "\n":
            j += 1
        else:
            removed.append(j)
        i += 1
    if full[i:].strip("\n"):
        return None
    removed.extend([length] * (size - i))
    return removed


class _JoinedLines:
    """The line an offset of a reading made without the line feeds of its tags is on: the line the
    same text is on in the reading that has them (`removed`, sorted: the offsets they stood
    before)."""

    def __init__(self, inner: "csp.Lines", removed: "list[int]") -> None:
        self.inner = inner
        self.removed = removed

    def of(self, offset: int) -> int:
        return self.inner.of(offset) + bisect.bisect_right(self.removed, offset)


class _JoinedFactory:
    """`csp.Lines` for a reading made without the line feeds of its tags (`_JoinedLines`); it keeps
    the offsets, for `_unmarked`."""

    def __init__(self, removed: "Iterable[int]") -> None:
        self.removed = array.array("I", removed)  # a list is nine times the size

    def __call__(self, text: str) -> "_JoinedLines":
        return _JoinedLines(csp.Lines(text), self.removed)


def _marker_for(raw_view: str) -> str:
    """A control character the page does not hold, to stand for a tag's line feed in `_detag`
    (`_TEXT_LF` unless the page has it; no rewrite of a view touches any of them). A page that
    holds all of them has no reading that leaves a tag's line feeds out, and is refused."""
    for marker in _TEXT_LF_CHOICES:
        if marker not in raw_view:
            return marker
    raise ScanTooComplex


def _two_readings(
    marked: str, deadline: "_Deadline | None", marker: str = _TEXT_LF
) -> "tuple[str, str | None, list[int] | None]":
    """`(full, joined, removed)` decoded from a `_detag(marker=_TEXT_LF)` view: the reading that keeps the
    line feeds of the tags, and (None when no tag held one) the reading a DOM has, without them.
    Each is decoded on its own, as a reference or a rewrite may join differently across them
    (`&not<b\\n>in;`). `removed` is where the markers stood in `joined` (what `_removed_line_feeds`
    finds, without the search), if decoding left both readings as they were made, else None."""
    if marker not in marked:
        return _decode(marked, deadline), None, None
    as_lf = marked.replace(marker, "\n")
    full = _decode(as_lf, deadline)
    bare = marked.replace(marker, "")
    joined = _decode(bare, deadline)
    removed = None
    if full == as_lf and joined == bare:
        _check_deadline(deadline)
        removed = list(itertools.accumulate(map(len, marked.split(marker)[:-1])))
    return full, joined, removed


def _joined(
    full: str,
    joined: str,
    deadline: "_Deadline | None" = None,
    removed: "list[int] | None" = None,
) -> "tuple[str, Callable[[str], Any], bool] | None":
    """The view for `joined` (`_decode`d, `_TEXT_LF` or the marker chosen for it already put back as a line feed), the reading of
    the page that `full` is with its tags' line feeds left out; None where it is `full`."""
    if joined == full:
        return None
    if removed is None:
        removed = _removed_line_feeds(full, joined, deadline)
    if removed is None:  # the text is right and the lines are the reading's own
        return joined, csp.Lines, True
    return joined, _JoinedFactory(removed), True


def _views(
    text: str,
    deadline: "_Deadline | None" = None,
    depth: int = 0,
    budget: "list | None" = None,
    dropped: bool = False,
) -> "Iterator[tuple[str, Callable[[str], Any], bool]]":
    """The views of `text`, one at a time, each as `(view, line counter, dedupe)`: a view is built
    when asked for, so the caller can scan it and let it go before the next one is made (the
    peak is one view, not all of them). The raw view, the text view, the old-rule view, the
    HTML-only view where a raw-text start tag or a CDATA opener is on the page, and last the
    attribute values. `dedupe` is False for the last: its line numbers are its own.

    A page with a line feed a browser drops (`_marked_newlines`) is read a second time with each
    taken out, by the same function with `dropped` (the text it is given is the page with
    `_DROPPED_LF` where each stood): only the readings that join text across tags, since the
    raw view, the old rules, the attribute values and the srcdocs are the first reading's."""
    marked = None if dropped else _marked_newlines(text, deadline)
    raw_view = _dashes_as_hyphen(
        _other_spaces_as_space(_one_line_ending(text, deadline), deadline), deadline
    )
    if budget is None:
        budget = [0, 0, _SRCDOC_LENGTH_FACTOR * len(text)]
    values = _AttributeValues(len(text))
    # the HTML-only view differs from the text view only where a raw-text start tag or a CDATA
    # opener is on the page: with none, it would be the same string, so it is not made
    html_only = _RAW_OR_CDATA.search(_markup_view(text, deadline)) is not None
    if not dropped:
        yield raw_view, csp.Lines, True
    # made as needed, never held while a view is scanned
    markup = _markup_view(text, deadline)
    marker = _marker_for(raw_view)
    full, joined, gone = _two_readings(
        _detag(raw_view, values, deadline, markup, marker=marker), deadline, marker
    )
    yield full, csp.Lines, True
    if joined is not None:
        other = _joined(full, joined, deadline, gone)
        if other is not None:
            yield other
        del joined, other
    del full, markup  # made again below if needed: not held while the views are scanned
    # the old rule, decoded with the six invisible characters 51f8d54 knew and with the full
    # list: each pair of a reader and a decode set a reference commit used is used here
    if not dropped:
        old_rule = _detag_old(raw_view, deadline)
        # `_decode_twice` keeps the unescaped string alive while the first view is scanned, so a
        # non-ASCII page holds one extra page-sized string (up to about 32 MB at the 8 MiB cap):
        # accepted, for unescaping once instead of twice.
        for view in _decode_twice(old_rule, deadline, _INVISIBLE_OLD_RE, _INVISIBLE_RE):
            yield view, csp.Lines, True
        del old_rule
    if html_only:
        markup = _markup_view(text, deadline)
        full, joined, gone = _two_readings(
            _detag(raw_view, values, deadline, markup, True, marker), deadline, marker
        )
        yield full, csp.Lines, True
        if joined is not None:
            other = _joined(full, joined, deadline, gone)
            if other is not None:
                yield other
            del joined, other
        del full, markup
    markup = _markup_view(text, deadline)
    foster = _may_foster(markup, deadline)
    html_pass = _html_pass_needed(markup)
    if foster or html_pass:
        # the page with its own line feeds as `marker`, for the readings that leave a tag's out
        raw_text = (
            raw_view.replace("\n", marker)
            if "\n" in raw_view and "<" in raw_view
            else None
        )
        # one reading by HTML rules with the foreign and select states classified; scripts
        # running or not only when the page has a `<noscript`
        exact = _template_then_col(markup)
        for scripting in (
            ()
            if exact or not html_pass
            else (True, False)
            if _NOSCRIPT_START.search(markup)
            else (True,)
        ):
            views, needs_exact = _detag_html(
                raw_view, markup, values, deadline, scripting=scripting
            )
            if needs_exact:
                exact = True
                break
            fulls = [_decode(view, deadline) for view in views]
            for full in fulls:
                yield full, csp.Lines, True
            if raw_text is not None:
                made, _ = _detag_html(
                    raw_text, markup, None, deadline, scripting=scripting
                )
                for full, view in zip(fulls, made, strict=True):
                    joined = _decode(view, deadline).replace(marker, "\n")
                    other = _joined(full, joined, deadline)
                    if other is not None:
                        yield other
            del views, fulls
        if foster:
            exact = True  # only the tree joins what a table moves (runcove-0cn27.285)
        # the tree decides how the page tokenizes: read it as html5lib does, or refuse; its text,
        # in DOM order, joins what the token views cannot (they are padded to the lines their text
        # began on, which puts back a tag's line feeds). Not in the second reading of a page with a
        # line feed a browser drops, unless the page has a table: the tree drops that line feed itself
        # where the tag is in the body, and DOM order joins it, but html5lib keeps it after a tag in
        # a table's cell, caption or fostered out of it (a browser drops it after any such start
        # tag), so the marked page, which has no line feed there to keep, is read by the tree too
        if exact and (not dropped or _TABLE_START.search(markup) is not None):
            yield from _exact_views(text, markup, deadline, values, dom_order=True)
    del markup
    del raw_view
    if dropped:
        return
    if marked is not None:
        for view, lines_of, dedupe in _views(
            marked, deadline, depth, budget, dropped=True
        ):
            if dedupe:  # not the attribute values: they are the first reading's
                view, lines_of = _unmarked(view, lines_of, deadline)
                yield view, lines_of, True
        del marked
    attributes = _attribute_view(values, deadline)
    if attributes is not None:
        view, lines = attributes
        yield view, lambda text: _ValueLines(text, lines), False
    for line, document in _srcdocs(values, depth, budget):
        for view, lines_of, dedupe in _views(document, deadline, depth + 1, budget):
            yield (
                view,
                lambda t, f=lines_of, base=line: _Shifted(f(t), base),
                dedupe,
            )


def _scan(text: str, deadline: "_Deadline | None" = None) -> list[Finding]:
    """`scan` without the slot: the views, the shapes, the bounds, and (when given) the deadline.

    The views are the outer loop and the shapes the inner one: each view is built, searched
    for every shape and freed, so the peak memory is one view. A shape's lines and its count of
    real matches carry from one view to the next in the order the views are made, so what a
    shape finds is what it found when the shapes were the outer loop."""
    shapes = [(name, *_fast_pattern(pattern)) for name, pattern in SHAPES]
    results = [_ShapeResult() for _ in shapes]
    scanned: set[tuple[int, int]] = set()
    try:
        _read_views(text, deadline, shapes, results, scanned)
    except ExactPathUnavailable as exc:
        exc.findings = _collect(shapes, results)
        raise
    return _collect(shapes, results)


# A text a shape cannot match without. `credential_fullwidth_equals` has no literal to start
# its search on (a `(?i:)` group must be ASCII, and this one holds the fullwidth sign), so it was
# tried at every position of every page; a page without the sign now skips it with one search.
_NEEDS_TEXT = {"credential_fullwidth_equals": "\uff1d"}


def _read_views(text, deadline, shapes, results, scanned) -> None:
    block = _BlockContext(text, deadline)
    for index, (view, lines_of, dedupe) in enumerate(_views(text, deadline)):
        if dedupe:
            # a view equal to one scanned is dropped at once: one scan less
            identity = (len(view), hash(view))
            if identity in scanned:
                del view  # not held while the next view is made
                continue
            scanned.add(identity)
        lowered = _lower_ascii(view)
        for (name, fast_pattern, needs_lowered), result in zip(
            shapes, results, strict=True
        ):
            if not result.done:
                _check_deadline(deadline)
                needed = _NEEDS_TEXT.get(name)
                if needed is not None and needed not in view:
                    continue  # a shape that cannot match without this text is not tried
                _search_view(
                    name,
                    fast_pattern,
                    needs_lowered,
                    view,
                    lowered,
                    lines_of,
                    result,
                    deadline,
                    raw=index == 0,
                    attributes=not dedupe,
                    block=block,
                )
        del view, lowered  # not held while the next view is made
        if results and all(result.done for result in results):
            break


def _collect(shapes, results) -> list[Finding]:
    findings: list[Finding] = []
    for (name, _fast, _lowered), result in zip(shapes, results, strict=True):
        for line in result.lines:
            found = Finding(shape=name, line=line)
            if line in result.near:
                object.__setattr__(found, "near", result.near[line])
            findings.append(found)
        if len(findings) >= _MAX_FINDINGS_TOTAL:
            break
    findings.sort(key=lambda f: (f.line, f.shape))
    return findings[:_MAX_FINDINGS_TOTAL]
