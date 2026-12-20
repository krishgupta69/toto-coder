from scores import best, average_score


def test_average_score():
    assert average_score([1, 2, 3]) == 2


def test_best():
    assert best([1, 5, 3]) == 5
