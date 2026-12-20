from scores import best, calc


def test_calc():
    assert calc([1, 2, 3]) == 2


def test_best():
    assert best([1, 5, 3]) == 5
