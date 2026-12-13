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
            self.assertEqual(db.health()["schema_version"], 2)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("order_fills", tables)
            self.assertIn("capital_ledger", tables)
            self.assertIn("selected_matches", tables)


if __name__ == "__main__":
    unittest.main()
