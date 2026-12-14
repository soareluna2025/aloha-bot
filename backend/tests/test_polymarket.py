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

    async def test_discovers_exact_over_half_yes_market_for_both_teams(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-1", "title": "Arsenal vs Chelsea"}]}
            if url.endswith("/events/event-1"):
                return {
                    "id": "event-1",
                    "title": "Arsenal vs Chelsea",
                    "markets": [{
                        "id": "market-1",
                        "question": "Over 0.5 Goals",
                        "version": "v1",
                        "active": True,
                        "closed": False,
                        "outcomes": '["Yes", "No"]',
                        "clobTokenIds": '["yes-asset", "no-asset"]',
                        "conditionId": "0xabc",
                    }],
                }
            raise AssertionError(url)

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Arsenal"},
            "away_team": {"name": "Chelsea"},
        })
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["yes_asset_id"], "yes-asset")
        self.assertNotIn("no_asset_id", result)
        self.assertEqual(result["condition_id"], "0xabc")

    async def test_discovers_aloha_scan_ou_format_and_selects_over_outcome(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-ou", "title": "Zlin vs Plzen"}]}
            if url.endswith("/events/event-ou"):
                return {
                    "id": "event-ou",
                    "title": "Zlin vs Plzen",
                    "markets": [{
                        "id": "market-ou",
                        "question": "Zlin vs Plzen: O/U 0.5",
                        "outcomes": ["Under", "Over"],
                        "clobTokenIds": ["under-asset", "over-asset"],
                    }],
                }
            raise AssertionError(url)

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Zlin"},
            "away_team": {"name": "Plzen"},
        })
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["yes_asset_id"], "over-asset")
        self.assertEqual(result["market_scope"], "over_0_5_goals_yes")
        self.assertNotIn("no_asset_id", result)

    async def test_rejects_team_specific_and_half_time_ou_markets(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-ou", "title": "Zlin vs Plzen"}]}
            if url.endswith("/events/event-ou"):
                return {
                    "id": "event-ou",
                    "title": "Zlin vs Plzen",
                    "markets": [
                        {"id": "team-line", "question": "Zlin: O/U 0.5", "outcomes": ["Under", "Over"], "clobTokenIds": ["u1", "o1"]},
                        {"id": "half-line", "question": "1st Half O/U 0.5", "outcomes": ["Under", "Over"], "clobTokenIds": ["u2", "o2"]},
                    ],
                }
            raise AssertionError(url)

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Zlin"},
            "away_team": {"name": "Plzen"},
        })
        self.assertEqual(result["status"], "not_found")

    async def test_ambiguous_market_requires_manual_review(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-1", "title": "Arsenal vs Chelsea"}]}
            return {
                "id": "event-1",
                "title": "Arsenal vs Chelsea",
                "markets": [
                    {"id": "m1", "question": "Over 0.5 Goals", "outcomes": ["Yes", "No"], "clobTokenIds": ["y1", "n1"]},
                    {"id": "m2", "question": "Over 0.5 Total Goals", "outcomes": ["Yes", "No"], "clobTokenIds": ["y2", "n2"]},
                ],
            }

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Arsenal"},
            "away_team": {"name": "Chelsea"},
        })
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["candidate_count"], 2)

    async def test_protocol_v2_over_half_yes_is_supported_without_retaining_no_asset(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-1", "title": "Arsenal vs Chelsea"}]}
            return {
                "id": "event-1",
                "title": "Arsenal vs Chelsea",
                "markets": [{
                    "id": "m2",
                    "version": "v2",
                    "question": "Over 0.5 Goals",
                    "outcomes": ["No", "Yes"],
                    "positionIds": ["no-position", "yes-position"],
                }],
            }

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Arsenal"},
            "away_team": {"name": "Chelsea"},
        })
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v2")
        self.assertEqual(result["yes_asset_id"], "yes-position")
        self.assertNotIn("no_asset_id", result)
        self.assertNotIn("metadata", result)

    async def test_ignores_all_non_over_half_market_questions(self):
        async def fake_get(url, params=None):
            if url.endswith("/public-search"):
                return {"events": [{"id": "event-1", "title": "Arsenal vs Chelsea"}]}
            return {
                "id": "event-1",
                "title": "Arsenal vs Chelsea",
                "markets": [
                    {"id": "m1", "question": "Will Arsenal win?", "outcomes": ["Yes", "No"], "clobTokenIds": ["a1", "a2"]},
                    {"id": "m2", "question": "Will Arsenal vs Chelsea end in a draw?", "outcomes": ["Yes", "No"], "clobTokenIds": ["d1", "d2"]},
                    {"id": "m3", "question": "Over 2.5 Goals", "outcomes": ["Yes", "No"], "clobTokenIds": ["o1", "o2"]},
                    {"id": "m4", "question": "Arsenal Over 0.5 Goals", "outcomes": ["Yes", "No"], "clobTokenIds": ["team-y", "team-n"]},
                ],
            }

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await self.service.discover({
            "home_team": {"name": "Arsenal"},
            "away_team": {"name": "Chelsea"},
        })
        self.assertEqual(result["status"], "not_found")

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

    def test_store_persists_market_state(self):
        state = {"source_match_id": "123", "status": "matched", "protocol_version": "v1", "yes_asset_id": "yes"}
        self.store.save("123", state)
        self.assertEqual(self.store.get("123"), state)
        self.assertEqual(self.store.asset_ids(), {"yes"})


if __name__ == "__main__":
    unittest.main()
