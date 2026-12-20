"""Make short text reports."""

from scores import best, average_score


def summary(name, scores):
    """Return one line about a player."""
    return f"{name}: average {average_score(scores):.1f}, best {best(scores)}"
