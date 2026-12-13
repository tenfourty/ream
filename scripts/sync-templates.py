#!/usr/bin/env python3
"""Keep every template's shared floor, and its link to the shared stylesheet, in step.

A template LINKS the pinned shared stylesheet (`<link rel="stylesheet" href="{{shared_css_href}}">`,
before its own `<style>`), and keeps inline only a small FLOOR: the design tokens (light and dark)
and the base rules (`*`, `html`, `body`), so the page is readable if the link fails (opened as a
local file, say). The floor is the region of `_shared.css` between its `floor: begin` and
`floor: end` comment lines; this script writes it into the region each template marks off:

    /* ==== shared: begin ... ==== */
    ...
    /* ==== shared: end ==== */

`_shared.css` itself is half generated: the token values the gallery and the pages share are
written into its two `design tokens` spans from `src/ream/design.py` (one set of standard
values), so this script writes those first, then splices the result. Run it after editing
`design.py` or `_shared.css`, or after adding a template. Then run
`pytest tests/test_templates.py`, which fails if any checked-in file has drifted
from what this script would write — so a template edited by hand and not synced
is caught, not shipped.

A deployment that keeps filled-in copies of the templates (a skill directory with
its own words in) makes them from these canonical files with its own script; none
is kept here.

It then archives the current `_shared.css` as `templates/_shared/<digest>.css` (`ream.sharedcss`),
the address a page links to keep this look; older archive files are never deleted, because published
pages link them.

`--check` writes nothing and exits 1 if anything is out of date (a missing or different archive
file for the current version included).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BEGIN = "/* ==== shared: begin — do not edit here; edit _shared.css and re-sync ==== */"
END = "/* ==== shared: end ==== */"

REPO = Path(__file__).resolve().parent.parent
CANON = REPO / "src" / "ream" / "templates"
VERSIONS = CANON / "_shared"
sys.path.insert(0, str(REPO / "src"))

from ream import design, sharedcss


def templates() -> list[Path]:
    found = sorted(p for p in CANON.glob("*.html"))
    if not found:
        raise SystemExit(f"no templates found in {CANON} — refusing to sync nothing")
    return found


def splice(text: str, shared: str, where: Path) -> str:
    """Return `text` with the region between the sentinels replaced by `shared`, and the link
    to the shared sheet present once (inserted before the first `<style>` when missing).

    Both sentinels must be present and in order. A file that has lost one fails
    loudly here rather than being silently written with an empty shared block —
    which would pass a naive "are they all identical?" check on every file at
    once.
    """
    start = text.find(BEGIN)
    end = text.find(END)
    if start < 0:
        raise SystemExit(f"{where}: missing the shared-begin sentinel")
    if end < 0:
        raise SystemExit(f"{where}: missing the shared-end sentinel")
    if end < start:
        raise SystemExit(f"{where}: shared-end comes before shared-begin")
    head = text[: start + len(BEGIN)]
    tail = text[end:]
    out = f"{head}\n{shared.rstrip(chr(10))}\n{tail}"
    if out.count(sharedcss.LINK_TAG) == 0:
        if out.count("<style>") != 1:
            raise SystemExit(
                f"{where}: needs exactly one <style> to put the link before"
            )
        out = out.replace("<style>", sharedcss.LINK_TAG + "\n<style>", 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--check", action="store_true", help="write nothing; exit 1 if stale"
    )
    args = ap.parse_args()

    current_shared = (CANON / "_shared.css").read_text(encoding="utf-8")
    shared = design.sync_shared_css(current_shared)
    try:
        floor = sharedcss.floor(shared)
    except ValueError as exc:
        raise SystemExit(f"src/ream/templates/_shared.css: {exc}") from None
    stale: list[str] = []
    written = 0
    if shared != current_shared:
        if args.check:
            stale.append(
                "src/ream/templates/_shared.css: design tokens differ from design.py"
            )
        else:
            (CANON / "_shared.css").write_text(shared, encoding="utf-8")
            written += 1

    for path in templates():
        current = path.read_text(encoding="utf-8")
        wanted = splice(current, floor, path)
        if current != wanted:
            if args.check:
                stale.append(
                    f"{path.relative_to(REPO)}: floor or link differs from _shared.css"
                )
            else:
                path.write_text(wanted, encoding="utf-8")
                written += 1

    # The archive of the current look, a byte copy under its own digest. `shared` is the text
    # as it stands after the write above (or as it would stand, with --check).
    wanted_bytes = shared.encode("utf-8")
    archive = VERSIONS / f"{sharedcss.digest(shared)}.css"
    have = archive.read_bytes() if archive.exists() else None
    if have != wanted_bytes:
        if args.check:
            stale.append(
                f"src/ream/templates/_shared/{archive.name}: "
                + ("missing" if have is None else "differs from _shared.css")
            )
        else:
            VERSIONS.mkdir(exist_ok=True)
            archive.write_bytes(wanted_bytes)
            written += 1

    if args.check:
        for line in stale:
            print(line, file=sys.stderr)
        print(
            f"checked {len(templates())} templates, {len(stale)} stale", file=sys.stderr
        )
        return 1 if stale else 0

    print(f"synced {len(templates())} templates, wrote {written} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
