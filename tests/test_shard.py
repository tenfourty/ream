"""CI's test sharding (runcove-5t3oj.208): the shards of a suite partition it."""

import pytest
from conftest import DEFAULT_FILE_SECONDS, FILE_SECONDS, shard_of

IDS = [
    f"tests/test_{f}.py::test_{t}[{p}]"
    for f in "abcdefg"
    for t in "xyz"
    for p in range(5)
]


@pytest.mark.parametrize("by", ["item", "file"])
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


def test_file_shards_keep_a_file_together():
    keep = shard_of(IDS, 2, 3, "file")
    for f in "abcdefg":
        marks = {k for n, k in zip(IDS, keep, strict=True) if f"test_{f}.py" in n}
        assert len(marks) == 1


def _files_of(shard, count, ids, seconds=None):
    keep = shard_of(ids, shard, count, "file", seconds)
    return {n.split("::", 1)[0] for n, k in zip(ids, keep, strict=True) if k}


def test_file_shards_are_balanced_by_the_timing_table():
    ids = [f"{f}::test_x" for f in FILE_SECONDS]
    loads = [sum(FILE_SECONDS[f] for f in _files_of(i, 4, ids)) for i in range(1, 5)]
    assert sum(loads) == sum(FILE_SECONDS.values())
    # longest first: the biggest file sits alone, and no shard is above it
    assert max(loads) == max(FILE_SECONDS.values())


def test_file_shards_deal_longest_first():
    table = {"tests/big.py": 10, "tests/a.py": 4, "tests/b.py": 4, "tests/c.py": 2}
    ids = [f"{f}::t" for f in table]
    assert _files_of(1, 2, ids, table) == {"tests/big.py"}
    assert _files_of(2, 2, ids, table) == {"tests/a.py", "tests/b.py", "tests/c.py"}


def test_a_file_missing_from_the_table_counts_the_default_and_still_runs_once():
    table = {"tests/known.py": DEFAULT_FILE_SECONDS * 3}
    ids = [f"tests/{f}.py::t" for f in ("known", "new1", "new2", "new3")]
    runs = [shard_of(ids, i, 2, "file", table) for i in (1, 2)]
    assert all(sum(col) == 1 for col in zip(*runs, strict=True))
    # three unknown files of the default weight balance one known file of three times it
    assert _files_of(1, 2, ids, table) == {"tests/known.py"}


@pytest.mark.parametrize("bad", [(0, 3), (4, 3), (1, 0)])
def test_a_shard_that_is_not_one_is_refused(bad):
    with pytest.raises(ValueError):
        shard_of(IDS, *bad)
