"""The templates an agent starts from, checked the way a reader would be hurt.

homelab-ij8.69. An agent cannot see the page it published -- the gallery holds
Jeremy's login and the page answers only a framed request with a token the agent
never gets. So every defect in a template is invisible to the agent that shipped
it, and these checks stand in for the look nobody can take. Two of them are
here because the defect reached Jeremy for real (homelab-ij8.38): a board that
kept its unedited title placeholder in the browser tab for two hours, and a
footer that asked for a page id which does not exist until after the publish.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from ream import csp, sharedcss, stamp, templates

REPO = Path(__file__).resolve().parent.parent
CANON = REPO / "src" / "ream" / "templates"
SHARED = CANON / "_shared.css"

BEGIN = "/* ==== shared: begin — do not edit here; edit _shared.css and re-sync ==== */"
END = "/* ==== shared: end ==== */"

TEMPLATES = sorted(CANON.glob("*.html"))


def _body(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_there_are_templates_at_all():
    """A glob that matches nothing makes every parametrised test below vacuous.

    Asserting a positive count rather than the absence of failures: an empty
    directory would otherwise report a clean run, which is the exact shape of
    gate that has burned this house before.
    """
    assert TEMPLATES, f"no templates in {CANON}"
    assert SHARED.is_file(), f"{SHARED} is missing"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_the_service_finds_nothing_it_will_break(path: Path):
    """Zero CSP warnings, from the service's own checker.

    This is the check that matters most. Before the warnings existed, a page
    with a Google Fonts link published 201 and looked fine until Jeremy opened
    it and half of it silently did not render.
    """
    found = csp.check(_body(path))
    assert found == [], f"{path.name}: {[f'{w.shape} line {w.line}' for w in found]}"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_it_is_a_whole_document(path: Path):
    body = _body(path)
    assert body.startswith("<!doctype html>"), (
        f"{path.name} does not open with a doctype"
    )
    assert "</html>" in body, f"{path.name} has no closing html"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_no_comment_swallows_the_page(path: Path):
    """HTML comments do not nest, so a '-->' inside one ends it early.

    Caught for real while writing the first template: the banner explaining the
    stamp marker contained the marker, which terminated the banner and would
    have spilled the rest of it onto the page as visible text.
    """
    depth = 0
    for match in re.finditer(r"<!--|-->", _body(path)):
        if match.group() == "<!--":
            depth += 1
            assert depth == 1, (
                f"{path.name}: a comment opens inside another at offset "
                f"{match.start()} — the outer one already ended"
            )
        else:
            depth = max(0, depth - 1)
    assert depth == 0, f"{path.name}: a comment is never closed"


def _strip_comments(body: str) -> str:
    """What is left after every comment a reader never sees is removed.

    Both kinds: HTML comments, and the CSS comments inside <style>. The rules
    below are about what reaches a reader, and a comment recording WHY a rule
    exists -- which usually means naming the day it was learned -- must not trip
    a check on what the page says.
    """
    body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
    return re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_the_stamp_is_a_marker_and_never_a_typed_date(path: Path):
    """No template types a time, and each one carries the marker at least once.

    The service substitutes the marker when it SERVES the page, so the stored
    body stays identical across an unchanged republish and an agent never holds
    a clock. A template that typed a date would teach every page built from it
    to be wrong about one.
    """
    body = _body(path)
    assert body.count(stamp.MARKER) >= 1, f"{path.name} has no updated-stamp marker"

    # Anything that looks like a date a human wrote, in what a reader sees. The
    # marker itself contains no digits, so it cannot trip this.
    typed = re.findall(
        r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}"
        r"|\b\d{4}-\d{2}-\d{2}\b"
        r"|\b\d{1,2}:\d{2}\s*(?:UTC|CET|CEST|GMT)\b",
        _strip_comments(body),
    )
    assert not typed, f"{path.name} types a date or time: {typed}"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_no_placeholder_a_reader_would_see(path: Path):
    """The two that reached Jeremy, plus the shape they share.

    A placeholder that looks like content is worse than an empty slot, because
    the agent that left it there cannot look at the page to notice.
    """
    body = _body(path)
    assert "PAGE TITLE" not in body, f"{path.name} still carries the title placeholder"
    assert "<code>ID</code>" not in body, (
        f"{path.name} asks for a page id, which does not exist until after the publish"
    )
    # A slot with a made-up id renders as a slot that never fills, which looks
    # exactly like one still loading (homelab-ij8.50). Templates ship the slot
    # commented out instead.
    live_slots = re.findall(
        r'<div data-artifact-decision="([^"]*)"', _strip_comments(body)
    )
    assert not live_slots, (
        f"{path.name} ships a live decision slot with id(s) {live_slots}; "
        "comment the slot out so a real id has to be put in deliberately"
    )


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_the_gallery_link_opens_a_new_tab(path: Path):
    """A same-tab gallery link is a dead link, found by Jeremy on a real page.

    The page is framed, the gallery refuses to be framed, and the frame's
    sandbox forbids top-level navigation.
    """
    visible = _strip_comments(_body(path))
    for link in re.findall(r"<a\b[^>]*artifacts\.tenfourty\.site[^>]*>", visible):
        assert 'target="_blank"' in link, (
            f"{path.name}: gallery link is not target=_blank"
        )
        assert "noopener" in link, f"{path.name}: gallery link has no rel=noopener"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_the_shared_block_is_the_floor_of_the_shared_sheet(path: Path):
    """Both sentinels present, and the region between them equal to the floor of _shared.css
    (what `scripts/sync-templates.py` writes: tokens and base rules, not the whole sheet).

    Asserting the markers FIRST is the point: a file that had lost one would
    otherwise contribute an empty region, and an all-empty comparison passes.
    """
    body = _body(path)
    assert BEGIN in body, f"{path.name} has lost the shared-begin sentinel"
    assert END in body, f"{path.name} has lost the shared-end sentinel"
    start = body.index(BEGIN) + len(BEGIN)
    end = body.index(END)
    assert end > start, f"{path.name}: the sentinels are in the wrong order"
    floor = sharedcss.floor(SHARED.read_text(encoding="utf-8"))
    assert floor.strip(), "the floor is empty"
    assert body[start:end].strip("\n") == floor.strip("\n"), (
        f"{path.name}: the floor has drifted from _shared.css — "
        "run scripts/sync-templates.py"
    )


def test_the_floor_is_small_and_holds_the_tokens_and_the_base():
    """The floor is a fraction of the sheet, and still carries what makes a page readable
    without it: both token sets and the body's colours and font."""
    raw = SHARED.read_text(encoding="utf-8")
    floor = sharedcss.floor(raw)
    assert len(floor) < len(raw) / 3
    for needle in (
        "--paper:",
        "--ink:",
        "prefers-color-scheme:dark",
        "body{",
        "var(--paper)",
    ):
        assert needle in floor, needle
    assert ".masthead" not in floor and ".card" not in floor


