"""Helpers for times."""

import re


def minutes(seconds):
    """Return whole minutes."""
    return seconds // 60


def parse_duration(text):
    """Turn "1h30m" into seconds."""
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text)
    if not text or not match:
        raise ValueError(f"not a duration: {text!r}")
    hours, mins, secs = (int(part or 0) for part in match.groups())
    return hours * 3600 + mins * 60 + secs
