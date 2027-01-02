"""Execute the gallery's browser script, rather than asserting on its text.

The script is served to a browser and never runs under pytest, so every other
test of it can only assert that certain bytes appear in the response. That
catches a missing line and nothing else: it cannot tell an origin check that
runs from one that is written down, nor `!==` from `===`. This runs the real
script in node against a small fake DOM and asserts on what it does to that
DOM -- the frame it sizes, the element it moves, the message it refuses.

Skipped, not failed, where node is absent: it is a real gap in that
environment, but a missing runtime is not a defect in this app.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from ream.gallery import _GALLERY_JS, _INBOX_JS, _MENUS_JS

_HARNESS = Path(__file__).parent / "js" / "viewer.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_gallery_script_behaves_when_actually_run(tmp_path):
    node = shutil.which("node")
    # Written from the module the app serves, never from a checked-in copy: a
    # copy is a second source of truth that silently stops matching.
    script = tmp_path / "gallery.js"
    script.write_text(_GALLERY_JS)
    menus = tmp_path / "menus.js"
    menus.write_text(_MENUS_JS)
    # Resolved absolute path, and both arguments are paths this test just built
    # itself. `check` is deliberately off: a non-zero exit is the harness
    # reporting a real failure, and its stdout names WHICH case, which a
    # CalledProcessError would throw away.
    result = subprocess.run(  # noqa: S603
        [node, str(_HARNESS), str(script), str(menus)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # The count is asserted, not just the exit code: a harness that silently
    # stopped running its cases would still exit 0 with nothing to show.
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 96, result.stdout


_INBOX = Path(__file__).parent / "js" / "inbox.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_inbox_script_behaves_when_actually_run(tmp_path):
    """A press on an option or Send counts once the window has been in front for a moment."""
    script = tmp_path / "inbox.js"
    script.write_text(_INBOX_JS)
    result = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(_INBOX), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 26, result.stdout


_RENEW = Path(__file__).parent / "js" / "renew.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_a_spent_frame_pass_is_renewed_when_actually_run(tmp_path, monkeypatch):
    """homelab-ij8.101. A frame's pass works once; a reload re-requests it. The
    gallery must fetch a fresh one, only for its own frame, only onto the same
    origin, and never in a loop."""
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    node = shutil.which("node")
    script = tmp_path / "gallery.js"
    script.write_text(_GALLERY_JS)
    result = subprocess.run(  # noqa: S603
        [node, str(_RENEW), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 27, result.stdout


_CODEBOXES = Path(__file__).parent / "js" / "codeboxes.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_code_boxes_behave_when_actually_run(tmp_path):
    """One box per character: advance, backspace, paste, and a full code
    continues once -- Jeremy's ask of 23 Sep 2026, run rather than read."""
    from ream.gallery import _CONNECT_JS

    script = tmp_path / "connect.js"
    script.write_text(_CONNECT_JS)
    result = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(_CODEBOXES), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 19, result.stdout


_COMMENTSJS = Path(__file__).parent / "js" / "comments.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_comment_on_selection_button_behaves_when_actually_run(tmp_path):
    """homelab-ij8.18: select text, choose Comment/Remove this/Looks good
    (page review step 1, homelab-ij8.108), the right thing happens."""
    from ream.forms_ui import FORMS_JS
    from ream.gallery import _COMMENTS_JS

    script = tmp_path / "comments.js"
    script.write_text(_COMMENTS_JS)
    guard = tmp_path / "gallery.js"
    guard.write_text(_GALLERY_JS)
    forms = tmp_path / "forms.js"
    forms.write_text(FORMS_JS)
    result = subprocess.run(  # noqa: S603
        [
            shutil.which("node"),
            str(_COMMENTSJS),
            str(script),
            str(guard),
            str(forms),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 483, result.stdout


_LIVEJS = Path(__file__).parent / "js" / "live.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_live_comments_loop_renews_and_catches_up_when_actually_run(tmp_path):
    """9 Nov 2026: an agent's comments never reached an open page. What matters is
    that the one held read (`/live`, 1 Dec 2026) is renewed after an answer, a quiet
    hold and an error, and that a hidden tab aborts it, asks nothing, and asks once
    without waiting when shown. The "newer version" offer rides the same read: it
    offers and never reloads, and a 503 or a dropped read backs off instead of
    looping."""
    from ream.gallery import _LIVE_JS

    script = tmp_path / "live.js"
    script.write_text(_LIVE_JS)
    result = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(_LIVEJS), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 48, result.stdout


def test_the_frame_handshake_is_written_on_both_sides(monkeypatch):
    """The hello (runcove-5t3oj.192). gallery.js is deferred and served no-cache, so
    on a slow fetch every height report of the page arrives before its listener
    exists and the frame stays at 78vh. The script says hello once it listens (and
    on the frame's load); the page shim answers only the gallery's window.

    Text-level, so the two ends cannot drift apart unnoticed; what each does when
    run is in `viewer.test.mjs` and `shim.test.mjs`, and in a browser in
    `test_panel_browser.py`."""
    from ream.content import _viewer_report

    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    # Gallery half: posted to the content origin the listener checks, never "*",
    # after the listener is attached, and again on the frame's load.
    listener = _GALLERY_JS.index('window.addEventListener("message"')
    hello = _GALLERY_JS.index('{type:"artifact-hello",places:places()},contentOrigin)')
    assert listener < hello
    assert 'places()},"*"' not in _GALLERY_JS
    assert 'iframe.addEventListener("load",hello)' in _GALLERY_JS
    assert "event.origin!==contentOrigin" in _GALLERY_JS
    # Shim half: inside the message listener, after its origin check, and only for
    # the window that embeds the page; the answer is the usual `send`.
    shim = _viewer_report()
    origin_check = shim.index(
        'if(e.origin!=="https://artifacts.tenfourty.site")return;'
    )
    answer = shim.index('if(d&&d.type==="artifact-hello"){if(e.source===parent){')
    assert origin_check < answer
    assert shim.index('addEventListener("message"') < origin_check


_RELAY = Path(__file__).parent / "js" / "relay.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_write_relay_checks_its_frame_and_forwards_only_to_its_page(tmp_path):
    """Live pages slice 3: `artifact-db-write` is relayed to this page's own `/db/batch` for its
    own live frame alone, 32 at a time, and the answer goes back to that frame's origin."""
    script = tmp_path / "gallery.js"
    script.write_text(_GALLERY_JS)
    result = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(_RELAY), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 13, result.stdout
