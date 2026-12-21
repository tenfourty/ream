"""Execute the link host's script (`linkview.LINK_JS`, served at `/l.js`) in node against a fake
`location`, `history`, `sessionStorage` and fetch (`tests/js/link.test.mjs`): the token's life
across reloads, and the reframe counter. Skipped where node is absent."""

import shutil
import subprocess
from pathlib import Path

import pytest

from ream.linkview import LINK_JS

_HARNESS = Path(__file__).parent / "js" / "link.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_link_script_keeps_and_forgets_its_token_when_actually_run(tmp_path):
    node = shutil.which("node")
    script = tmp_path / "l.js"
    script.write_text(LINK_JS)
    result = subprocess.run(  # noqa: S603
        [node, str(_HARNESS), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 16, result.stdout
