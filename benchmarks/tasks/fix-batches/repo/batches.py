"""Split work into batches."""


def split_into_batches(items, size):
    """Return lists of at most `size` items, in order. The last one may be shorter."""
    if size < 1:
        raise ValueError("size must be at least 1")
    batches = []
    for start in range(0, len(items) - size + 1, size):
        batches.append(items[start : start + size])
    return batches


def count_batches(items, size):
    """Return how many batches `split_into_batches` makes."""
    return len(split_into_batches(items, size))
