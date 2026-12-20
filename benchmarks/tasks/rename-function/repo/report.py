"""Make short text reports."""

from scores import best, calc


def summary(name, scores):
    """Return one line about a player."""
    return f"{name}: average {calc(scores):.1f}, best {best(scores)}"
