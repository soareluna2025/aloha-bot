import unittest

from backend.app.main import _synthetic_paper_buy_message, _synthetic_paper_sell_message


class SyntheticPaperTelegramMessageTests(unittest.TestCase):
    def test_buy_message_is_formatted_and_contains_open_position_accounting(self):
        status = {
            "open_position": {"source_match_id": "90001"},
            "available_balance": "40",
            "locked_balance": "10",
            "total_balance": "50",
        }
        position = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "average_entry_price": "0.85",
            "shares": "11.7647058824",
            "invested": "10",
        }
        message = _synthetic_paper_buy_message(position, status)
        self.assertIn("<b>ALOHA-BOT · SYNTHETIC PAPER</b>", message)
        self.assertIn("🟢 <b>POZIȚIE DESCHISĂ</b>", message)
        self.assertIn("Northbridge FC vs Riverside United", message)
        self.assertIn("85.00¢", message)
        self.assertIn("10.000000 USDC", message)
        self.assertIn("40.000000 USDC", message)
        self.assertIn("50.000000 USDC", message)

    def test_sell_message_highlights_close_and_realized_profit(self):
        closed = {
            "source_match_id": "90001",
            "match_name": "Northbridge FC vs Riverside United",
            "average_entry_price": "0.85",
            "exit_price": "0.99",
            "invested": "10",
            "exit_proceeds": "11.6470588235",
            "realized_profit": "1.6470588235",
        }
        status = {"available_balance": "51.6470588235", "total_balance": "51.6470588235", "open_position": None}
        message = _synthetic_paper_sell_message(closed, status)
        self.assertIn("🔴 <b>POZIȚIE ÎNCHISĂ AUTOMAT</b>", message)
        self.assertIn("🟢 <b>PROFIT REALIZAT", message)
        self.assertIn("99.00¢", message)
        self.assertIn("11.647059 USDC", message)
        self.assertIn("51.647059 USDC", message)


if __name__ == "__main__":
    unittest.main()
