"""Connectivity card rows for the private Polymarket account and the quote reader."""
from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from backend.app.market_prices import connectivity_status as prices_connectivity
from backend.app.polymarket_account import connectivity_status as account_connectivity

ROOT = Path(__file__).resolve().parents[2]


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class PolymarketConnectivityTests(unittest.TestCase):
    def test_connected_when_authenticated_and_synced(self):
        row = account_connectivity({"connection": {
            "status": "connected", "authenticated": True, "checked_at_utc": "2026-12-21T00:00:00Z"}})
        self.assertEqual(row["status"], "connected")
        self.assertEqual(row["checked_at_utc"], "2026-12-21T00:00:00Z")

    def test_partial_sync_is_degraded(self):
        row = account_connectivity({"connection": {"status": "partial", "authenticated": True}})
        self.assertEqual(row["status"], "degraded")

    def test_not_authenticated_is_disconnected(self):
        self.assertEqual(account_connectivity({"connection": {"status": "connected", "authenticated": False}})["status"],
                         "disconnected")
        self.assertEqual(account_connectivity({})["status"], "disconnected")

    def test_failed_sync_is_error(self):
        self.assertEqual(account_connectivity({"connection": {"status": "error", "authenticated": True}})["status"],
                         "error")


class PricesConnectivityTests(unittest.TestCase):
    def snapshot(self, **values):
        base = {"status": "ok", "checked_at_utc": "2026-12-21T00:00:00Z", "interval_seconds": 30}
        base.update(values)
        return base

    def test_fresh_ok_is_connected(self):
        row = prices_connectivity(_at("2026-12-21T00:00:40Z"), self.snapshot())
        self.assertEqual(row["status"], "connected")

    def test_old_data_is_stale(self):
        self.assertEqual(prices_connectivity(_at("2026-12-21T00:05:00Z"), self.snapshot())["status"], "stale")

    def test_error_and_starting(self):
        self.assertEqual(prices_connectivity(_at("2026-12-21T00:00:10Z"), self.snapshot(status="error"))["status"],
                         "error")
        self.assertEqual(prices_connectivity(
            _at("2026-12-21T00:00:10Z"), self.snapshot(status="starting", checked_at_utc=None))["status"],
            "degraded")


class DashboardConnectivityTests(unittest.TestCase):
    def test_dashboard_snapshot_adds_both_rows(self):
        from backend.app import main as main_module

        account = {
            "connection": {"status": "connected", "authenticated": True},
            "safety": {"real_order_execution_enabled": False},
        }
        base = {"connectivity": {"aloha_api": {}}, "bot_settings": {"min_sell_price_cents_x100": 9900}}
        with (
            patch.object(main_module.DB, "dashboard", return_value=base),
            patch.object(main_module, "polymarket_account_status", return_value=account),
            patch.object(main_module, "bot_dashboard_status", return_value={}),
            patch.object(main_module.PAPER, "status", return_value={}),
            patch.object(main_module, "SYNTHETIC_PAPER_ENABLED", False),
        ):
            snapshot = main_module.dashboard_snapshot()

        self.assertEqual(snapshot["connectivity"]["polymarket"]["status"], "connected")
        self.assertIn(snapshot["connectivity"]["market_prices"]["status"],
                      {"connected", "degraded", "stale", "error"})


class FrontendContractTests(unittest.TestCase):
    def test_rows_exist_in_markup_and_script(self):
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "frontend" / "assets" / "js" / "app.js").read_text(encoding="utf-8")
        for element_id in ("connectionPolymarket", "connectionPrices"):
            self.assertIn(f'id="{element_id}"', html)
            self.assertIn(f'"{element_id}"', script)
        self.assertIn('["polymarket", "connectionPolymarket"]', script)
        self.assertIn('["market_prices", "connectionPrices"]', script)
        self.assertNotIn("DIN 3 ACTIVE", script)

    def test_asset_version_changes_with_the_script(self):
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("precise-price-controls-v1", html)


if __name__ == "__main__":
    unittest.main()
