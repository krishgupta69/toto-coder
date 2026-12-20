"""Helpers for number ranges."""


def length(start, end):
    """Return how long a range is."""
    return end - start


def merge_ranges(ranges):
    """Join ranges that overlap or touch."""
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
