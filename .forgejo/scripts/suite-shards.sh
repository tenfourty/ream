#!/usr/bin/env bash
# suite-shards.sh -- how ci.yml's three suite jobs cut the tests that are not browser tests
# (runcove-5t3oj.208). One `suite` job ran five steps of all of them in turn (16-21 min on a quiet runner);
# now each KIND is a job of its own, with as many shards as its seconds need (run 1606, seconds of test work
# in all, setup and pytest start-up excluded): ~4 x 300 s of timing tests, ~4 x 310 + 4 x 245 s on Postgres,
# ~4 x 140 + 4 x 130 s on SQLite. Since 9 Dec 2026 (run 141459: 23.5 of 199 slot-minutes) the REAM_PLUGINS=none
# run is on SQLite only; Postgres runs the suite once.
#
#   kind      job        shards  work of a shard (est.)   what a shard runs
#   scaling   scaling    3       ~400 s                    the `scaling` tests, serial, dealt by seconds
#   postgres  postgres   3       ~450-600 s                the suite once
#   sqlite    sqlite     3       ~450 s                    the suite, then the suite with REAM_PLUGINS=none (no Postgres service)
#
#   suite-shards.sh run <kind> <i> [plain|core]   run shard i of that kind (`plain` is the default; `core` is
#                                  the core-bare run: REAM_PLUGINS=none, kind sqlite only)
#   suite-shards.sh check          every test is in exactly one shard of each kind (collects the suite twice, no
#                                  browser needed), and the three jobs' `matrix.shard` in ci.yml are 1..count
#   suite-shards.sh check-ci [<ci.yml>]   only the ci.yml half (no uv project, no pytest)
#
# To change a count, edit COUNT_<kind> here and the `shard` list of the job in ci.yml together; `check` fails if
# they differ. tests/conftest.py (`_select_shard`, `shard_of`) does the dealing from REAM_TEST_SHARD=i/n.
set -euo pipefail

COUNT_scaling=3
COUNT_postgres=3
COUNT_sqlite=3
KINDS="scaling postgres sqlite"

count_of() { local v="COUNT_$1"; [ "$1" = scaling ] || [ "$1" = postgres ] || [ "$1" = sqlite ] || return 1; echo "${!v}"; }

# matrix_list <ci.yml> <job> <key> <str|int> <expected...>: the job's `strategy.matrix.<key>` list must be exactly
# the expected values (any order, no duplicates, right type) and be the matrix's only key. Same as
# browser-shards.sh; fails closed.
matrix_list() {
  local py
  if python3 -I -c 'import yaml' >/dev/null 2>&1; then
    py=(python3 -I)
  elif command -v uv >/dev/null 2>&1; then
    py=(uv run --no-project --quiet --with 'pyyaml==6.0.3' python -I)
  else
    echo "suite-shards: no PyYAML (python3 without yaml, and no uv) to read $1" >&2
    return 1
  fi
  # shellcheck disable=SC2016 # the single quotes hold Python, not shell
  "${py[@]}" -c '
import sys
import yaml

path, job, key, kind, *want = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    matrix = doc["jobs"][job]["strategy"]["matrix"]
    got = matrix[key]
except Exception as e:
    sys.exit(f"cannot read jobs.{job}.strategy.matrix.{key} of {path}: {type(e).__name__}: {e}")
if not isinstance(matrix, dict) or list(matrix) != [key]:
    sys.exit(f"jobs.{job}.strategy.matrix must hold only `{key}` (it holds {list(matrix)!r})")
want_type = int if kind == "int" else str
if not isinstance(got, list) or any(type(v) is not want_type for v in got):
    sys.exit(f"jobs.{job}.strategy.matrix.{key} must be a list of {kind} values, not {got!r}")
if len(set(got)) != len(got) or sorted(map(str, got)) != sorted(want):
    sys.exit(f"jobs.{job}.strategy.matrix.{key} is {got!r}; the script has {want!r}")
' "$@"
}

# check_ci [<ci.yml>]: each kind's job (named like the kind) has `matrix.shard` exactly 1..COUNT, and ci.yml has no
# `suite` job left over (its jobs would run the tests a second time, or none of them if it were dropped).
check_ci() {
  local ci="${1:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)/.forgejo/workflows/ci.yml}" k n
  for k in $KINDS; do
    n=$(count_of "$k")
    # shellcheck disable=SC2046 # one word per shard
    matrix_list "$ci" "$k" shard int $(seq 1 "$n") || {
      echo "suite-shards: ci.yml's $k matrix is not 1..$n (COUNT_$k)" >&2
      return 1
    }
    echo "suite-shards: ci.yml's $k job runs shards 1..$n"
  done
  if grep -qE '^  suite:' "$ci"; then
    echo "suite-shards: ci.yml still has a \`suite\` job" >&2
    return 1
  fi
}

