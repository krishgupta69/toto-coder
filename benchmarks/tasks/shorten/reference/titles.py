"""Helpers for titles."""


def title_case(text):
    """Capitalise every word."""
    return " ".join(word.capitalize() for word in text.split())


def shorten(text, limit):
    """Cut text at a space so that it fits in `limit` characters with "..."."""
    if limit < 4:
        raise ValueError("limit must be at least 4")
    if len(text) <= limit:
        return text
    room = limit - 3
    space = text.rfind(" ", 0, room + 1)
    return (text[:space] if space > 0 else text[:room]) + "..."
