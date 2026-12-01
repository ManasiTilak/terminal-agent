import unittest

from orders.models import Item, Order
from orders.pricing import total
from orders.serialize import from_dict, to_dict


class OrderTest(unittest.TestCase):
    def test_total(self):
        order = Order(1, [Item("a", 2.5, 2), Item("b", 1.0)])
        self.assertEqual(total(order), 6.0)

    def test_round_trip(self):
        order = Order(1, [Item("a", 2.5, 2)])
        self.assertEqual(from_dict(to_dict(order)), order)


if __name__ == "__main__":
    unittest.main()
