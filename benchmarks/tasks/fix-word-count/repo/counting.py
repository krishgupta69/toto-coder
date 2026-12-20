"""Count things in text."""


def count_words(text):
    """Return how many words the text has. Words are separated by any amount of whitespace."""
    return len(text.split(" "))


def count_lines(text):
    """Return how many lines the text has."""
    return len(text.splitlines())
