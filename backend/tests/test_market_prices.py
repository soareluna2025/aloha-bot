from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import market_prices
from backend.app.market_prices import (
    attach_quotes, build_items, market_prices_enabled, quote_for_dashboard,
    refresh_once, run_market_price_monitor,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
FORBIDDEN = ("create_market_order", "post_order", "cancel_wallet_orders", "redeem_positions",
             "cancel_order", "transfer")


def stamp(delta_hours: float) -> str:
    return (NOW + timedelta(hours=delta_hours)).isoformat().replace("+00:00", "Z")


def match(source_id: str, hours: float = 2.0) -> dict:
    return {"source_match_id": source_id, "kickoff_utc": stamp(hours),
            "home_team": {"name": "H" + source_id}, "away_team": {"name": "A" + source_id}}


def quoted(source_id: str, ask: str = "0.87") -> dict:
    return {"status": "matched", "reason": "matched", "quote_valid": True,
            "quote_confirmed_at_utc": stamp(0), "book": {"best_ask": ask}}


class FakeDatabase:
    def __init__(self, matches):
        self.matches = matches

    def selected_matches(self):
        return list(self.matches)


class FakeSdk:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True

    def __getattr__(self, name):
        if name in FORBIDDEN:
            raise AssertionError(f"order method {name} must never be reached")
        raise AttributeError(name)


def fake_factory(results, seen=None):
    class Data:
        def __init__(self, sdk):
            self.sdk = sdk

        async def resolve_markets(self, matches):
            if seen is not None:
                seen.append([m["source_match_id"] for m in matches])
            return results

    return Data


def fresh_snapshot() -> dict:
    return {"status": "starting", "checked_at_utc": None, "interval_seconds": 30, "items": {}, "summary": {}}


class BuildItemsTests(unittest.TestCase):
    def test_price_only_when_book_is_valid(self):
        items = build_items(
            [match("1"), match("2"), match("3")],
            {"1": quoted("1", "0.91"),
             "2": {"status": "unmatched", "reason": "over_0_5_market_not_found"},
             "3": {"status": "matched", "reason": "order_book_not_valid", "quote_valid": False,
                   "book": {"best_ask": "0.50"}}})
        self.assertEqual((items["1"]["quoted"], items["1"]["best_ask"], items["1"]["source"]), (True, "0.91", "rest"))
        self.assertEqual((items["2"]["quoted"], items["2"]["best_ask"]), (False, None))
        self.assertEqual(items["2"]["reason"], "over_0_5_market_not_found")
        self.assertEqual((items["3"]["quoted"], items["3"]["best_ask"]), (False, None))

    def test_invalid_book_exposes_detail_and_age(self):
        items = build_items(
            [match("3")],
            {"3": {"status": "matched", "reason": "order_book_not_valid", "quote_valid": False,
                   "book": {"best_ask": "0.50", "invalid_reason": "stale", "book_age_seconds": 42}}})
        self.assertEqual((items["3"]["detail"], items["3"]["book_age_seconds"]), ("stale", 42))

    def test_missing_result_is_not_resolved(self):
        items = build_items([match("9")], {})
        self.assertEqual(items["9"]["reason"], "market_not_resolved")
        self.assertFalse(items["9"]["quoted"])


class RefreshOnceTests(unittest.TestCase):
    def test_only_matches_in_the_window_are_read(self):
        seen, snap = [], fresh_snapshot()
        db = FakeDatabase([match("1", 2), match("2", 80), match("3", -30)])
        asyncio.run(refresh_once(db, FakeSdk(), market_data_factory=fake_factory({"1": quoted("1")}, seen),
                                 clock=lambda: NOW, snapshot=snap))
        self.assertEqual(seen, [["1"]])
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["summary"], {"matches": 1, "quoted": 1, "unavailable": 0})
        self.assertEqual(snap["checked_at_utc"], "2026-12-20T12:00:00Z")

    def test_no_matches_means_no_market_calls(self):
        seen, snap = [], fresh_snapshot()
        asyncio.run(refresh_once(FakeDatabase([]), FakeSdk(), market_data_factory=fake_factory({}, seen),
                                 clock=lambda: NOW, snapshot=snap))
        self.assertEqual(seen, [])
        self.assertEqual(snap["items"], {})
        self.assertEqual(snap["status"], "ok")


class MonitorTests(unittest.TestCase):
    def run_monitor(self, sdk_factory, db, results, cycles=2):
        snap, sleeps = fresh_snapshot(), []

        async def sleep(seconds):
            sleeps.append(seconds)

        asyncio.run(run_market_price_monitor(
            db, sdk_factory=sdk_factory, market_data_factory=fake_factory(results),
            interval_seconds=30, clock=lambda: NOW, sleep=sleep, snapshot=snap, max_cycles=cycles))
        return snap, sleeps

    def test_failed_connect_is_retried_and_recovers(self):
        calls, sdk = [], FakeSdk()

        async def factory():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("down")
            return sdk

        snap, sleeps = self.run_monitor(factory, FakeDatabase([match("1")]), {"1": quoted("1")})
        self.assertEqual(len(calls), 2)
        self.assertEqual(snap["status"], "ok")
        self.assertEqual(snap["summary"]["quoted"], 1)
        self.assertEqual(sleeps, [30])
        self.assertTrue(sdk.closed)

    def test_failure_keeps_previous_items_and_marks_error(self):
        snap = fresh_snapshot()
        snap["items"] = {"1": {"quoted": True, "best_ask": "0.80", "source": "rest", "quote_at_utc": stamp(0),
                               "reason": "matched"}}
        sdk = FakeSdk()

        class Broken(FakeDatabase):
            def selected_matches(self):
                raise RuntimeError("db locked")

        async def factory():
            return sdk

        async def sleep(_):
            return None

        asyncio.run(run_market_price_monitor(
            Broken([]), sdk_factory=factory, market_data_factory=fake_factory({}), clock=lambda: NOW,
            sleep=sleep, snapshot=snap, max_cycles=1))
        self.assertEqual(snap["status"], "error")
        self.assertIn("RuntimeError", snap["message"])
        self.assertEqual(snap["items"]["1"]["best_ask"], "0.80")
        self.assertTrue(sdk.closed)

    def test_cancellation_is_not_swallowed_and_sdk_is_closed(self):
        sdk = FakeSdk()

        async def factory():
            return sdk

        async def sleep(_):
            raise asyncio.CancelledError()

        async def go():
            await run_market_price_monitor(
                FakeDatabase([]), sdk_factory=factory, market_data_factory=fake_factory({}),
                clock=lambda: NOW, sleep=sleep, snapshot=fresh_snapshot(), max_cycles=5)

        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(go())
        self.assertTrue(sdk.closed)


