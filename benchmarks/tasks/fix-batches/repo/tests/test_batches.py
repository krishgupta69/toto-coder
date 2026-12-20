from batches import split_into_batches


def test_the_last_batch_can_be_shorter():
    assert split_into_batches([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
