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
            self.assertIsNotNone(snapshot["connectivity"]["sqlite"]["checked_at_utc"])

    def test_stop_remains_disabled_without_execution_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stop.sqlite3")
            db.initialize()
            with db.connection() as conn:
                conn.execute("UPDATE bot_state SET state='running' WHERE id=1")
            snapshot = db.dashboard()
            self.assertEqual(snapshot["bot"]["state"], "running")
            self.assertFalse(snapshot["bot"]["can_stop"])


    def test_paper_open_matches_returns_entry_snapshot_until_position_closes(self):
        from backend.app.paper import PaperEngine, polymarket_fee_calculator
        from decimal import Decimal
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "paper-open.sqlite3")
            db.initialize()
            engine = PaperEngine(db)
            engine.configure_balance(Decimal("20"), "paper-fund")
            self.assertTrue(engine.start("paper-start")["ok"])
            now = datetime.now(timezone.utc)
            stamp = now.isoformat().replace("+00:00", "Z")
            match = {
                "source_match_id": "991", "source": {"fixture_id": 991},
                "kickoff_utc": "2026-12-15T10:00:00Z", "updated_at_utc": stamp,
                "status": "live", "status_short": "1H", "minute": 10,
                "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
            }
            market = {
                "status": "matched", "market_scope": "over_0_5_goals_yes",
                "quote_valid": True, "quote_connection": "websocket", "quote_confirmed_at_utc": stamp,
                "book": {"depth_valid": True, "best_ask": "0.80", "asks": [{"price": "0.80", "size": "100"}]},
            }
            fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
            opened = engine.open_position(match, market, fee, "paper-buy", now)
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(db.paper_open_matches()[0]["source_match_id"], "991")

    def test_initialization_is_idempotent_and_adds_aloha_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            db.initialize()
            db.initialize()
            self.assertEqual(db.health()["schema_version"], 11)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("order_fills", tables)
            self.assertIn("capital_ledger", tables)
            self.assertIn("selected_matches", tables)

    def test_upgrade_from_stockholm_schema_v2_preserves_selected_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stockholm-v2.sqlite3")
            db.initialize()
            payload = {
                "source_match_id": "production-fixture-42",
                "home": {"name": "Home FC"},
                "away": {"name": "Away FC"},
                "lambda_total": 2.15,
                "updated_at_utc": "2026-12-15T10:00:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("production-fixture-42", 1, json.dumps(payload),
                     payload["updated_at_utc"], "2026-12-15T10:00:01Z"),
                )
                # Reproduce the Stockholm v2 shape: the original production tables
                # remain, while PAPER and the Telegram outbox do not yet exist.
                for table in ("paper_decisions", "paper_ledger", "paper_positions",
                              "paper_account", "telegram_outbox"):
                    conn.execute(f"DROP TABLE {table}")
                conn.execute("PRAGMA user_version = 2")

            db.initialize()

            self.assertEqual(db.health()["schema_version"], 11)
            self.assertEqual(db.selected_matches()[0]["source_match_id"], "production-fixture-42")
            self.assertEqual(db.selected_matches()[0]["lambda_total"], 2.15)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertTrue({
                "paper_account", "paper_positions", "paper_ledger",
                "paper_decisions", "telegram_outbox",
            }.issubset(tables))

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


    def test_upgrade_v4_to_v5_preserves_data_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stockholm-v4.sqlite3")
            db.initialize()
            payload = {
                "source_match_id": "production-v4-fixture",
                "home": {"name": "Stockholm Home"},
                "away": {"name": "Stockholm Away"},
                "lambda_total": 2.41,
                "updated_at_utc": "2026-12-14T20:00:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("production-v4-fixture", 1, json.dumps(payload),
                     payload["updated_at_utc"], "2026-12-14T20:00:01Z"),
                )
                conn.execute("DROP TABLE IF EXISTS match_eligibility")
                conn.execute("PRAGMA user_version = 4")

            db.initialize()
            self.assertEqual(db.health()["schema_version"], 11)
            self.assertEqual(db.selected_matches()[0]["source_match_id"], "production-v4-fixture")
            self.assertEqual(db.selected_matches()[0]["lambda_total"], 2.41)
            with db.connection() as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertIn("match_eligibility", {
                    row["name"] for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                })

            db.initialize()
            self.assertEqual(db.health()["schema_version"], 11)
            with db.connection() as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

if __name__ == "__main__":
    unittest.main()
