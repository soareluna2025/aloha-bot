from __future__ import annotations

import asyncio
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
        self.account_trades = []
        self.posted_event = asyncio.Event()
        self.open_orders = []
        self.cancel_calls = []
        self.balance = "100000000"
        self.redeem_calls = []
        self.order_response = {
            "ok": True, "order_id": "exchange-live-worker",
            "status": "matched", "making_amount": "10",
            "taking_amount": "12.5", "trade_ids": [],
        }
        self.closed = False

    async def get_closed_only_mode(self):
        return self.closed_only

    async def get_trading_approvals_state(self):
        return {"is_fully_approved": self.approved}

    async def get_collateral_balance_allowance(self):
        return {"balance": self.balance}

    async def list_wallet_open_orders_all(self):
        return list(self.open_orders)

    async def cancel_wallet_orders(self, order_ids):
        self.cancel_calls.append(list(order_ids))
        self.open_orders = [item for item in self.open_orders if item.get("id") not in order_ids]
        return {"canceled": list(order_ids)}

    async def list_positions_all(self):
        return self.positions

    async def create_market_order(self, **kwargs):
        self.create_calls.append(kwargs)
        return {"signed": True}

    async def post_order(self, signed):
        self.post_calls.append(signed)
        self.posted_event.set()
        return self.order_response

    async def list_account_trades_all(self, *, asset_id=None, market=None, after=None):
        return list(self.account_trades)

    async def get_order(self, order_id):
        return None

    async def redeem_positions(self, *, condition_id):
        self.redeem_calls.append(condition_id)
        self.positions = []
        return {"transaction_hash": "0xredeemed"}

    async def close(self):
        self.closed = True