def test_floor_markers_are_required():
    raw = SHARED.read_text(encoding="utf-8")
    for bad in (
        raw.replace("floor: begin", "gone", 1),
        raw.replace("floor: end", "gone", 1),
        "",
    ):
        with pytest.raises(ValueError):
            sharedcss.floor(bad)


@pytest.mark.parametrize("name", templates.names())
def test_a_served_template_links_the_current_pinned_sheet_once(name: str):
    """`{{shared_css_href}}` is filled with the current pinned address, in one link placed
    before the template's own style; the floor is still inline."""
    served = templates.body(name)
    href = sharedcss.href()
    link = f'<link rel="stylesheet" href="{href}">'
    assert served.count(link) == 1, name
    assert len(re.findall(r"/_shared\.[0-9a-f]{16}\.css", served)) == 1, name
    assert served.index(link) < served.index("<style>"), name
    assert "{{shared_css_href}}" not in served, name
    assert served.index(link) < served.index(templates.SHARED_END), name


def test_the_link_is_in_every_raw_template_as_the_variable():
    for path in TEMPLATES:
        assert _body(path).count(sharedcss.LINK_TAG) == 1, path.name


def test_the_sync_script_agrees_that_nothing_is_stale():
    """The script's own --check, so the test and the fixer cannot disagree."""
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(REPO / "scripts" / "sync-templates.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,  # the assertion below reports the script's own message
    )
    assert done.returncode == 0, done.stderr


def test_the_canvas_template_falls_back_to_plain_html():
    """HTML-in-Canvas (runcove-5t3oj.149) draws only where the browser has the API, and
    most readers, and an agent's own read_page, see the HTML. So the starter tests for
    the API before it moves anything into the canvas, keeps the card in normal flow
    until then, and reaches for nothing off the page."""
    body = _body(CANON / "canvas.html")
    visible = _strip_comments(body)
    check = "if (!api.paint || !(api.webgl || api.draw2d))"
    move = "canvas.appendChild(card)"
    assert check in visible and move in visible
    assert visible.index(check) < visible.index(move), (
        "the card moves into the canvas before the API is checked for"
    )
    # Both generations of the API, detected by name, never by browser.
    for name in (
        "drawElementImage",
        "drawElement",
        "texElementSubImage2D",
        "texElementImage2D",
        "updateElementGeometry",
        "requestPaint",
    ):
        assert f'"{name}"' in visible, f"the starter does not test for {name}"
    assert not re.search(r"userAgent|navigator\.vendor", visible), (
        "support is decided by the feature, never by the browser's name"
    )
    assert re.search(
        r'<canvas[^>]*\blayoutsubtree\b[^>]*content="drawable"[^>]*\bhidden\b', body
    )
    after_canvas = body.split("</canvas>", 1)[1]
    assert 'id="drawn"' in after_canvas, (
        "the card must start outside the canvas, readable without the API"
    )
    drawn = re.search(r'<div\b[^>]*\bid="drawn"[^>]*>', body)
    assert drawn and re.search(r"\sdrawable[\s>]", drawn.group()), (
        "drawElementImage draws only a child marked drawable"
    )
    assert re.search(r"\.stage\[hidden\]\s*\{\s*display:\s*none", visible), (
        "the stage's display:block would show a blank band where the canvas is hidden"
    )
    assert re.search(r"catch\s*\(\w+\)\s*\{\s*fallBack\(\)", visible), (
        "a throw after the card has moved must put the plain HTML back"
    )
    assert "visibilityState" in visible, (
        "a tab opened in the background does not paint: the no-paint timer must "
        "run only while the page is visible"
    )
    assert re.search(r'getElementById\("plain"\)', visible) and re.search(
        r'<button\b[^>]*\bid="plain"[^>]*\bhidden\b', body
    ), "the reader needs a way to see the page without the effect, hidden until it runs"


