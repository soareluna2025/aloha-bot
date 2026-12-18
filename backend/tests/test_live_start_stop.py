"""START / STOP contract for the LIVE engine.

Every test uses fakes only. No real order is ever signed, posted or redeemed.
Blocked operations are simulated with asyncio gates so that STOP is proven to answer
while signing, POST, reads and reconciliation are still unfinished.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backend.app.bot_control import bot_dashboard_status
from backend.app.db import Database, LiveEngineStopped
from backend.app.live_control import LiveControl, LiveStartRefused
from backend.app.live_worker import LiveTradingEngine, LiveTradingPreflightError
from backend.tests.test_live_worker import FakeMarketService, FakeSDK, FakeTelegram


class GatedSDK(FakeSDK):
    """FakeSDK that records every call and can hold any call open until released."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.calls: list[str] = []
        self.gates: dict[str, asyncio.Event] = {}
        self.entered: dict[str, asyncio.Event] = {}
        self.fail: dict[str, Exception] = {}

    def entered_event(self, name: str) -> asyncio.Event:
        return self.entered.setdefault(name, asyncio.Event())

    def hold(self, name: str) -> asyncio.Event:
        gate = self.gates.setdefault(name, asyncio.Event())
        return gate

    async def _enter(self, name: str) -> None:
        self.calls.append(name)
        self.entered_event(name).set()
        gate = self.gates.get(name)
        if gate is not None:
            await gate.wait()
        if name in self.fail:
            raise self.fail[name]

    async def get_closed_only_mode(self):
        await self._enter("get_closed_only_mode")
        return await super().get_closed_only_mode()

    async def get_trading_approvals_state(self):
        await self._enter("get_trading_approvals_state")
        return await super().get_trading_approvals_state()

    async def get_collateral_balance_allowance(self):
        await self._enter("get_collateral_balance_allowance")
        return await super().get_collateral_balance_allowance()

    async def list_wallet_open_orders_all(self):
        await self._enter("list_wallet_open_orders_all")
        return await super().list_wallet_open_orders_all()

    async def list_positions_all(self):
        await self._enter("list_positions_all")
        return await super().list_positions_all()

    async def create_market_order(self, **kwargs):
        await self._enter("create_market_order")
        return await super().create_market_order(**kwargs)

    async def post_order(self, signed):
        await self._enter("post_order")
        return await super().post_order(signed)

    async def list_account_trades_all(self, *, asset_id=None, market=None, after=None):
        await self._enter("list_account_trades_all")
        return await super().list_account_trades_all(asset_id=asset_id, market=market, after=after)

    async def get_order(self, order_id):
        await self._enter("get_order")
        return await super().get_order(order_id)

    async def redeem_positions(self, *, condition_id):
        await self._enter("redeem_positions")
        return await super().redeem_positions(condition_id=condition_id)


class GatedMarketService(FakeMarketService):
    def __init__(self, now_text):
        super().__init__(now_text)
        self.resolution_gate: asyncio.Event | None = None
        self.resolution_entered = asyncio.Event()

    async def fetch_resolution(self, market):
        self.resolution_entered.set()
        if self.resolution_gate is not None:
            await self.resolution_gate.wait()
        return await super().fetch_resolution(market)


async def _wait(event: asyncio.Event, timeout: float = 2.0) -> None:
    await asyncio.wait_for(event.wait(), timeout)


class LiveStartStopBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "start-stop.sqlite3")
        self.db.initialize()
        self.now = datetime.now(timezone.utc)
        self.stamp = self.now.isoformat().replace("+00:00", "Z")
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            match = {
                "source_match_id": "1001", "source": {"fixture_id": 1001},
                "home": {"name": "Home FC"}, "away": {"name": "Away FC"},
                "kickoff_utc": self.stamp, "updated_at_utc": self.stamp,
                "status": "live", "status_short": "1H", "minute": 20,
                "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
            }
            conn.execute(
                """INSERT INTO selected_matches
                   (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES (?,?,?,?,?)""",
                ("1001", 1, json.dumps(match), self.stamp, self.stamp),
            )
            conn.execute(
                "INSERT INTO match_eligibility (source_match_id,state,updated_at_utc) VALUES (?, 'eligible', ?)",
                ("1001", self.stamp),
            )
        self.sdk = GatedSDK()
        self.market = GatedMarketService(self.stamp)
        self.telegram = FakeTelegram()
        self.sdk_factory_calls = 0
        self.engine = LiveTradingEngine(
            self.db, self.market, self.telegram,
            sdk_factory=self._sdk_factory, geoblock_checker=self._geoblock,
        )
        self.control = LiveControl(self.db, self.engine)

    async def asyncTearDown(self):
        await self.engine.close()
        self.tmp.cleanup()

    async def _sdk_factory(self):
        self.sdk_factory_calls += 1
        return self.sdk

    async def _geoblock(self):
        return {"blocked": False, "ip": "192.0.2.10", "country": "US", "region": None}

    def _order_rows(self):
        with self.db.connection() as conn:
            return [dict(r) for r in conn.execute("SELECT id,side,status FROM orders ORDER BY created_at_utc")]

    def _state(self):
        return self.db.live_engine_control()

    async def _create_open_position(self):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key="live-buy:position:1001", source_match_id="1001",
            match_name="Home FC vs Away FC", market="Over 0.5 Goals YES",
            market_id="market-1001", condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": "1001"},
            request={"side": "BUY", "order_type": "FAK"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission(
            intent["order_id"], status="submitted", exchange_order_id="exchange-entry",
            response={"accepted": True}, submitted_at_utc=self.stamp,
        )
        self.db.record_live_order_fills(
            intent["order_id"],
            [{"trade_id": "entry-fill", "side": "BUY", "shares": "5", "price": "0.80",
              "fee": "0", "filled_at_utc": self.stamp}],
            self.stamp, terminal_status="filled",
        )
        self.sdk.positions = [{"condition_id": "condition-1001", "asset_id": "asset-1001",
                               "current_size": "5"}]
        return intent

    async def _start(self, **overrides):
        async def wallet_sync():
            return {}
        kwargs = {"wallet_sync": wallet_sync, "readiness": lambda: (True, [])}
        kwargs.update(overrides)
        return await self.control.start(**kwargs)

    def _stop_the_engine(self):
        """Put the engine in the stopped state through the real STOP path."""
        return self.control.stop()


class StopIsImmediateTests(LiveStartStopBase):
    """Criteria 1-5: STOP answers at once, whatever the worker is doing."""

    async def test_stop_answers_immediately_during_an_active_cycle(self):
        gate = self.sdk.hold("list_wallet_open_orders_all")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("list_wallet_open_orders_all"))
        started = time.monotonic()
        result = self.control.stop()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertFalse(cycle.done(), "the cycle is still blocked, STOP did not wait for it")
        self.assertEqual(self._state()["state"], "stopped")
        self.assertTrue(result["was_active"])
        self.assertTrue(self.engine.halted)
        gate.set()
        await cycle
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        # The blocked read finished, but nothing new started after it.
        self.assertEqual(self.sdk.calls.count("list_wallet_open_orders_all"), 1)
        self.assertNotIn("list_positions_all", self.sdk.calls)
        self.assertNotIn("create_market_order", self.sdk.calls)

    async def test_stop_has_no_lock_to_wait_for(self):
        self.assertFalse(hasattr(self.engine, "_cycle_lock"))
        self.assertFalse(hasattr(self.control, "_lock"))

    async def test_stop_answers_immediately_during_signing(self):
        gate = self.sdk.hold("create_market_order")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("create_market_order"))
        started = time.monotonic()
        self.control.stop()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(cycle.done())
        gate.set()
        await cycle
        # Signing finished after STOP, so the POST is never sent.
        self.assertEqual(self.sdk.post_calls, [])
        self.assertNotIn("post_order", self.sdk.calls)
        rows = self._order_rows()
        self.assertEqual([r["status"] for r in rows], ["pending_submit"])

    async def test_stop_answers_immediately_during_a_post_already_started(self):
        gate = self.sdk.hold("post_order")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("post_order"))
        started = time.monotonic()
        self.control.stop()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(cycle.done(), "STOP did not wait for the POST")
        calls_at_stop = list(self.sdk.calls)
        gate.set()
        await cycle
        # The POST that had already begun finished and its result is recorded...
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.assertEqual(self._order_rows()[0]["status"], "submitted")
        # ...but absolutely nothing else was started afterwards.
        self.assertEqual(self.sdk.calls, calls_at_stop)
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.calls, calls_at_stop)

    async def test_signing_finished_after_stop_and_a_fast_restart_still_cannot_post(self):
        gate = self.sdk.hold("create_market_order")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("create_market_order"))
        epoch_before = self._state()["epoch"]
        self.control.stop()
        # A complete START happens while the old cycle is still signing.
        new_epoch = self.db.commit_live_start(self._state()["epoch"], self.stamp, "restart", {})
        self.assertIsNotNone(new_epoch)
        self.engine.wake()
        self.assertEqual(self._state()["state"], "running")
        gate.set()
        await cycle
        self.assertGreater(new_epoch, epoch_before)
        self.assertEqual(self.sdk.post_calls, [])
        self.assertNotIn("post_order", self.sdk.calls)

    async def test_no_new_polymarket_read_or_write_starts_after_stop(self):
        gate = self.sdk.hold("list_wallet_open_orders_all")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("list_wallet_open_orders_all"))
        calls_at_stop = list(self.sdk.calls)
        self.control.stop()
        gate.set()
        await cycle
        self.assertEqual(self.sdk.calls, calls_at_stop)
        for _ in range(3):
            await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.calls, calls_at_stop)

    async def test_stop_during_reconciliation_discards_the_result_and_keeps_the_order_pending(self):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key="live-buy:recon", source_match_id="1001",
            match_name="Home FC vs Away FC", market="Over 0.5 Goals YES",
            market_id="market-1001", condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": "1001"}, request={"side": "BUY"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission(
            intent["order_id"], status="submitted", exchange_order_id="exchange-x",
            response={"accepted": True}, submitted_at_utc=self.stamp,
        )
        gate = self.sdk.hold("list_account_trades_all")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("list_account_trades_all"))
        self.control.stop()
        gate.set()
        await cycle
        self.assertNotIn("get_order", self.sdk.calls)
        self.assertEqual(len(self.db.live_orders_requiring_reconciliation()), 1)

    async def test_stop_during_resolution_check_never_redeems(self):
        await self._create_open_position()
        self.market.resolution = {"resolved": True, "outcome": "yes"}
        self.market.resolution_gate = asyncio.Event()
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.market.resolution_entered)
        self.control.stop()
        self.market.resolution_gate.set()
        await cycle
        self.assertEqual(self.sdk.redeem_calls, [])
        self.assertNotIn("redeem_positions", self.sdk.calls)
        self.assertEqual(self.db.live_open_positions()[0]["redeem_status"], "not_started")

    async def test_stop_during_redeem_geoblock_check_prevents_followup_sdk_reads(self):
        await self._create_open_position()
        self.market.resolution = {"resolved": True, "outcome": "yes"}
        self.engine._last_geoblock_check = self.now
        entered = asyncio.Event()
        release = asyncio.Event()

        async def blocked_geoblock():
            entered.set()
            await release.wait()
            return {"blocked": False, "ip": "192.0.2.10", "country": "US"}

        self.engine.geoblock_checker = blocked_geoblock
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(entered)
        calls_at_stop = list(self.sdk.calls)
        self.control.stop()
        release.set()
        await cycle

        self.assertEqual(self.sdk.calls, calls_at_stop)
        self.assertEqual(self.sdk.redeem_calls, [])
        self.assertEqual(self.db.live_open_positions()[0]["redeem_status"], "not_started")


