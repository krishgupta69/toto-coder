from counting import count_words


def test_extra_spaces_do_not_count_as_words():
    assert count_words("one  two   three") == 3
