"""A last-in, first-out stack."""


class EmptyStackError(Exception):
    """Raised when taking from a stack that has nothing in it."""


class Stack:
    def __init__(self):
        self._items = []

    def push(self, item):
        """Put an item on top."""
        self._items.append(item)

    def pop(self):
        """Take the top item off and return it."""
        if not self._items:
            raise EmptyStackError("the stack is empty")
        return self._items.pop()

    def peek(self):
        """Return the top item without taking it off."""
        if not self._items:
            raise EmptyStackError("the stack is empty")
        return self._items[-1]

    def size(self):
        """Return how many items there are."""
        return len(self._items)
