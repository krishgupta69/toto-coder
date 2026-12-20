import pytest
from batches import count_batches, split_into_batches


@pytest.mark.parametrize(
    ("count", "size", "lengths"),
    [(5, 2, [2, 2, 1]), (4, 2, [2, 2]), (1, 3, [1]), (0, 3, []), (3, 1, [1, 1, 1]), (3, 9, [3])],
)
def test_batches(count, size, lengths):
    items = list(range(count))
    batches = split_into_batches(items, size)

    assert [len(batch) for batch in batches] == lengths
    assert [item for batch in batches for item in batch] == items
    assert count_batches(items, size) == len(lengths)


def test_a_size_below_one_is_still_refused():
    with pytest.raises(ValueError):
        split_into_batches([1], 0)
