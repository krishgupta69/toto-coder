"""Functions that change text."""


def shout(text: str) -> str:
    """Return the text in capitals with an exclamation mark."""
    return text.upper() + "!"


def first_line(text: str) -> str:
    """Return everything before the first line break."""
    return text.split("\n")[0]
