import unittest
from unittest.mock import patch

from backend.app import bots, polymarket_account
from backend.app.polymarket_account import account_status


class PrivateDepositWalletAccountTests(unittest.TestCase):
    def test_every_position_counts_and_the_page_gets_a_few(self):
        positions = [{"asset_id": f"a{item}", "current_size": "1"} for item in range(30)]
        orders = [{"id": f"o{item}"} for item in range(30)]
        with patch.dict(polymarket_account.PRIVATE_ACCOUNT_SNAPSHOT, {"positions": positions, "open_orders": orders}):
            status = account_status()
            page = polymarket_account.get_polymarket_account_status()["account_data"]
        seen = bots.reading(status)
        self.assertEqual((len(seen.shares), len(seen.orders)), (30, 30))
        self.assertEqual((len(page["positions"]["items"]), page["positions"]["count"]), (20, 30))
        self.assertEqual((len(page["open_orders"]["items"]), page["open_orders"]["count"]), (25, 30))

    def test_authenticated_private_snapshot_drives_account_status(self):
        private_snapshot = {
            "status": "connected",
            "balance": {"balance": "1000000", "allowances": {"exchange": "5000000"}},
            "open_orders": [],
            "positions": [{"asset": "private-token", "size": "2"}],
            "activity": [{"type": "TRADE"}],
            "trades": [{"side": "BUY"}],
            "reserved_usdc": "0",
            "available_usdc": "1",
            "checked_at_utc": "2026-12-17T00:00:00Z",
            "errors": [],
            "message": "private sync",
        }
        module = __import__("backend.app.polymarket_account", fromlist=["PRIVATE_ACCOUNT_SNAPSHOT"])
        owner_credential_status = {
            "provider": "systemd_credentials",
            "available": True,
            "credentials": {"polymarket-owner-private-key": True},
            "configured_count": 1,
            "required_count": 1,
        }
        with patch("backend.app.polymarket_account.credentials_configured", return_value=True):
            with patch("backend.app.polymarket_account.credential_status", return_value=owner_credential_status):
                with patch.object(module, "PRIVATE_ACCOUNT_SNAPSHOT", private_snapshot):
                    with patch.dict("os.environ", {"ALOHABOT_REAL_ORDER_EXECUTION_ENABLED": "1"}):
                        status = account_status()
        self.assertTrue(status["connector_enabled"])
        self.assertEqual(status["identity"]["wallet_type"], "DEPOSIT_WALLET")
        self.assertTrue(status["permissions"]["read_positions"])
        self.assertTrue(status["permissions"]["read_activity"])
        self.assertTrue(status["permissions"]["place_orders"])
        self.assertTrue(status["safety"]["real_order_execution_enabled"])
        self.assertFalse(status["safety"]["fund_transfers_enabled"])
        self.assertEqual(status["account_data"]["balance"]["available"], 1.0)
        self.assertEqual(status["account_data"]["positions"]["count"], 1)

    def test_missing_private_data_fails_closed(self):
        status = account_status()
        data = status["account_data"]
        self.assertFalse(status["connector_enabled"])
        self.assertEqual(data["balance"]["status"], "not_synced")
        self.assertEqual(data["positions"]["status"], "not_synced")
        self.assertEqual(data["activity"]["status"], "not_synced")
        self.assertEqual(data["portfolio_value"]["status"], "not_synced")
        self.assertFalse(status["safety"]["real_order_execution_enabled"])

    def test_profile_identity_is_displayed_without_claiming_authentication(self):
        with patch.dict("os.environ", {}, clear=True):
            status = account_status()
        self.assertEqual(status["profile"]["username"], "Laganenze")
        self.assertEqual(status["profile"]["profile_wallet_address_kind"], "deposit_wallet")
        self.assertEqual(status["connection"]["status"], "not_connected")
        self.assertFalse(status["connection"]["authenticated"])


if __name__ == "__main__":
    unittest.main()
