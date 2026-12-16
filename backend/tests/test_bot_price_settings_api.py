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

    def test_put_rejects_values_outside_range_and_non_integer_values(self):
        for value in (59, 96, 85.5, True, "invalid", None):
            with self.subTest(value=value):
                with self.assertRaises(HTTPException) as raised:
                    main.update_bot_price_settings({"max_buy_price_cents": value})
                self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(main.get_bot_price_settings()["max_buy_price_cents"], 85)


if __name__ == "__main__":
    unittest.main()
