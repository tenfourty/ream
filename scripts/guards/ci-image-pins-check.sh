#!/usr/bin/env bash
# ci-image-pins-check.sh -- Dockerfile.ci repeats the pinned uv of workflow-runner-guard.sh
# (UV_VERSION and the two sha256s); fail if the two disagree. `--selftest` proves it can fail.
# Exit: 0 agree, 1 differ or a pin missing, 2 selftest failed.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 3

pin() { # pin <file> <name> <sep>  -> the value, or empty
  sed -n "s/^\(ARG \)\{0,1\}$2$3\"\{0,1\}\([^\"]*\)\"\{0,1\}\$/\2/p" "$1" | head -n1
}

check() { # check <guard> <dockerfile>
  local n a b rc=0
  for n in UV_VERSION UV_SHA256_X86_64 UV_SHA256_AARCH64; do
    a=$(pin "$1" "$n" =); b=$(pin "$2" "$n" =)
    if [ -z "$a" ] || [ -z "$b" ]; then echo "ci-image-pins-check: $n missing in $1 or $2" >&2; rc=1
    elif [ "$a" != "$b" ]; then echo "ci-image-pins-check: $n differs between $1 and $2" >&2; rc=1; fi
  done
  return $rc
}

if [ "${1:-}" = "--selftest" ]; then
  t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
  check scripts/guards/workflow-runner-guard.sh Dockerfile.ci || { echo "selftest: the real pair must agree"; exit 2; }
  sed 's/^ARG UV_VERSION=.*/ARG UV_VERSION=0.0.1/' Dockerfile.ci >"$t/d"
  check scripts/guards/workflow-runner-guard.sh "$t/d" 2>/dev/null && { echo "selftest: a changed version passed"; exit 2; }
  grep -v '^ARG UV_SHA256_AARCH64' Dockerfile.ci >"$t/d"
  check scripts/guards/workflow-runner-guard.sh "$t/d" 2>/dev/null && { echo "selftest: a missing pin passed"; exit 2; }
  echo "ci-image-pins-check selftest ok"; exit 0
fi
check scripts/guards/workflow-runner-guard.sh Dockerfile.ci && echo "ci-image-pins-check: uv pins agree"
