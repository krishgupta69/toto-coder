"""Helpers for titles."""


def title_case(text):
    """Capitalise every word."""
    return " ".join(word.capitalize() for word in text.split())
