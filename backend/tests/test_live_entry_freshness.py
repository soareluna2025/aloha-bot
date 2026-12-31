from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone

from backend.app.market_stream import MarketBookState, MarketStream
from backend.app.paper import evaluate_entry_candidate
from backend.app.private_market_data import EventCache
from backend.tests import test_live_worker_market_data as base_tests
from backend.tests.test_live_worker_market_data import matched_market


class SlowMarketData:
    """Like the real reader: the quote is stamped when it arrives, after the cycle started."""

    async def resolve_markets(self, matches):
        await asyncio.sleep(0.05)
        stamp = datetime.now(timezone.utc).isoformat()
        return {m["source_match_id"]: matched_market(stamp) for m in matches}


class FreshnessTests(base_tests.WorkerMarketDataTests):
    async def test_quote_fetched_during_the_cycle_is_fresh(self):
        engine = self.engine(SlowMarketData(), execution_enabled=False,
                             market_stream_factory=self.stream_factory("0.86"))
        await engine.run_once(sdk=self.sdk)
        self.assertEqual("execution_disabled_dry_run", engine.last_entry_decisions["1001"]["reason"])

    async def test_match_that_cannot_qualify_costs_no_market_read(self):
        with self.db.connection() as conn:
            row = conn.execute("SELECT payload_json FROM selected_matches").fetchone()
            match = {**json.loads(row["payload_json"]), "score": {"home": 1, "away": 0}}
            conn.execute("UPDATE selected_matches SET payload_json=?", (json.dumps(match),))
        data = SlowMarketData()
        engine = self.engine(data, execution_enabled=False)
        await engine.run_once(sdk=self.sdk)
        self.assertEqual("score_not_0_0", engine.last_entry_decisions["1001"]["reason"])

    async def test_small_clock_drift_is_accepted_and_upcoming_is_not_called_stale(self):
        now = datetime.now(timezone.utc)
        base = {"source_match_id": "7", "source": {"fixture_id": 7}, "kickoff_utc": now.isoformat(),
                "status": "live", "status_short": "1H", "minute": 10, "score": {"home": 0, "away": 0},
                "cards": {"home_red": 0, "away_red": 0}}
        ahead = {**base, "updated_at_utc": (now + timedelta(seconds=3)).isoformat()}
        self.assertEqual("market_data_missing", evaluate_entry_candidate(ahead, None, now).reason)
        upcoming = {**base, "status": "scheduled", "status_short": "NS",
                    "updated_at_utc": (now - timedelta(hours=1)).isoformat()}
        self.assertEqual("match_not_live", evaluate_entry_candidate(upcoming, None, now).reason)

    async def test_events_are_loaded_once_per_period(self):
        clock, calls = [0.0], []
        cache = EventCache(60, timer=lambda: clock[0])

        async def load():
            calls.append(1)
            return []

        await asyncio.gather(cache.get(load), cache.get(load))
        self.assertEqual(1, len(calls))
        clock[0] = 61
        await cache.get(load)
        await asyncio.sleep(0)
        self.assertEqual(2, len(calls))

    async def test_a_new_event_list_is_read_without_waiting_for_it(self):
        clock, gate, calls = [0.0], asyncio.Event(), []
        cache = EventCache(60, timer=lambda: clock[0])

        async def load():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("down")
            if len(calls) > 2:
                await gate.wait()
            return [{"id": len(calls)}]

        first = await cache.get(load)
        clock[0] = 61
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(first, await cache.get(load))   # fails in the background: the old list stays
            await asyncio.sleep(0.01)
        self.assertEqual(first, await cache.get(load))
        await asyncio.sleep(0.01)
        self.assertEqual(2, len(calls))                      # a short pause after a failure
        clock[0] = 67
        for _ in range(3):
            self.assertEqual(first, await asyncio.wait_for(cache.get(load), 0.2))
            await asyncio.sleep(0)
        self.assertEqual(3, len(calls))                      # one reading at a time
        gate.set()
        await asyncio.sleep(0.01)
        self.assertEqual([{"id": 3}], await cache.get(load))
        clock[0] = 67 + 301
        self.assertEqual([{"id": 4}], await cache.get(load)) # too old: waited for


class RestMismatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_quiet_market_with_rest_mismatch_resubscribes(self):
        subscriptions, stop = [], asyncio.Event()

        class Handle:
            dropped = 0

            def __init__(self):
                self.closed, self.first = asyncio.Event(), True

            def __aiter__(self):
                return self

            async def __anext__(self):
                if self.first:
                    self.first = False
                    return {"type": "book", "payload": {
                        "asset_id": "a", "tick_size": "0.01", "asks": [{"price": "0.9", "size": "10"}]}}
                await self.closed.wait()
                raise StopAsyncIteration

            async def close(self):
                self.closed.set()

        class Client:
            def subscribe(self, spec):
                subscriptions.append(1)
                if len(subscriptions) == 2:
                    stop.set()
                return Handle()

        async def rest(asset_id):
            return {"depth_valid": True, "tick_size": "0.01", "asks": [{"price": "0.85", "size": "10"}]}

        stream = MarketStream(Client(), MarketBookState(["a"]), spec_factory=lambda ids: ids,
                              reconcile_book=rest, reconcile_seconds=0.02, reconnect_delays=(0.01,))
        await asyncio.wait_for(stream.run(stop), 2)
        self.assertEqual(2, len(subscriptions))
