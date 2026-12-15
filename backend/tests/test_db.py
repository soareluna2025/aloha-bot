import json
import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database


class DatabaseFoundationTests(unittest.TestCase):
    def test_initialization_creates_empty_truthful_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            db.initialize()
            self.assertEqual(db.health()["status"], "connected")
            snapshot = db.dashboard()
            self.assertEqual(snapshot["bot"]["state"], "stopped")
            self.assertFalse(snapshot["bot"]["can_start"])
            self.assertIsNone(snapshot["capital"]["available"])
            self.assertIsNone(snapshot["capital"]["locked"])
            self.assertIsNone(snapshot["capital"]["net_profit"])
            self.assertIsNone(snapshot["active_position"])
            self.assertIsNone(snapshot["next_match"])
            self.assertEqual(snapshot["selected_matches"], [])
            self.assertEqual(snapshot["operations"], [])
            self.assertEqual(snapshot["connectivity"]["sqlite"]["status"], "connected")

    def test_initialization_is_idempotent_and_adds_aloha_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            db.initialize()
            db.initialize()
            self.assertEqual(db.health()["schema_version"], 3)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("order_fills", tables)
            self.assertIn("capital_ledger", tables)
            self.assertIn("selected_matches", tables)
            self.assertIn("match_eligibility", tables)

    def test_lambda_enrichment_only_fills_missing_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "lambda.sqlite3")
            db.initialize()
            payload = {
                "source_match_id": "fixture-1",
                "lambda_home": None,
                "lambda_away": 1.05,
                "updated_at_utc": "2026-12-15T10:00:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("fixture-1", 1, json.dumps(payload), payload["updated_at_utc"], payload["updated_at_utc"]),
                )
            changed = db.fill_missing_lambda_components(
                {"fixture-1": (1.42, 9.99)}, "2026-12-15T10:01:00Z"
            )
            self.assertEqual(changed, 1)
            stored = db.selected_matches()[0]
            self.assertEqual(stored["lambda_home"], 1.42)
            self.assertEqual(stored["lambda_away"], 1.05)
            changed_again = db.fill_missing_lambda_components(
                {"fixture-1": (8.88, 8.88)}, "2026-12-15T10:02:00Z"
            )
            self.assertEqual(changed_again, 0)
            stored_again = db.selected_matches()[0]
            self.assertEqual(stored_again["lambda_home"], 1.42)
            self.assertEqual(stored_again["lambda_away"], 1.05)

    def test_dashboard_reports_waiting_external_connectivity_before_first_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "connectivity.sqlite3")
            db.initialize()
            connectivity = db.dashboard()["connectivity"]
            self.assertEqual(connectivity["aloha_api"]["status"], "waiting")
            self.assertEqual(connectivity["polymarket"]["status"], "waiting")
            self.assertEqual(connectivity["telegram"]["status"], "not_configured")
            self.assertEqual(connectivity["sqlite"]["status"], "connected")

    def test_dashboard_remains_compatible_with_legacy_sqlite_match_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "legacy.sqlite3")
            db.initialize()
            legacy = {
                "source_match_id": "legacy-123",
                "competition": "MLS",
                "competition_id": "253",
                "home": {"name": "Inter Miami", "logo_url": "https://example.test/home.png"},
                "away": {"name": "Orlando City", "logo_url": None},
                "kickoff_utc": "2026-12-15T00:00:00Z",
                "status": "live",
                "elapsed_minute": 31,
                "score": {"home": 0, "away": 0},
                "red_cards": {"home": 0, "away": 1},
                "yellow_cards": {"home": 1, "away": 2},
                "goal_events": [],
                "updated_at_utc": "2026-12-14T23:59:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("legacy-123", 1, json.dumps(legacy), legacy["updated_at_utc"], "2026-12-14T23:59:01Z"),
                )
            match = db.dashboard()["next_match"]
            self.assertEqual(match["home"]["name"], "Inter Miami")
            self.assertEqual(match["away"]["name"], "Orlando City")
            self.assertEqual(match["competition"], "MLS")
            self.assertEqual(match["elapsed_minute"], 31)
            self.assertEqual(match["red_cards"], {"home": 0, "away": 1})
            self.assertEqual(match["yellow_cards"], {"home": 1, "away": 2})


if __name__ == "__main__":
    unittest.main()
