from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backend.app.db import Database
from backend.app.live_worker import LiveTradingEngine


class NoMarketData:
    def __init__(self):
        self.calls = []

    def get_match_state(self, *args, **kwargs):
        self.calls.append("get_match_state")
        raise AssertionError("Public market data must not be called")

    async def fetch_fee_info(self, *args, **kwargs):
        self.calls.append("fetch_fee_info")
        raise AssertionError("Public fee endpoint must not be called")

    async def fetch_resolution(self, *args, **kwargs):
        self.calls.append("fetch_resolution")
        raise AssertionError("Public resolution endpoint must not be called")


class PrivateMarketDataRemovalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "live-worker.sqlite3")
        self.db.initialize()
        self.market = NoMarketData()
        self.engine = LiveTradingEngine(self.db, self.market, object(), sdk_factory=lambda: None)

    async def asyncTearDown(self):
        await self.engine.close()
        self.tmp.cleanup()

    async def test_live_entry_fails_closed_without_private_market_data(self):
        await self.engine._maybe_buy(object(), datetime.now(timezone.utc), "2026-12-18T00:00:00Z")
        self.assertEqual(self.market.calls, [])

    async def test_existing_position_is_not_modified_without_private_market_data(self):
        await self.engine._manage_position(
            object(),
            {"id": "position-1", "source_match_id": "fixture-1", "filled_shares": "1"},
            pending_position_ids=set(),
            now_utc="2026-12-18T00:00:00Z",
        )
        self.assertEqual(self.market.calls, [])


if __name__ == "__main__":
    unittest.main()
