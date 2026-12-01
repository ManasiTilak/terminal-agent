import unittest

from stack import BoundedStack, StackOverflow, StackUnderflow


class BoundedStackTest(unittest.TestCase):
    def test_lifo(self):
        s = BoundedStack(3)
        s.push(1)
        s.push(2)
        self.assertEqual(s.pop(), 2)
        self.assertEqual(s.pop(), 1)

    def test_peek_does_not_remove(self):
        s = BoundedStack(2)
        s.push("a")
        self.assertEqual(s.peek(), "a")
        self.assertEqual(len(s), 1)

    def test_overflow(self):
        s = BoundedStack(1)
        s.push(1)
        with self.assertRaises(StackOverflow):
            s.push(2)

    def test_underflow(self):
        s = BoundedStack(1)
        with self.assertRaises(StackUnderflow):
            s.pop()
        with self.assertRaises(StackUnderflow):
            s.peek()

    def test_is_empty_and_len(self):
        s = BoundedStack(2)
        self.assertTrue(s.is_empty())
        s.push(1)
        self.assertFalse(s.is_empty())
        self.assertEqual(len(s), 1)

    def test_bad_capacity(self):
        with self.assertRaises(ValueError):
            BoundedStack(0)


if __name__ == "__main__":
    unittest.main()
