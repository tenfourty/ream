"""The scan against Chromium's own DOM, scripting on and off (runcove-0cn27.276, round 4).

The guarantee under test (the docstring of `ream.scan`): text a conforming parser puts in the DOM
is found by the scan, or the page is refused. html5lib is the scan's own parser, so it cannot
vouch for itself; Chromium is the net under it, and under the patches `ream.htmltree` carries.
Each page is loaded in a real headless Chromium over its DevTools pipe (`ream.devtools`), with
`Emulation.setScriptExecutionDisabled` set both ways (a `<noscript>` is markup or text by it), and
its DOM read back as a reader sees it: every text node in DOM order, `<template>` content and an
iframe's document included, joined across elements with nothing between them; and each
attribute value apart. Where a fake key is in that text, the scan finds it or refuses the page.

The corpus is `tests/test_scan_oracle.py`'s seeded generator, a row for each context that changes
tokenizing (`tests/test_scan_classifier.py::_SPLIT`: textarea, title, xmp, plaintext, noscript,
template, svg and math foreign content with style and CDATA, an iframe's srcdoc, an unclosed
comment, a stray `</`), and foster parenting (a table moving text, runcove-0cn27.285: `FOSTER`).
Text that a script or a stylesheet assembles is a named limit of the scan and not in the corpus.

It runs on every change, in the browser step of `.forgejo/workflows/ci.yml` and `sec.yml`, with
REAM_REQUIRE_BROWSER=1, so a missing browser fails the run (tests/conftest.py) and never skips it.
Without a browser the Chromium tests skip, and the second half of this file still runs: the
same comparison with html5lib's tree standing in for Chromium's, which checks the logic here.
"""

import base64
import os
import subprocess
import sys
import tempfile
import time

import pytest

from ream import devtools, rendercore, scan, scanslots, thumbs

html5lib = pytest.importorskip("html5lib")

from test_scan_classifier import _SPLIT
from test_scan_exact import CDATA_PAGES, FOSTER_PAGES, JOIN_PAGES
from test_scan_oracle import _dom_text, _pages

AWS = "AKIA" + "IOSFODNN7EXAMPLE"
H1, H2 = "-----BEGIN RSA ", "PRIVATE KEY-----"
HEADER = {"private_key_header", "rsa_private_key_header"}

# runcove-0cn27.285: a table's foster parenting puts text before the table, so the DOM joins
# what the source separates. The rows are `test_scan_exact.py`'s: the AWS key, the private-key
# header (only these two are looked for in a DOM here) in each place a table fosters text.
FOSTER = {
    name: page
    for name, (page, shapes) in FOSTER_PAGES.items()
    if shapes <= {"aws_access_key_id"} | HEADER
}

_NEEDS_BROWSER = pytest.mark.skipif(
    not thumbs.available(),
    reason="no headless browser: set REAM_BROWSER to a chrome binary, or put chromium on PATH; "
    "these tests do NOT run without one (CI sets REAM_REQUIRE_BROWSER=1, which fails instead)",
)


# ---- the comparison, with the DOM from wherever ---------------------------------------------


def _outcome(page: str) -> set[str] | None:
    """The shapes the scan finds, or None where it refuses."""
    try:
        return {f.shape for f in scan._scan(page, None)}
    except (scanslots.ScanBusy, scan.ScanTimeout):
        return None


def _missed(page: str, shown: list[str]) -> str | None:
    """None where the scan finds each fake key `shown` holds (or refuses the page, or the page
    shows none); else the shape it missed. `shown` is the DOM's text pieces and values."""
    want_aws = any(AWS in s for s in shown)
    want_header = any(H1 + H2 in s for s in shown)
    if not (want_aws or want_header):
        return None
    found = _outcome(page)
    if found is None:
        return None
    if want_aws and "aws_access_key_id" not in found:
        return "aws_access_key_id"
    if want_header and not HEADER <= found:
        return "private_key_header"
    return None


def _html5lib_shown(page: str) -> list[str]:
    text, values = _dom_text(page)
    return [text, *values]