def test_the_canvas_template_carries_the_lessons():
    """runcove-5t3oj.155: what a larger page built on the API taught, kept in the starter
    an agent copies: the drawn transform given to the browser for hit-testing, data
    colours scoped to the shader, drawing on demand, and the safety nets."""
    visible = _strip_comments(_body(CANON / "canvas.html"))
    # Hit-testing follows the drawing, with a probe and a CSS fallback.
    assert "canvasTransform: new DOMMatrix(m)" in visible
    assert 'card.style.transform = "matrix("' in visible
    assert "getElementTransform" not in _body(CANON / "canvas.html")
    # Data colours, only while the shader draws, and the masks read from them.
    assert re.search(r"\.stage\.gl \.card\s*\{[^}]*color:#000", visible)
    assert re.search(
        r"\.stage\.gl[^{]*::selection\s*\{\s*background:#f00;color:#00f", visible
    )
    assert "max(t.a - t.r - t.g - t.b, 0.)" in visible
    # On demand: pictures on the paint event's changed elements and the reader's events.
    assert "changedElements" in visible and "selectionchange" in visible
    for event in ("input", "change", "focusin", "focusout", "click", "keyup"):
        assert f'"{event}"' in visible
    # Safety nets.
    assert "readPixels" in visible, "a dark first frame must be caught"
    assert "webglcontextlost" in visible
    assert re.search(r"Math\.min\(2, Math\.max\(1, window\.devicePixelRatio", visible)
    assert "MAX_PIXELS" in visible
    assert "prefers-reduced-motion" in visible
    off_page = re.findall(r"https?://|\b(?:src|href)=\"//|url\(", visible)
    assert not off_page, f"the starter reaches off the page: {off_page}"
    assert not re.search(r"\bnew\s+(?:Shared)?Worker\b|\bfetch\(|@import", visible)


def _js_block(text: str, head: str) -> str:
    """The body of the block that opens at the first `{` after `head`, braces matched."""
    start = text.index(head)
    at = text.index("{", start)
    depth = 0
    for i in range(at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[at + 1 : i]
    raise AssertionError(f"no end to the block after {head!r}")


def test_the_canvas_template_safety_nets_do_what_they_say():
    """runcove-5t3oj.155 review: the safety nets pinned by what their code does,
    not by the names it mentions."""
    visible = _strip_comments(_body(CANON / "canvas.html"))
    # Falling back stops everything that could draw again or move the card back.
    back = _js_block(visible, "function fallBack(why)")
    for stop in (
        "removeEventListener",
        "cancelAnimationFrame(frameId)",
        "clearTimeout(timer)",
        "watcher.disconnect()",
    ):
        assert stop in back, f"fallBack does not {stop}"
    # The reader's button falls back, then focuses the card it gave back.
    click = _js_block(visible, 'on(button, "click", function ()')
    assert "fallBack(" in click
    assert click.index("fallBack(") < click.index("card.focus(")
    assert re.search(r'<span\b[^>]*\bid="mode"[^>]*\brole="status"', visible)
    # Reduced motion: no tilt, and no pointer listeners at all.
    assert re.search(r"var angle = still \? 0 :", visible)
    pointer = _js_block(visible, "if (!still)")
    assert '"pointermove"' in pointer and visible.count('"pointermove"') == 1
    # Neither drawing call present: the listeners already bound are dropped.
    assert "if (!api.draw2d) { fallBack(); return; }" in visible
    # The first frame drawn is the one checked, and a blank picture fails too.
    assert "drawGL(m, !drawn)" in visible
    assert "check = true" not in visible
    gl_draw = _js_block(visible, "function drawGL(m, check)")
    assert re.search(
        r"if \(check && \(dark\(m\) \|\| blank\(\)\)\) \{ fallBack\(\); \}", gl_draw
    )
    assert "inkOnly" in _js_block(visible, "function dark(m)")
    # The upload: the documented five arguments, and a GL error is a throw.
    upload = _js_block(visible, "function upload()")
    assert "gl.texElementSubImage2D(gl.TEXTURE_2D, 0, 0, 0, card);" in upload
    assert "getElementImageDefaultSize" in upload
    assert re.search(r"if \(gl\.getError\(\)\) \{ throw ", upload)
    # The current 2D call places the card itself: no second geometry update.
    assert 'if (api.draw2d === "drawElementImage") { geo = "auto"; }' in visible
    assert 'if (geo === "auto") { return; }' in _js_block(visible, "function place(m)")
    # The starter has no editable, so it sets no caret rule.
    assert "caret-color" not in visible
