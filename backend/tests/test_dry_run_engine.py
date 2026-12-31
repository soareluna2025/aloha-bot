"""Engine behavior with real execution OFF (the default) and the read-only positions sync."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.app import account_positions
from backend.app.db import Database
from backend.app.live_worker import LiveTradingEngine
from backend.app.polymarket_account import account_status
from backend.tests.test_live_worker import FakeSDK, FakeTelegram
from backend.tests.test_live_worker_market_data import FakeMarketData, matched_market


class DryRunEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "dry.sqlite3")
        self.db.initialize()
        self.now = datetime.now(timezone.utc)
        self.stamp = self.now.isoformat().replace("+00:00", "Z")
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            for order, source_id in enumerate(("1001", "1002"), start=1):
                match = {
                    "source_match_id": source_id, "source": {"fixture_id": int(source_id)},
                    "home": {"name": f"Home {source_id}"}, "away": {"name": f"Away {source_id}"},
                    "kickoff_utc": self.stamp, "updated_at_utc": self.stamp,
                    "status": "live", "status_short": "1H", "minute": 20,
                    "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0}, "action": {"last10": 5, "played": 20},
                }
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    (source_id, order, json.dumps(match), self.stamp, self.stamp))
                conn.execute(
                    "INSERT INTO match_eligibility (source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)",
                    (source_id, self.stamp))
        self.sdk = FakeSDK()
        self.telegram = FakeTelegram()

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def engine(self, data=None, **kwargs):
        async def geo():
            return {"blocked": False, "ip": "192.0.2.10", "country": "CY"}

        async def factory():
            return self.sdk

        return LiveTradingEngine(
            self.db, None, self.telegram, sdk_factory=factory, geoblock_checker=geo,
            market_data_factory=(lambda sdk: data) if data is not None else None, **kwargs)

    def assert_nothing_sent(self):
        self.assertEqual(self.sdk.create_calls, [])
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(self.sdk.cancel_calls, [])
        self.assertEqual(self.sdk.redeem_calls, [])

    async def test_every_eligible_match_gets_a_decision_not_only_the_first(self):
        data = FakeMarketData({
            "1001": matched_market(self.stamp), "1002": matched_market(self.stamp),
        })
        engine = self.engine(data)
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual(set(engine.last_entry_decisions), {"1001", "1002"})
        for decision in engine.last_entry_decisions.values():
            self.assertEqual(decision["reason"], "execution_disabled_dry_run")
        self.assert_nothing_sent()

    async def test_run_once_plans_even_when_the_execution_gate_would_be_closed(self):
        self.sdk.approved = False
        data = FakeMarketData({"1001": matched_market(self.stamp)})
        engine = self.engine(data)
        await engine.run_once(sdk=self.sdk)
        self.assertIn("1001", engine.last_entry_decisions)
        self.assertEqual(engine.last_entry_decisions["1001"]["reason"], "execution_disabled_dry_run")
        self.assert_nothing_sent()
        self.assertEqual(self.telegram.messages, [])

    async def test_dry_run_scan_is_throttled(self):
        data = FakeMarketData({"1001": matched_market(self.stamp)})
        engine = self.engine(data)
        await engine.run_once(sdk=self.sdk)
        await engine.run_once(sdk=self.sdk)
        self.assertEqual(len(data.calls), 1)

    async def test_stop_with_execution_off_halts_without_cancelling_or_selling(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopping' WHERE id=1")
        engine = self.engine(FakeMarketData({}))
        await engine.run_once(sdk=self.sdk)
        self.assertEqual(engine._bot_state(), "stopped")
        self.assert_nothing_sent()

    async def test_request_stop_with_execution_off_ends_stopped(self):
        engine = self.engine(FakeMarketData({}))
        result = await engine.request_stop(self.stamp)
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "stopped")

    async def test_preflight_with_execution_off_reports_but_does_not_require_funding_or_approvals(self):
        self.sdk.approved = False
        self.sdk.balance = "20000"  # 0.02 USDC
        self.db.update_bot_settings(
            max_buy_price_cents=85, updated_at_utc=self.stamp,
            stake_mode="fixed", stake_amount_usdc=1,
        )
        result = await self.engine().preflight()
        self.assertFalse(result["approvals_confirmed"])
        self.assertFalse(result["entry_budget_ready"])
        self.assertFalse(result["execution_enabled"])
        self.assert_nothing_sent()

    async def test_preflight_with_execution_off_still_blocks_untracked_wallet_state(self):
        from backend.app.live_worker import LiveTradingPreflightError

        self.sdk.positions = [{"condition_id": "c", "asset_id": "a", "current_size": "2"}]
        with self.assertRaises(LiveTradingPreflightError):
            await self.engine().preflight()

    async def test_foreign_redeemable_position_does_not_block_preflight(self):
        self.sdk.positions = [{"condition_id": "c", "asset_id": "a", "current_size": "82.5",
                               "redeemable": True, "status": "REDEEMABLE"}]
        result = await self.engine().preflight()
        self.assertFalse(result["execution_enabled"])

    async def test_foreign_status_only_terminal_position_does_not_block(self):
        self.sdk.positions = [{"condition_id": "c", "asset_id": "a", "current_size": "3",
                               "status": "resolved"}]
        self.assertFalse(self.engine()._has_untracked_wallet_positions(self.sdk.positions))

    async def test_engine_owned_redeemable_position_stays_compared(self):
        wallet = [{"condition_id": "c", "asset_id": "a", "current_size": "5", "redeemable": True}]
        engine = self.engine()
        with patch.object(self.db, "live_open_positions",
                          return_value=[{"condition_id": "c", "asset_id": "a", "filled_shares": "2"}]):
            self.assertTrue(engine._has_untracked_wallet_positions(wallet))

    async def test_preflight_with_execution_off_still_requires_closed_only_false(self):
        from backend.app.live_worker import LiveTradingPreflightError

        self.sdk.closed_only = None
        with self.assertRaises(LiveTradingPreflightError):
            await self.engine().preflight()


class FakePositionsSDK:
    def __init__(self, positions=None, activity=None, error=None):
        self.positions = positions if positions is not None else []
        self.activity = activity if activity is not None else []
        self.error = error
        self.closed = False
        self.activity_limits = []

    async def list_positions_all(self):
        if self.error:
            raise self.error
        return self.positions

    async def list_recent_activity(self, limit=50):
        self.activity_limits.append(limit)
        return self.activity

    async def close(self):
        self.closed = True


class AccountPositionsTests(unittest.IsolatedAsyncioTestCase):
    def fresh_clock(self, text="2026-12-20T19:00:00Z"):
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return lambda: value

    async def test_refresh_stores_positions_and_activity(self):
        snapshot = {"positions": None, "activity": None, "checked_at_utc": None}
        sdk = FakePositionsSDK(positions=[{"asset_id": "a", "current_size": "5"}], activity=[{"type": "TRADE"}])
        await account_positions.refresh_once(sdk, clock=self.fresh_clock(), snapshot=snapshot)
        self.assertEqual(snapshot["positions"], [{"asset_id": "a", "current_size": "5"}])
        self.assertEqual(snapshot["activity"], [{"type": "TRADE"}])
        self.assertEqual(snapshot["checked_at_utc"], "2026-12-20T19:00:00Z")
        self.assertEqual(sdk.activity_limits, [account_positions.ACTIVITY_LIMIT])

    async def test_an_empty_wallet_is_synced_not_missing(self):
        snapshot = {"positions": None, "activity": None, "checked_at_utc": None}
        await account_positions.refresh_once(FakePositionsSDK(), clock=self.fresh_clock(), snapshot=snapshot)
        positions, activity = account_positions.fresh_positions_and_activity(
            datetime.fromisoformat("2026-12-20T19:00:10+00:00"), snapshot)
        self.assertEqual(positions, [])
        self.assertEqual(activity, [])

    async def test_failed_refresh_keeps_the_previous_snapshot(self):
        snapshot = {"positions": None, "activity": None, "checked_at_utc": None}
        await account_positions.refresh_once(
            FakePositionsSDK(positions=[{"asset_id": "a"}]), clock=self.fresh_clock(), snapshot=snapshot)
        with self.assertRaises(RuntimeError):
            await account_positions.refresh_once(
                FakePositionsSDK(error=RuntimeError("down")),
                clock=self.fresh_clock("2026-12-20T19:05:00Z"), snapshot=snapshot)
        self.assertEqual(snapshot["positions"], [{"asset_id": "a"}])
        self.assertEqual(snapshot["checked_at_utc"], "2026-12-20T19:00:00Z")

    async def test_old_data_is_reported_as_not_synced(self):
        snapshot = {"positions": [], "activity": [], "checked_at_utc": "2026-12-20T19:00:00Z",
                    "interval_seconds": 30}
        stale = datetime.fromisoformat("2026-12-20T19:05:00+00:00")
        self.assertEqual(account_positions.fresh_positions_and_activity(stale, snapshot), (None, None))
        self.assertEqual(account_positions.fresh_positions_and_activity(None, {}), (None, None))

    async def test_monitor_survives_errors_and_closes_the_sdk(self):
        snapshot = {"positions": None, "activity": None, "checked_at_utc": None}
        sdks = [FakePositionsSDK(error=RuntimeError("boom")),
                FakePositionsSDK(positions=[{"asset_id": "z"}])]

        async def factory():
            return sdks.pop(0)

        async def no_sleep(_):
            return None

        await account_positions.run_account_positions_monitor(
            sdk_factory=factory, sleep=no_sleep, snapshot=snapshot,
            clock=self.fresh_clock(), max_cycles=2)
        self.assertEqual(snapshot["positions"], [{"asset_id": "z"}])
        self.assertEqual(sdks, [])

    def test_account_status_shows_synced_positions_from_the_sdk_snapshot(self):
        private_snapshot = {
            "status": "connected",
            "balance": {"balance": "20000", "allowances": {"exchange": "5000000"}},
            "open_orders": [], "trades": [], "reserved_usdc": "0", "available_usdc": "0.02",
            "checked_at_utc": "2026-12-20T19:00:00Z", "errors": [], "message": "private sync",
        }
        owner = {"provider": "systemd_credentials", "available": True,
                 "credentials": {"polymarket-owner-private-key": True},
                 "configured_count": 1, "required_count": 1}
        module = __import__("backend.app.polymarket_account", fromlist=["PRIVATE_ACCOUNT_SNAPSHOT"])
        with patch("backend.app.polymarket_account.credentials_configured", return_value=True), \
                patch("backend.app.polymarket_account.credential_status", return_value=owner), \
                patch.object(module, "PRIVATE_ACCOUNT_SNAPSHOT", private_snapshot), \
                patch("backend.app.polymarket_account.fresh_positions_and_activity",
                      return_value=([], [{"type": "TRADE"}])):
            status = account_status()
        data = status["account_data"]
        self.assertEqual(data["positions"]["status"], "synced")
        self.assertEqual(data["positions"]["count"], 0)
        self.assertEqual(data["activity"]["status"], "synced")
        self.assertTrue(status["permissions"]["read_positions"])
        self.assertTrue(status["permissions"]["read_activity"])


if __name__ == "__main__":
    unittest.main()
