from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database


class MatchFeedCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "feed.sqlite3")
        self.db.initialize()

    def add(self, match_id, stamp):
        with self.db.connection() as conn:
            conn.execute(
                """INSERT INTO match_feed_snapshots
                   (source,source_match_id,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES ('aloha',?,'{}',?,?)""", (match_id, stamp, stamp))

    def left(self):
        with self.db.connection() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT source_match_id,received_at_utc FROM match_feed_snapshots ORDER BY id")]

    def test_old_rows_go_in_batches_and_recent_rows_stay(self):
        for day in range(1, 6):
            self.add("1", f"2026-12-0{day}T10:00:00Z")
        self.add("1", "2026-12-20T10:00:00Z")
        cutoff = "2026-12-10T00:00:00Z"
        self.assertEqual([self.db.prune_match_feed(cutoff, limit=2) for _ in range(4)], [2, 2, 1, 0])
        self.assertEqual(self.left(), [("1", "2026-12-20T10:00:00Z")])

    def test_matches_with_an_open_position_keep_their_history(self):
        old = "2026-12-01T10:00:00Z"
        for match_id, status in (("open", "open"), ("done", "closed")):
            self.add(match_id, old)
            with self.db.connection() as conn:
                conn.execute(
                    """INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                       VALUES (?,?,'A vs B','m',?,?,?)""", (match_id, match_id, status, old, old))
                conn.execute(
                    """INSERT INTO live_position_metadata
                       (position_id,source_match_id,market_id,condition_id,asset_id,updated_at_utc)
                       VALUES (?,?,'m','c','a',?)""", (match_id, match_id, old))
        self.assertEqual(self.db.prune_match_feed("2026-12-10T00:00:00Z"), 1)
        self.assertEqual(self.left(), [("open", old)])

    def test_finished_matches_leave_the_list_unless_money_is_on_them(self):
        old, new, cut = "2026-12-01T10:00:00Z", "2026-12-01T23:00:00Z", "2026-12-01T12:00:00Z"
        with self.db.connection() as conn:
            for order, (match_id, short, stamp) in enumerate((
                    ("done", "FT", old), ("called_off", "CANC", old), ("fresh", "FT", new), ("live", "2H", old), ("bet", "FT", old))):
                conn.execute("""INSERT INTO selected_matches(source_match_id,selection_order,payload_json,
                                source_updated_at_utc,received_at_utc) VALUES (?,?,?,?,?)""",
                             (match_id, order, '{"status_short":"%s"}' % short, stamp, stamp))
                conn.execute("INSERT INTO match_eligibility(source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)", (match_id, stamp))
            for match_id, status in (("bet", "open"), ("done", "closed")):
                conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                                VALUES (?,?,'A vs B','m',?,?,?)""", (match_id, match_id, status, old, old))

        def listed(table):
            with self.db.connection() as conn:
                return {row[0] for row in conn.execute(f"SELECT source_match_id FROM {table}")}

        self.assertEqual(self.db.prune_finished_matches(cut, new), 2)
        for table in ("selected_matches", "match_eligibility"):
            self.assertEqual(listed(table), {"fresh", "live", "bet"})
        self.assertEqual(listed("positions"), {"bet", "done"})
        with self.db.connection() as conn:
            conn.execute("UPDATE positions SET status='closed'")
        self.assertEqual(self.db.prune_finished_matches(cut, new), 1)
