#!/usr/bin/env bash
# browser-shards.sh -- which browser tests each shard of ci.yml's `browser` job runs
# (runcove-5t3oj.208). One serial run took 46 min on a 2-CPU slot, 27 of them in
# tests/test_scan_chromium.py (ten batch tests of ~2.2 min each) and 11 in test_shots_offline.py;
# the shards below deal about 2,750 s of test work over seven slots, ~390 s each (a slot also spends
# ~2 min installing chromium and syncing).
#
#   browser-shards.sh run <1..7>   run that shard (pytest, serially; the job sets REAM_REQUIRE_BROWSER)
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
SHARDS=7

# Test items, so a file can be dealt across shards (a function id selects all its parameters; the check
# below fails if any item is in no shard or two, e.g. a test added to one of these files and named nowhere).
SC=tests/test_scan_chromium.py
BATCH="$SC::test_what_chromium_shows_is_found_or_the_page_refused"
LF="$SC::test_a_key_a_dropped_or_a_tag_s_line_feed_joins_chromium_shows_is_found"
SPLIT="$SC::test_a_key_split_across_each_tokenizing_context_chromium_shows_is_found_or_refused"
FOSTER="$SC::test_a_key_a_table_foster_parents_together_chromium_shows_is_found"
SO=tests/test_shots_offline.py

# One list per shard, printed one argument per line. Seconds measured on run 1606 (8 Dec 2026), ESTIMATES
# for the split files (only the slowest 30 tests of a shard are timed): each scan batch 133 (ten of them);
# line-feed 62 off / 60 on, split 32 / 30, foster 22 / 19; the other scan tests ~2; shots_offline 684 in
# all (reaches_nothing, stun and spin ~295; the rest ~390), workers_held 211, panel 108, the other
# browser files under 60 each.
#   1  shots_offline, the rest                                     ~390
#   2  shots_offline reaches_nothing, stun, spin; split, foster    ~400
#   3  workers_held, panel, canvas, session cookie, scan cheap     ~385
#   4  batches on-0 on-1, line-feed on; renderd, shots             ~340-390
#   5  batches on-2 on-3, line-feed off; menus, shim, thumbs       ~330-390
#   6  batches on-4 off-0 off-1                                     ~400
#   7  batches off-2 off-3 off-4                                    ~400
shard_args() {
  case "$1" in
    1) printf '%s\n' "$SO::test_the_probe_fires_with_the_block_off" \
         "$SO::test_another_local_file_shows_with_the_block_off" "$SO::test_another_local_file_is_not_drawn" \
         "$SO::test_a_framed_local_file_shows_with_the_block_off" "$SO::test_a_framed_local_file_is_not_drawn" \
         "$SO::test_every_local_way_is_tried" "$SO::test_the_flags_are_in_every_run" \
         "$SO::test_a_render_runs_on_the_pipe_and_never_by_its_own_screenshot" ;;
    2) printf '%s\n' "$SO::test_a_page_reaches_nothing" "$SO::test_the_spin_page_sends_stun_with_the_block_off" \
         "$SO::test_the_webrtc_flags_alone_stop_stun" "$SO::test_stun_leaves_without_the_webrtc_flags" \
         "$SO::test_the_offline_emulation_alone_stops_stun" \
         "$SPLIT" "$FOSTER" ;;
    3) printf '%s\n' tests/test_render_workers_held.py tests/test_panel_browser.py tests/test_canvas_html.py \
         tests/test_browser_session_cookie.py \
         "$SC::test_a_refusal_is_not_a_miss" "$SC::test_the_comparison_over_the_corpus_with_html5lib_standing_in" \
         "$SC::test_the_comparison_reports_a_miss_when_the_scan_finds_nothing" \
         "$SC::test_the_foster_rows_show_their_key_to_html5lib_and_are_found" \
         "$SC::test_the_split_rows_show_their_key_to_html5lib_and_are_found_or_refused" ;;
    4) printf '%s\n' "${BATCH}[scripting-on-0]" "${BATCH}[scripting-on-1]" "${LF}[scripting-on]" \
         tests/test_renderd.py tests/test_shots.py ;;
    5) printf '%s\n' "${BATCH}[scripting-on-2]" "${BATCH}[scripting-on-3]" "${LF}[scripting-off]" \
         tests/test_menus_browser.py tests/test_shim_marks.py tests/test_thumbs.py \
         tests/test_thumbnail_wall.py tests/test_render_findings_browser.py ;;
    6) printf '%s\n' "${BATCH}[scripting-on-4]" "${BATCH}[scripting-off-0]" "${BATCH}[scripting-off-1]" ;;
    7) printf '%s\n' "${BATCH}[scripting-off-2]" "${BATCH}[scripting-off-3]" "${BATCH}[scripting-off-4]" ;;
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
