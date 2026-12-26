#!/usr/bin/env bash
# Wait until a job's Postgres service takes connections: wait-postgres.sh HOST PORT SECONDS
# The one place for ci.yml's jobs that have such a service. The bound is wall-clock time and
# generous, because a service container on a busy host can need more than half a minute to start.
# --selftest: a port that opens late is waited for, and one that never opens fails in time.
set -euo pipefail

wait_for() {
  python3 -I - "$@" <<'PY'
import socket
import sys
import time

host, port, bound = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
start, last = time.monotonic(), "not tried"
while time.monotonic() - start < bound:
    try:
        socket.create_connection((host, port), timeout=1).close()
    except OSError as exc:
        last = str(exc)
        time.sleep(min(1, bound / 10))
    else:
        print(f"{host}:{port} is up after {time.monotonic() - start:.0f} s")
        sys.exit(0)
print(f"{host}:{port} never became reachable in {bound:.0f} s: {last}", file=sys.stderr)
sys.exit(1)
PY
}

selftest() {
  local port late
  port=$(python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  if wait_for 127.0.0.1 "$port" 1 2>/dev/null; then
    echo "FAIL: a closed port was called reachable" >&2
    return 1
  fi
  python3 -I -c 'import socket, sys, time
time.sleep(1)
s = socket.create_server(("127.0.0.1", int(sys.argv[1])))
s.settimeout(20)
s.accept()' "$port" &
  late=$!
  if ! wait_for 127.0.0.1 "$port" 20 >/dev/null; then
    echo "FAIL: a port that opened late was not waited for" >&2
    kill "$late" 2>/dev/null || true
    return 1
  fi
  wait "$late"
  echo "ok: wait-postgres.sh selftest"
}

if [ "${1:-}" = "--selftest" ]; then
  selftest
elif [ $# -eq 3 ]; then
  wait_for "$@"
else
  echo "usage: wait-postgres.sh HOST PORT SECONDS | --selftest" >&2
  exit 2
fi
