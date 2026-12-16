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
        self.assertEqual(status["profile"]["profile_wallet_address_kind"], "profile_api_only")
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
        self.assertIsNone(status["identity"]["signer_address"])

    def test_signer_and_wallet_type_are_never_inferred_from_profile_address(self):
        status = account_status()

        self.assertIsNone(status["identity"]["signer_address"])
        self.assertEqual(status["identity"]["wallet_type"], "unverified")
        self.assertEqual(status["identity"]["identity_status"], "pending")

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
