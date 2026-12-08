"""CI's test sharding (runcove-5t3oj.208): the shards of a suite partition it."""

import pytest
from conftest import (
    DEFAULT_FILE_SECONDS,
    FILE_SECONDS,
    ITEM_SECONDS,
    MIN_ITEM_SECONDS,
    _weights,
    shard_of,
)

IDS = [
    f"tests/test_{f}.py::test_{t}[{p}]"
    for f in "abcdefg"
    for t in "xyz"
    for p in range(5)
]


@pytest.mark.parametrize("by", ["item", "time"])
@pytest.mark.parametrize("count", [1, 2, 3, 4, 7])
def test_every_test_runs_in_exactly_one_shard(by, count):
    runs = [shard_of(IDS, i, count, by) for i in range(1, count + 1)]
    assert all(sum(col) == 1 for col in zip(*runs, strict=True))


def test_item_shards_are_even_and_a_family_spreads():
    sizes = [sum(shard_of(IDS, i, 4)) for i in range(1, 5)]
    assert max(sizes) - min(sizes) <= 1
    family = [n for n in IDS if "test_a.py::test_x" in n]
    assert (
        len(
            {
                k
                for k in range(1, 5)
                if any(shard_of(IDS, k, 4)[IDS.index(n)] for n in family)
            }
        )
        > 1
    )


def _ids_of(shard, count, ids, seconds=None, known=None):
    keep = shard_of(ids, shard, count, "time", seconds, known)
    return {n for n, k in zip(ids, keep, strict=True) if k}


def test_time_shards_split_one_file_over_the_shards():
    ids = [f"tests/big.py::t[{p}]" for p in range(8)]
    sizes = [len(_ids_of(i, 4, ids, {"tests/big.py": 80}, {})) for i in (1, 2, 3, 4)]
    assert sizes == [2, 2, 2, 2]


def test_time_shards_deal_longest_first_by_each_tests_own_seconds():
    known = {"tests/a.py::big": 10, "tests/a.py::x": 4, "tests/b.py::y": 4}
    ids = [*known, "tests/b.py::z"]
    files = {"tests/a.py": 14, "tests/b.py": 6}  # z is what b.py has left: 2
    assert _ids_of(1, 2, ids, files, known) == {"tests/a.py::big"}
    assert _ids_of(2, 2, ids, files, known) == {
        "tests/a.py::x",
        "tests/b.py::y",
        "tests/b.py::z",
    }


def test_ties_go_to_the_lower_shard_by_id_whatever_the_order_of_collection():
    ids = ["tests/a.py::c", "tests/a.py::a", "tests/a.py::b", "tests/a.py::d"]
    known = dict.fromkeys(ids, 1)
    for order in (ids, ids[::-1], sorted(ids)):
        assert _ids_of(1, 2, order, {}, known) == {"tests/a.py::a", "tests/a.py::c"}
        assert _ids_of(2, 2, order, {}, known) == {"tests/a.py::b", "tests/a.py::d"}


def test_time_shards_do_not_depend_on_the_order_of_collection():
    ids = [f"tests/test_{f}.py::t[{p}]" for f in "abc" for p in range(9)]
    flipped = ids[::-1]
    for i in (1, 2, 3):
        assert _ids_of(i, 3, ids) == _ids_of(i, 3, flipped)


def test_untimed_tests_share_what_their_file_has_left():
    known = {"tests/f.py::slow": 30}
    ids = ["tests/f.py::slow", "tests/f.py::a", "tests/f.py::b"]
    w = _weights(ids, {"tests/f.py": 50}, known)
    assert w == {"tests/f.py::slow": 30, "tests/f.py::a": 10, "tests/f.py::b": 10}


def test_a_file_over_its_seconds_still_gives_each_untimed_test_the_floor():
    w = _weights(
        ["tests/f.py::slow", "tests/f.py::a"],
        {"tests/f.py": 5},
        {"tests/f.py::slow": 30},
    )
    assert w["tests/f.py::a"] == MIN_ITEM_SECONDS


def test_a_file_missing_from_the_table_shares_the_default_over_its_tests():
    ids = [f"tests/new.py::t{k}" for k in range(4)]
    w = _weights(ids, {}, {})
    assert set(w.values()) == {DEFAULT_FILE_SECONDS / 4}
    runs = [shard_of(ids, i, 2, "time", {}, {}) for i in (1, 2)]
    assert all(sum(col) == 1 for col in zip(*runs, strict=True))


def test_the_listed_tests_belong_to_a_file_and_fit_inside_its_seconds():
    for f in {n.split("::", 1)[0] for n in ITEM_SECONDS}:
        listed = sum(s for n, s in ITEM_SECONDS.items() if n.startswith(f + "::"))
        assert listed <= FILE_SECONDS[f], f


def test_the_real_tables_balance_the_scaling_step_over_four_shards():
    # the unlisted tests of each file, as many as the last run had (run 1602's counts)
    unlisted = {
        "tests/test_htmlbound.py": 231,
        "tests/test_csp_scan.py": 39,
        "tests/test_sections.py": 16,
        "tests/test_traps.py": 22,
        "tests/test_render_findings.py": 25,
        "tests/test_embedded_fonts.py": 5,
        "tests/test_parse_budget.py": 13,
        "tests/test_scan.py": 1,
    }
    ids = [n for n in ITEM_SECONDS]
    for f, total in unlisted.items():
        have = sum(n.startswith(f + "::") for n in ITEM_SECONDS)
        ids += [f"{f}::unlisted[{k}]" for k in range(total - have)]
    w = _weights(ids, FILE_SECONDS, ITEM_SECONDS)
    loads = [sum(w[n] for n in _ids_of(i, 4, ids)) for i in (1, 2, 3, 4)]
    assert sum(loads) == pytest.approx(sum(w.values()))
    # the tests are small beside a shard, so the shards are within the slowest test of each other
    assert max(loads) - min(loads) <= max(w.values())


@pytest.mark.parametrize("bad", [(0, 3), (4, 3), (1, 0)])
def test_a_shard_that_is_not_one_is_refused(bad):
    with pytest.raises(ValueError):
        shard_of(IDS, *bad)


def test_a_split_that_is_not_known_is_refused():
    with pytest.raises(ValueError, match="REAM_TEST_SHARD_BY"):
        shard_of(IDS, 1, 2, "file")
