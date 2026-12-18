import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend.app import main
from backend.app.db import Database


class BotPriceSettingsApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "bot-settings-api.sqlite3")
        self.db.initialize()
        self.patch_db = patch.object(main, "DB", self.db)
        self.patch_db.start()

    def tearDown(self):
        self.patch_db.stop()
        self.tmp.cleanup()

    def test_get_returns_persisted_default(self):
        self.assertEqual(main.get_bot_price_settings()["max_buy_price_cents"], 85)

    def test_put_persists_integer_price_and_returns_timestamp(self):
        result = main.update_bot_price_settings({"max_buy_price_cents": 91})
        self.assertEqual(result["max_buy_price_cents"], 91)
        self.assertTrue(result["updated_at_utc"].endswith("Z"))
        self.assertEqual(main.get_bot_price_settings()["max_buy_price_cents"], 91)

    def test_put_persists_unlimited_stake_mode_and_fixed_amount(self):
        result = main.update_bot_price_settings({
            "stake_mode": "unlimited",
            "stake_amount_usdc": 200,
        })
        self.assertEqual(result["stake_mode"], "unlimited")
        self.assertEqual(result["stake_amount_usdc"], 200)
        self.assertEqual(main.get_bot_price_settings()["stake_mode"], "unlimited")
        self.assertEqual(main.get_bot_price_settings()["stake_amount_usdc"], 200)

    def test_put_rejects_invalid_stake_settings(self):
        for payload in (
            {"stake_mode": "uncapped"},
            {"stake_amount_usdc": 0},
            {"stake_amount_usdc": 5001},
            {"stake_amount_usdc": 12.5},
            {"stake_amount_usdc": True},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException) as raised:
                    main.update_bot_price_settings(payload)
                self.assertEqual(raised.exception.status_code, 422)

    def test_put_accepts_two_decimal_buy_and_sell_prices(self):
        result = main.update_bot_price_settings({
            "max_buy_price_cents_exact": "85.12",
            "min_sell_price_cents_exact": "99.12",
        })
        self.assertEqual(result["max_buy_price_cents_exact"], "85.12")
        self.assertEqual(result["min_sell_price_cents_exact"], "99.12")

    def test_put_rejects_values_outside_range_and_non_integer_values(self):
        for value in (59, 96, 85.123, True, "invalid", None):
            with self.subTest(value=value):
                with self.assertRaises(HTTPException) as raised:
                    main.update_bot_price_settings({"max_buy_price_cents": value})
                self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(main.get_bot_price_settings()["max_buy_price_cents"], 85)


if __name__ == "__main__":
    unittest.main()
