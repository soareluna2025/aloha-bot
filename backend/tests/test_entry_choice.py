"""The match coloured on the screen must be the one the LIVE worker would buy."""
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backend.app.entry_choice import next_choice

NOW = datetime(2026, 12, 27, 15, 20, tzinfo=timezone.utc)
SETTINGS = {"max_buy_price_cents_x100": 8800, "exclude_minute": 50, "min_minute": 15}


def match(number, average=None, lam=3.0, **changes):
    item = {
        "source_match_id": str(number), "source": {"fixture_id": number}, "lambda_total": lam,
        "kickoff_utc": "2026-12-27T15:00:00Z", "status": "live", "status_short": "1H", "minute": 20,
        "added_time": None, "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
        "updated_at_utc": (NOW - timedelta(seconds=2)).isoformat(),
        "action": None if average is None else {"average": average},
    }
    return {**item, **changes}


def choose(matches, **asks):
    quotes = {str(item["source_match_id"]): {"quoted": True, "best_ask": "0.80", "source": "websocket"} for item in matches}
    for key, quote in asks.items():
        quotes[key[1:]] = {**quotes[key[1:]], **quote}
    return next_choice(matches, quotes, SETTINGS, Decimal("0.01"), NOW)


class NextChoiceTests(unittest.TestCase):
    def test_one_match_out_of_a_hundred_the_highest_average(self):
        self.assertEqual(choose([match(n, average=n / 200, lam=4 - n / 100) for n in range(1, 101)]), "100")

    def test_equal_averages_highest_lambda_and_no_average_last(self):
        self.assertEqual(choose([match(1, 0.5, 3.1), match(2, 0.5, 3.4), match(3, None, 4.5)]), "2")
        self.assertEqual(choose([match(1, None, 3.1), match(2, None, 3.4)]), "2")

    def test_the_highest_average_is_skipped_when_it_breaks_a_rule(self):
        for broken in ({"score": {"home": 1, "away": 0}}, {"cards": {"home_red": 1, "away_red": 0}}, {"minute": 50},
                       {"status": "half_time", "status_short": "BT"}, {"status": "interrupted", "status_short": "INT"}, {"updated_at_utc": "2026-12-27T15:19:40Z"}):
            self.assertEqual(choose([match(1, 0.9, **broken), match(2, 0.1)]), "2", broken)
        for quote in ({"best_ask": "0.90"}, {"quoted": False, "best_ask": None}, {"source": "stale"}):
            self.assertEqual(choose([match(1, 0.9), match(2, 0.1)], m1=quote), "2", quote)
        self.assertEqual(choose([match(1, 0.9), match(2, 0.1)], m1={"best_ask": "0.89"}), "1")  # rests at the limit

    def test_half_time_counts_like_play(self):
        pause = {"status": "half_time", "status_short": "HT", "minute": 45}
        self.assertEqual(choose([match(1, 0.9, **pause), match(2, 0.1)]), "1")
        self.assertEqual(choose([match(1, 0.1, **pause), match(2, 0.9)]), "2")
        for broken in ({"score": {"home": 1, "away": 0}}, {"cards": {"home_red": 0, "away_red": 1}}, {"updated_at_utc": "2026-12-27T15:19:40Z"}):
            self.assertIsNone(choose([match(1, 0.9, **{**pause, **broken})]), broken)
        self.assertIsNone(next_choice([match(1, 0.9, **pause)], {"1": {"quoted": True, "best_ask": "0.80", "source": "websocket"}},
                                      {**SETTINGS, "exclude_minute": 45}, Decimal("0.01"), NOW))

    def test_nothing_is_coloured_when_nothing_can_be_bought(self):
        self.assertIsNone(choose([]))
        self.assertIsNone(choose([match(1, 0.9, minute=60)]))


if __name__ == "__main__":
    unittest.main()
