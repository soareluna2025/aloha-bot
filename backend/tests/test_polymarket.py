from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import asyncio
import json
import tempfile
from decimal import Decimal
from datetime import datetime, timezone
import unittest
import httpx
from pathlib import Path
from unittest.mock import AsyncMock

from backend.app.db import Database
from backend.app.polymarket import (
    PolymarketService,
    PolymarketStore,
    estimate_buy,
    normalise_book,
    utc_now,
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

    def test_connectivity_writer_is_safe_without_database(self):
        self.service.database = None
        self.service._set_connectivity("connected", "unit test")

    def test_polymarket_connectivity_expires_after_thirty_seconds(self):
        database = Database(self.path)
        database.initialize()
        self.service.database = database
        self.service._set_connectivity("connected", "test connection")
        with database.connection() as conn:
            conn.execute(
                "UPDATE service_checks SET checked_at_utc=? WHERE service='polymarket'",
                ("2020-01-01T00:00:00Z",),
            )
        changed = self.service._mark_connectivity_stale(now=datetime.now(timezone.utc))
        self.assertTrue(changed)
        with database.connection() as conn:
            row = conn.execute(
                "SELECT status FROM service_checks WHERE service='polymarket'"
            ).fetchone()
        self.assertEqual(row["status"], "degraded")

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

    async def test_concurrent_refreshes_for_same_match_are_serialized(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed_discover(match):
            started.set()
            await release.wait()
            return {"status": "ambiguous", "reason": "test discovery"}

        self.service.discover = AsyncMock(side_effect=delayed_discover)
        match = {
            "source_match_id": "concurrent-refresh",
            "source": {"fixture_id": 12345},
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
            "kickoff_utc": "2026-12-17T20:00:00Z",
        }
        first = asyncio.create_task(self.service.refresh_match(match))
        await asyncio.wait_for(started.wait(), timeout=1.0)
        second = asyncio.create_task(self.service.refresh_match(match))
        release.set()
        results = await asyncio.gather(first, second)

        self.assertEqual(len(results), 2)
        self.service.discover.assert_awaited_once()




    def _refresh_fixture(self, source_id):
        return {
            "source_match_id": source_id,
            "source": {"fixture_id": 12345},
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
            "kickoff_utc": (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(),
            "status_short": "1H",
        }

    async def test_many_waiters_on_small_executor_do_not_deadlock(self):
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=2))
        self.service.discover = AsyncMock(return_value={"status": "ambiguous", "reason": "t"})
        match = self._refresh_fixture("many")
        results = await asyncio.wait_for(
            asyncio.gather(*(self.service.refresh_match(match) for _ in range(12))), timeout=5
        )
        self.assertEqual(len(results), 12)
        self.service.discover.assert_awaited_once()

    async def test_different_matches_refresh_in_parallel(self):
        both_started, started = asyncio.Event(), []

        async def discover(match):
            started.append(match["source_match_id"])
            if len(started) == 2:
                both_started.set()
            await both_started.wait()
            return {"status": "ambiguous", "reason": "t"}

        self.service.discover = discover
        await asyncio.wait_for(asyncio.gather(
            self.service.refresh_match(self._refresh_fixture("a")),
            self.service.refresh_match(self._refresh_fixture("b")),
        ), timeout=5)

    async def test_cancelled_owner_hands_over_and_cancelled_waiter_is_harmless(self):
        started, release, calls = asyncio.Event(), asyncio.Event(), []

        async def discover(match):
            calls.append(1)
            started.set()
            await release.wait()
            return {"status": "ambiguous", "reason": "t"}

        self.service.discover = discover
        match = self._refresh_fixture("cancel")
        owner = asyncio.create_task(self.service.refresh_match(match))
        await asyncio.wait_for(started.wait(), timeout=2)
        dropped = asyncio.create_task(self.service.refresh_match(match))
        kept = asyncio.create_task(self.service.refresh_match(match))
        await asyncio.sleep(0.05)
        dropped.cancel()
        owner.cancel()
        release.set()
        result = await asyncio.wait_for(kept, timeout=5)
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.service._inflight, {})

    async def test_stale_poll_snapshot_does_not_erase_newly_selected_match(self):
        match = self._refresh_fixture("late")
        self.service.discover = AsyncMock(return_value={"status": "ambiguous", "reason": "t"})
        await self.service.refresh_match(match)
        # The poll cycle decided "not selected" from an older, empty snapshot.
        self.service.database = type("Db", (), {"selected_matches": lambda _: [match]})()
        self.assertFalse(self.service._mark_not_selected_if_still_absent("late"))
        self.assertEqual(self.service.store.get("late")["status"], "ambiguous")

    async def test_polling_keeps_finished_fixture_selected_while_paper_position_is_open(self):
        from unittest.mock import patch
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from backend.app.db import Database
        from backend.app.polymarket import PolymarketService
        with TemporaryDirectory() as temp:
            db = Database(Path(temp) / "paper.sqlite3")
            db.initialize()
            match = {
                "source_match_id": "771", "source": {"fixture_id": 771},
                "home_team": {"name": "Home"}, "away_team": {"name": "Away"},
                "kickoff_utc": "2026-12-15T10:00:00Z", "updated_at_utc": "2026-12-15T10:00:00Z",
                "status": "finished", "status_short": "FT", "minute": 90,
                "score": {"home": 1, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
            }
            from decimal import Decimal
            from backend.app.paper import PaperEngine, polymarket_fee_calculator
            from datetime import datetime, timezone
            engine = PaperEngine(db)
            engine.configure_balance(Decimal("20"), "funding-open-fixture")
            engine.start("start-open-fixture")
            now = datetime.now(timezone.utc)
            live_match = dict(match, status="live", status_short="1H", minute=10,
                              score={"home": 0, "away": 0},
                              updated_at_utc=now.isoformat().replace("+00:00", "Z"))
            market = {
                "status": "matched", "market_scope": "over_0_5_goals_yes",
                "quote_valid": True, "quote_connection": "websocket",
                "quote_confirmed_at_utc": now.isoformat().replace("+00:00", "Z"),
                "book": {"depth_valid": True, "best_ask": "0.80",
                         "asks": [{"price": "0.80", "size": "100"}]},
            }
            fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
            opened = engine.open_position(live_match, market, fee, "paper-open-771", now)
            self.assertTrue(opened["ok"], opened)
            db.ingest_aloha_matches([match], "2026-12-15T12:00:00Z")
            service = PolymarketService(db.path, db)
            service.initialize()
            refreshed = []
            async def fake_ws():
                await service._stop.wait()
            async def fake_refresh(item):
                refreshed.append(item)
                service._stop.set()
                return {}
            service._websocket_loop = fake_ws
            service.refresh_match = fake_refresh
            try:
                with patch("backend.app.polymarket.POLL_SECONDS", 0.01):
                    await service.run()
                self.assertEqual(len(refreshed), 1)
                self.assertEqual(refreshed[0]["source_match_id"], "771")
                self.assertEqual(refreshed[0]["status"], "live")
            finally:
                await service.close()

    async def test_resolution_requires_closed_market_and_exact_binary_prices(self):
        state = {"market_id": "gamma-123"}
        self.service._get_json = AsyncMock(return_value={
            "closed": True, "acceptingOrders": False, "outcomes": '["Over","Under"]',
            "outcomePrices": '["1","0"]',
        })
        yes = await self.service.fetch_resolution(state)
        self.assertEqual(yes, {"resolved": True, "outcome": "yes", "source": "gamma_closed_market"})
        self.service._get_json = AsyncMock(return_value={
            "closed": True, "acceptingOrders": False, "outcomes": '["Over","Under"]',
            "outcomePrices": '["0","1"]',
        })
        no = await self.service.fetch_resolution(state)
        self.assertEqual(no["outcome"], "no")

    async def test_resolution_refuses_open_ambiguous_or_partial_market_outcomes(self):
        state = {"market_id": "gamma-123"}
        self.service._get_json = AsyncMock(return_value={
            "closed": False, "acceptingOrders": True, "outcomes": '["Over","Under"]',
            "outcomePrices": '["1","0"]',
        })
        self.assertEqual((await self.service.fetch_resolution(state))["reason"], "market_not_closed")
        self.service._get_json = AsyncMock(return_value={
            "closed": True, "acceptingOrders": False, "outcomes": '["Over","Under"]',
            "outcomePrices": '["0.5","0.5"]',
        })
        self.assertEqual((await self.service.fetch_resolution(state))["reason"], "market_not_final_binary_yes_no")

    async def test_v2_fee_metadata_uses_gamma_market_level_dynamic_schedule(self):
        self.service._get_json = AsyncMock(return_value={
            "feesEnabled": True,
            "feeSchedule": {"rate": "0.05", "exponent": 1, "takerOnly": True, "rebateRate": "0.25"},
        })
        result = await self.service.fetch_fee_info({
            "status": "matched", "market_scope": "over_0_5_goals_yes",
            "protocol_version": "v2", "market_id": "gamma-v2",
        })
        self.assertEqual(result["model"], "gamma_market_fee_schedule")
        self.assertEqual(result["rate"], "0.05")
        self.assertEqual(result["exponent"], "1")
        self.service._get_json.assert_awaited_once_with("https://gamma-api.polymarket.com/markets/gamma-v2")

    async def test_v1_fee_free_and_nonzero_gamma_fee_schedules_are_supported(self):
        state = {
            "status": "matched", "market_scope": "over_0_5_goals_yes",
            "protocol_version": "v1", "market_id": "gamma-v1",
        }
        self.service._get_json = AsyncMock(return_value={"feesEnabled": False})
        free = await self.service.fetch_fee_info(state)
        self.assertTrue(free["supported"])
        self.assertEqual(free["rate"], "0")
        self.service._get_json = AsyncMock(return_value={
            "feesEnabled": True,
            "feeSchedule": {"rate": "0.03", "exponent": 1, "takerOnly": True, "rebateRate": "0"},
        })
        charged = await self.service.fetch_fee_info(state)
        self.assertTrue(charged["supported"])
        self.assertEqual(charged["rate"], "0.03")

    async def test_gamma_missing_or_invalid_fee_schedule_fails_closed(self):
        self.service._get_json = AsyncMock(return_value={
            "feesEnabled": True, "feeSchedule": {"rate": "bad", "exponent": 1, "takerOnly": True},
        })
        result = await self.service.fetch_fee_info({
            "status": "matched", "market_scope": "over_0_5_goals_yes",
            "protocol_version": "v2", "market_id": "gamma-v2",
        })
        self.assertFalse(result["supported"])
        self.assertEqual(result["reason"], "gamma_fee_schedule_invalid")

    async def test_history_uses_current_data_api_v2_contract_for_v1_and_v2_assets(self):
        self.service._get_json = AsyncMock(return_value={
            "data": [{"timestamp": 1, "price": 0.72, "resolution_seconds": 3600}],
            "pagination": {"has_more": False, "next_cursor": None},
        })
        state = {"status": "matched", "protocol_version": "v1", "market_scope": "over_0_5_goals_yes", "question": "O/U 0.5", "yes_asset_id": "yes-token"}
        result = await self.service.fetch_history(state, "1d")
        self.assertEqual(result["data"][0]["price"], 0.72)
        self.service._get_json.assert_awaited_once_with(
            "https://data-api.polymarket.com/v2/prices-history",
            {"token_id": "yes-token", "interval": "1d", "bucket_seconds": 3600},
        )

        v2_state = dict(state, protocol_version="v2", yes_asset_id="yes-position")
        await self.service.fetch_history(v2_state, "6h")
        self.service._get_json.assert_awaited_with(
            "https://data-api.polymarket.com/v2/prices-history",
            {"token_id": "yes-position", "interval": "6h", "bucket_seconds": 3600},
        )
        await self.service.fetch_history(state, "max")
        self.service._get_json.assert_awaited_with(
            "https://data-api.polymarket.com/v2/prices-history",
            {"token_id": "yes-token", "interval": "max"},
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
            "over_05_yes_best_ask_cents_exact": "42.00",
        })
        result = self.service.get_match_state("fixture-1")
        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("book", result)
        self.assertNotIn("yes_asset_id", result)
        self.assertNotIn("over_05_yes_best_ask_cents", result)
        self.assertNotIn("over_05_yes_best_ask_cents_exact", result)
        self.assertFalse(result["quote_valid"])

    async def test_discovery_retry_is_gated_for_sixty_seconds(self):
        match = {
            "source_match_id": "fixture-retry",
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
            "kickoff_utc": "2026-12-15T12:00:00Z",
            "source": {"fixture_id": 123},
        }
        self.store.save("fixture-retry", {
            "source_match_id": "fixture-retry",
            "status": "not_found",
            "last_discovery_at_utc": utc_now(),
            "aloha_match": {
                "home": "Home", "away": "Away",
                "kickoff_utc": "2026-12-15T12:00:00Z", "fixture_id": 123,
            },
        })
        self.service.discover = AsyncMock(return_value={"status": "not_found"})
        await self.service.refresh_match(match)
        self.service.discover.assert_not_awaited()

    async def test_discovery_retry_runs_after_sixty_seconds_or_fixture_change(self):
        match = {
            "source_match_id": "fixture-retry-old",
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
            "kickoff_utc": "2026-12-15T12:00:00Z",
            "source": {"fixture_id": 123},
        }
        self.store.save("fixture-retry-old", {
            "source_match_id": "fixture-retry-old",
            "status": "not_found",
            "last_discovery_at_utc": "2020-01-01T00:00:00Z",
            "aloha_match": {
                "home": "Home", "away": "Away",
                "kickoff_utc": "2026-12-15T12:00:00Z", "fixture_id": 123,
            },
        })
        self.service.discover = AsyncMock(return_value={"status": "not_found"})
        await self.service.refresh_match(match)
        self.service.discover.assert_awaited_once_with(match)

    async def test_refresh_match_polls_order_book_on_every_call(self):
        state = {
            "source_match_id": "fixture-poll",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-poll",
            "initial_book_loaded": True,
            "last_discovery_at_utc": "2026-12-14T10:00:00Z",
        }
        self.store.save("fixture-poll", state)
        self.service._ws_connected = True
        self.service.fetch_book = AsyncMock(side_effect=[
            {"best_ask": "0.51", "asks": [{"price": "0.51", "size": "5"}]},
            {"best_ask": "0.53", "asks": [{"price": "0.53", "size": "5"}]},
        ])
        match = {"source_match_id": "fixture-poll", "home_team": {"name": "Home"}, "away_team": {"name": "Away"}}
        first = await self.service.refresh_match(match)
        second = await self.service.refresh_match(match)
        self.assertEqual(self.service.fetch_book.await_count, 2)
        self.assertEqual(first["over_05_yes_best_ask_cents_exact"], "51.00")
        self.assertEqual(second["over_05_yes_best_ask_cents_exact"], "53.00")
        self.assertTrue(second["quote_valid"])

    async def test_rest_poll_failure_preserves_valid_quote_while_websocket_connected(self):
        self.store.save("fixture-rest-error", {
            "source_match_id": "fixture-rest-error",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-rest-error",
            "last_discovery_at_utc": "2026-12-14T10:00:00Z",
            "book": {
                "bids": [{"price": "0.51", "size": "5"}],
                "asks": [{"price": "0.54", "size": "7"}],
                "best_bid": "0.51",
                "best_ask": "0.54",
            },
            "over_05_yes_best_ask_cents": 54,
            "over_05_yes_best_ask_cents_exact": "54.00",
            "quote_valid": True,
            "quote_connection": "websocket",
            "quote_confirmed_at_utc": "2026-12-14T12:00:00Z",
        })
        self.service._ws_connected = True
        self.service.fetch_book = AsyncMock(side_effect=RuntimeError("temporary CLOB REST failure"))
        result = await self.service.refresh_match({
            "source_match_id": "fixture-rest-error",
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
        })
        self.assertTrue(result["quote_valid"])
        self.assertEqual(result["book"]["best_ask"], "0.54")
        self.assertEqual(result["over_05_yes_best_ask_cents_exact"], "54.00")
        self.assertEqual(result["quote_connection"], "websocket")
        self.assertIn("temporary CLOB REST failure", result["market_data_error"])

    async def test_rest_poll_does_not_restore_quote_while_websocket_disconnected(self):
        self.store.save("fixture-disconnected", {
            "source_match_id": "fixture-disconnected",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-disconnected",
            "last_discovery_at_utc": "2026-12-14T10:00:00Z",
            "quote_valid": False,
            "quote_connection": "disconnected",
        })
        self.service._ws_connected = False
        self.service.fetch_book = AsyncMock(return_value={
            "best_ask": "0.62", "asks": [{"price": "0.62", "size": "4"}]
        })
        result = await self.service.refresh_match({
            "source_match_id": "fixture-disconnected",
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
        })
        self.assertFalse(result["quote_valid"])
        self.assertNotIn("book", result)
        self.assertIsNone(result["over_05_yes_best_ask_cents"])
        self.assertIsNone(result["over_05_yes_best_ask_cents_exact"])

    async def test_reconnect_resync_fetches_and_persists_yes_book(self):
        self.store.save("fixture-resync", {
            "source_match_id": "fixture-resync",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-resync",
            "initial_book_loaded": True,
            "quote_valid": False,
        })
        self.service._ws_connected = True
        self.service.fetch_book = AsyncMock(return_value={
            "best_ask": "0.61", "asks": [{"price": "0.61", "size": "3"}]
        })
        await self.service._resync_assets(["yes-resync"])
        self.service.fetch_book.assert_awaited_once()
        saved = self.store.get("fixture-resync")
        self.assertTrue(saved["quote_valid"])
        self.assertEqual(saved["over_05_yes_best_ask_cents_exact"], "61.00")
        self.assertEqual(saved["quote_connection"], "rest")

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
                "depth_valid": True,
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

    async def test_dashboard_update_callback_is_scheduled_from_worker_thread(self):
        callback = AsyncMock()
        self.service.set_update_callback(callback)
        self.service._loop = asyncio.get_running_loop()

        await asyncio.to_thread(self.service._emit_update)
        for _ in range(10):
            if callback.await_count:
                break
            await asyncio.sleep(0)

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


    def test_market_resolved_event_invalidates_the_yes_quote(self):
        self.store.save("fixture-resolved", {
            "source_match_id": "fixture-resolved",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "condition_id": "condition-resolved",
            "yes_asset_id": "yes-resolved",
            "quote_valid": True,
            "over_05_yes_best_ask_cents": 52,
            "over_05_yes_best_ask_cents_exact": "52.00",
            "book": {"bids": [], "asks": [{"price": "0.52", "size": "5"}], "best_ask": "0.52", "depth_valid": True},
        })
        self.service._ws_connected = True

        self.service._apply_market_event({
            "event_type": "market_resolved",
            "market": "condition-resolved",
            "winning_asset_id": "yes-resolved",
            "winning_outcome": "Over",
        })

        saved = self.store.get("fixture-resolved")
        self.assertEqual(saved["status"], "market_resolved")
        self.assertFalse(saved["quote_valid"])
        self.assertIsNone(saved["over_05_yes_best_ask_cents"])
        self.assertIsNone(saved["over_05_yes_best_ask_cents_exact"])
        self.assertIsNone(saved["book"])
        public = self.service.get_match_state("fixture-resolved")
        self.assertNotIn("yes_asset_id", public)
        self.assertFalse(public["quote_valid"])

    async def test_resolved_market_is_not_rediscovered_during_same_fixture(self):
        self.store.save("fixture-resolved", {
            "source_match_id": "fixture-resolved",
            "status": "market_resolved",
            "last_discovery_at_utc": utc_now(),
            "aloha_match": {
                "home": "Home", "away": "Away",
                "kickoff_utc": "2026-12-15T12:00:00Z", "fixture_id": 123,
            },
        })
        self.service.discover = AsyncMock(return_value={"status": "matched"})
        self.service.fetch_book = AsyncMock()
        await self.service.refresh_match({
            "source_match_id": "fixture-resolved",
            "home_team": {"name": "Home"},
            "away_team": {"name": "Away"},
            "kickoff_utc": "2026-12-15T12:00:00Z",
            "source": {"fixture_id": 123},
        })
        self.service.discover.assert_not_awaited()
        self.service.fetch_book.assert_not_awaited()

    def test_best_bid_ask_event_invalidates_depth_for_paper_estimates(self):
        self.store.save("fixture-depth", {
            "source_match_id": "fixture-depth",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "yes-depth",
            "quote_valid": True,
            "over_05_yes_best_ask_cents": 54,
            "over_05_yes_best_ask_cents_exact": "54.00",
            "book": {
                "bids": [{"price": "0.50", "size": "10"}],
                "asks": [{"price": "0.54", "size": "100"}],
                "best_bid": "0.50",
                "best_ask": "0.54",
                "depth_valid": True,
            },
        })
        self.service._ws_connected = True

        self.service._apply_market_event({
            "event_type": "best_bid_ask",
            "asset_id": "yes-depth",
            "best_bid": "0.51",
            "best_ask": "0.55",
            "spread": "0.04",
        })

        saved = self.store.get("fixture-depth")
        self.assertTrue(saved["quote_valid"])
        self.assertEqual(saved["over_05_yes_best_ask_cents_exact"], "55.00")
        self.assertFalse(saved["book"]["depth_valid"])
        self.assertEqual(saved["book"]["asks"], [])
        self.assertEqual(saved["book"]["bids"], [])
        public = self.service.get_match_state("fixture-depth", budget_usdc="10")
        self.assertEqual(public["paper_buy_estimate"]["estimated_shares"], "0")
        self.assertEqual(public["paper_buy_estimate"]["unfilled_budget_usdc"], "10")

    async def test_public_api_retries_rate_limit_then_succeeds(self):
        url = "https://gamma-api.polymarket.com/events"
        request = httpx.Request("GET", url)
        rate_limited = httpx.Response(429, headers={"Retry-After": "0"}, request=request)
        success = httpx.Response(200, json={"events": []}, request=request)
        self.service.client.get = AsyncMock(side_effect=[rate_limited, success])

        result = await self.service._get_json(url, {"tag_id": "100350"})

        self.assertEqual(result, {"events": []})
        self.assertEqual(self.service.client.get.await_count, 2)

    async def test_public_api_does_not_retry_non_transient_client_errors(self):
        url = "https://gamma-api.polymarket.com/events"
        request = httpx.Request("GET", url)
        bad_request = httpx.Response(400, json={"error": "invalid query"}, request=request)
        self.service.client.get = AsyncMock(return_value=bad_request)

        with self.assertRaises(httpx.HTTPStatusError):
            await self.service._get_json(url, {"tag_id": "invalid"})

        self.service.client.get.assert_awaited_once()


    def test_stale_quote_is_hidden_from_api_state(self):
        self.store.save("fixture-stale", {
            "source_match_id": "fixture-stale",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "yes_asset_id": "asset-stale",
            "quote_valid": True,
            "quote_connection": "websocket",
            "quote_confirmed_at_utc": "2020-01-01T00:00:00Z",
            "book": {"best_ask": "0.80", "bids": [], "asks": []},
            "over_05_yes_best_ask_cents": 80,
            "over_05_yes_best_ask_cents_exact": "80.00",
        })
        result = self.service.get_match_state("fixture-stale")
        self.assertFalse(result["quote_valid"])
        self.assertTrue(result["quote_stale"])
        self.assertNotIn("book", result)
        self.assertNotIn("yes_asset_id", result)

    def test_unselected_fixture_with_open_position_keeps_market_subscription(self):
        class FakeDatabase:
            def active_position_match_ids(self):
                return {"fixture-open"}
            def paper_open_matches(self):
                return []
        self.service.database = FakeDatabase()
        self.store.save("fixture-open", {
            "source_match_id": "fixture-open",
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "quote_valid": True,
        })
        self.assertFalse(self.service._mark_not_selected("fixture-open"))
        self.assertEqual(self.store.get("fixture-open")["status"], "matched")

    async def test_websocket_heartbeat_runs_during_continuous_market_events(self):
        from unittest.mock import patch

        self.store.save("fixture-ws", {
            "source_match_id": "fixture-ws",
            "status": "matched",
            "yes_asset_id": "asset-ws",
        })
        self.service._resync_assets = AsyncMock()
        sent = []

        class FakeWebSocket:
            ping_sent = False

            async def __aenter__(inner):
                return inner

            async def __aexit__(inner, exc_type, exc, tb):
                return False

            async def send(inner, message):
                sent.append(message)
                if message == "PING":
                    inner.ping_sent = True

            async def recv(inner):
                await asyncio.sleep(0)
                if inner.ping_sent:
                    self.service._stop.set()
                    return "PONG"
                return json.dumps({"event_type": "continuous_market_event"})

        with patch("backend.app.polymarket.websockets.connect", return_value=FakeWebSocket()), patch(
            "backend.app.polymarket.WS_HEARTBEAT_INTERVAL_SECONDS", 0.01
        ), patch("backend.app.polymarket.WS_HEARTBEAT_TIMEOUT_SECONDS", 0.02):
            await self.service._websocket_loop()

        self.assertIn("PING", sent)
        self.assertTrue(self.service._ws_last_pong_at)

    async def test_websocket_heartbeat_runs_during_initial_book_resync(self):
        from unittest.mock import patch

        self.store.save("fixture-ws-resync", {
            "source_match_id": "fixture-ws-resync",
            "status": "matched",
            "yes_asset_id": "asset-ws-resync",
        })
        ping_received = asyncio.Event()
        resync_started = asyncio.Event()

        async def slow_resync(asset_ids):
            resync_started.set()
            await ping_received.wait()

        self.service._resync_assets = slow_resync

        class FakeWebSocket:
            async def __aenter__(inner):
                return inner

            async def __aexit__(inner, exc_type, exc, tb):
                return False

            async def send(inner, message):
                if message == "PING":
                    ping_received.set()

            async def recv(inner):
                await resync_started.wait()
                await ping_received.wait()
                self.service._stop.set()
                return "PONG"

        with patch("backend.app.polymarket.websockets.connect", return_value=FakeWebSocket()), patch(
            "backend.app.polymarket.WS_HEARTBEAT_INTERVAL_SECONDS", 0.01
        ), patch("backend.app.polymarket.WS_HEARTBEAT_TIMEOUT_SECONDS", 0.02):
            await self.service._websocket_loop()

        self.assertTrue(ping_received.is_set())
        self.assertTrue(resync_started.is_set())

    async def test_websocket_ping_cadence_is_not_stretched_by_pong_latency(self):
        from unittest.mock import patch

        self.store.save("fixture-ws-cadence", {
            "source_match_id": "fixture-ws-cadence",
            "status": "matched",
            "yes_asset_id": "asset-ws-cadence",
        })
        self.service._resync_assets = AsyncMock()
        ping_times = []
        incoming = asyncio.Queue()

        class FakeWebSocket:
            async def __aenter__(inner):
                return inner

            async def __aexit__(inner, exc_type, exc, tb):
                return False

            async def send(inner, message):
                if message == "PING":
                    ping_times.append(asyncio.get_running_loop().time())
                    await incoming.put("PONG")

            async def recv(inner):
                message = await incoming.get()
                await asyncio.sleep(0.03)
                if len(ping_times) >= 3:
                    self.service._stop.set()
                return message

        with patch("backend.app.polymarket.websockets.connect", return_value=FakeWebSocket()), patch(
            "backend.app.polymarket.WS_HEARTBEAT_INTERVAL_SECONDS", 0.05
        ), patch("backend.app.polymarket.WS_HEARTBEAT_TIMEOUT_SECONDS", 0.2):
            await self.service._websocket_loop()

        self.assertGreaterEqual(len(ping_times), 3)
        intervals = [right - left for left, right in zip(ping_times, ping_times[1:])]
        self.assertTrue(all(0.04 <= interval < 0.07 for interval in intervals), intervals)

    async def test_websocket_reconnects_when_heartbeat_pong_is_missing(self):
        from unittest.mock import patch

        self.store.save("fixture-ws-timeout", {
            "source_match_id": "fixture-ws-timeout",
            "status": "matched",
            "yes_asset_id": "asset-ws-timeout",
        })
        self.service._resync_assets = AsyncMock()
        connections = []

        class FakeWebSocket:
            def __init__(inner, stop_on_enter=False):
                inner.stop_on_enter = stop_on_enter

            async def __aenter__(inner):
                if inner.stop_on_enter:
                    self.service._stop.set()
                return inner

            async def __aexit__(inner, exc_type, exc, tb):
                return False

            async def send(inner, message):
                pass

            async def recv(inner):
                await asyncio.sleep(0)
                return json.dumps({"event_type": "continuous_market_event"})

        def fake_connect(*args, **kwargs):
            connections.append(True)
            return FakeWebSocket(stop_on_enter=len(connections) > 1)

        with self.assertLogs("backend.app.polymarket", level="WARNING") as captured, patch(
            "backend.app.polymarket.websockets.connect", side_effect=fake_connect
        ), patch("backend.app.polymarket.WS_HEARTBEAT_INTERVAL_SECONDS", 0.005), patch(
            "backend.app.polymarket.WS_HEARTBEAT_TIMEOUT_SECONDS", 0.005
        ), patch("backend.app.polymarket.WS_RECONNECT_DELAY_SECONDS", 0.001):
            await self.service._websocket_loop()

        self.assertGreaterEqual(len(connections), 2)
        self.assertTrue(any("PONG not received" in item for item in captured.output))
        self.assertTrue(any("disconnected at " in item for item in captured.output))

    async def test_websocket_shutdown_cancels_receiver_and_heartbeat_tasks(self):
        from unittest.mock import patch

        self.store.save("fixture-ws-stop", {
            "source_match_id": "fixture-ws-stop",
            "status": "matched",
            "yes_asset_id": "asset-ws-stop",
        })
        self.service._resync_assets = AsyncMock()
        connected = asyncio.Event()

        class FakeWebSocket:
            async def __aenter__(inner):
                connected.set()
                return inner

            async def __aexit__(inner, exc_type, exc, tb):
                return False

            async def send(inner, message):
                pass

            async def recv(inner):
                await asyncio.Future()

        with patch("backend.app.polymarket.websockets.connect", return_value=FakeWebSocket()), patch(
            "backend.app.polymarket.WS_HEARTBEAT_INTERVAL_SECONDS", 60
        ):
            task = asyncio.create_task(self.service._websocket_loop())
            await asyncio.wait_for(connected.wait(), timeout=1)
            task.cancel()
            with self.assertLogs("backend.app.polymarket", level="INFO") as captured:
                with self.assertRaises(asyncio.CancelledError):
                    await task
            await asyncio.sleep(0)

        remaining = [
            item for item in asyncio.all_tasks()
            if item is not asyncio.current_task()
            and item.get_name() in {
                "polymarket-market-ws-receiver",
                "polymarket-market-ws-heartbeat",
            }
        ]
        self.assertEqual(remaining, [])
        self.assertTrue(any("disconnected at " in item for item in captured.output))

if __name__ == "__main__":
    unittest.main()