def _row_line(name: str, scripting: bool, page: str, shown: list[str]) -> str:
    """One line for one row: its name, the scripting mode, whether the browser RENDERED a key (key
    text is in what it shows) and what the scan did with the page: found (every key shown is
    found), refused (`ScanBusy`, `ScanTimeout`, `ScanTooComplex`), missed (a key shown that is
    not found) or n/a (no key shown, so nothing to find). Names and outcomes only: never the key
    or any text of the page."""
    rendered = any(AWS in s or H1 + H2 in s for s in shown)
    if not rendered:
        scan_says = "n/a"
    elif _outcome(page) is None:
        scan_says = "refused"
    else:
        scan_says = "missed" if _missed(page, shown) else "found"
    return (
        f"[chromium row] {name} scripting={'on' if scripting else 'off'} "
        f"rendered={'yes' if rendered else 'no'} scan={scan_says}"
    )


def _compare(
    pages, shown_of, report=None, names=None
) -> tuple[int, list[tuple[str, str]]]:
    """(how many pages showed a key, [(page, missed shape)]). With `report`, it is called with
    one `_row_line`-style line for each page, named from `names` (same order as `pages`)."""
    checked, missed = 0, []
    for index, page in enumerate(pages):
        shown = shown_of(page)
        if any(AWS in s or H1 + H2 in s for s in shown):
            checked += 1
        gap = _missed(page, shown)
        if gap:
            missed.append((page, gap))
        if report is not None:
            report(names[index], page, shown)
    return checked, missed


# ---- Chromium over its DevTools pipe ---------------------------------------------------------

# Read in the page: the text of the document, of every template's content, of every open shadow
# root and of every iframe's
# document, each as its own piece with the text nodes joined in DOM order; and every attribute
# value. `Runtime.evaluate` is not a page script, so it runs with script execution disabled too.
_READ_JS = """(() => {
  const pieces = [], values = [];
  const read = (root) => {
    const text = [];
    const walk = (n) => {
      if (n.nodeType === 3) text.push(n.data);
      if (n.nodeType === 1) {
        for (const a of n.attributes) values.push(a.value);
        if (n.localName === 'template' && n.content) walk(n.content);
        // a declarative shadow root (`<template shadowrootmode=open>`): the parser makes it the
        // host's shadow root, no template element is left
        if (n.shadowRoot) walk(n.shadowRoot);
        if (n.localName === 'iframe') {
          try { if (n.contentDocument) read(n.contentDocument); } catch (e) {}
        }
      }
      for (let c = n.firstChild; c; c = c.nextSibling) walk(c);
    };
    walk(root);
    pieces.push(text.join(''));
  };
  read(document);
  return {pieces, values};
})()"""

_BROWSER_SECONDS = 600
_PAGE_SECONDS = 30
_CLOSE_SECONDS = 15


class _Chromium:
    """One headless Chromium on its DevTools pipe, with script execution set as asked."""

    def __init__(self, binary: str, scripting: bool) -> None:
        self.scripting = scripting
        self._dir = tempfile.TemporaryDirectory(prefix="scan-chromium-")
        work = self._dir.name
        to_r, to_w = os.pipe()
        from_r, from_w = os.pipe()
        argv = [
            rendercore._SHELL,
            "-c",
            rendercore._PIPE_SHIM,
            binary,
            *rendercore._isolation_flags(),
            "--window-size=800,600",
            "--remote-debugging-pipe",
            "about:blank",
        ]
        try:
            self.proc = subprocess.Popen(  # noqa: S603 -- fixed argv, the configured browser
                argv,
                stdin=to_r,
                stdout=from_w,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env={"HOME": work, "TMPDIR": work, "PATH": "/usr/bin:/bin"},
                cwd=work,
            )
        finally:
            os.close(to_r)
            os.close(from_w)
        self._fds = (to_w, from_r)
        self.pipe = devtools.Pipe(
            to_w,
            from_r,
            deadline=time.monotonic() + _BROWSER_SECONDS,
            max_message=64 * 1024 * 1024,
            keep=frozenset({"Page.loadEventFired"}),
            max_kept=1024 * 1024,
        )

    def close(self) -> None:
        rendercore._kill_group(self.proc)
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        for fd in self._fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._dir.cleanup()

    def shown(self, page: str) -> list[str]:
        """The text pieces and attribute values Chromium's DOM holds for `page`."""
        pipe = self.pipe
        pipe.deadline = min(pipe.deadline, time.monotonic() + _PAGE_SECONDS)
        target = pipe.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        try:
            session = pipe.call(
                "Target.attachToTarget", {"targetId": target, "flatten": True}
            )["sessionId"]
            pipe.call("Page.enable", session=session)
            pipe.call(
                "Emulation.setScriptExecutionDisabled",
                {"value": not self.scripting},
                session,
            )
            url = "data:text/html;charset=utf-8;base64," + base64.b64encode(
                page.encode("utf-8")
            ).decode("ascii")
            pipe.call("Page.navigate", {"url": url}, session)
            # The first load event may be the blank page's: read the document's own address.
            for _ in range(5):
                pipe.wait_for("Page.loadEventFired", session)
                here = pipe.call(
                    "Runtime.evaluate",
                    {"expression": "document.URL", "returnByValue": True},
                    session,
                )
                if str((here.get("result") or {}).get("value", "")).startswith("data:"):
                    break
            else:
                raise AssertionError("the page never loaded")
            got = pipe.call(
                "Runtime.evaluate",
                {"expression": _READ_JS, "returnByValue": True},
                session,
            )
            if got.get("exceptionDetails"):
                raise AssertionError("the DOM could not be read")
            value = got["result"]["value"]
            return [*value["pieces"], *value["values"]]
        finally:
            # Closing the tab is a command like any other: a browser that has stopped
            # answering must fail here within seconds (the pipe's own Timeout, "the browser
            # did not answer in time"), not hold the job until pytest's timeout, as it did
            # with the whole-browser deadline (runcove-5t3oj.191).
            pipe.deadline = time.monotonic() + _CLOSE_SECONDS
            try:
                pipe.call("Target.closeTarget", {"targetId": target})
            except devtools.Timeout:
                raise
            except devtools.DevToolsError:
                pass
            pipe.deadline = time.monotonic() + _BROWSER_SECONDS


