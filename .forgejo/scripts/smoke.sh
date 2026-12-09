#!/usr/bin/env bash
# smoke.sh -- the smoke set of ci.yml's `smoke` job, the part of the `fast-gate` that tests code
# (runcove-5t3oj.208; docs/decisions.md, "Small fixes land on main directly; main deploys after a fast gate").
# On a push to main, `core-lock` (the deploy) waits for lint, this set and the image build, not for the full suite.
#
#   smoke.sh run      run the set on SQLite (no Postgres service), one slot, REAM_BROWSER none
#   smoke.sh check    every file named below exists, once, and ci.yml's deploy job (`core-lock`) needs
#                     `fast-gate` and `image` and not `test`, and its `if:` holds no status function (always(),
#                     !cancelled(), failure(), success(), cancelled()) (needs PyYAML, or uv)
#   smoke.sh list     print the files, one a line
#
# The one list. Publish, the secret scan's reading and its call sites, API keys and `/me`, the gallery and its
# sign-in gate, the owner and settings guards, the production entrypoint. About 280 tests; no browser tests.
# Expected run: a few minutes on a 2-CPU slot (see the estimate in the commit that added this; re-measure
# on the first CI run and edit this comment).
set -euo pipefail

FILES=(
  tests/test_publish.py
  tests/test_scan_classifier.py
  tests/test_scan_call_sites.py
  tests/test_csp_scan.py
  tests/test_keys.py
  tests/test_whoami.py
  tests/test_gallery.py
  tests/test_gate_covers_every_route.py
  tests/test_serve.py
  tests/test_owner.py
  tests/test_settings.py
)

check() {
  local f n=0 seen=" "
  for f in "${FILES[@]}"; do
    [ -f "$f" ] || { echo "smoke: $f does not exist" >&2; return 1; }
    case "$seen" in *" $f "*) echo "smoke: $f is listed twice" >&2; return 1 ;; esac
    seen="$seen$f "
    n=$((n + 1))
  done
  [ "$n" -gt 0 ] || { echo "smoke: empty list" >&2; return 1; }
  local py ci="${1:-.forgejo/workflows/ci.yml}"
  if python3 -I -c 'import yaml' >/dev/null 2>&1; then
    py=(python3 -I)
  elif command -v uv >/dev/null 2>&1; then
    py=(uv run --no-project --quiet --with 'pyyaml==6.0.3' python -I)
  else
    echo "smoke: no PyYAML (python3 without yaml, and no uv) to read $ci" >&2
    return 1
  fi
  "${py[@]}" - "$ci" <<'PY'
import sys

import yaml

jobs = yaml.safe_load(open(sys.argv[1]))["jobs"]
need = lambda j: set([jobs[j]["needs"]] if isinstance(jobs[j]["needs"], str) else jobs[j]["needs"])
got = need("core-lock")
assert got == {"fast-gate", "image"}, f"core-lock needs {sorted(got)}, expected fast-gate and image"
assert {"lint", "smoke"} <= need("fast-gate"), "fast-gate must need lint and smoke"
import re

cond = str(jobs["core-lock"].get("if", ""))
bad = re.findall(r"\b(always|cancelled|failure|success)\s*\(", cond, re.I)
assert not bad, f"core-lock's if: holds a status function {bad}: it would run past a red fast-gate"
assert {"lint", "smoke"} & need("test") == {"lint"}, "test (the full gate) must not wait for smoke"
print("smoke: core-lock needs fast-gate and image; fast-gate needs lint and smoke")
PY
  echo "smoke: $n files exist"
}

case "${1:-}" in
  run)
    export REAM_TEST_DB=sqlite REAM_BROWSER=/nonexistent/browser
    exec uv run pytest -q -n auto --maxprocesses 2 -p no:cacheprovider --durations=30 "${FILES[@]}" ;;
  check) check "${2:-}" ;;
  list) printf '%s\n' "${FILES[@]}" ;;
  *) echo "usage: smoke.sh run | check [<ci.yml>] | list" >&2; exit 2 ;;
esac
