#!/usr/bin/env bash
# scripts/guards/run-selftests.sh — run every guard's own selftest, plus the
# whole-tree scans and the lefthook dispatch regression.
#
# A guard that lives only in the clone that installed it is not a guard for an
# agent on another machine, so this runs in CI too (ij8.76). One difference
# there: CI has no lefthook, so it is invoked with --no-lefthook, which prints
# a loud NOT PROVEN line instead of silently passing. Pinning a lefthook
# binary in CI would close that, and is the one piece of this port left open.
#
# CI splits the work over three parallel jobs (ci.yml `lint`, runcove-5t3oj.208) because the two slowest
# selftests (ggshield-gate ~4.7 min, workflow-runner-guard ~2.5 min) dominated one serial job:
#   --part ggshield       only the ggshield-gate selftest
#   --part runner-guard   only the workflow-runner-guard selftest
#   --part rest           every other check (the other selftests, the whole-tree scans, the notes)
#   --part all            everything (the default, and what sec.yml runs)
# Every check is in exactly one of the first three: `--check-parts` proves it (and CI runs it), so a
# check added later cannot be left out of every job. `--list` prints the labels a run would run.
#
# `--check-parts` also reads ci.yml: the `lint` job's `matrix.part` list must be exactly these three parts, so a
# part added here and not there (or the reverse) fails instead of silently never running.
#
# Usage: scripts/guards/run-selftests.sh [--no-lefthook] [--part all|ggshield|runner-guard|rest] [--list]
#        scripts/guards/run-selftests.sh --check-parts [--ci-file <ci.yml>]
set -uo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." >/dev/null 2>&1 && pwd)
cd "$ROOT" || exit 1

SKIP_LEFTHOOK=0
PART=all
LIST=0
CHECK_PARTS=0
PARTS="ggshield runner-guard rest"
CI_FILE=".forgejo/workflows/ci.yml"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-lefthook) SKIP_LEFTHOOK=1 ;;
    --list) LIST=1 ;;
    --check-parts) CHECK_PARTS=1 ;;
    --ci-file)
      shift
      CI_FILE="${1:?--ci-file wants a path}"
      ;;
    --part)
      shift
      PART="${1:-}"
      case "$PART" in all | ggshield | runner-guard | rest) ;; *)
        echo "run-selftests: --part wants all, ggshield, runner-guard or rest, not '$PART'" >&2
        exit 2
        ;;
      esac
      ;;
    *) echo "run-selftests: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done