@pytest.fixture(
    scope="module", params=[True, False], ids=["scripting-on", "scripting-off"]
)
def chromium(request):
    binary = rendercore.browser_path()
    if binary is None:
        pytest.skip("no headless browser")
    browser = _Chromium(binary, request.param)
    try:
        yield browser
    finally:
        browser.close()


def _reporter(request, scripting: bool):
    """A function that writes one line per row to the terminal reporter, so it is in the CI log
    without `-s` (a run with `-n0`, as the browser step is; with no reporter, as in an xdist
    worker, it falls back to stderr). It writes only `_row_line`'s text."""

    def report(name: str, page: str, shown: list[str]) -> None:
        line = _row_line(name, scripting, page, shown)
        terminal = request.config.pluginmanager.get_plugin("terminalreporter")
        if terminal is not None:
            terminal.write_line(line)
        else:
            print(line, file=sys.__stderr__, flush=True)

    return report


# The shards run with `--timeout=120`, and a test's limit covers the browser it launches and the
# module fixture's close when it is the last user of one, not only its own rows. The line-feed
# test took 73 s on a quiet runner and hit 120 s on two loaded ones, in `shown` and in `close`
# (runs 141199 and 141351, shard 5; the batches beside it ran 2.2x slower). Every test that uses
# the browser keeps this wider bound of its own (runcove-5t3oj.208).
_BROWSER_TIMEOUT = pytest.mark.timeout(600)


def _batches(count: int, size: int):
    pages = list(_pages(2762, count))
    return [pages[i : i + size] for i in range(0, count, size)]


@_NEEDS_BROWSER
@pytest.mark.slow(reason="a real browser: seconds, not milliseconds")
# 300 pages in one browser: 80-115 s a batch on a loaded runner (sec run 118275), past
# the job's 120 s per-test limit; the batch keeps its own, wider bound.
@_BROWSER_TIMEOUT
@pytest.mark.parametrize("batch", range(5))
def test_what_chromium_shows_is_found_or_the_page_refused(chromium, batch, request):
    pages = _batches(1500, 300)[batch]
    names = [f"generated batch {batch} row {i}" for i in range(len(pages))]
    checked, missed = _compare(
        pages,
        chromium.shown,
        _reporter(request, chromium.scripting),
        names,
    )
    # the generator gives html5lib 126-152 keys a batch, so Chromium has some to show
    assert checked > 30, checked
    assert not missed, (len(missed), missed[:5])


