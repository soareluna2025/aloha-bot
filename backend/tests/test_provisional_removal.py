from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database

NOW = "2026-12-28T15:30:00Z"


class ProvisionalRemovalTests(unittest.TestCase):
    """AlohaScan swaps weak live matches every minute; a match the bot holds must stay."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "p.sqlite3")
        self.db.initialize()
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO selected_matches(source_match_id,selection_order,payload_json,
                            source_updated_at_utc,received_at_utc) VALUES ('7',1,'{}',?,?)""", (NOW, NOW))

    def tearDown(self):
        self.tmp.cleanup()

    def present(self):
        with self.db.connection() as conn:
            return conn.execute("SELECT 1 FROM selected_matches").fetchone() is not None

    def position(self, status):
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                            VALUES ('p','7','A vs B','Over 0.5',?,?,?)""", (status, NOW, NOW))

    def order(self, status):
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO orders(id,idempotency_key,match_id,market,side,status,created_at_utc,updated_at_utc)
                            VALUES ('o','k','7','Over 0.5','BUY',?,?,?)""", (status, NOW, NOW))

    def test_held_matches_are_reported_until_the_money_is_out(self):
        self.assertEqual(self.db.held_match_ids(), [])
        self.position("open")
        self.assertEqual(self.db.held_match_ids(), ["7"])
        with self.db.connection() as conn:
            conn.execute("UPDATE positions SET status='closed'")
        self.assertEqual(self.db.held_match_ids(), [])
        self.order("submitted")
        self.assertEqual(self.db.held_match_ids(), ["7"])

    def test_free_match_is_swapped_out(self):
        self.assertIs(True, self.db.remove_selected_match("7", NOW, provisional=True))
        self.assertFalse(self.present())
        self.assertIs(False, self.db.remove_selected_match("7", NOW, provisional=True))

    def test_open_position_keeps_the_match(self):
        self.position("open")
        self.assertIsNone(self.db.remove_selected_match("7", NOW, provisional=True))
        self.assertTrue(self.present())

    def test_waiting_order_keeps_the_match(self):
        self.order("submitted")
        self.assertIsNone(self.db.remove_selected_match("7", NOW, provisional=True))

    def test_finished_trade_does_not_hold_it(self):
        self.position("closed")
        self.order("cancelled")
        self.assertIs(True, self.db.remove_selected_match("7", NOW, provisional=True))

    def test_removal_by_hand_works_as_before(self):
        self.position("open")
        self.assertIs(True, self.db.remove_selected_match("7", NOW))


if __name__ == "__main__":
    unittest.main()
