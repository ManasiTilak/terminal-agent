import asyncio
import unittest

from fetcher import fetch_all


class FetchAllTest(unittest.TestCase):
    def test_returns_contents_in_order(self):
        result = asyncio.run(fetch_all(["a", "b"]))
        self.assertEqual(result, ["content of a", "content of b"])


if __name__ == "__main__":
    unittest.main()
