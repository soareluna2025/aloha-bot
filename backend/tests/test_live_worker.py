from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backend.app.db import Database
from backend.app.live_worker import LiveTradingEngine, LiveTradingPreflightError


class FakeSDK:
    def __init__(self, *, approved=True, closed_only=False):
        self.approved = approved
        self.closed_only = closed_only
        self.create_calls = []
        self.post_calls = []
        self.positions = []
        self.closed = False

    async def get_closed_only_mode(self):
        return self.closed_only

    async def get_trading_approvals_state(self):
        return {"is_fully_approved": self.approved}

    async def get_collateral_balance_allowance(self):
        return {"balance": "100000000"}

    async def list_wallet_open_orders_all(self):
        return []

    async def list_positions_all(self):
        return self.positions

    async def create_market_order(self, **kwargs):
        self.create_calls.append(kwargs)
        return {"signed": True}

    async def post_order(self, signed):
        self.post_calls.append(signed)
        return {
            "ok": True, "order_id": "exchange-live-worker",
            "status": "matched", "making_amount": "10",
            "taking_amount": "12.5", "trade_ids": [],
        }

    async def close(self):
        self.closed = True


class FakeMarketService:
    def __init__(self, now_text):
        self.now_text = now_text

    def get_match_state(self, source_id):
        return {
            "status": "matched", "market_scope": "over_0_5_goals_yes",
            "market_id": "market-1001", "condition_id": "condition-1001",
            "yes_asset_id": "asset-1001", "quote_valid": True,
            "quote_connection": "websocket",
            "quote_confirmed_at_utc": self.now_text,
            "book": {
                "depth_valid": True, "best_ask": "0.80", "best_bid": "0.10",
                "asks": [{"price": "0.80", "size": "1000"}],
                "bids": [{"price": "0.10", "size": "1000"}],
            },
        }

    async def fetch_fee_info(self, market):
        return {"supported": True, "rate": "0", "exponent": "1"}

    async def fetch_resolution(self, market):
        return {"resolved": False, "reason": "market_not_closed"}


class FakeTelegram:
    def __init__(self):
        self.messages = []

    def enqueue(self, event_id, message):
        self.messages.append((event_id, message))
        return True


class LiveTradingWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "live-worker.sqlite3")
        self.db.initialize()
        self.now = datetime.now(timezone.utc)
        self.stamp = self.now.isoformat().replace("+00:00", "Z")
        with self.db.connection() as conn:
            conn.execute("UPDATE bot_state SET state='running' WHERE id=1")
            match = {
                "source_match_id": "1001",
                "source": {"fixture_id": 1001},
                "home": {"name": "Home FC"},
                "away": {"name": "Away FC"},
                "kickoff_utc": self.stamp,
                "updated_at_utc": self.stamp,
                "status": "live", "status_short": "1H", "minute": 20,
                "score": {"home": 0, "away": 0},
                "cards": {"home_red": 0, "away_red": 0},
            }
            conn.execute(
                """INSERT INTO selected_matches
                   (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES (?,?,?,?,?)""",
                ("1001", 1, json.dumps(match), self.stamp, self.stamp),
            )
            conn.execute(
                """INSERT INTO match_eligibility
                   (source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)""",
                ("1001", self.stamp),
            )
        self.sdk = FakeSDK()
        self.telegram = FakeTelegram()
        self.market = FakeMarketService(self.stamp)
        self.engine = LiveTradingEngine(
            self.db, self.market, self.telegram,
            sdk_factory=lambda: self._sdk_factory(),
            geoblock_checker=lambda: self._geoblock(),
        )

    async def asyncTearDown(self):
        await self.engine.close()
        self.tmp.cleanup()

    async def _sdk_factory(self):
        return self.sdk

    async def _geoblock(self):
        return {"blocked": False, "ip": "192.0.2.10", "country": "US", "region": None}

    async def test_preflight_is_read_only_and_requires_approvals(self):
        self.sdk.approved = False
        with self.assertRaisesRegex(LiveTradingPreflightError, "approvals"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertTrue(self.sdk.closed)

    async def test_preflight_blocks_untracked_wallet_positions(self):
        self.sdk.positions = [{
            "condition_id": "manual-condition", "asset_id": "manual-asset",
            "current_size": "2",
        }]
        with self.assertRaisesRegex(LiveTradingPreflightError, "positions not owned"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_worker_consumes_saved_stake_and_posts_one_bounded_fak_buy(self):
        self.db.update_bot_settings(
            max_buy_price_cents=85, updated_at_utc=self.stamp,
            stake_mode="fixed", stake_amount_usdc=10,
        )
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(len(self.sdk.post_calls), 1)
        arguments = self.sdk.create_calls[0]
        self.assertEqual(arguments["side"], "BUY")
        self.assertEqual(arguments["order_type"], "FAK")
        self.assertEqual(arguments["max_price"], "0.85")
        self.assertEqual(arguments["max_spend"], "10")
        self.assertEqual(arguments["amount"], "10")
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT status,exchange_order_id FROM orders"
            ).fetchone()
        self.assertEqual(row["status"], "submitted")
        self.assertEqual(row["exchange_order_id"], "exchange-live-worker")

    async def test_geoblock_preflight_fails_closed_without_signing(self):
        async def blocked():
            return {"blocked": True, "ip": "192.0.2.10", "country": "US"}
        self.engine.geoblock_checker = blocked
        with self.assertRaisesRegex(LiveTradingPreflightError, "geoblock"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])


if __name__ == "__main__":
    unittest.main()
