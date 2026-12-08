"""CI's test sharding (runcove-5t3oj.208): the shards of a suite partition it."""

import pytest
from conftest import shard_of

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


@pytest.mark.parametrize("bad", [(0, 3), (4, 3), (1, 0)])
def test_a_shard_that_is_not_one_is_refused(bad):
    with pytest.raises(ValueError):
        shard_of(IDS, *bad)
