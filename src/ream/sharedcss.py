"""Versioned addresses for the shared stylesheet (stdlib only).

`/_shared.css` is always the latest look. A page that wants to keep the look it was made with
links `/_shared.<digest>.css` instead, where the digest is the first 16 hex characters of the
sha256 of the RAW file text (`templates/_shared.css` as it is on disk, before the deployment's
words and theme are added, so the address does not depend on any setting).

Every version that was ever current is archived byte for byte as `templates/_shared/<digest>.css`
(written by `scripts/sync-templates.py`, never deleted: published pages link those addresses
for good). The archive ships in the wheel next to `_shared.css`.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
CURRENT_FILE = TEMPLATES_DIR / "_shared.css"
VERSIONS_DIR = TEMPLATES_DIR / "_shared"

_DIGEST = re.compile(r"[0-9a-f]{16}")


def digest(raw: str) -> str:
    """The version name of a stylesheet's raw text: 16 hex of its sha256."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _current_text() -> str:
    return CURRENT_FILE.read_text(encoding="utf-8")


def current() -> str:
    """The digest of the current `_shared.css`."""
    return digest(_current_text())


def href() -> str:
    """The versioned address of the current stylesheet."""
    return f"/_shared.{current()}.css"


def raw_for(d: str) -> str | None:
    """The raw text of version `d`: the archived file, or the current file's when `d` is the
    current digest; None for anything else. `d` is checked to be exactly 16 lowercase hex
    before the filesystem is touched, so a path-like value never reaches it."""
    if not isinstance(d, str) or _DIGEST.fullmatch(d) is None:
        return None
    text = _current_text()
    if digest(text) == d:
        return text
    try:
        found = (VERSIONS_DIR / f"{d}.css").read_text(encoding="utf-8")
    except OSError:
        return None
    # An archive file is trusted only if its name is its own digest.
    return found if digest(found) == d else None