class FakeMarketService:
    def __init__(self, now_text):
        self.now_text = now_text
        self.best_bid = "0.10"
        self.tick_size = "0.0001"
        self.resolution = {"resolved": False, "reason": "market_not_closed"}

    def get_match_state(self, source_id):
        return {
            "status": "matched", "market_scope": "over_0_5_goals_yes",
            "market_id": "market-1001", "condition_id": "condition-1001",
            "yes_asset_id": "asset-1001", "quote_valid": True,
            "quote_connection": "websocket",
            "quote_confirmed_at_utc": self.now_text,
            "book": {
                "depth_valid": True, "tick_size": self.tick_size, "best_ask": "0.80", "best_bid": self.best_bid,
                "asks": [{"price": "0.80", "size": "1000"}],
                "bids": [{"price": "0.10", "size": "1000"}],
            },
        }

    async def fetch_fee_info(self, market):
        return {"supported": True, "rate": "0", "exponent": "1"}

    async def fetch_resolution(self, market):
        return self.resolution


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
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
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

    async def test_legacy_running_bot_state_does_not_activate_live_worker(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE bot_state SET state='running' WHERE id=1")
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        self.assertEqual(self.engine._bot_state(), "stopped")
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_worker_cycle_checks_low_queue_telegram_warning(self):
        self.sdk.approved = False
        await self.engine.run_once(sdk=self.sdk)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT event_id FROM telegram_outbox WHERE event_id LIKE 'live-queue-low:v1:%'"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_preflight_is_read_only_and_requires_approvals(self):
        self.sdk.approved = False
        with self.assertRaisesRegex(LiveTradingPreflightError, "approvals"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertTrue(self.sdk.closed)

    async def test_preflight_blocks_wallet_share_amount_mismatch(self):
        await self._create_open_position()
        self.sdk.positions[0]["current_size"] = "4"
        with self.assertRaisesRegex(LiveTradingPreflightError, "positions not owned"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_preflight_requires_closed_only_mode_explicitly_false(self):
        self.sdk.closed_only = None
        with self.assertRaisesRegex(LiveTradingPreflightError, "could not be confirmed disabled"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_worker_does_not_submit_when_approval_gate_is_closed(self):
        self.sdk.approved = False
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertTrue(any("trading_approvals_missing" in message for _, message in self.telegram.messages))

    async def test_preflight_allows_existing_position_with_no_free_collateral(self):
        await self._create_open_position()
        self.sdk.balance = "0"
        result = await self.engine.preflight()
        self.assertTrue(result["live_work_pending"])
        self.assertFalse(result["entry_budget_ready"])

    async def test_preflight_rejects_unfunded_fixed_stake_before_new_entries(self):
        self.db.update_bot_settings(
            max_buy_price_cents=85, updated_at_utc=self.stamp,
            stake_mode="fixed", stake_amount_usdc=10,
        )
        self.sdk.balance = "5000000"
        with self.assertRaisesRegex(LiveTradingPreflightError, "below the saved fixed stake"):
            await self.engine.preflight()
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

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

    async def _create_open_position(self, source_id="1001"):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key=f"live-buy:position:{source_id}",
            source_match_id=source_id, match_name="Home FC vs Away FC",
            market="Over 0.5 Goals YES", market_id="market-1001",
            condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": source_id},
            request={"side": "BUY", "order_type": "FAK"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission(
            intent["order_id"], status="submitted",
            exchange_order_id="exchange-entry", response={"accepted": True},
            submitted_at_utc=self.stamp,
        )
        self.db.record_live_order_fills(
            intent["order_id"],
            [{"trade_id": "entry-fill", "side": "BUY", "shares": "5",
              "price": "0.80", "fee": "0", "filled_at_utc": self.stamp}],
            self.stamp, terminal_status="filled",
        )
        self.sdk.positions = [{
            "condition_id": "condition-1001", "asset_id": "asset-1001",
            "current_size": "5",
        }]
        return intent

    async def test_goal_confirmed_and_bid_at_99_cents_creates_bounded_fak_sell(self):
        intent = await self._create_open_position()
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.99"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.sdk.create_calls), 1)
        arguments = self.sdk.create_calls[0]
        self.assertEqual(arguments["side"], "SELL")
        self.assertEqual(arguments["order_type"], "FAK")
        self.assertEqual(arguments["min_price"], "0.99")
        self.assertEqual(arguments["shares"], "5")
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT side,status FROM orders WHERE idempotency_key LIKE 'live-sell:%'"
            ).fetchone()
        self.assertEqual(row["side"], "SELL")
        self.assertEqual(row["status"], "submitted")

    async def test_normal_sell_uses_saved_minimum_price_to_two_decimal_cents(self):
        await self._create_open_position()
        self.db.update_bot_settings(
            85, self.stamp, min_sell_price_cents_x100=9875,
        )
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.9875"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(self.sdk.create_calls[0]["side"], "SELL")
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.9875")

    async def test_normal_sell_does_not_lower_99_99_floor_when_market_tick_cannot_represent_it(self):
        await self._create_open_position()
        self.db.update_bot_settings(
            85, self.stamp, min_sell_price_cents_x100=9999,
        )
        self.market.tick_size = "0.001"
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.999"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_normal_sell_rounds_minimum_up_to_valid_market_tick(self):
        await self._create_open_position()
        self.db.update_bot_settings(
            85, self.stamp, min_sell_price_cents_x100=9912,
        )
        self.market.tick_size = "0.001"
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.992"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.992")

    async def test_normal_sell_waits_when_bid_is_below_saved_minimum(self):
        await self._create_open_position()
        self.db.update_bot_settings(
            85, self.stamp, min_sell_price_cents_x100=9875,
        )
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.9874"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_partial_sell_keeps_engine_on_current_match_until_all_shares_are_sold(self):
        position_intent = await self._create_open_position()
        position = self.db.live_open_positions()[0]
        sell_intent = self.db.prepare_live_sell_intent(
            idempotency_key="test-partial-sell-before-next-match",
            position_id=position["id"],
            request={"asset_id": "asset-1001", "side": "SELL", "shares": "5", "min_price": "0.99", "order_type": "FAK"},
            now_utc=self.stamp,
        )
        self.db.record_live_order_fills(
            sell_intent["order_id"],
            [{"trade_id": "partial-sell-fill", "side": "SELL", "shares": "3",
              "price": "0.99", "fee": "0", "filled_at_utc": self.stamp}],
            self.stamp, terminal_status="filled",
        )
        self.sdk.positions = [{
            "condition_id": "condition-1001", "asset_id": "asset-1001",
            "current_size": "2",
        }]
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.99"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.db.live_open_positions()), 1)
        self.assertEqual(self.db.live_open_positions()[0]["filled_shares"], "2")
        self.assertEqual([item["side"] for item in self.sdk.create_calls], ["SELL"])
        self.assertEqual(self.sdk.create_calls[0]["shares"], "2")
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.99")

    async def test_stop_sells_at_99_without_strategy_signal_and_never_redeems(self):
        await self._create_open_position()
        self.market.best_bid = "0.10"
        self.market.resolution = {"resolved": True, "outcome": "yes"}
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
            conn.execute(
                """UPDATE match_eligibility SET state='eligible',reason=NULL,
                   updated_at_utc=? WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(self.sdk.create_calls[0]["side"], "SELL")
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.99")
        self.assertEqual(self.sdk.create_calls[0]["shares"], "5")
        self.assertEqual(self.sdk.redeem_calls, [])
        self.assertEqual(self.sdk.post_calls, [{"signed": True}])
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_stop_rechecks_geoblock_before_sell_even_when_previous_gate_was_open(self):
        await self._create_open_position()
        self.engine._trading_allowed = True
        self.engine._geoblock_allowed = True
        self.engine._last_geoblock_check = self.now

        async def blocked_geoblock():
            return {"blocked": True, "ip": "192.0.2.10", "country": "US"}

        self.engine.geoblock_checker = blocked_geoblock
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")

        await self.engine.run_once(sdk=self.sdk)

        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_stop_detects_position_sold_manually_and_does_not_submit_duplicate_sell(self):
        await self._create_open_position()
        self.sdk.positions = []
        self.sdk.account_trades = [{
            "id": "manual-sell-fill-1", "side": "SELL", "size": "5",
            "price": "0.97", "fee_rate_bps": "0", "trader_side": "TAKER",
            "matched_at": self.stamp, "taker_order_id": "manual-sell-order",
        }]
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.db.live_open_positions(), [])
        self.assertEqual(self.engine._bot_state(), "stopped")

    async def test_stop_reconciles_manual_partial_sale_before_selling_only_remaining_shares(self):
        await self._create_open_position()
        self.sdk.positions = [{
            "condition_id": "condition-1001", "asset_id": "asset-1001",
            "current_size": "2",
        }]
        self.sdk.account_trades = [{
            "id": "manual-sell-fill-2", "side": "SELL", "size": "3",
            "price": "0.97", "fee_rate_bps": "0", "trader_side": "TAKER",
            "matched_at": self.stamp, "taker_order_id": "manual-sell-order-2",
        }]
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(self.sdk.create_calls[0]["side"], "SELL")
        self.assertEqual(self.sdk.create_calls[0]["shares"], "2")
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.99")
        with self.db.connection() as conn:
            external = conn.execute(
                "SELECT status,filled_shares FROM orders WHERE idempotency_key LIKE 'live-external-sell:%'"
            ).fetchone()
        self.assertEqual(external["status"], "filled")
        self.assertEqual(external["filled_shares"], "3")

    async def test_worker_wakes_immediately_after_start_notification(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        worker = asyncio.create_task(self.engine.run())
        try:
            await asyncio.sleep(0)
            with self.db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            self.engine.notify_start()
            await asyncio.wait_for(self.sdk.posted_event.wait(), timeout=0.75)
            self.assertEqual(len(self.sdk.create_calls), 1)
            self.assertEqual(self.sdk.create_calls[0]["side"], "BUY")
        finally:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    async def test_stop_during_buy_signing_blocks_post_order(self):
        class BlockingSignSDK(FakeSDK):
            def __init__(self):
                super().__init__()
                self.sign_started = asyncio.Event()
                self.release_sign = asyncio.Event()

            async def create_market_order(self, **kwargs):
                self.create_calls.append(kwargs)
                self.sign_started.set()
                await self.release_sign.wait()
                return {"signed": True}

        self.sdk = BlockingSignSDK()
        self.engine.sdk_factory = lambda: self._sdk_factory()
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await asyncio.wait_for(self.sdk.sign_started.wait(), timeout=1.0)

        stop = asyncio.create_task(self.engine.request_stop(self.stamp))
        for _ in range(100):
            if self.engine._bot_state() == "stopping":
                break
            await asyncio.sleep(0)
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertFalse(stop.done())

        self.sdk.release_sign.set()
        await asyncio.wait_for(cycle, timeout=1.0)
        result = await asyncio.wait_for(stop, timeout=1.0)

        self.assertTrue(result["ok"])
        self.assertEqual(self.sdk.create_calls[0]["side"], "BUY")
        self.assertEqual(self.sdk.post_calls, [])
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT o.status,m.last_error FROM orders o
                   LEFT JOIN live_order_metadata m ON m.order_id=o.id
                   WHERE o.side='BUY' ORDER BY o.created_at_utc DESC LIMIT 1"""
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "rejected")
        self.assertIn("submission_blocked_before_post", row["last_error"])
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(self.engine._bot_state(), "stopped")

    async def test_stop_during_buy_post_waits_for_result_and_never_reposts(self):
        class BlockingPostSDK(FakeSDK):
            def __init__(self):
                super().__init__()
                self.post_started = asyncio.Event()
                self.release_post = asyncio.Event()

            async def post_order(self, signed):
                self.post_calls.append(signed)
                self.post_started.set()
                await self.release_post.wait()
                self.posted_event.set()
                return self.order_response

        self.sdk = BlockingPostSDK()
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await asyncio.wait_for(self.sdk.post_started.wait(), timeout=1.0)

        stop = asyncio.create_task(self.engine.request_stop(self.stamp))
        for _ in range(100):
            if self.engine._bot_state() == "stopping":
                break
            await asyncio.sleep(0)
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertFalse(stop.done())

        self.sdk.release_post.set()
        await asyncio.wait_for(cycle, timeout=1.0)
        result = await asyncio.wait_for(stop, timeout=1.0)

        self.assertTrue(result["ok"])
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(self.engine._bot_state(), "stopping")
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT status FROM orders WHERE side='BUY' ORDER BY created_at_utc DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(row["status"], "submitted")

    async def test_stop_during_opportunity_scan_interrupts_before_wallet_position_scan(self):
        class BlockingScanSDK(FakeSDK):
            def __init__(self):
                super().__init__()
                self.scan_started = asyncio.Event()
                self.release_scan = asyncio.Event()
                self.position_scan_calls = 0

            async def list_wallet_open_orders_all(self):
                self.scan_started.set()
                await self.release_scan.wait()
                return []

            async def list_positions_all(self):
                self.position_scan_calls += 1
                return self.positions

        self.sdk = BlockingScanSDK()
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await asyncio.wait_for(self.sdk.scan_started.wait(), timeout=1.0)

        stop = asyncio.create_task(self.engine.request_stop(self.stamp))
        for _ in range(100):
            if self.engine._bot_state() == "stopping":
                break
            await asyncio.sleep(0)
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertFalse(stop.done())

        self.sdk.release_scan.set()
        await asyncio.wait_for(cycle, timeout=1.0)
        result = await asyncio.wait_for(stop, timeout=1.0)

        self.assertTrue(result["ok"])
        self.assertEqual(self.sdk.position_scan_calls, 0)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.engine._bot_state(), "stopped")

    async def test_stop_state_is_persisted_immediately_and_waits_for_active_cycle(self):
        await self.engine._cycle_lock.acquire()
        task = asyncio.create_task(self.engine.request_stop(self.stamp))
        await asyncio.sleep(0)
        self.assertEqual(self.engine._bot_state(), "stopping")
        self.assertFalse(task.done())
        self.engine._cycle_lock.release()
        result = await task
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(self.engine._bot_state(), "stopped")

    async def test_stop_request_keeps_live_position_in_stopping_state(self):
        await self._create_open_position()
        result = await self.engine.request_stop(self.stamp)
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "stopping")
        self.assertEqual(self.engine._bot_state(), "stopping")

    async def test_stop_cancels_only_tracked_engine_order_before_reconciliation(self):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key="live-buy:stop-cancel-test",
            source_match_id="1001", match_name="Home FC vs Away FC",
            market="Over 0.5 Goals YES", market_id="market-1001",
            condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": "1001"},
            request={"side": "BUY", "order_type": "FAK"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission(
            intent["order_id"], status="submitted",
            exchange_order_id="exchange-pending-stop",
            response={"accepted": True, "shares": "1", "trade_ids": []},
            submitted_at_utc=self.stamp,
        )
        self.sdk.open_orders = [{"id": "exchange-pending-stop", "side": "BUY"}, {"id": "manual-order", "side": "BUY"}]
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.cancel_calls, [["exchange-pending-stop"]])
        self.assertEqual(self.sdk.open_orders, [{"id": "manual-order", "side": "BUY"}])
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.engine._bot_state(), "stopping")

    async def test_stop_during_redemption_preflight_blocks_redeem_and_switches_to_stop_sell(self):
        await self._create_open_position()
        self.market.resolution = {"resolved": True, "outcome": "yes"}
        geoblock_started = asyncio.Event()
        release_geoblock = asyncio.Event()
        calls = 0

        async def delayed_geoblock():
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"blocked": False, "ip": "192.0.2.10", "country": "US"}
            geoblock_started.set()
            await release_geoblock.wait()
            return {"blocked": False, "ip": "192.0.2.10", "country": "US"}

        self.engine.geoblock_checker = delayed_geoblock
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await asyncio.wait_for(geoblock_started.wait(), timeout=1.0)

        stop = asyncio.create_task(self.engine.request_stop(self.stamp))
        for _ in range(100):
            if self.engine._bot_state() == "stopping":
                break
            await asyncio.sleep(0)
        self.assertEqual(self.engine._bot_state(), "stopping")

        release_geoblock.set()
        await asyncio.wait_for(cycle, timeout=1.0)
        result = await asyncio.wait_for(stop, timeout=1.0)

        self.assertTrue(result["ok"])
        self.assertEqual(self.sdk.redeem_calls, [])
        self.assertEqual(len(self.sdk.create_calls), 1)
        self.assertEqual(self.sdk.create_calls[0]["side"], "SELL")
        self.assertEqual(self.sdk.create_calls[0]["min_price"], "0.99")
        self.assertEqual(self.engine._bot_state(), "stopping")

    async def test_ambiguous_redemption_blocks_any_followup_sell(self):
        intent = await self._create_open_position()
        position = self.db.live_open_positions()[0]
        self.db.mark_live_redeem_started(position["id"], self.stamp)
        self.db.mark_live_redeem_unknown(position["id"], self.stamp, "timeout")
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=?
                   WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.99"
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.db.live_open_positions()[0]["redeem_status"],
                         "reconciliation_required")

    async def test_confirmed_yes_resolution_redeems_once_and_closes_position(self):
        await self._create_open_position()
        self.market.resolution = {"resolved": True, "outcome": "yes"}
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.redeem_calls, ["condition-1001"])
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT p.status,m.redeem_status,m.redeem_tx_hash
                   FROM positions p JOIN live_position_metadata m ON m.position_id=p.id"""
            ).fetchone()
            payout = conn.execute(
                "SELECT amount FROM capital_ledger WHERE external_ref='live-redeem:' || (SELECT id FROM positions)"
            ).fetchone()
        self.assertEqual(row["status"], "closed")
        self.assertEqual(row["redeem_status"], "redeemed")
        self.assertEqual(row["redeem_tx_hash"], "0xredeemed")
        self.assertEqual(payout["amount"], "5")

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
