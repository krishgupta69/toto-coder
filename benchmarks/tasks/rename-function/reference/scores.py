"""Work with lists of scores."""


def average_score(scores):
    """Return the average of the scores, or 0 if there are none."""
    if not scores:
        return 0
    return sum(scores) / len(scores)


def best(scores):
    """Return the highest score, or 0 if there are none."""
    return max(scores, default=0)
