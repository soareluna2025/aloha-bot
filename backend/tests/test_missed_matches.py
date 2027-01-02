"""How close a lost match came to its price: one audit row per match, nothing decided from it."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database
from backend.app.missed_matches import MissedMatches

AT = "2027-01-02T13:40:00Z"


def match(minute=10, score=(0, 0), red=0, lam=3.15, number="7"):
    return {"source_match_id": number, "home_team": {"name": "Al-Faisaly"}, "away_team": {"name": "Al Riyadh"},
            "minute": minute, "status_short": "1H", "lambda_total": lam,
            "score": {"home": score[0], "away": score[1]}, "cards": {"home_red": red, "away_red": 0}}


def quote(ask, **changes):
    return {"7": {"quoted": True, "best_ask": ask, "source": "websocket", **changes}}


class MissedMatchesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.db = Database(Path(self.folder.name) / "bot.sqlite3")
        self.db.initialize()
        self.db.update_bot_settings(AT, buy_steps_x100=[5500, 6600, 8600, 9200, 9400, 9500], min_minute=5, exclude_minute=45)
        self.running(True)
        self.missed = MissedMatches(self.db)

    def running(self, on):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state=? WHERE id=1", ("running" if on else "stopped",))

    def rows(self):
        with self.db.connection() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT detail FROM audit_log WHERE event_type='match_missed'")]

    def test_a_goal_writes_the_lowest_price_once(self):
        for minute, ask in ((3, "0.90"), (6, "0.95"), (8, "0.93"), (9, "0.94")):   # minute 3 is before the first minute
            self.missed.note([match(minute)], quote(ask), AT)
        self.missed.note([match(10)], quote(None, quoted=False), AT)              # the market is gone
        for _ in range(3):
            self.missed.note([match(11, (1, 0))], quote("0.99"), AT)
        self.missed.removed("7", AT)
        self.assertEqual(self.rows(), [{
            "source_match_id": "7", "match": "Al-Faisaly - Al Riyadh", "lambda": "3.15", "limit_x100": 9200,
            "first_ask": "0.95", "lowest_ask": "0.93", "lowest_minute": 8, "cents_above_price": "1",
            "ended_by": "goal", "ended_minute": 11}])

    def test_red_card_last_minute_and_removal_end_it_too_and_a_restart_loses_nothing(self):
        for end, reason in ((lambda m: m.note([match(12, red=1)], {}, AT), "red_card"),
                            (lambda m: m.note([match(45)], {}, AT), "last_minute"), (lambda m: m.removed("7", AT), "removed")):
            self.missed.note([match(9)], quote("0.94"), AT)
            end(MissedMatches(self.db))
            self.missed = MissedMatches(self.db)
            self.assertEqual(self.rows()[-1]["ended_by"], reason)
        self.assertEqual(len(self.rows()), 3)

    def test_nothing_is_written_while_stopped_without_a_price_or_after_a_buy(self):
        self.running(False)
        self.missed.note([match(9)], quote("0.94"), AT)
        self.running(True)
        self.missed.note([match(9)], quote("0.94", source="stale"), AT)
        self.missed.note([match(9, lam=None)], quote("0.94"), AT)
        self.missed.note([match(12, (1, 0))], {}, AT)
        self.missed.note([match(9)], quote("0.92"), AT)
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,filled_shares,created_at_utc,updated_at_utc)
                            VALUES('p','7','x','m','open','5',?,?)""", (AT, AT))
        self.missed.note([match(12, (1, 0))], {}, AT)
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
