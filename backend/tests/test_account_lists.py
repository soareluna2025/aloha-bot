"""The server keeps every position and order of the account; only the page gets short lists."""
import unittest
from unittest.mock import patch

from backend.app import bots, polymarket_account


class AccountListsTests(unittest.TestCase):
    def test_every_position_counts_and_the_page_gets_a_few(self):
        positions = [{"asset_id": f"a{item}", "current_size": "1"} for item in range(30)]
        orders = [{"id": f"o{item}"} for item in range(30)]
        with patch.dict(polymarket_account.PRIVATE_ACCOUNT_SNAPSHOT, {"positions": positions, "open_orders": orders}):
            status = polymarket_account.account_status()
            page = polymarket_account.get_polymarket_account_status()["account_data"]
        seen = bots.reading(status)
        self.assertEqual((len(seen.shares), len(seen.orders)), (30, 30))
        self.assertEqual((len(page["positions"]["items"]), page["positions"]["count"]), (20, 30))
        self.assertEqual((len(page["open_orders"]["items"]), page["open_orders"]["count"]), (25, 30))


if __name__ == "__main__":
    unittest.main()
