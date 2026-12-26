#!/usr/bin/env bash
# browser-shards.sh -- which browser tests each shard of ci.yml's `browser` job runs
# (runcove-5t3oj.208). One serial run took 46 min on a 2-CPU slot, 27 of them in
# tests/test_scan_chromium.py (ten batch tests of ~2.2 min each) and 11 in test_shots_offline.py;
# the shards below deal about 3,270 s of (loaded-runner) test work over seven slots, ~468 s each (a slot also
# spends ~2 min installing chromium and syncing).
#
#   browser-shards.sh run <1..7>   run that shard (pytest, serially; the job sets REAM_REQUIRE_BROWSER)
#   browser-shards.sh check        collect every shard and the whole list: each browser test must be in
#                                  exactly one shard (collecting needs no browser), and the `browser` job's
#                                  `matrix.shard` in ci.yml must be exactly 1..SHARDS
#   browser-shards.sh check-ci [<ci.yml>]   only the ci.yml half of `check` (needs no uv project, no pytest)
#
# To change the number of shards, edit SHARDS, `shard_args` and the `shard` list of the job in ci.yml together;
# `check` fails if they differ.
set -euo pipefail

ALL=(tests/test_panel_browser.py tests/test_menus_browser.py tests/test_shim_marks.py
  tests/test_thumbs.py tests/test_thumbnail_wall.py tests/test_render_findings_browser.py
  tests/test_renderd.py tests/test_shots.py tests/test_shots_offline.py
  tests/test_render_workers_held.py tests/test_canvas_html.py
  tests/test_browser_session_cookie.py tests/test_scan_chromium.py tests/test_changes_strip_browser.py
  tests/test_pdf_browser.py tests/test_renderd_pdf.py tests/test_runtime_browser.py
  tests/test_runtime_write_browser.py tests/test_link_live_browser.py
  tests/test_answer_browser.py tests/test_write_card_browser.py
  tests/test_edge_line_browser.py tests/test_comment_list_browser.py
  tests/test_reply_options_browser.py tests/test_reply_once_browser.py tests/test_hub_page_browser.py)
SHARDS=7

# Test items, so a file can be dealt across shards (a function id selects all its parameters; the check
# below fails if any item is in no shard or two, e.g. a test added to one of these files and named nowhere).
SC=tests/test_scan_chromium.py
BATCH="$SC::test_what_chromium_shows_is_found_or_the_page_refused"
LF="$SC::test_a_key_a_dropped_or_a_tag_s_line_feed_joins_chromium_shows_is_found"
SPLIT="$SC::test_a_key_split_across_each_tokenizing_context_chromium_shows_is_found_or_refused"
FOSTER="$SC::test_a_key_a_table_foster_parents_together_chromium_shows_is_found"
SO=tests/test_shots_offline.py

