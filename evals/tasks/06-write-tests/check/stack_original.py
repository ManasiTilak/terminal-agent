class StackOverflow(Exception):
    pass


class StackUnderflow(Exception):
    pass


class BoundedStack:
    """A LIFO stack holding at most ``capacity`` items."""

    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self._items = []

    def push(self, item):
        if len(self._items) >= self.capacity:
            raise StackOverflow("stack is full")
        self._items.append(item)

    def pop(self):
        if not self._items:
            raise StackUnderflow("stack is empty")
        return self._items.pop()

    def peek(self):
        if not self._items:
            raise StackUnderflow("stack is empty")
        return self._items[-1]

    def is_empty(self):
        return not self._items

    def __len__(self):
        return len(self._items)
