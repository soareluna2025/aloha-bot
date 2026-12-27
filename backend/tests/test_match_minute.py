"""First-half stoppage time counts as minute 45 in every buying rule; the second half is unchanged."""
import ast
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.match_eligibility import advance_eligibility, match_minute
from backend.app.paper import evaluate_entry_candidate

NOW = datetime(2026, 12, 27, 15, 20, tzinfo=timezone.utc)


def match(short, minute, added=None, status="live", **changes):
    return {"source_match_id": "7", "source": {"fixture_id": 7}, "kickoff_utc": "2026-12-27T14:30:00Z",
            "status": status, "status_short": short, "minute": minute, "added_time": added,
            "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
            "updated_at_utc": (NOW - timedelta(seconds=1)).isoformat(), **changes}


def eligibility(item, previous=None, limit=50):
    return advance_eligibility(item, previous, NOW.isoformat(), max_match_minute=limit)


class MatchMinuteTests(unittest.TestCase):
    def test_minutes(self):
        for item, expected in ((match("1H", 44), 44), (match("1H", 45, 7), 45), (match("HT", 45, None, "half_time"), 45),
                               (match("2H", 46), 46), (match("2H", 90, 4), 94), (match("1H", 70, 1), 70), (match("NS", None, None, "scheduled"), None)):
            self.assertEqual(match_minute(item), expected)

    def test_a_long_first_half_stays_buyable_through_half_time_and_until_the_limit(self):
        state = None
        for item in (match("1H", 45, 5), match("1H", 45, 9), match("HT", 45, None, "half_time"), match("2H", 46), match("2H", 49)):
            state = eligibility(item, state)
            self.assertEqual(state["state"], "eligible", item)
            self.assertEqual(evaluate_entry_candidate(item, None, NOW, max_live_minute=50).reason, "market_data_missing", item)
        late = match("2H", 50)
        self.assertEqual(eligibility(late, state)["reason"], "minute_limit_exceeded")
        self.assertEqual(evaluate_entry_candidate(late, None, NOW, max_live_minute=50).reason, "minute_limit_reached")

    def test_a_limit_of_45_or_less_still_ends_in_the_first_half(self):
        self.assertEqual(eligibility(match("1H", 45, 1), limit=45)["reason"], "minute_limit_exceeded")
        self.assertEqual(evaluate_entry_candidate(match("1H", 45, 1), None, NOW, max_live_minute=45).reason, "minute_limit_reached")

    def test_a_goal_or_red_card_in_stoppage_time_still_stops_the_buy(self):
        self.assertEqual(eligibility(match("1H", 45, 5, score={"home": 1, "away": 0}))["state"], "goal_pending")
        self.assertEqual(eligibility(match("1H", 45, 5, cards={"home_red": 1, "away_red": 0}))["reason"], "red_card")

    def test_a_missing_or_broken_minute_is_never_bought(self):
        for minute in (None, "x"):
            self.assertEqual(evaluate_entry_candidate(match("1H", minute), None, NOW).reason, "match_minute_missing_or_invalid")

    def test_every_live_check_uses_the_same_minute(self):
        app = Path(__file__).resolve().parents[1] / "app"
        for name in ("db.py", "live_worker.py", "paper.py", "match_eligibility.py"):
            source = (app / name).read_text(encoding="utf-8")
            ast.parse(source)
            self.assertIn("match_minute(match)", source, name)
            if name != "match_eligibility.py":
                self.assertNotIn('get("added_time") or 0', source, name)


if __name__ == "__main__":
    unittest.main()