class WorkerStaysIdleTests(LiveStartStopBase):
    """Criterion 6: completely inactive until START."""

    async def test_stopped_cycle_touches_nothing(self):
        self.control.stop()
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.calls, [])
        self.assertEqual(self.sdk_factory_calls, 0)
        self.assertEqual(self.telegram.messages, [])

    async def test_background_loop_never_connects_while_stopped(self):
        self.control.stop()
        ticks = 0

        async def fast_sleep(_seconds):
            nonlocal ticks
            ticks += 1
            await asyncio.sleep(0)

        self.engine.sleep = fast_sleep
        loop = asyncio.create_task(self.engine.run())
        while ticks < 25:
            await asyncio.sleep(0)
        loop.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await loop
        self.assertEqual(self.sdk_factory_calls, 0)
        self.assertEqual(self.sdk.calls, [])

    async def test_position_ready_to_sell_is_not_managed_while_stopped(self):
        await self._create_open_position()
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE match_eligibility SET state='disqualified',
                   reason='goal_confirmed_after_grace_period',updated_at_utc=? WHERE source_match_id='1001'""",
                (self.stamp,),
            )
        self.market.best_bid = "0.99"
        self.control.stop()
        for _ in range(3):
            await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.calls, [])
        self.assertEqual(self.sdk.redeem_calls, [])

    async def test_only_start_reactivates_the_worker(self):
        self.control.stop()
        await self.engine.run_once(sdk=self.sdk)
        self.assertEqual(self.sdk.calls, [])
        await self._start()
        self.assertFalse(self.engine.halted)
        await self.engine.run_once(sdk=self.sdk)
        self.assertIn("list_wallet_open_orders_all", self.sdk.calls)


class StartSequenceTests(LiveStartStopBase):
    """Criterion 7 and the failure rule: START verifies first, stays stopped on any failure."""

    async def test_start_runs_the_required_steps_in_order_before_waking_the_worker(self):
        self.control.stop()
        events: list[str] = []
        engine = self.engine

        async def wallet_sync():
            events.append("wallet_sync")
            self.assertTrue(engine.halted)

        def readiness():
            events.append("readiness")
            return True, []

        originals = {name: getattr(engine, name) for name in
                     ("sync_wallet_state", "reconcile_for_start", "preflight")}

        def wrap(name):
            async def inner(*args, **kwargs):
                events.append(name)
                self.assertEqual(self._state()["state"], "stopped")
                self.assertTrue(engine.halted)
                return await originals[name](*args, **kwargs)
            return inner

        for name in originals:
            setattr(engine, name, wrap(name))
        real_commit = self.db.commit_live_start

        def commit(*args, **kwargs):
            events.append("persist_running")
            self.assertTrue(engine.halted, "worker must still be asleep when running is persisted")
            return real_commit(*args, **kwargs)

        self.db.commit_live_start = commit
        result = await self.control.start(wallet_sync=wallet_sync, readiness=readiness)
        self.assertEqual(events, ["wallet_sync", "readiness", "sync_wallet_state",
                                  "reconcile_for_start", "preflight", "persist_running"])
        self.assertEqual(result["state"], "running")
        self.assertEqual(self._state()["state"], "running")
        self.assertFalse(engine.halted)

    async def test_failed_preflight_leaves_the_engine_stopped(self):
        self.control.stop()
        epoch = self._state()["epoch"]
        self.sdk.approved = False
        with self.assertRaises(LiveTradingPreflightError):
            await self._start()
        self.assertEqual(self._state()["state"], "stopped")
        self.assertEqual(self._state()["epoch"], epoch)
        self.assertTrue(self.engine.halted)

    async def test_account_not_ready_leaves_the_engine_stopped(self):
        self.control.stop()
        with self.assertRaises(LiveStartRefused) as raised:
            await self._start(readiness=lambda: (False, ["polymarket_not_authenticated"]))
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(self._state()["state"], "stopped")
        self.assertTrue(self.engine.halted)

    async def test_failed_wallet_sync_leaves_the_engine_stopped(self):
        self.control.stop()
        self.sdk.fail["list_positions_all"] = RuntimeError("network down")
        with self.assertRaises(RuntimeError):
            await self._start()
        self.assertEqual(self._state()["state"], "stopped")
        self.assertTrue(self.engine.halted)

    async def test_failed_reconciliation_leaves_the_engine_stopped(self):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key="live-buy:recon-fail", source_match_id="1001",
            match_name="Home FC vs Away FC", market="Over 0.5 Goals YES",
            market_id="market-1001", condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": "1001"}, request={"side": "BUY"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission(
            intent["order_id"], status="submitted", exchange_order_id="exchange-x",
            response={"accepted": True}, submitted_at_utc=self.stamp,
        )
        self.control.stop()
        self.sdk.fail["list_account_trades_all"] = RuntimeError("trades unavailable")
        with self.assertRaises(RuntimeError):
            await self._start()
        self.assertEqual(self._state()["state"], "stopped")
        self.assertTrue(self.engine.halted)

    async def test_start_is_refused_unless_the_engine_is_stopped(self):
        with self.assertRaises(LiveStartRefused) as raised:
            await self._start()
        self.assertEqual(raised.exception.code, "bot_not_stopped")


class StartRaceTests(LiveStartStopBase):
    """Criterion 8: a late START cannot undo a STOP."""

    async def test_stop_during_start_cancels_it_and_the_engine_stays_stopped(self):
        self.control.stop()
        epoch_at_start = self._state()["epoch"]
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def slow_wallet_sync():
            entered.set()
            await gate.wait()

        starting = asyncio.create_task(self._start(wallet_sync=slow_wallet_sync))
        await _wait(entered)
        self.assertTrue(self.control.start_in_progress)
        result = self.control.stop()
        self.assertTrue(result["start_cancelled"])
        self.assertTrue(result["was_active"])
        gate.set()
        with self.assertRaises(LiveEngineStopped):
            await starting
        self.assertEqual(self._state()["state"], "stopped")
        self.assertGreater(self._state()["epoch"], epoch_at_start)
        self.assertTrue(self.engine.halted)
        self.assertFalse(self.control.start_in_progress)

    async def test_stop_during_start_prevents_any_further_polymarket_read(self):
        self.control.stop()
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def slow_wallet_sync():
            entered.set()
            await gate.wait()

        starting = asyncio.create_task(self._start(wallet_sync=slow_wallet_sync))
        await _wait(entered)
        self.control.stop()
        gate.set()
        with self.assertRaises(LiveEngineStopped):
            await starting
        # START was cancelled before its own SDK reads: nothing was contacted at all.
        self.assertEqual(self.sdk.calls, [])
        self.assertEqual(self.sdk_factory_calls, 0)

    async def test_stop_after_the_last_start_check_is_still_beaten_by_the_db_guard(self):
        self.control.stop()
        real_commit = self.db.commit_live_start
        calls = []

        def commit_after_a_sneaky_stop(epoch, *args, **kwargs):
            # STOP lands in the DB after START's final in-memory check but before its commit.
            self.db.request_live_stop(self.stamp, "stop")
            calls.append(epoch)
            return real_commit(epoch, *args, **kwargs)

        self.db.commit_live_start = commit_after_a_sneaky_stop
        with self.assertRaises(LiveEngineStopped):
            await self._start()
        self.assertEqual(self._state()["state"], "stopped")
        self.assertTrue(self.engine.halted)

    async def test_commit_with_a_stale_epoch_never_persists_running(self):
        self.control.stop()
        stale_epoch = self._state()["epoch"]
        self.control.stop()
        self.assertIsNone(self.db.commit_live_start(stale_epoch, self.stamp, "late", {}))
        self.assertEqual(self._state()["state"], "stopped")

    async def test_two_concurrent_starts_arm_the_engine_exactly_once(self):
        self.control.stop()
        epoch = self._state()["epoch"]
        results = await asyncio.gather(self._start(), self._start(), return_exceptions=True)
        successes = [r for r in results if isinstance(r, dict)]
        failures = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(self._state()["state"], "running")
        self.assertEqual(self._state()["epoch"], epoch + 1)

    async def test_stop_is_idempotent_and_always_advances_the_epoch(self):
        first = self.control.stop()
        second = self.control.stop()
        self.assertTrue(first["was_active"])
        self.assertFalse(second["was_active"])
        self.assertEqual(second["epoch"], first["epoch"] + 1)
        self.assertEqual(self._state()["state"], "stopped")


class StateAndOrdersPreservedTests(LiveStartStopBase):
    """Criterion 9: orders and positions survive STOP and START untouched."""

    async def test_open_position_survives_stop_and_start_without_being_sold_or_redeemed(self):
        await self._create_open_position()
        before = self.db.live_open_positions()
        self.control.stop()
        self.assertEqual(self.db.live_open_positions(), before)
        await self._start()
        after = self.db.live_open_positions()
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]["filled_shares"], before[0]["filled_shares"])
        self.assertEqual(after[0]["redeem_status"], "not_started")
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.sdk.redeem_calls, [])
        self.assertEqual(len(self._order_rows()), 1)

    async def test_ambiguous_order_is_kept_for_reconciliation_and_not_resubmitted(self):
        intent = self.db.prepare_live_buy_intent(
            idempotency_key="live-buy:ambiguous", source_match_id="1001",
            match_name="Home FC vs Away FC", market="Over 0.5 Goals YES",
            market_id="market-1001", condition_id="condition-1001", asset_id="asset-1001",
            match_payload={"source_match_id": "1001"}, request={"side": "BUY"}, now_utc=self.stamp,
        )
        self.db.mark_live_order_submission_started(intent["order_id"], self.stamp)
        self.db.mark_live_order_submission(
            intent["order_id"], status="submission_unknown", exchange_order_id=None,
            response={"stage": "post"}, submitted_at_utc=self.stamp,
            error="post_outcome_unknown:TimeoutError", outcome_unknown=True,
        )
        self.control.stop()
        self.assertEqual(len(self.db.live_orders_requiring_reconciliation()), 1)
        result = await self._start()
        self.assertEqual(result["reconciliation"]["orders_reconciled_attempts"], 1)
        # Still locked for manual reconciliation, never re-sent, nothing new created.
        self.assertEqual(len(self.db.live_orders_requiring_reconciliation()), 1)
        self.assertEqual(len(self._order_rows()), 1)
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_order_whose_post_never_started_is_cleared_as_no_fill_at_start(self):
        gate = self.sdk.hold("create_market_order")
        cycle = asyncio.create_task(self.engine.run_once(sdk=self.sdk))
        await _wait(self.sdk.entered_event("create_market_order"))
        self.control.stop()
        gate.set()
        await cycle
        self.assertEqual([r["status"] for r in self._order_rows()], ["pending_submit"])
        await self._start()
        self.assertEqual(self.db.live_orders_requiring_reconciliation(), [])
        with self.db.connection() as conn:
            status = conn.execute("SELECT status FROM orders").fetchone()["status"]
        self.assertEqual(status, "no_fill")
        self.assertEqual(self.sdk.post_calls, [])


class DatabaseGuardTests(LiveStartStopBase):
    """Criterion 10 (persistence level): no external operation can begin after STOP."""

    async def test_every_external_boundary_refuses_a_stopped_engine(self):
        await self._create_open_position()
        position = self.db.live_open_positions()[0]
        request = {"asset_id": "asset-1001", "side": "SELL", "shares": "5", "min_price": "0.99"}
        sell = self.db.prepare_live_sell_intent(
            idempotency_key="live-sell:guard", position_id=position["id"], request=request,
            now_utc=self.stamp,
        )
        self.control.stop()
        with self.assertRaises(LiveEngineStopped):
            self.db.mark_live_order_submission_started(sell["order_id"], self.stamp)
        with self.assertRaises(LiveEngineStopped):
            self.db.prepare_live_sell_intent(
                idempotency_key="live-sell:guard-2", position_id=position["id"],
                request=request, now_utc=self.stamp,
            )
        with self.assertRaises(LiveEngineStopped):
            self.db.mark_live_redeem_started(position["id"], self.stamp)
        with self.assertRaises(LiveEngineStopped):
            self.db.prepare_live_buy_intent(
                idempotency_key="live-buy:guard", source_match_id="9999",
                match_name="x", market="m", market_id="m", condition_id="c", asset_id="a",
                match_payload={}, request={}, now_utc=self.stamp,
            )
        self.assertEqual(self.db.live_open_positions()[0]["redeem_status"], "not_started")

    async def test_a_cycle_from_before_stop_is_refused_even_after_a_new_start(self):
        await self._create_open_position()
        position = self.db.live_open_positions()[0]
        old_epoch = self._state()["epoch"]
        self.control.stop()
        await self._start()
        self.assertEqual(self._state()["state"], "running")
        with self.assertRaises(LiveEngineStopped):
            self.db.mark_live_redeem_started(position["id"], self.stamp, expected_epoch=old_epoch)
        # The current epoch is accepted, so the guard does not block legitimate work.
        identity = self.db.mark_live_redeem_started(
            position["id"], self.stamp, expected_epoch=self._state()["epoch"],
        )
        self.assertEqual(identity["condition_id"], "condition-1001")

    async def test_legacy_stopping_state_is_migrated_to_stopped(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
        epoch = self._state()["epoch"]
        self.db.initialize()
        self.assertEqual(self._state()["state"], "stopped")
        self.assertGreater(self._state()["epoch"], epoch)

    async def test_epoch_column_is_added_to_an_existing_database(self):
        with self.db.connection() as conn:
            conn.execute("ALTER TABLE live_engine_control DROP COLUMN epoch")
        self.db.initialize()
        self.assertEqual(self._state()["epoch"], 0)


class DashboardControlTests(LiveStartStopBase):
    async def test_stop_stays_available_while_start_is_in_progress(self):
        self.control.stop()
        status = bot_dashboard_status(self.db, {}, engine_available=True, start_in_progress=False)
        self.assertFalse(status["can_stop"])
        status = bot_dashboard_status(self.db, {}, engine_available=True, start_in_progress=True)
        self.assertTrue(status["can_stop"])
        self.assertFalse(status["can_start"])

    async def test_stop_is_available_only_when_running(self):
        status = bot_dashboard_status(self.db, {}, engine_available=True)
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["can_stop"])


if __name__ == "__main__":
    unittest.main()
