"""Make text from models and checks safe to show."""

import re

ESCAPE_CODES = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|.)")


def clean_text(text: str) -> str:
    """Remove colours and other control codes, which could change what the terminal shows."""
    text = ESCAPE_CODES.sub("", text).replace("\r\n", "\n")
    return "".join(c for c in text if c in "\n\t" or c.isprintable())


def first_line(text: str, limit: int = 160) -> str:
    """The first line of a text, cleaned and cut to a length that fits a terminal."""
    return clean_text(text).strip().split("\n")[0][:limit]
