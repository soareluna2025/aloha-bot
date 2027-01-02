"""A few of the random stories; the long run is by hand: python -m backend.tests.random_money 1 500 chain."""
import asyncio
import logging
import unittest

from backend.tests import random_money


class RandomMoneyTests(unittest.TestCase):
    def test_some_stories_end_with_the_truth(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        # Each of these went wrong once, before the fix or while it was written.
        for seed, late in ((1249, False), (1249, True), (1240, True), (2224, True), (3088, True), (4061, True)):
            with self.subTest(seed=seed, late=late):
                self.assertEqual(asyncio.run(random_money.one(seed, late))[1], [])
        # With trades that are cancelled or retried, rounding and missing fee fields.
        for seed in (1, 6, 42, 103044, 200008, 201024, 203059, 412013, 612119):
            with self.subTest(seed=seed, chain=True):
                self.assertEqual(asyncio.run(random_money.one(seed, True, True))[1], [])


if __name__ == "__main__":
    unittest.main()
