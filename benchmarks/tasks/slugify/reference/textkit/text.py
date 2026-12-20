"""Functions that change text."""

import re
import unicodedata


def shout(text: str) -> str:
    """Return the text in capitals with an exclamation mark."""
    return text.upper() + "!"


def first_line(text: str) -> str:
    """Return everything before the first line break."""
    return text.split("\n")[0]


def slugify(text: str) -> str:
    """Turn a title into a web address."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