@_NEEDS_BROWSER
@pytest.mark.slow(reason="a real browser: seconds, not milliseconds")
@_BROWSER_TIMEOUT
def test_a_key_split_across_each_tokenizing_context_chromium_shows_is_found_or_refused(
    chromium, request
):
    pages = list(_SPLIT.values())
    checked, missed = _compare(
        pages,
        chromium.shown,
        _reporter(request, chromium.scripting),
        list(_SPLIT),
    )
    # most of the rows put the key in the DOM text; a row whose parse hides it from
    # a reader (a comment between) shows none, and is not checked
    assert checked >= 8, checked
    assert not missed, missed


@_NEEDS_BROWSER
@pytest.mark.slow(reason="a real browser: seconds, not milliseconds")
@_BROWSER_TIMEOUT
def test_a_key_a_table_foster_parents_together_chromium_shows_is_found(
    chromium, request
):
    pages = list(FOSTER.values())
    checked, missed = _compare(
        pages,
        chromium.shown,
        _reporter(request, chromium.scripting),
        [f"foster: {name}" for name in FOSTER],
    )
    # most rows show the key whole in Chromium's DOM; one it reads differently is not checked
    assert checked >= len(pages) - 3, checked
    assert not missed, missed


@_NEEDS_BROWSER
@pytest.mark.slow(reason="a real browser: seconds, not milliseconds")
@_BROWSER_TIMEOUT
def test_a_key_a_dropped_or_a_tag_s_line_feed_joins_chromium_shows_is_found(
    chromium, request
):
    # runcove-0cn27.306: the line feed after `<pre>`, `<listing>` and `<textarea>`, a line
    # feed inside a tag, a CDATA section where Chromium reads a comment, a MathML template
    pages = list(JOIN_PAGES.values())
    checked, missed = _compare(
        pages,
        chromium.shown,
        _reporter(request, chromium.scripting),
        [f"join: {name}" for name in JOIN_PAGES],
    )
    # nearly every row shows the key whole in Chromium's DOM: a row where it does not is not
    # checked (a row the scan refuses is not a miss, but these are small and not refused). The
    # CDATA rows show it whole only where the browser reads a bogus comment (older builds do,
    # such as 1217; a build that reads a section shows `AKIAxIOS...`): the scan reads both ways
    # and finds the key under either (`test_scan_exact.py`), so whether they are checked is the
    # browser's, not the scan's, and this holds whichever way the CI browser reads them
    # so only the rows that are not CDATA ones are held to the old bound (four may be unchecked)
    cdata_checked, _ = _compare(list(CDATA_PAGES.values()), chromium.shown)
    assert checked - cdata_checked >= len(pages) - len(CDATA_PAGES) - 4, checked
    assert not missed, missed
    assert not any(_outcome(page) is None for page in pages)


# ---- no browser needed: the same comparison, html5lib standing in ---------------------------


def test_the_comparison_over_the_corpus_with_html5lib_standing_in():
    checked, missed = _compare(
        [p for b in _batches(1500, 300) for p in b], _html5lib_shown
    )
    assert checked > 50, checked
    assert not missed, (len(missed), missed[:5])


def test_the_split_rows_show_their_key_to_html5lib_and_are_found_or_refused():
    checked, missed = _compare(_SPLIT.values(), _html5lib_shown)
    assert checked >= 8, checked
    assert not missed, missed


# stock html5lib puts text fostered in a template where no browser does (`htmltree` item 9): the
# template rows are shown by Chromium above, and by our own tree in test_scan_exact.py
@pytest.mark.parametrize(
    "page",
    [p for n, p in FOSTER.items() if "template" not in n],
    ids=[n for n in FOSTER if "template" not in n],
)
def test_the_foster_rows_show_their_key_to_html5lib_and_are_found(page):
    shown = _html5lib_shown(page)
    assert any(AWS in s or H1 + H2 in s for s in shown), shown
    found = _outcome(page)
    assert found is not None  # found, not refused: the rows are small
    assert not _missed(page, shown)


def test_the_comparison_reports_a_miss_when_the_scan_finds_nothing(monkeypatch):
    monkeypatch.setattr(scan, "_scan", lambda page, deadline: [])
    assert _missed("x", [f"a {AWS} b"]) == "aws_access_key_id"
    assert _missed("x", [f"a {H1}{H2} b"]) == "private_key_header"
    assert _missed("x", ["nothing here"]) is None


def test_a_refusal_is_not_a_miss(monkeypatch):
    def refuse(page, deadline):
        raise scan.ScanTooComplex

    monkeypatch.setattr(scan, "_scan", refuse)
    assert _missed("x", [AWS]) is None