# One list per shard, printed one argument per line. Seconds are from the green runs 141459 (loaded runner;
# the dealing uses these) and 140754 (quieter, ~15% less overall; workers_held and panel ran 1.5-2x slower
# loaded), 8-9 Dec 2026. Shard totals were 320/520/617/445/464/466/443 s (loaded) before this dealing, with
# shard 3 the slowest. Only a shard's 30 slowest tests are timed, so the small items are ESTIMATES: each
# scan batch 152 (ten of them); line-feed 69 on / 72 off; split 76; foster 48; shots_offline
# reaches_nothing 237; its four stun tests 33 + 30 + ~48 + ~48; the other eight shots_offline functions
# 310 in all (probe 55, shows_with_the_block_off 100, not_drawn 70, framed ~35, the rest ~50);
# workers_held 295; panel 130; canvas 16; session cookie plus the five cheap scan tests ~176; renderd and
# shots ~66 (renderd_pdf ~3); menus, shim, thumbs, wall and findings ~98. Total ~3,270 s over seven shards, ~468 each.
#   1  workers_held, canvas, answer (~25), batch on-0                ~488
#   2  reaches_nothing, split, batch on-1                            ~465
#   3  batches on-2 on-3 on-4, write card (~25), edge line (~25)      ~506
#   4  batches off-0 off-1 off-2, comment list (~30)                 ~486
#   5  batches off-3 off-4, panel, stun offline                      ~467
#   6  session cookie, cheap scan, probe/shows/framed-shows, line-feed on, renderd, shots   ~486
#   7  not_drawn and the other shots_offline, line-feed off, menus..findings, foster, three stun   ~479
shard_args() {
  case "$1" in
    1) printf '%s\n' tests/test_render_workers_held.py tests/test_canvas_html.py tests/test_answer_browser.py \
         tests/test_hub_page_browser.py "${BATCH}[scripting-on-0]" ;;
    2) printf '%s\n' "$SO::test_a_page_reaches_nothing" "$SPLIT" "${BATCH}[scripting-on-1]" ;;
    3) printf '%s\n' "${BATCH}[scripting-on-2]" "${BATCH}[scripting-on-3]" "${BATCH}[scripting-on-4]" \
         tests/test_write_card_browser.py tests/test_edge_line_browser.py ;;
    4) printf '%s\n' "${BATCH}[scripting-off-0]" "${BATCH}[scripting-off-1]" "${BATCH}[scripting-off-2]" \
         tests/test_comment_list_browser.py tests/test_reply_options_browser.py \
         tests/test_reply_once_browser.py ;;
    5) printf '%s\n' "${BATCH}[scripting-off-3]" "${BATCH}[scripting-off-4]" tests/test_panel_browser.py \
         "$SO::test_the_offline_emulation_alone_stops_stun" ;;
    6) printf '%s\n' tests/test_browser_session_cookie.py \
         "$SC::test_a_refusal_is_not_a_miss" "$SC::test_the_comparison_over_the_corpus_with_html5lib_standing_in" \
         "$SC::test_the_comparison_reports_a_miss_when_the_scan_finds_nothing" \
         "$SC::test_the_foster_rows_show_their_key_to_html5lib_and_are_found" \
         "$SC::test_the_split_rows_show_their_key_to_html5lib_and_are_found_or_refused" \
         "$SO::test_the_probe_fires_with_the_block_off" "$SO::test_another_local_file_shows_with_the_block_off" \
         "$SO::test_a_framed_local_file_shows_with_the_block_off" "${LF}[scripting-on]" \
         tests/test_renderd.py tests/test_renderd_pdf.py tests/test_shots.py ;;
    7) printf '%s\n' "$SO::test_another_local_file_is_not_drawn" "$SO::test_a_framed_local_file_is_not_drawn" \
         "$SO::test_every_local_way_is_tried" "$SO::test_the_flags_are_in_every_run" \
         "$SO::test_a_render_runs_on_the_pipe_and_never_by_its_own_screenshot" "${LF}[scripting-off]" \
         tests/test_menus_browser.py tests/test_shim_marks.py tests/test_thumbs.py \
         tests/test_thumbnail_wall.py tests/test_render_findings_browser.py tests/test_changes_strip_browser.py tests/test_pdf_browser.py tests/test_runtime_browser.py tests/test_runtime_write_browser.py tests/test_link_live_browser.py "$FOSTER" \
         "$SO::test_the_spin_page_sends_stun_with_the_block_off" "$SO::test_stun_leaves_without_the_webrtc_flags" \
         "$SO::test_the_webrtc_flags_alone_stop_stun" ;;
    *) echo "browser-shards: no shard '$1' (1..$SHARDS)" >&2; return 2 ;;
  esac
}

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
    echo "browser-shards: no PyYAML (python3 without yaml, and no uv) to read $1" >&2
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

# check_ci [<ci.yml>]: the `browser` job's `matrix.shard` is exactly 1..SHARDS.
check_ci() {
  local ci="${1:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)/.forgejo/workflows/ci.yml}"
  # shellcheck disable=SC2046 # one word per shard
  matrix_list "$ci" browser shard int $(seq 1 "$SHARDS") || {
    echo "browser-shards: ci.yml's browser matrix is not 1..$SHARDS (SHARDS)" >&2
    return 1
  }
  echo "browser-shards: ci.yml's browser job runs shards 1..$SHARDS"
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
  check-ci) check_ci "${2:-}" ;;
  check)
    check_ci || exit 1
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
  *) echo "usage: browser-shards.sh run <n> | check | check-ci [<ci.yml>]" >&2; exit 2 ;;
esac
