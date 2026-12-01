import unittest

from shop.pricing import calc_total


class PricingTest(unittest.TestCase):
    def test_total_includes_tax(self):
        self.assertEqual(calc_total([(10.0, 2)]), 24.0)


if __name__ == "__main__":
    unittest.main()
