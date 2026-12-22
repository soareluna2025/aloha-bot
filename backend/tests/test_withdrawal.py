from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import withdrawal
from backend.app.db import Database

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SETTINGS = {"reserve_usdc": "1000", "interval_hours": 2, "wallet": "Exodus"}


class Sdk:
    """Only the two reads the simulation may use; anything else raises."""

    def __init__(self, usdc, orders=()):
        self.usdc, self.orders = usdc, list(orders)

    async def get_collateral_balance_allowance(self):
        return {"balance": str(self.usdc * 1_000_000)}

    async def list_wallet_open_orders_all(self):
        return self.orders


class WithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.directory.name) / "t.sqlite3")
        self.db.initialize()
        self.sent = []

    def tearDown(self):
        self.directory.cleanup()

    def run_at(self, sdk, hours):
        return asyncio.run(withdrawal.run_once(
            self.db, sdk, NOW + timedelta(hours=hours), lambda *a: self.sent.append(a)))

    def test_simulates_only_the_surplus_when_due(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        self.assertIsNone(self.run_at(Sdk(1250), 1))
        self.assertIn("250.00 USDC", self.run_at(Sdk(1250), 2))
        self.assertEqual(len(self.sent), 1)

    def test_open_order_or_low_balance_withdraws_nothing(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        self.assertIn("Amânat", self.run_at(Sdk(5000, ["order"]), 2))
        self.assertIn("Nimic", self.run_at(Sdk(900), 4))
        self.assertEqual(self.sent, [])

    def test_reserve_below_fixed_stake_is_rejected_and_stop_disables(self):
        with self.assertRaises(ValueError):
            withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="1"), NOW)
        withdrawal.save(self.db, SETTINGS, NOW)
        withdrawal.stop(self.db)
        self.assertIsNone(self.run_at(Sdk(5000), 10))

    def test_telegram_message_is_delivered_by_the_outbox(self):
        stamp = "2026-12-23T12:00:00Z"
        self.assertTrue(self.db.enqueue_telegram_notification("withdraw-sim:v1:x", "m", stamp))
        self.assertEqual(len(self.db.claim_telegram_notifications(stamp)), 1)
