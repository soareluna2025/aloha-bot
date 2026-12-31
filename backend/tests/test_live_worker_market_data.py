from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.app.db import Database
from backend.app.live_worker import LiveTradingEngine
from backend.tests.test_live_worker import FakeSDK, FakeTelegram
from backend.tests.boti import ready


def matched_market(now_text: str, *, ask: str = "0.86", reason: str = "matched") -> dict:
    return {
        "status": "matched", "reason": reason, "market_scope": "over_0_5_goals_yes",
        "market_id": "m-1", "condition_id": "0xcond", "yes_asset_id": "111",
        "quote_valid": True, "quote_connection": "rest",
        "quote_confirmed_at_utc": now_text,
        "book": {"depth_valid": True, "tick_size": "0.01", "best_ask": ask, "min_order_size": "5",
                 "asks": [{"price": ask, "size": "500"}]},
        "fee_info": {"supported": True, "rate": "0.03", "exponent": "1"},
    }


class FakeMarketData:
    def __init__(self, results=None, error=None):
        self.results = results or {}
        self.error = error
        self.calls = []

    async def resolve_markets(self, matches):
        self.calls.append([m["source_match_id"] for m in matches])
        if self.error:
            raise self.error
        return self.results


class FakeMarketStream:
    def __init__(self, state, now, ask, age_seconds=0, disconnect=False):
        self.state, self.now, self.ask = state, now, ask
        self.age_seconds, self.disconnect = age_seconds, disconnect
    async def run(self, stop):
        if self.ask is not None:
            event = {"type":"book","payload":{"asset_id":"111","market":"0xcond","condition_id":"0xcond","bids":[{"price":"0.80","size":"100"}],"asks":[{"price":self.ask,"size":"500"}],"tick_size":"0.01","sequence":1}}
            event_time = datetime.fromtimestamp(self.now.timestamp()-self.age_seconds, timezone.utc)
            self.state.apply(event, event_time)
            if self.disconnect:
                self.state.invalidate_all("test_disconnect")
        await stop.wait()


class WorkerMarketDataTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Most tests follow one match from BUY to the end; the comparison has its own tests (CompareTests).
        one = patch("backend.app.live_worker.COMPARE_AT_LEAST", 1)
        one.start()
        self.addCleanup(one.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "w.sqlite3")
        self.db.initialize()
        ready(self.db, amount="100", mode="fixed", stake=100)
        self.now = datetime.now(timezone.utc)
        self.stamp = self.now.isoformat().replace("+00:00", "Z")
        match = {
            "source_match_id": "1001", "source": {"fixture_id": 1001},
            "home": {"name": "Home FC"}, "away": {"name": "Away FC"},
            "kickoff_utc": self.stamp, "updated_at_utc": self.stamp,
            "status": "live", "status_short": "1H", "minute": 20,
            "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0}, "action": {"last10": 5, "played": 20},
        }
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            conn.execute(
                """INSERT INTO selected_matches
                   (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES (?,?,?,?,?)""",
                ("1001", 1, json.dumps(match), self.stamp, self.stamp))
            conn.execute(
                "INSERT INTO match_eligibility (source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)",
                ("1001", self.stamp))
        self.sdk = FakeSDK()
        self.telegram = FakeTelegram()
        self.engines = []

    async def asyncTearDown(self):
        for engine in self.engines:
            await engine._stop_market_stream()
        self.tmp.cleanup()

    def engine(self, data, **kwargs):
        async def geo():
            return {"blocked": False, "ip": "192.0.2.10"}
        engine = LiveTradingEngine(
            self.db, None, self.telegram, geoblock_checker=geo,
            market_data_factory=lambda sdk: data, **kwargs)
        engine._trading_allowed = True
        self.engines.append(engine)
        return engine

    def stream_factory(self, ask, *, age_seconds=0, disconnect=False):
        return lambda sdk, state, **kwargs: FakeMarketStream(state, self.now, ask, age_seconds, disconnect)

    def order_rows(self):
        with self.db.connection() as conn:
            return conn.execute("SELECT 1 FROM live_order_metadata").fetchall()

    async def test_execution_is_off_by_default(self):
        self.assertFalse(LiveTradingEngine(self.db, None, self.telegram).execution_enabled)

    async def test_dry_run_plans_but_never_sends_or_persists_orders(self):
        data = FakeMarketData({"1001": matched_market(self.stamp, ask="0.93")})
        engine = self.engine(data, market_stream_factory=self.stream_factory("0.86"))
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(data.calls, [["1001"]])
        decision = engine.last_entry_decisions["1001"]
        self.assertTrue(decision["eligible"])
        self.assertEqual(decision["best_ask"], "0.86")
        self.assertEqual(decision["reason"], "execution_disabled_dry_run")
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.order_rows(), [])

    async def test_price_above_cap_is_rejected(self):
        data = FakeMarketData({"1001": matched_market(self.stamp, ask="0.86")})
        engine = self.engine(data, market_stream_factory=self.stream_factory("0.93"))
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertFalse(engine.last_entry_decisions["1001"]["eligible"])
        self.assertEqual(self.sdk.post_calls, [])

    async def test_missing_stale_or_disconnected_websocket_quote_blocks_buy(self):
        cases = [("missing", self.stream_factory(None)), ("stale", self.stream_factory("0.86", age_seconds=20)), ("disconnected", self.stream_factory("0.86", disconnect=True))]
        for label, factory in cases:
            with self.subTest(state=label):
                engine = self.engine(FakeMarketData({"1001": matched_market(self.stamp)}), market_stream_factory=factory)
                await engine._maybe_buy(self.sdk, self.now, self.stamp)
                self.assertFalse(engine.last_entry_decisions["1001"]["eligible"])
                self.assertEqual(self.sdk.post_calls, [])

    async def test_a_match_that_ends_does_not_restart_the_prices_of_the_others(self):
        started = []

        def factory(sdk, state, **kwargs):
            started.append(state)
            return FakeMarketStream(state, self.now, "0.86")
        engine = self.engine(FakeMarketData({}), market_stream_factory=factory)
        one = {**matched_market(self.stamp), "yes_asset_id": "111"}
        two = {**matched_market(self.stamp), "yes_asset_id": "222"}
        await engine._markets_with_websocket(self.sdk, {"1": one, "2": two}, self.now)
        markets = await engine._markets_with_websocket(self.sdk, {"1": one}, self.now)
        self.assertEqual(1, len(started))
        self.assertEqual(["111"], started[0].tracked())
        self.assertTrue(markets["1"]["quote_valid"])

    async def test_a_known_market_without_a_price_does_not_slow_down_the_scan(self):
        engine = self.engine(FakeMarketData({}), market_stream_factory=self.stream_factory("0.86"))
        markets = {"1": {**matched_market(self.stamp), "yes_asset_id": "111"},
                   "2": {**matched_market(self.stamp), "yes_asset_id": "222"}}  # never gets a book
        await engine._markets_with_websocket(self.sdk, markets, self.now)
        started = asyncio.get_running_loop().time()
        result = await engine._markets_with_websocket(self.sdk, markets, self.now)
        self.assertLess(asyncio.get_running_loop().time() - started, 0.2)
        self.assertTrue(result["1"]["quote_valid"])
        self.assertFalse(result["2"]["quote_valid"])

    async def test_unmatched_market_records_reason_and_does_nothing(self):
        data = FakeMarketData({"1001": {"status": "unmatched", "reason": "event_not_found"}})
        engine = self.engine(data)
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(engine.last_entry_decisions["1001"]["reason"], "event_not_found")
        self.assertEqual(self.sdk.post_calls, [])

    async def test_market_data_failure_fails_closed(self):
        engine = self.engine(FakeMarketData(error=RuntimeError("down")))
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(engine.last_entry_decisions, {})
        self.assertEqual(self.sdk.post_calls, [])

    async def test_untracked_open_orders_block_before_market_data(self):
        self.sdk.open_orders = [{"id": "x"}]
        data = FakeMarketData({"1001": matched_market(self.stamp)})
        engine = self.engine(data)
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(data.calls, [])

    async def test_stopped_bot_does_nothing(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        data = FakeMarketData({"1001": matched_market(self.stamp)})
        await self.engine(data)._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(data.calls, [])

    async def test_explicit_opt_in_submits_one_persisted_order(self):
        data = FakeMarketData({"1001": matched_market(self.stamp, ask="0.93")})
        engine = self.engine(data, execution_enabled=True, market_stream_factory=self.stream_factory("0.86"))
        async def gate(sdk, now, force=False):
            return True
        engine._refresh_execution_gate = gate
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.assertEqual(len(self.order_rows()), 1)


if __name__ == "__main__":
    unittest.main()
