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
        self.assertEqual(main.get_bot_price_settings()["buy_steps_x100"], [8000, 8400, 8800, 9200, 9400, 9600])

    def test_put_persists_integer_price_and_returns_timestamp(self):
        result = main.update_bot_price_settings({"buy_steps": [70, 84, 88, 92, 94, 95]})
        self.assertEqual(result["buy_steps_x100"], [7000, 8400, 8800, 9200, 9400, 9500])
        self.assertTrue(result["updated_at_utc"].endswith("Z"))
        self.assertEqual(main.get_bot_price_settings()["buy_steps_x100"], [7000, 8400, 8800, 9200, 9400, 9500])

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
            "buy_steps": ["85.12"] * 6,
            "min_sell_price_cents_exact": "99.12",
        })
        self.assertEqual(result["buy_steps_x100"], [8512] * 6)
        self.assertEqual(result["min_sell_price_cents_exact"], "99.12")

    def test_put_rejects_values_outside_range_and_non_integer_values(self):
        good = [80, 84, 88, 92, 94]
        for payload in (*({"buy_steps": good + [value]} for value in (49, 99, 85.123, True, "invalid", None)),
                        {"buy_steps": good}, {"buy_steps": 90}, {"buy_steps": good + [97], "min_sell_price_cents_exact": "96.5"},
                        {"min_sell_price_cents_exact": "96"}, {"max_buy_price_cents": 90}, {"max_buy_price_cents_exact": "90"}):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException) as raised:
                    main.update_bot_price_settings(payload)
                self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(main.get_bot_price_settings()["buy_steps_x100"], [8000, 8400, 8800, 9200, 9400, 9600])

    def test_first_minute_is_saved_sent_to_alohascan_and_always_under_the_last_one(self):
        self.assertEqual(main.get_bot_price_settings()["min_minute"], 15)
        self.assertEqual(main.update_bot_price_settings({"min_minute": 20})["min_minute"], 20)
        self.assertEqual(main.aloha_rules()["min_minute"], 20)
        main.update_bot_price_settings({"buy_steps": [84] * 6})   # another setting leaves it alone
        self.assertEqual(self.db.get_bot_settings()["min_minute"], 20)
        for payload in ({"min_minute": 0}, {"min_minute": 61}, {"min_minute": 12.5}, {"min_minute": True}, {"min_minute": None},
                        {"exclude_minute": 20}, {"min_minute": 60, "exclude_minute": 60}):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException) as raised:
                    main.update_bot_price_settings(payload)
                self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(self.db.get_bot_settings()["min_minute"], 20)

    def test_an_older_database_gets_the_first_minute_under_its_last_one(self):
        for last, expected in ((75, 15), (10, 9), (1, 1)):
            path = Path(self.tmp.name) / f"old-{last}.sqlite3"
            old = Database(path)
            old.initialize()
            with old.connection() as conn:
                conn.execute("ALTER TABLE bot_settings DROP COLUMN min_minute")
                conn.execute("UPDATE bot_settings SET exclude_minute=?", (last,))
            old.initialize()
            self.assertEqual(old.get_bot_settings()["min_minute"], expected)
            old.initialize()   # a second start changes nothing
            self.assertEqual(old.get_bot_settings()["min_minute"], expected)


if __name__ == "__main__":
    unittest.main()
