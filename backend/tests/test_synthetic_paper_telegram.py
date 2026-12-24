import os
import unittest
from unittest.mock import patch

from backend.app.main import _synthetic_paper_buy_message, _synthetic_paper_sell_message


class SyntheticPaperTelegramMessageTests(unittest.TestCase):
    def test_buy_message_uses_compact_purchase_layout(self):
        position = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "average_entry_price": "0.85",
            "shares": "11.7647058824",
            "invested": "10",
            "entry_minute": 18,
            "entry_time": "2026-12-15T20:34:12Z",
        }
        status = {
            "open_position": {"source_match_id": "90001"},
            "available_balance": "40",
            "locked_balance": "10",
            "total_balance": "50",
        }
        with patch.dict(os.environ, {"APP_TIMEZONE": "UTC"}):
            message = _synthetic_paper_buy_message(position, status)
        self.assertIn("↓ <b>CUMPĂRARE · BUY</b>", message)
        self.assertIn("Northbridge FC vs Riverside United", message)
        self.assertIn("<b>+10.00 $</b>", message)
        self.assertIn("<b>SUMĂ INVESTITĂ</b>", message)
        self.assertIn("Preț cumpărare: <b>0.85 $</b>", message)
        self.assertIn("Ora cumpărării: 20:34:12", message)
        self.assertIn("Minutul meciului: 18'", message)
        self.assertNotIn("ALOHA-BOT", message)
        self.assertNotIn("POZIȚIE DESCHISĂ", message)
        self.assertNotIn("Shares", message)
        self.assertNotIn("USDC", message)
        self.assertNotIn("Disponibil", message)
        self.assertNotIn("Blocată", message)
        self.assertNotIn("Buget total", message)

    def test_sell_message_uses_compact_sale_layout(self):
        closed = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "average_entry_price": "0.85",
            "exit_price": "0.99",
            "invested": "10",
            "exit_proceeds": "11.6470588235",
            "realized_profit": "1.6470588235",
            "exit_time": "2026-12-15T20:35:12Z",
        }
        status = {
            "available_balance": "51.6470588235",
            "total_balance": "51.6470588235",
            "open_position": None,
        }
        with patch.dict(os.environ, {"APP_TIMEZONE": "UTC"}):
            message = _synthetic_paper_sell_message(closed, status)
        self.assertIn("↑ <b>VÂNZARE · SELL</b>", message)
        self.assertIn("Northbridge FC vs Riverside United", message)
        self.assertIn("<b>+1.65 $</b>", message)
        self.assertIn("<b>PROFIT REALIZAT</b>", message)
        self.assertIn("Preț vânzare: <b>0.99 $</b>", message)
        self.assertIn("Ora vânzării: 20:35:12", message)
        self.assertIn("Sold cont: <b>51.65 $</b>", message)
        self.assertNotIn("ALOHA-BOT", message)
        self.assertNotIn("POZIȚIE ÎNCHISĂ AUTOMAT", message)
        self.assertNotIn("Shares", message)
        self.assertNotIn("USDC", message)
        self.assertNotIn("Minutul meciului", message)
        self.assertNotIn("Disponibil", message)
        self.assertNotIn("Încasare", message)


if __name__ == "__main__":
    unittest.main()