# pytest_run <kind> <i> <plain|core>
run_shard() {
  local kind="$1" i="$2" variant="${3:-plain}" n
  n=$(count_of "$kind") || { echo "suite-shards: no kind '$kind' ($KINDS)" >&2; return 2; }
  case "$i" in ''|*[!0-9]*) echo "suite-shards: no shard '$i' (1..$n)" >&2; return 2 ;; esac
  { [ "$i" -ge 1 ] && [ "$i" -le "$n" ]; } || { echo "suite-shards: no shard '$i' (1..$n)" >&2; return 2; }
  export REAM_TEST_SHARD="$i/$n"
  case "$kind:$variant" in
    scaling:plain)
      # The timing comparisons, serially: they skip under xdist (other workers share the 2 CPUs and make the 8x
      # page look slower than it is). Dealt out by seconds, longest first (ITEM_SECONDS, FILE_SECONDS in conftest).
      export REAM_TEST_SHARD_BY=time REAM_TEST_SHARD_MARK=scaling
      exec uv run pytest -q -n0 -m scaling -rs -p no:cacheprovider --durations=30 ;;
    postgres:plain) ;;
    sqlite:plain) export REAM_TEST_DB=sqlite ;;
    sqlite:core) export REAM_TEST_DB=sqlite REAM_PLUGINS=none ;;
    *) echo "suite-shards: '$variant' is not a run of kind '$kind'" >&2; return 2 ;;
  esac
  # -n auto capped at 2: the slot has 2 CPUs and ~1 GiB (see ci.yml).
  exec uv run pytest -q -n auto --maxprocesses 2 -p no:cacheprovider --durations=30
}

# The collected test ids, one a line. Fails closed: pytest's own exit status must be 0 (a collection error, a bad
# marker or a crash is non-zero, and the ids it still printed are not the suite); an empty list is `check`'s to refuse.
collect() {
  local out rc=0
  out=$(uv run pytest --collect-only -q -p no:cacheprovider "$@" 2>&1) || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "suite-shards: pytest --collect-only $* exited $rc; its last lines:" >&2
    printf '%s\n' "$out" | tail -n 15 >&2
    return 1
  fi
  printf '%s\n' "$out" | grep '::' || true
}

check() {
  check_ci || return 1
  local d; d=$(mktemp -d); trap 'rm -rf "$d"' RETURN
  collect >"$d/all" || return 1
  collect -m scaling >"$d/scaling" || return 1
  [ -s "$d/all" ] && [ -s "$d/scaling" ] || { echo "suite-shards: collected nothing" >&2; return 1; }
  # The shards are dealt by conftest's own function, on the ids collected here: every id in exactly one shard
  # of each kind (scaling: of the scaling tests, by seconds; the others: of all tests).
  uv run python - "$d/all" "$d/scaling" "$COUNT_scaling" "$COUNT_postgres" "$COUNT_sqlite" <<'PY'
import sys
from collections import Counter

sys.path.insert(0, "tests")
from conftest import shard_of  # noqa: E402

allf, scalef, *counts = sys.argv[1:]
ids = {k: open(f).read().split("\n") for k, f in (("all", allf), ("scaling", scalef))}
ids = {k: [x for x in v if "::" in x] for k, v in ids.items()}
assert set(ids["scaling"]) <= set(ids["all"]), "a scaling test that is not in the suite"
bad = 0
for kind, pool, by, n in (
    ("scaling", ids["scaling"], "time", int(counts[0])),
    ("postgres", ids["all"], "item", int(counts[1])),
    ("sqlite", ids["all"], "item", int(counts[2])),
):
    seen = Counter()
    sizes = []
    for i in range(1, n + 1):
        mine = [t for t, k in zip(pool, shard_of(pool, i, n, by), strict=True) if k]
        seen.update(mine)
        sizes.append(len(mine))
    wrong = [t for t in pool if seen[t] != 1]
    print(f"suite-shards: {kind}: {len(pool)} tests over {n} shards {sizes}, "
          f"{len(wrong)} not in exactly one")
    bad += bool(wrong) or not pool
sys.exit(1 if bad else 0)
PY
}

case "${1:-}" in
  run) run_shard "${2:?kind}" "${3:?shard number}" "${4:-plain}" ;;
  check-ci) check_ci "${2:-}" && echo "suite-shards: ci.yml matches the script" ;;
  check) REAM_BROWSER=/nonexistent/browser check ;;
  *) echo "usage: suite-shards.sh run <kind> <n> [plain|core] | check | check-ci [<ci.yml>]" >&2; exit 2 ;;
esac
