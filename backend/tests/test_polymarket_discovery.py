import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from backend.app.polymarket import PolymarketService
from backend.app.polymarket_discovery import discover_soccer_market, team_similarity


class FakeDatabase:
    def __init__(self, matches):
        self.matches = matches

    def selected_matches(self):
        return self.matches


class AlohaScanDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "poly.sqlite3"
        self.match = {
            "source_match_id": "fixture-101",
            "home_team": {"name": "FC Zlin"},
            "away_team": {"name": "Viktoria Plzen"},
            "kickoff_utc": "2026-12-15T16:00:00Z",
        }
        self.service = PolymarketService(
            self.path, FakeDatabase([self.match])
        )

    async def asyncTearDown(self):
        await self.service.client.aclose()
        self.tmp.cleanup()

    def event(self):
        return {
            "id": "event-101",
            "slug": "cze1-fcz-fvp-2026-12-15",
            "title": "FC Zlín vs. FC Viktoria Plzeň",
            "endDate": "2026-12-15T16:00:00Z",
            "active": True,
            "closed": False,
            "teams": [
                {"name": "FC Zlín", "ordering": "home"},
                {"name": "FC Viktoria Plzeň", "ordering": "away"},
            ],
        }

    def market(self, question="FC Zlín vs. FC Viktoria Plzeň: O/U 0.5"):
        return {
            "id": "market-101",
            "question": question,
            "active": True,
            "closed": False,
            "outcomes": '["Under", "Over"]',
            "clobTokenIds": '["under-token", "over-token"]',
        }

    async def test_follows_soccer_series_and_secondary_more_markets_event(self):
        calls = []

        async def fake_get(url, params=None):
            calls.append((url, params))
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events") and params.get("series_id"):
                return [self.event()]
            if url.endswith("/events") and params.get("tag_id"):
                return []
            if url.endswith("/events") and params.get("slug"):
                self.assertEqual(params["slug"], "cze1-fcz-fvp-2026-12-15-more-markets")
                return [{"id": "event-101-more", "markets": [self.market()]}]
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["yes_asset_id"], "over-token")
        self.assertEqual(result["market_scope"], "over_0_5_goals_yes")
        self.assertEqual(result["question"], self.market()["question"])
        self.assertFalse(any(url.endswith("/public-search") for url, _ in calls))
        self.assertTrue(any(params and params.get("tag_id") == "100350" for _, params in calls))

    async def test_rejects_team_lines_halves_and_other_goal_lines(self):
        calls = []

        async def fake_get(url, params=None):
            calls.append((url, params))
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events") and params.get("series_id"):
                return [self.event()]
            if url.endswith("/events") and params.get("tag_id"):
                return []
            if url.endswith("/events") and params.get("slug"):
                return [{"id": "event-more", "markets": [
                    self.market("FC Zlín: O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: FC Zlín O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: FC Viktoria Plzeň O/U 0.5"),
                    self.market("1st Half O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: O/U 2.5"),
                ]}]
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("yes_asset_id", result)

    async def test_protocol_v2_uses_over_position_id_from_secondary_event(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events") and params.get("series_id"):
                return [self.event()]
            if url.endswith("/events") and params.get("tag_id"):
                return []
            if url.endswith("/events") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "V2",
                    "outcomes": ["Over", "Under"],
                    "positionIds": ["over-position", "under-position"],
                })
                market.pop("clobTokenIds")
                return [{"id": "event-more", "markets": [market]}]
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v2")
        self.assertEqual(result["yes_asset_id"], "over-position")

    async def test_rejects_ambiguous_multiple_over05_markets(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events") and params.get("series_id"):
                return [self.event()]
            if url.endswith("/events") and params.get("tag_id"):
                return []
            if url.endswith("/events") and params.get("slug"):
                second = self.market()
                second["id"] = "market-102"
                return [{"id": "event-more", "markets": [self.market(), second]}]
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "ambiguous")

    async def test_discovery_never_introduces_polymarket_only_fixtures(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events"):
                return [self.event()]
            raise AssertionError((url, params))

        self.service.database = FakeDatabase([])
        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("yes_asset_id", result)

    async def test_soccer_matcher_handles_accents_and_common_club_prefixes(self):
        self.assertGreaterEqual(team_similarity("FC Zlín", "Zlin"), 0.8)
        self.assertGreaterEqual(team_similarity("FC Viktoria Plzeň", "Viktoria Plzen"), 0.8)

    async def test_no_soccer_event_match_returns_not_found_without_search_endpoint(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return []
            if url.endswith("/events"):
                return []
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "not_found")
        self.service._get_json.assert_any_await("https://gamma-api.polymarket.com/sports")
        self.assertFalse(any(call.args[0].endswith("/public-search") for call in self.service._get_json.await_args_list))


if __name__ == "__main__":
    unittest.main()
