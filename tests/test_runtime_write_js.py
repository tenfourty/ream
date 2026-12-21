"""Live pages slice 3, step 5: the runtime shim's write side, run in node against a fake fetch,
parent window and DOM (`tests/js/runtime_write.test.mjs`); written from `content.RUNTIME_JS`,
never from a copy. Skipped where node is absent."""

import shutil
import subprocess
from pathlib import Path

import pytest

from ream.content import RUNTIME_JS

_HARNESS = Path(__file__).parent / "js" / "runtime_write.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node runtime here")
def test_the_runtime_write_queue_view_and_errors_when_actually_run(tmp_path):
    script = tmp_path / "runtime.js"
    script.write_text(RUNTIME_JS)
    result = subprocess.run(  # noqa: S603
        [shutil.which("node"), str(_HARNESS), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
    passed = int(result.stdout.rsplit("\n", 2)[-2].split(" passed")[0].strip())
    assert passed >= 44, result.stdout
