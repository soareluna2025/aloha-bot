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
        self.assertIn("cumpărare", telegram.sent[0][1])

    def test_relayer_key_is_optional(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(relayer_api_key())


if __name__ == "__main__":
    unittest.main()
