"""ci-image-digest-check.py -- ci.yml pins the CI job image (ream-ci) by digest, one digest.

Stdlib only. Every `image:` line of ci.yml that names ream-ci must be
`git.tenfourty.site/ream-ci/ream-ci@sha256:<64 hex>`, all the same digest and not all zeros, and there must
be at least one. ci.yml may not hold an old `runcove/ream-ci` reference.
Usage: python3 -I scripts/guards/ci-image-digest-check.py [--selftest]
Exit: 0 ok, 1 refused, 2 selftest failed.
"""

import re
import sys
from pathlib import Path

CI = ".forgejo/workflows/ci.yml"
IMAGE = re.compile(r"^\s*image:\s*(\S*ream-ci\S*)\s*$", re.MULTILINE)
PINNED = re.compile(r"^git\.tenfourty\.site/ream-ci/ream-ci@sha256:([0-9a-f]{64})$")
OLD = re.compile(r"runcove/ream-ci")


def problems(ci_text):
    """Returns a list of refusal messages for the text of ci.yml."""
    bad, digests = [], set()
    refs = IMAGE.findall(ci_text)
    if not refs:
        bad.append("ci.yml: no ream-ci image pinned")
    for ref in refs:
        m = PINNED.match(ref)
        if m and set(m.group(1)) == {"0"}:
            bad.append("ci.yml: the CI image digest is all zeros")
        elif m:
            digests.add(m.group(1))
        else:
            bad.append(
                f"ci.yml: image {ref!r} is not git.tenfourty.site/ream-ci/ream-ci@sha256:<64 hex>"
            )
    if len(digests) > 1:
        bad.append(f"ci.yml pins {len(digests)} different digests: {sorted(digests)}")
    if OLD.search(ci_text):
        bad.append(f"{CI}: an old runcove/ream-ci reference")
    return bad


def selftest():
    d = "a" * 64
    ok = f"jobs:\n  a:\n    container:\n      image: git.tenfourty.site/ream-ci/ream-ci@sha256:{d}\n"
    two = ok + ok.replace("a:", "b:")
    cases = [
        ("agreeing", ok, True),
        ("two jobs, one digest", two, True),
        ("a tag, not a digest", ok.replace("@sha256:" + d, ":ci-abc"), False),
        ("all zeros", ok.replace(d, "0" * 64), False),
        ("a short digest", ok.replace(d, "a" * 63), False),
        (
            "different digests",
            ok + ok.replace(d, "b" * 64).replace("a:", "b:"),
            False,
        ),
        ("ci.yml with no pin", "jobs: {}\n", False),
        ("the old path", ok.replace("ream-ci/ream-ci", "runcove/ream-ci"), False),
    ]
    for label, ci_text, want in cases:
        if (not problems(ci_text)) != want:
            print(f"selftest FAIL: {label}")
            return 2
    print("ci-image-digest-check selftest ok")
    return 0


def main():
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    root = Path(__file__).resolve().parents[2]
    bad = problems((root / CI).read_text())
    for b in bad:
        print("ci-image-digest-check:", b, file=sys.stderr)
    if not bad:
        print("ci-image-digest-check: ci.yml pins one ream-ci digest")
    return 1 if bad else 0


sys.exit(main())
