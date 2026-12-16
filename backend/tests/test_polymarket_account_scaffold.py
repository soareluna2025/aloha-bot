import unittest
from unittest.mock import patch

from backend.app.polymarket_account import account_status


class PolymarketAccountScaffoldTests(unittest.TestCase):
    def test_existing_profile_identity_is_displayed_without_claiming_connection(self):
        with patch.dict("os.environ", {}, clear=True):
            status = account_status()

        self.assertEqual(status["profile"]["username"], "Laganenze")
        self.assertEqual(
            status["profile"]["profile_wallet_address"],
            "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca",
        )
        self.assertEqual(status["profile"]["profile_wallet_address_kind"], "deposit_wallet")
        self.assertEqual(status["connection"]["status"], "not_connected")
        self.assertFalse(status["connection"]["authenticated"])

    def test_profile_identity_can_be_overridden_without_authentication(self):
        with patch.dict(
            "os.environ",
            {
                "ALOHABOT_POLYMARKET_PROFILE_USERNAME": "Example",
                "ALOHABOT_POLYMARKET_PROFILE_WALLET_ADDRESS": "0x" + "1" * 40,
            },
            clear=True,
        ):
            status = account_status()

        self.assertEqual(status["profile"]["username"], "Example")
        self.assertEqual(status["profile"]["profile_wallet_address"], "0x" + "1" * 40)
        self.assertFalse(status["connection"]["authenticated"])
        self.assertEqual(
            status["identity"]["signer_address"],
            "0xC9a322421D9107986A6Da226214D4e541ED9741C",
        )
        self.assertFalse(status["connection"]["authenticated"])

    def test_verified_account_metadata_is_separate_from_authentication(self):
        status = account_status()

        self.assertEqual(
            status["identity"]["signer_address"],
            "0xC9a322421D9107986A6Da226214D4e541ED9741C",
        )
        self.assertEqual(status["identity"]["wallet_type"], "DEPOSIT_WALLET")
        self.assertEqual(status["identity"]["signature_type"], 3)
        self.assertEqual(
            status["identity"]["identity_status"],
            "known_from_profile_not_authenticated",
        )
        self.assertFalse(status["connection"]["authenticated"])

    def test_private_account_data_remains_unsynced(self):
        status = account_status()
        account_data = status["account_data"]

        self.assertEqual(account_data["balance"]["status"], "not_synced")
        self.assertIsNone(account_data["balance"]["total"])
        self.assertEqual(account_data["positions"]["status"], "not_synced")
        self.assertIsNone(account_data["positions"]["count"])
        self.assertEqual(account_data["open_orders"]["status"], "not_synced")
        self.assertIsNone(account_data["open_orders"]["count"])
        self.assertEqual(account_data["activity"]["status"], "not_synced")
        self.assertIsNone(account_data["activity"]["count"])

    def test_public_snapshot_does_not_masquerade_as_cash_balance_or_authentication(self):
        status = account_status({
            "status": "connected",
            "positions": [{"asset": "token"}],
            "activity": [{"type": "TRADE"}],
            "trades": [{"side": "BUY"}],
            "pnl": {"points": [{"timestamp": 1, "realized_pnl": 1.5}]},
            "portfolio_value": {"value": 10.0},
        })
        data = status["account_data"]

        self.assertEqual(status["connection"]["status"], "connected")
        self.assertFalse(status["connection"]["authenticated"])
        self.assertEqual(data["positions"]["count"], 1)
        self.assertEqual(data["trades"]["count"], 1)
        self.assertEqual(data["pnl_history"]["status"], "synced")
        self.assertEqual(data["portfolio_value"]["total"], 10.0)
        self.assertEqual(data["balance"]["status"], "not_synced")
        self.assertIsNone(data["balance"]["total"])
        self.assertEqual(data["open_orders"]["status"], "not_synced")
        self.assertFalse(status["connector_enabled"])

    def test_credentials_and_privileged_actions_remain_disabled(self):
        status = account_status()

        self.assertEqual(status["authentication"]["clob_credentials"], "not_configured")
        self.assertEqual(status["authentication"]["relayer_credentials"], "not_configured")
        self.assertEqual(status["authentication"]["session_key"], "not_configured")
        self.assertTrue(all(value is False for value in status["permissions"].values()))
        self.assertFalse(status["safety"]["real_order_execution_enabled"])
        self.assertFalse(status["safety"]["fund_transfers_enabled"])
        self.assertFalse(status["connector_enabled"])


if __name__ == "__main__":
    unittest.main()
