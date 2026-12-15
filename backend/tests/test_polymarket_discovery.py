import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.app.polymarket import PolymarketService
from backend.app.polymarket_discovery import _match_events, _timestamp, discover_soccer_market, team_similarity


class FakeDatabase:
    def __init__(self, matches):
        self.matches = matches

    def selected_matches(self):
        return self.matches


class PolymarketDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "poly.sqlite3"
        self.match = {
            "source_match_id": "fixture-101",
            "home_team": {"name": "FC Zlin"},
            "away_team": {"name": "Viktoria Plzen"},
            "kickoff_utc": "2026-12-14T16:00:00Z",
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
            "slug": "cze1-fcz-fvp-2026-12-14",
            "title": "FC Zlín vs. FC Viktoria Plzeň",
            "startTime": "2026-12-14T16:00:00Z",
            "endDate": "2026-12-14T23:59:00Z",
            "active": True,
            "closed": False,
            "teams": [
                {"name": "FC Zlín", "ordering": "home"},
                {"name": "FC Viktoria Plzeň", "ordering": "away"},
            ],
        }

    def market(self, question="O/U 0.5"):
        return {
            "id": "market-101",
            "conditionId": "condition-101",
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
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                self.assertEqual(params["slug"], "cze1-fcz-fvp-2026-12-14-more-markets")
                return {"events": [{"id": "event-101-more", "markets": [self.market()]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["yes_asset_id"], "over-token")
        self.assertEqual(result["market_scope"], "over_0_5_goals_yes")
        self.assertEqual(result["question"], self.market()["question"])
        self.assertFalse(any(url.endswith("/public-search") for url, _ in calls))
        self.assertTrue(any(params and params.get("tag_id") == "100350" for _, params in calls))
        secondary_params = next(params for url, params in calls if url.endswith("/events/keyset") and params.get("slug"))
        self.assertEqual(secondary_params.get("version"), ("v1", "v2"))
        series_params = next(params for url, params in calls if url.endswith("/events/keyset") and params.get("series_id"))
        self.assertIn("start_time_min", series_params)
        self.assertIn("start_time_max", series_params)
        self.assertEqual(series_params.get("version"), ("v1", "v2"))
        self.assertNotIn("end_date_min", series_params)
        self.assertNotIn("end_date_max", series_params)

    async def test_rejects_team_lines_halves_and_other_goal_lines(self):
        calls = []

        async def fake_get(url, params=None):
            calls.append((url, params))
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                return {"events": [{"id": "event-more", "markets": [
                    self.market("FC Zlín: O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: FC Zlín O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: FC Viktoria Plzeň O/U 0.5"),
                    self.market("1st Half O/U 0.5"),
                    self.market("FC Zlín vs. FC Viktoria Plzeň: O/U 2.5"),
                ]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("yes_asset_id", result)

    async def test_protocol_v2_uses_over_position_id_from_secondary_event(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "V2",
                    "outcomes": ["Over", "Under"],
                    "positionIds": ["over-position", "under-position"],
                })
                market.pop("clobTokenIds")
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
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
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                second = self.market()
                second["id"] = "market-102"
                return {"events": [{"id": "event-more", "markets": [self.market(), second]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "ambiguous")

    async def test_soccer_matcher_handles_accents_and_common_club_prefixes(self):
        self.assertGreaterEqual(team_similarity("FC Zlín", "Zlin"), 0.8)
        self.assertGreaterEqual(team_similarity("FC Viktoria Plzeň", "Viktoria Plzen"), 0.8)

    async def test_no_soccer_event_match_returns_not_found_without_search_endpoint(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return []
            if url.endswith("/events/keyset"):
                return {"events": [], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "not_found")
        self.service._get_json.assert_any_await("https://gamma-api.polymarket.com/sports")
        self.assertFalse(any(call.args[0].endswith("/public-search") for call in self.service._get_json.await_args_list))


    async def test_protocol_v2_missing_position_id_never_falls_back_to_ctf_token(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                event = self.event()
                event["version"] = "v2"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({"version": "v2", "clobTokenIds": '["under-token", "over-token"]'})
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "unsupported_protocol")
        self.assertNotIn("yes_asset_id", result)

    async def test_protocol_v1_uses_clob_token_ids_when_both_id_families_exist(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                event = self.event()
                event["version"] = "v1"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "v1",
                    "positionIds": ["under-position", "over-position"],
                    "clobTokenIds": '["under-token", "over-token"]',
                })
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v1")
        self.assertEqual(result["yes_asset_id"], "over-token")


    def test_kickoff_and_one_team_similarity_do_not_create_a_match(self):
        kickoff = datetime.fromisoformat("2026-12-14T16:00:00+00:00")
        event = {
            "slug": "wrong-opponent-event",
            "home": "FC Zlin",
            "away": "Unrelated Town",
            "timestamp_ms": kickoff.timestamp() * 1000,
        }
        fixture = {
            "source_match_id": "fixture-101",
            "home_team": {"name": "FC Zlin"},
            "away_team": {"name": "Viktoria Plzen"},
            "kickoff_utc": "2026-12-14T16:00:00Z",
        }
        matched, ambiguous = _match_events([event], [fixture])
        self.assertEqual(matched, {})
        self.assertNotIn("fixture-101", ambiguous)

    def test_competing_aloha_fixtures_are_both_marked_ambiguous(self):
        kickoff = datetime.fromisoformat("2026-12-14T16:00:00+00:00")
        event = {
            "slug": "one-gamma-event",
            "home": "FC Zlin",
            "away": "Viktoria Plzen",
            "timestamp_ms": kickoff.timestamp() * 1000,
        }
        fixtures = [
            {
                "source_match_id": fixture_id,
                "home_team": {"name": "FC Zlin"},
                "away_team": {"name": "Viktoria Plzen"},
                "kickoff_utc": "2026-12-14T16:00:00Z",
            }
            for fixture_id in ("fixture-101", "fixture-duplicate")
        ]
        matched, ambiguous = _match_events([event], fixtures)
        self.assertEqual(matched, {})
        self.assertEqual(ambiguous, {"fixture-101", "fixture-duplicate"})

    def test_competing_gamma_events_do_not_leave_a_false_match(self):
        kickoff = datetime.fromisoformat("2026-12-14T16:00:00+00:00")
        fixture = {
            "source_match_id": "fixture-101",
            "home_team": {"name": "FC Zlin"},
            "away_team": {"name": "Viktoria Plzen"},
            "kickoff_utc": "2026-12-14T16:00:00Z",
        }
        events = [
            {
                "slug": slug,
                "home": "FC Zlin",
                "away": "Viktoria Plzen",
                "timestamp_ms": kickoff.timestamp() * 1000,
            }
            for slug in ("gamma-event-primary", "gamma-event-duplicate")
        ]
        matched, ambiguous = _match_events(events, [fixture])
        self.assertEqual(matched, {})
        self.assertEqual(ambiguous, {"fixture-101"})

    def test_event_matching_uses_kickoff_not_event_expiry(self):
        event = {
            "startTime": "2026-12-14T16:00:00Z",
            "endDate": "2026-12-14T23:59:00Z",
        }
        expected = datetime.fromisoformat(event["startTime"].replace("Z", "+00:00")).timestamp() * 1000
        self.assertEqual(_timestamp(event), expected)
        self.assertIsNone(_timestamp({"endDate": "2026-12-14T16:00:00Z"}))

    async def test_200_selected_matches_share_one_gamma_matching_pass(self):
        kickoff = datetime.now(timezone.utc).replace(microsecond=0)
        kickoff_text = kickoff.isoformat().replace("+00:00", "Z")
        fixtures, events = [], []
        for index in range(200):
            suffix = f"{index:03d}"
            home, away = f"Home Side {suffix}", f"Away Side {suffix}"
            fixture_id = f"fixture-{suffix}"
            fixtures.append({
                "source_match_id": fixture_id,
                "home_team": {"name": home},
                "away_team": {"name": away},
                "kickoff_utc": kickoff_text,
                "source": {"fixture_id": index},
            })
            events.append({
                "id": f"event-{suffix}",
                "slug": f"match-{suffix}",
                "title": f"{home} vs {away}",
                "version": "v1",
                "startTime": kickoff_text,
                "endDate": (kickoff + timedelta(hours=5)).isoformat().replace("+00:00", "Z"),
                "active": True,
                "closed": False,
                "teams": [
                    {"name": home, "ordering": "home"},
                    {"name": away, "ordering": "away"},
                ],
            })
        self.service.database = FakeDatabase(fixtures)

        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                if params.get("after_cursor"):
                    return {"events": events[100:], "next_cursor": None}
                return {"events": events[:100], "next_cursor": "cursor-100"}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return {"events": [], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("slug"):
                slug = params["slug"]
                market = self.market()
                market["id"] = f"market-{slug}"
                market["conditionId"] = f"condition-{slug}"
                market["clobTokenIds"] = f'["under-{slug}", "over-{slug}"]'
                return {"events": [{"id": f"more-{slug}", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        with patch(
            "backend.app.polymarket_discovery._match_events",
            wraps=__import__("backend.app.polymarket_discovery", fromlist=["_match_events"])._match_events,
        ) as matcher:
            results = await asyncio.gather(
                *(discover_soccer_market(self.service, fixture) for fixture in fixtures)
            )

        self.assertEqual(len(results), 200)
        self.assertTrue(all(result["status"] == "matched" for result in results))
        self.assertEqual(matcher.call_count, 1)
        self.assertEqual(
            sum(1 for call in self.service._get_json.await_args_list if call.args[0].endswith("/sports")),
            1,
        )

    async def test_missing_condition_id_is_not_marked_as_a_match(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.pop("conditionId", None)
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "unsupported_protocol")
        self.assertNotIn("yes_asset_id", result)

    async def test_gamma_event_query_failures_are_not_reported_as_no_market(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset"):
                raise RuntimeError("Gamma events unavailable")
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        with self.assertRaisesRegex(RuntimeError, "All Gamma soccer event queries failed"):
            await discover_soccer_market(self.service, self.match)

    async def test_soccer_tag_index_avoids_scanning_every_league_series(self):
        calls = []

        async def fake_get(url, params=None):
            calls.append((url, params))
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return {"events": [self.event()], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("series_id"):
                raise AssertionError("series fallback should not run when tag index has events")
            if url.endswith("/events/keyset") and params.get("slug"):
                return {"events": [{"id": "event-more", "markets": [self.market()]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        tag_params = next(params for url, params in calls if url.endswith("/events/keyset") and params.get("tag_id"))
        self.assertEqual(tag_params.get("version"), ("v1", "v2"))
        self.assertFalse(any(params and params.get("series_id") for _, params in calls))

    async def test_v2_uses_outcome_level_position_id_without_legacy_position_ids(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                event = self.event()
                event["version"] = "v2"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "v2",
                    "outcomes": {
                        "yes": {"label": "Over", "positionId": "over-position"},
                        "no": {"label": "Under", "positionId": "under-position"},
                    },
                })
                market.pop("positionIds", None)
                market.pop("clobTokenIds", None)
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v2")
        self.assertEqual(result["yes_asset_id"], "over-position")

    async def test_v1_uses_outcome_level_token_id_without_legacy_token_array(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("series_id"):
                event = self.event()
                event["version"] = "v1"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("tag_id"):
                return []
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "v1",
                    "outcomes": [
                        {"label": "Under", "tokenId": "under-token"},
                        {"label": "Over", "tokenId": "over-token"},
                    ],
                })
                market.pop("positionIds", None)
                market.pop("clobTokenIds", None)
                return {"events": [{"id": "event-more", "markets": [market]}], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v1")
        self.assertEqual(result["yes_asset_id"], "over-token")

    async def test_secondary_event_version_overrides_primary_event_version(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("tag_id"):
                event = self.event()
                event["version"] = "v1"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "v2",
                    "positionIds": ["under-position", "over-position"],
                    "clobTokenIds": '["under-token", "over-token"]',
                })
                return {
                    "events": [{
                        "id": "event-more",
                        "version": "v2",
                        "markets": [market],
                    }],
                    "next_cursor": None,
                }
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v2")
        self.assertEqual(result["yes_asset_id"], "over-position")

    async def test_child_market_version_overrides_primary_when_secondary_version_missing(self):
        async def fake_get(url, params=None):
            if url.endswith("/sports"):
                return [{"tags": "100350", "series": "soccer-series"}]
            if url.endswith("/events/keyset") and params.get("tag_id"):
                event = self.event()
                event["version"] = "v1"
                return {"events": [event], "next_cursor": None}
            if url.endswith("/events/keyset") and params.get("slug"):
                market = self.market()
                market.update({
                    "version": "v2",
                    "positionIds": ["under-position", "over-position"],
                    "clobTokenIds": '["under-token", "over-token"]',
                })
                return {
                    "events": [{"id": "event-more", "markets": [market]}],
                    "next_cursor": None,
                }
            if url.endswith("/events/keyset") and params.get("series_id"):
                return {"events": [], "next_cursor": None}
            raise AssertionError((url, params))

        self.service._get_json = AsyncMock(side_effect=fake_get)
        result = await discover_soccer_market(self.service, self.match)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["protocol_version"], "v2")
        self.assertEqual(result["yes_asset_id"], "over-position")

if __name__ == "__main__":
    unittest.main()
