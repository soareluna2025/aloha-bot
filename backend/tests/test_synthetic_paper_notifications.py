import os
import unittest
from unittest.mock import patch

from backend.app.main import _synthetic_paper_buy_message, _synthetic_paper_sell_message


class SyntheticPaperTelegramCardTests(unittest.TestCase):
    def test_buy_card_uses_arrow_and_only_compact_purchase_details(self):
        position = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "average_entry_price": "0.85",
            "invested": "10",
            "entry_minute": 18,
            "entry_time": "2026-12-15T20:34:12Z",
        }
        with patch.dict(os.environ, {"APP_TIMEZONE": "UTC"}):
            message = _synthetic_paper_buy_message(position, {})
        self.assertIn("↓ <b>CUMPĂRARE · BUY</b>", message)
        self.assertIn("<b>+10.00 $</b>", message)
        self.assertIn("<b>SUMĂ INVESTITĂ</b>", message)
        self.assertIn("Preț cumpărare: <b>0.85 $</b>", message)
        self.assertIn("Ora cumpărării: 20:34:12", message)
        self.assertIn("Minutul meciului: 18'", message)
        self.assertNotIn("ALOHA-BOT", message)
        self.assertNotIn("POZIȚIE DESCHISĂ", message)
        self.assertNotIn("Shares", message)
        self.assertNotIn("USDC", message)

    def test_sell_card_uses_arrow_and_only_compact_sale_details(self):
        closed = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "realized_profit": "1.64",
            "exit_price": "0.99",
            "exit_time": "2026-12-15T20:35:12Z",
        }
        status = {"total_balance": "51.64"}
        with patch.dict(os.environ, {"APP_TIMEZONE": "UTC"}):
            message = _synthetic_paper_sell_message(closed, status)
        self.assertIn("↑ <b>VÂNZARE · SELL</b>", message)
        self.assertIn("<b>+1.64 $</b>", message)
        self.assertIn("<b>PROFIT REALIZAT</b>", message)
        self.assertIn("Preț vânzare: <b>0.99 $</b>", message)
        self.assertIn("Ora vânzării: 20:35:12", message)
        self.assertIn("Sold cont: <b>51.64 $</b>", message)
        self.assertNotIn("ALOHA-BOT", message)
        self.assertNotIn("POZIȚIE ÎNCHISĂ AUTOMAT", message)
        self.assertNotIn("Shares", message)
        self.assertNotIn("USDC", message)


if __name__ == "__main__":
    unittest.main()