class DashboardTests(unittest.TestCase):
    def snapshot(self, checked):
        return {"status": "ok", "message": "m", "checked_at_utc": checked, "interval_seconds": 30,
                "items": {"1": {"quoted": True, "best_ask": "0.88", "source": "rest",
                                "quote_at_utc": stamp(0), "reason": "matched"},
                          "2": {"quoted": False, "best_ask": None, "source": None, "quote_at_utc": None,
                                "reason": "event_not_found"}},
                "summary": {"matches": 2, "quoted": 1, "unavailable": 1}}

    def test_fresh_quote_is_rest_and_old_quote_is_stale(self):
        snap = self.snapshot(stamp(0))
        self.assertEqual(quote_for_dashboard("1", NOW + timedelta(seconds=60), snap)["source"], "rest")
        self.assertEqual(quote_for_dashboard("1", NOW + timedelta(seconds=121), snap)["source"], "stale")
        self.assertEqual(quote_for_dashboard("2", NOW + timedelta(hours=5), snap)["reason"], "event_not_found")
        self.assertIsNone(quote_for_dashboard("404", NOW, snap))

    def test_unparseable_check_time_is_stale(self):
        self.assertEqual(quote_for_dashboard("1", NOW, self.snapshot("garbage"))["source"], "stale")

    def test_attach_quotes_covers_queue_and_next_match(self):
        data = {"selected_matches": [{"source_match_id": "1"}, {"source_match_id": "2"}, {"source_match_id": "7"}],
                "next_match": {"source_match_id": "1"}}
        attach_quotes(data, NOW, self.snapshot(stamp(0)))
        self.assertEqual(data["selected_matches"][0]["market_quote"]["best_ask"], "0.88")
        self.assertEqual(data["selected_matches"][1]["market_quote"]["reason"], "event_not_found")
        self.assertNotIn("market_quote", data["selected_matches"][2])
        self.assertEqual(data["next_match"]["market_quote"]["best_ask"], "0.88")
        self.assertEqual(data["market_prices"]["summary"]["quoted"], 1)

    def test_attach_quotes_without_matches_still_reports_status(self):
        data = {}
        attach_quotes(data, NOW, self.snapshot(stamp(0)))
        self.assertEqual(data["market_prices"]["status"], "ok")


class SafetyTests(unittest.TestCase):
    def test_flag_defaults_on_and_can_be_switched_off(self):
        self.assertTrue(market_prices_enabled({}))
        self.assertTrue(market_prices_enabled({"ALOHABOT_MARKET_PRICES_ENABLED": "1"}))
        for off in ("0", "false", "no", "off", ""):
            self.assertFalse(market_prices_enabled({"ALOHABOT_MARKET_PRICES_ENABLED": off}))

    def test_module_never_references_an_order_method(self):
        source = Path(market_prices.__file__).read_text(encoding="utf-8")
        for name in FORBIDDEN:
            self.assertNotIn(name, source)


if __name__ == "__main__":
    unittest.main()


class LiveStreamQuoteTests(unittest.TestCase):
    def test_stream_price_replaces_rest_price_and_reaches_dashboard(self):
        class Handle:
            dropped = 0

            def __init__(self):
                self.sent = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self.sent:
                    self.sent = True
                    return {"type": "book", "payload": {"asset_id": "A1", "tick_size": "0.01",
                                                        "asks": [{"price": "0.91", "size": "10"}]}}
                await asyncio.sleep(3600)

            async def close(self):
                pass

        class StreamSdk:
            def subscribe(self, spec):
                return Handle()

            async def get_order_book(self, **kwargs):
                return {"tick_size": "0.01", "asks": [{"price": "0.91", "size": "10"}]}

            async def close(self):
                pass

        async def scenario():
            snapshot, seen = {}, []

            async def on_change():
                item = snapshot["items"]["1"]
                seen.append((item["best_ask"], item["source"]))

            async def sdk_factory():
                return StreamSdk()

            async def sleep(_seconds):
                await asyncio.wait_for(asyncio.sleep(0.05), 1)

            result = dict(quoted("1"), yes_asset_id="A1")
            await run_market_price_monitor(
                FakeDatabase([match("1")]), sdk_factory=sdk_factory,
                market_data_factory=fake_factory({"1": result}), snapshot=snapshot,
                clock=lambda: NOW, sleep=sleep, max_cycles=2, on_change=on_change,
            )
            return seen

        import backend.app.market_stream as stream_module
        original = stream_module._default_spec_factory
        stream_module._default_spec_factory = lambda assets: assets
        try:
            seen = asyncio.run(scenario())
        finally:
            stream_module._default_spec_factory = original
        self.assertIn(("0.91", "websocket"), seen)
