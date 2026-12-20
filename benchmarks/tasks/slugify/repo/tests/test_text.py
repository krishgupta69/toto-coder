from textkit.text import first_line, shout


def test_shout():
    assert shout("hello") == "HELLO!"


def test_first_line():
    assert first_line("one\ntwo") == "one"
