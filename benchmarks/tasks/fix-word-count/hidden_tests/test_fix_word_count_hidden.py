import pytest
from counting import count_lines, count_words


@pytest.mark.parametrize(
    ("text", "count"),
    [("one  two   three", 3), ("", 0), ("   ", 0), ("word", 1), (" a\tb\nc ", 3), ("a b", 2)],
)
def test_count_words(text, count):
    assert count_words(text) == count


def test_count_lines_still_works():
    assert count_lines("a\nb\n") == 2
