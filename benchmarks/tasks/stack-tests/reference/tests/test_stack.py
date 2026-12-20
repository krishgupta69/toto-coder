import pytest
from stack import EmptyStackError, Stack


def test_push_and_pop_are_last_in_first_out():
    stack = Stack()
    stack.push(1)
    stack.push(2)
    assert stack.pop() == 2
    assert stack.pop() == 1


def test_peek_leaves_the_item():
    stack = Stack()
    stack.push("a")
    assert stack.peek() == "a"
    assert stack.size() == 1


def test_size():
    stack = Stack()
    assert stack.size() == 0
    stack.push(1)
    stack.push(2)
    assert stack.size() == 2


@pytest.mark.parametrize("take", ["pop", "peek"])
def test_taking_from_an_empty_stack_is_an_error(take):
    with pytest.raises(EmptyStackError):
        getattr(Stack(), take)()
