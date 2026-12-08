#!/usr/bin/env bash
# browser-shards.sh -- which browser tests each shard of ci.yml's `browser` job runs
# (runcove-5t3oj.208). One serial run took 46 min on a 2-CPU slot, 27 of them in
# tests/test_scan_chromium.py (ten batch tests of ~2.4 min each) and 11 in test_shots_offline.py;
# the shards below put about a third of that work on each of three slots.
#
#   browser-shards.sh run <1..3>   run that shard (pytest, serially; the job sets REAM_REQUIRE_BROWSER)
#   browser-shards.sh check        collect every shard and the whole list: each browser test must be in
#                                  exactly one shard (collecting needs no browser)
#
# To change the number of shards, edit SHARDS, `shard_args` and the `shard` list of the job in ci.yml together.
set -euo pipefail

ALL=(tests/test_panel_browser.py tests/test_menus_browser.py tests/test_shim_marks.py
  tests/test_thumbs.py tests/test_thumbnail_wall.py tests/test_render_findings_browser.py
  tests/test_renderd.py tests/test_shots.py tests/test_shots_offline.py
  tests/test_render_workers_held.py tests/test_canvas_html.py
  tests/test_browser_session_cookie.py tests/test_scan_chromium.py)
SHARDS=3
BATCH='tests/test_scan_chromium.py::test_what_chromium_shows_is_found_or_the_page_refused'

# One list per shard, printed one argument per line. Measured on run 1596 (8 Dec 2026), minutes:
# scan_chromium 2.4 per batch x 10 + 3.8 for its other tests, shots_offline 10.6, workers_held 3.4,
# panel 1.8, the rest under 1 each.
shard_args() {
  case "$1" in
    1) printf '%s\n' tests/test_shots_offline.py tests/test_render_workers_held.py \
         tests/test_browser_session_cookie.py ;;
    2) printf '%s\n' "${BATCH}[scripting-on-0]" "${BATCH}[scripting-on-1]" "${BATCH}[scripting-on-2]" \
         "${BATCH}[scripting-on-3]" "${BATCH}[scripting-on-4]" \
         tests/test_panel_browser.py tests/test_menus_browser.py tests/test_shim_marks.py \
         tests/test_thumbs.py tests/test_thumbnail_wall.py tests/test_render_findings_browser.py \
         tests/test_renderd.py tests/test_shots.py tests/test_canvas_html.py ;;
    3) printf '%s\n' tests/test_scan_chromium.py \
         --deselect "${BATCH}[scripting-on-0]" --deselect "${BATCH}[scripting-on-1]" \
         --deselect "${BATCH}[scripting-on-2]" --deselect "${BATCH}[scripting-on-3]" \
         --deselect "${BATCH}[scripting-on-4]" ;;
    *) echo "browser-shards: no shard '$1' (1..$SHARDS)" >&2; return 2 ;;
  esac
}

collect() { uv run pytest --collect-only -q -p no:cacheprovider "$@" 2>&1 | grep '::' || true; }

case "${1:-}" in
  run)
    n="${2:?shard number}"
    case "$n" in [1-9]*) [ "$n" -le "$SHARDS" ] 2>/dev/null || { echo "browser-shards: no shard '$n' (1..$SHARDS)" >&2; exit 2; } ;;
      *) echo "browser-shards: no shard '$n' (1..$SHARDS)" >&2; exit 2 ;; esac
    args=()
    while IFS= read -r line; do args+=("$line"); done < <(shard_args "$n")
    [ "${#args[@]}" -gt 0 ] || { echo "browser-shards: shard $n has no tests" >&2; exit 2; }
    exec uv run pytest -v -n0 -p no:cacheprovider --durations=30 --timeout=120 --timeout-method=thread "${args[@]}"
    ;;
  check)
    want=$(collect "${ALL[@]}" | sort)
    [ -n "$want" ] || { echo "browser-shards: collected nothing" >&2; exit 1; }
    got=""
    for i in $(seq 1 "$SHARDS"); do
      mapfile -t args < <(shard_args "$i")
      part=$(collect "${args[@]}")
      echo "browser-shards: shard $i collects $(echo "$part" | grep -c .) tests"
      got+="$part"$'\n'
    done
    got=$(printf '%s' "$got" | grep . | sort)
    if [ "$got" != "$want" ]; then
      echo "browser-shards: the shards are not a partition of the browser tests:" >&2
      diff <(echo "$want") <(echo "$got") | head -20 >&2
      exit 1
    fi
    echo "browser-shards: $(echo "$want" | grep -c .) tests, each in exactly one of $SHARDS shards"
    ;;
  *) echo "usage: browser-shards.sh run <n> | check" >&2; exit 2 ;;
esac
