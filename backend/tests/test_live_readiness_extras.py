import os
import unittest
from unittest.mock import patch

from backend.app.live_worker import LiveTradingEngine
from backend.app.polymarket_deposit_wallet import relayer_api_key


class _Telegram:
    def __init__(self):
        self.sent = []

    def enqueue(self, event_id, message):
        self.sent.append((event_id, message))


class LiveReadinessExtrasTests(unittest.TestCase):
    def test_uncertain_order_is_announced(self):
        telegram = _Telegram()
        engine = LiveTradingEngine(None, None, telegram)
        engine._notify_uncertain_order({"id": "o1", "side": "BUY"})
        self.assertEqual(telegram.sent[0][0], "live-error:v1:uncertain:o1")
        self.assertIn("ORDIN NECLARIFICAT · BUY", telegram.sent[0][1])

    def test_relayer_key_is_optional(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(relayer_api_key())



class TotalPnlTests(unittest.TestCase):
    def test_total_pnl_comes_from_the_newest_point(self):
        from backend.app.polymarket_account import _total_pnl

        self.assertIsNone(_total_pnl(None))
        self.assertEqual(_total_pnl([]), 0.0)
        self.assertEqual(_total_pnl([{"economic_pnl": "1"}, {"economic_pnl": "2.5"}]), 2.5)
        self.assertEqual(
            _total_pnl([{"economic_pnl": None, "realized_pnl": "3", "unrealized_pnl": "-1"}]), 2.0)


if __name__ == "__main__":
    unittest.main()
