import asyncio
import json
import tempfile
from decimal import Decimal
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from backend.app.polymarket import (
    PolymarketService,
    PolymarketStore,
    estimate_buy,
    normalise_book,
)


class PolymarketReadOnlyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "poly.sqlite3"
        self.store = PolymarketStore(self.path)
        self.store.initialize()
        self.service = PolymarketService(self.path, database=None)

    async def asyncTearDown(self):
        await self.service.client.aclose()
        self.tmp.cleanup()

    async def test_v2_book_fetch_uses_only_the_yes_position_id(self):
        self.service._get_json = AsyncMock(return_value={
            "bids": [{"price": "0.40", "size": "10"}],
            "asks": [{"price": "0.52", "size": "8"}],
        })
        result = await self.service.fetch_book({
            "status": "matched",
            "protocol_version": "v2",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-position-only",
        })
        self.service._get_json.assert_awaited_once_with(
            "https://clob.polymarket.com/book",
            {"token_id": "yes-position-only"},
        )
        self.assertEqual(result["best_ask"], "0.52")

    async def test_book_access_is_blocked_for_any_non_over_half_market(self):
        self.service._get_json = AsyncMock()
        with self.assertRaisesRegex(ValueError, "only Over 0.5 Goals YES is authorized"):
            await self.service.fetch_book({
                "status": "matched",
                "market_scope": "some_other_market",
                "question": "Will Arsenal win?",
                "yes_asset_id": "other-market-yes",
            })
        self.service._get_json.assert_not_awaited()

    async def test_service_reopens_http_client_after_lifespan_shutdown(self):
        await self.service.client.aclose()
        self.assertTrue(self.service.client.is_closed)
        self.service.initialize()
        self.assertFalse(self.service.client.is_closed)

    async def test_history_uses_public_data_api_and_validates_interval(self):
        self.service._get_json = AsyncMock(return_value={"data": [{"price": 0.72}]})
        state = {"status": "matched", "protocol_version": "v1", "market_scope": "over_0_5_goals_yes", "question": "Over 0.5 Goals", "yes_asset_id": "yes-asset"}
        result = await self.service.fetch_history(state, "1d")
        self.assertEqual(result["data"][0]["price"], 0.72)
        self.service._get_json.assert_awaited_once_with(
            "https://data-api.polymarket.com/v2/prices-history",
            {"token_id": "yes-asset", "interval": "1d", "bucket_seconds": 3600},
        )
        with self.assertRaises(ValueError):
            await self.service.fetch_history(state, "unsupported")

    def test_order_book_uses_executable_best_prices_and_sorts_levels(self):
        book = normalise_book({
            "bids": [{"price": "0.40", "size": "10"}, {"price": "0.45", "size": "2"}],
            "asks": [{"price": "0.60", "size": "3"}, {"price": "0.55", "size": "4"}],
            "last_trade_price": "0.54",
            "min_order_size": "5",
            "tick_size": "0.01",
        })
        self.assertEqual(book["best_bid"], "0.45")
        self.assertEqual(book["best_ask"], "0.55")
        self.assertEqual(book["spread"], "0.10")
        self.assertEqual(book["midpoint"], "0.50")
        self.assertEqual(book["asks"][0]["price"], "0.55")

    def test_paper_buy_estimate_walks_ask_levels_without_creating_order(self):
        estimate = estimate_buy({
            "asks": [
                {"price": "0.40", "size": "5"},
                {"price": "0.60", "size": "20"},
            ]
        }, Decimal("10"))
        self.assertTrue(estimate["fully_fillable_from_visible_asks"])
        self.assertEqual(Decimal(estimate["estimated_spend_usdc"]), Decimal("10"))
        self.assertEqual(estimate["mode"], "read_only_estimate_not_an_order")

    def test_non_matching_market_state_never_exposes_old_yes_quote(self):
        self.store.save("fixture-1", {
            "source_match_id": "fixture-1",
            "status": "not_found",
            "reason": "No Over 0.5 market",
            "book": {"best_ask": "0.42"},
            "yes_asset_id": "old-asset",
            "over_05_yes_best_ask_cents": 42,
        })
        result = self.service.get_match_state("fixture-1")
        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("book", result)
        self.assertNotIn("yes_asset_id", result)
        self.assertNotIn("over_05_yes_best_ask_cents", result)

    def test_store_subscribes_to_v1_and_v2_yes_assets(self):
        self.store.save("v1", {"source_match_id": "v1", "status": "matched", "protocol_version": "v1", "yes_asset_id": "asset-v1"})
        self.store.save("v2", {"source_match_id": "v2", "status": "matched", "protocol_version": "v2", "yes_asset_id": "position-v2"})
        self.assertEqual(self.store.asset_ids(), {"asset-v1", "position-v2"})

    def test_price_change_updates_book_and_preserves_decimal_precision(self):
        self.store.save("fixture-1", {
            "source_match_id": "fixture-1", "status": "matched",
            "yes_asset_id": "yes-asset", "book": {
                "bids": [{"price": "0.80", "size": "5"}],
                "asks": [{"price": "0.875", "size": "8"}],
                "best_bid": "0.80", "best_ask": "0.875",
            },
        })
        self.service._ws_connected = True
        self.service._apply_market_event({
            "event_type": "price_change",
            "price_changes": [{
                "asset_id": "yes-asset", "side": "SELL",
                "price": "0.875", "size": "0",
            }],
        })
        state = self.store.get("fixture-1")
        self.assertIsNone(state["book"]["best_ask"])
        self.assertIsNone(state["over_05_yes_best_ask_cents_exact"])
        self.assertFalse(state["quote_valid"])

    def test_tick_size_change_updates_book_metadata(self):
        self.store.save("fixture-1", {
            "source_match_id": "fixture-1", "status": "matched",
            "yes_asset_id": "yes-asset", "book": {
                "bids": [], "asks": [{"price": "0.875", "size": "8"}],
                "best_ask": "0.875",
            },
        })
        self.service._ws_connected = True
        self.service._apply_market_event({
            "event_type": "tick_size_change",
            "asset_id": "yes-asset", "new_tick_size": "0.001",
        })
        state = self.store.get("fixture-1")
        self.assertEqual(state["book"]["tick_size"], "0.001")
        self.assertEqual(state["over_05_yes_best_ask_cents_exact"], "87.500")

    async def test_periodic_rest_reconciliation_refreshes_quote_while_ws_is_connected(self):
        from datetime import datetime, timezone

        self.store.save("fixture-quote", {
            "source_match_id": "fixture-quote", "status": "matched",
            "market_scope": "over_0_5_goals_yes", "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-asset", "last_market_update_at_utc": "2026-12-14T20:00:00Z",
            "book": {"bids": [], "asks": [{"price": "0.70", "size": "5"}]},
        })
        self.service._ws_connected = True
        self.service.fetch_book = AsyncMock(return_value={
            "bids": [{"price": "0.68", "size": "4"}],
            "asks": [{"price": "0.71", "size": "6"}],
            "best_bid": "0.68", "best_ask": "0.71",
            "received_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        })
        await self.service._reconcile_quote_snapshot("fixture-quote")
        saved = self.store.get("fixture-quote")
        self.assertEqual(saved["book"]["best_ask"], "0.71")
        self.assertTrue(saved["quote_valid"])
        self.assertEqual(saved["quote_source"], "rest_reconciliation")

    async def test_newer_websocket_event_wins_over_inflight_rest_snapshot(self):
        from datetime import datetime, timezone

        self.store.save("fixture-race", {
            "source_match_id": "fixture-race", "status": "matched",
            "market_scope": "over_0_5_goals_yes", "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-asset", "last_market_update_at_utc": "2026-12-14T20:00:00Z",
        })
        self.service._ws_connected = True

        async def fetch_then_apply_ws(_state):
            latest = self.store.get("fixture-race")
            latest["book"] = {"bids": [], "asks": [{"price": "0.82", "size": "3"}], "best_ask": "0.82"}
            latest["last_market_update_at_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            self.store.save("fixture-race", latest)
            return {
                "bids": [], "asks": [{"price": "0.61", "size": "9"}],
                "best_ask": "0.61", "received_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }

        self.service.fetch_book = AsyncMock(side_effect=fetch_then_apply_ws)
        await self.service._reconcile_quote_snapshot("fixture-race")
        self.assertEqual(self.store.get("fixture-race")["book"]["best_ask"], "0.82")

    def test_stale_quote_is_hidden_from_api_state(self):
        self.store.save("fixture-stale", {
            "source_match_id": "fixture-stale", "status": "matched",
            "market_scope": "over_0_5_goals_yes", "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-asset", "quote_valid": True,
            "quote_confirmed_at_utc": "2020-01-01T00:00:00Z",
            "over_05_yes_best_ask_cents": 72,
            "over_05_yes_best_ask_cents_exact": "72.0",
            "book": {"asks": [{"price": "0.72", "size": "5"}], "best_ask": "0.72"},
        })
        state = self.service.get_match_state("fixture-stale")
        self.assertFalse(state["quote_valid"])
        self.assertIsNone(state["over_05_yes_best_ask_cents"])
        self.assertNotIn("book", state)

    async def test_dashboard_update_does_not_reset_websocket_state(self):
        callback = AsyncMock()
        self.service.set_update_callback(callback)
        self.service._ws_connected = True
        self.service._books["yes-asset"] = {"best_ask": "0.52"}

        self.service._emit_update()
        await asyncio.sleep(0)

        self.assertTrue(self.service._ws_connected)
        self.assertIs(self.service._update_callback, callback)
        self.assertEqual(self.service._books["yes-asset"]["best_ask"], "0.52")
        callback.assert_awaited_once()

    def test_finished_fixture_is_not_overwritten_as_not_selected(self):
        finished = {
            "source_match_id": "fixture-finished",
            "status": "finished",
            "quote_valid": False,
            "over_05_yes_best_ask_cents": None,
            "book": None,
            "reason": "Fixture finished; removed from monitoring.",
        }
        self.store.save("fixture-finished", finished)

        changed = self.service._mark_not_selected("fixture-finished")

        self.assertFalse(changed)
        self.assertEqual(self.store.get("fixture-finished"), finished)

    def test_unselected_fixture_with_open_position_keeps_market_subscription(self):
        class ActivePositionDatabase:
            @staticmethod
            def active_position_match_ids():
                return {"fixture-active"}

        self.service.database = ActivePositionDatabase()
        original = {
            "source_match_id": "fixture-active", "status": "matched",
            "yes_asset_id": "yes-asset", "quote_valid": True,
        }
        self.store.save("fixture-active", original)
        changed = self.service._mark_not_selected("fixture-active")
        self.assertFalse(changed)
        self.assertEqual(self.store.get("fixture-active"), original)

    def test_unselected_non_finished_fixture_is_marked_not_selected(self):
        self.store.save("fixture-unselected", {
            "source_match_id": "fixture-unselected",
            "status": "not_found",
            "over_05_yes_best_ask_cents": 52,
        })

        changed = self.service._mark_not_selected("fixture-unselected")

        self.assertTrue(changed)
        saved = self.store.get("fixture-unselected")
        self.assertEqual(saved["status"], "not_selected")
        self.assertNotIn("over_05_yes_best_ask_cents", saved)

    def test_store_persists_market_state(self):
        state = {"source_match_id": "123", "status": "matched", "protocol_version": "v1", "yes_asset_id": "yes"}
        self.store.save("123", state)
        self.assertEqual(self.store.get("123"), state)
        self.assertEqual(self.store.asset_ids(), {"yes"})


if __name__ == "__main__":
    unittest.main()