# matrix_list <ci.yml> <job> <key> <str|int> <expected...>: the job's `strategy.matrix.<key>` list must be exactly
# the expected values (any order, no duplicates, right type) and be the matrix's only key (an `include` or
# `exclude` would change the legs). Parsed with PyYAML as workflow-runner-guard.sh does (python3 if it has
# it, else uv with the same pinned pyyaml). Fails closed: a missing file, job, key or parser is a failure.
matrix_list() {
  local py
  if python3 -I -c 'import yaml' >/dev/null 2>&1; then
    py=(python3 -I)
  elif command -v uv >/dev/null 2>&1; then
    py=(uv run --no-project --quiet --with 'pyyaml==6.0.3' python -I)
  else
    echo "run-selftests: no PyYAML (python3 without yaml, and no uv) to read $1" >&2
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

if [ "$CHECK_PARTS" -eq 1 ]; then
  # The labels of `all` must be the labels of the three parts together, each in exactly one.
  all=$("$0" --no-lefthook --list | grep '^check: ' | sort)
  parts=$(for p in $PARTS; do "$0" --no-lefthook --part "$p" --list; done | grep '^check: ' | sort)
  n=$(printf '%s\n' "$all" | grep -c .)
  if [ "$n" -lt 10 ] || [ "$all" != "$parts" ]; then
    echo "✖ run-selftests parts are not a partition of the checks ($n in all):" >&2
    diff <(printf '%s\n' "$all") <(printf '%s\n' "$parts") >&2
    exit 1
  fi
  # shellcheck disable=SC2086 # PARTS is a list of words
  matrix_list "$CI_FILE" lint part str $PARTS || {
    echo "✖ run-selftests: ci.yml's lint matrix is not the script's parts ($PARTS)" >&2
    exit 1
  }
  echo "✔ run-selftests: $n checks, each in exactly one of ${PARTS// /, }; ci.yml's lint matrix runs exactly those parts"
  exit 0
fi

# in_part <part>: does this run include the checks of that part?
in_part() { [ "$PART" = all ] || [ "$PART" = "$1" ]; }

fails=0
ran=0
run() { # run <label> <command...>   (the part of a check is the group it sits in, below)
  local label="$1"; shift
  if [ "$LIST" -eq 1 ]; then
    printf 'check: %s\n' "$label"
    return 0
  fi
  ran=$((ran + 1))
  local out rc
  out=$("$@" 2>&1); rc=$?
  if [ "$rc" -eq 0 ]; then
    printf '✔ %s\n' "$label"
  else
    printf '✖ %s (rc=%s)\n' "$label" "$rc"
    printf '%s\n' "$out" | sed 's/^/    /'
    fails=$((fails + 1))
  fi
}

if [ "$LIST" -eq 0 ]; then echo "== guard selftests (part: $PART) =="; fi
if in_part rest; then
run "amend-guard --selftest"            scripts/guards/amend-guard.sh --selftest
run "push-count-guard --selftest"       scripts/guards/push-count-guard.sh --selftest
run "sec-branch-guard --selftest"       scripts/guards/sec-branch-guard.sh --selftest
run "commit-msg-guard --selftest"       scripts/guards/commit-msg-guard.sh --selftest
run "secret-on-cmdline-guard --selftest" scripts/guards/secret-on-cmdline-guard.sh --selftest
fi
if in_part ggshield; then
run "ggshield-gate --selftest"          scripts/guards/ggshield-gate.sh --selftest
fi
if in_part rest; then
run "no-environ-guard --selftest"       scripts/guards/no-environ-guard.sh --selftest
run "ci-image-pins-check --selftest"    scripts/guards/ci-image-pins-check.sh --selftest
run "ci-image-digest-check --selftest"  python3 -I scripts/guards/ci-image-digest-check.py --selftest
fi
if in_part runner-guard; then
run "workflow-runner-guard --selftest"  scripts/guards/workflow-runner-guard.sh --selftest
fi

if in_part rest; then
if [ "$LIST" -eq 0 ]; then echo; echo "== whole-tree scans (the pre-commit hook only ever sees a staged diff) =="; fi
run "secret-on-cmdline-guard --tree"    scripts/guards/secret-on-cmdline-guard.sh --tree
run "no-environ-guard --tree"           scripts/guards/no-environ-guard.sh --tree
run "workflow-runner-guard (.forgejo + .github workflows)" scripts/guards/workflow-runner-guard.sh
run "ci-image-pins-check (Dockerfile.ci vs the guard)" scripts/guards/ci-image-pins-check.sh
run "ci-image-digest-check (ci.yml pins one CI image, sec.yml none)" python3 -I scripts/guards/ci-image-digest-check.py

if [ "$LIST" -eq 0 ]; then echo; echo "== lefthook dispatch =="; fi
if [ "$SKIP_LEFTHOOK" -eq 1 ]; then
  if [ "$LIST" -eq 0 ]; then
    echo "! prepush-hooks-fire NOT RUN (--no-lefthook): whether lefthook actually"
    echo "  dispatches the pre-push guards is UNPROVEN in this environment."
  fi
else
  run "prepush-hooks-fire"              scripts/tests/prepush-hooks-fire.sh
fi

if [ "$LIST" -eq 0 ]; then
  echo
  echo "== this clone =="
  if [ -f .git/hooks/pre-commit ] && grep -q lefthook .git/hooks/pre-commit 2>/dev/null; then
    echo "✔ lefthook hooks are installed here"
  else
    echo "! lefthook hooks are NOT installed in this clone — run: lefthook install"
  fi
fi
fi

[ "$LIST" -eq 1 ] && exit 0
echo
# A part that ran nothing would read as green: refuse it.
if [ "$ran" -eq 0 ]; then
  echo "✖ no check ran (part: $PART)"
  exit 1
fi
if [ "$fails" -eq 0 ]; then
  echo "all guard selftests passed ($ran checks, part: $PART)"
  exit 0
fi
echo "$fails guard check(s) FAILED"
exit 1
