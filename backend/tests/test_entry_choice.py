"""The match coloured on the screen must be the one the LIVE worker would buy."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.entry_choice import entry_rank, next_choice
from backend.app.price_steps import limit_x100

NOW = datetime(2026, 12, 27, 15, 20, tzinfo=timezone.utc)
SETTINGS = {"buy_steps_x100": [8000, 8400, 8800, 9200, 9400, 9600], "exclude_minute": 50, "min_minute": 15}


def match(number, lam=3.0, shots=0, minute=20, **changes):
    item = {
        "source_match_id": str(number), "source": {"fixture_id": number}, "lambda_total": lam,
        "kickoff_utc": "2026-12-27T15:00:00Z", "status": "live", "status_short": "1H", "minute": minute,
        "added_time": None, "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
        "updated_at_utc": (NOW - timedelta(seconds=2)).isoformat(), "action": {"shots_on_target": shots},
    }
    return {**item, **changes}


def choose(matches, **asks):
    quotes = {str(item["source_match_id"]): {"quoted": True, "best_ask": "0.75", "source": "websocket"} for item in matches}
    for key, quote in asks.items():
        quotes[key[1:]] = {**quotes[key[1:]], **quote}
    return next_choice(matches, quotes, SETTINGS, NOW)


class NextChoiceTests(unittest.TestCase):
    def test_one_match_out_of_fifty_the_highest_lambda(self):
        self.assertEqual(choose([match(n, lam=1 + n / 10, shots=60 - n) for n in range(1, 51)]), "50")

    def test_almost_equal_lambda_shots_on_target_then_the_younger_match(self):
        self.assertEqual(choose([match(1, 3.44, shots=2), match(2, 3.36, shots=3)]), "2")
        self.assertEqual(choose([match(1, 3.4, minute=40), match(2, 3.4, minute=16)]), "2")
        self.assertEqual(choose([match(1, 3.5, minute=40), match(2, 3.4, shots=9, minute=16)]), "1")   # a tenth is a real difference

    def test_statistics_are_never_needed(self):
        for action in (None, {}, {"last10": 0}, {"last10": None}):
            self.assertEqual(choose([match(1, action=action)]), "1")

    def test_same_order_as_in_alohascan_on_the_same_data(self):
        cases = json.loads(Path(__file__).with_name("clasament_cazuri.json").read_text(encoding="utf-8"))
        matches = [match(item["id"], item["lambda"], item["shots"], item["minute"]) for item in cases["matches"]]
        self.assertEqual([int(item["source_match_id"]) for item in sorted(matches, key=entry_rank)], cases["order"])

    def test_the_price_of_each_lambda(self):
        for value, price in ((0.5, 8000), (1.99, 8000), (2.0, 8400), (2.49, 8400), (2.5, 8800), (2.99, 8800), (3.0, 9200),
                             (3.29, 9200), (3.3, 9400), (3.69, 9400), (3.7, 9600), (6, 9600), (None, None), (0, None), ("x", None)):
            self.assertEqual(limit_x100(SETTINGS, match(1, value)), price, value)

    def test_the_best_one_too_expensive_gives_way_to_the_next(self):
        both = [match(1, 3.8), match(2, 2.62)]
        self.assertEqual(choose(both, m1={"best_ask": "0.97"}, m2={"best_ask": "0.88"}), "2")   # bought now comes before waiting at one cent
        self.assertEqual(choose(both, m1={"best_ask": "0.97"}, m2={"best_ask": "0.89"}), "1")   # both wait: lambda
        self.assertIsNone(choose(both, m1={"best_ask": "0.98"}, m2={"best_ask": "0.90"}))
        self.assertEqual(choose(both, m1={"best_ask": "0.96"}, m2={"best_ask": "0.70"}), "1")

    def test_the_best_one_is_skipped_when_it_breaks_a_rule(self):
        for broken in ({"score": {"home": 1, "away": 0}}, {"cards": {"home_red": 1, "away_red": 0}}, {"minute": 50}, {"minute": 14},
                       {"status": "half_time", "status_short": "BT"}, {"status": "interrupted", "status_short": "INT"},
                       {"updated_at_utc": "2026-12-27T15:19:40Z"}, {"lambda_total": None}):
            self.assertEqual(choose([{**match(1, 3.9), **broken}, match(2, 2.1)]), "2", broken)
        for quote in ({"quoted": False, "best_ask": None}, {"source": "stale"}):
            self.assertEqual(choose([match(1, 3.9), match(2, 2.1)], m1=quote), "2", quote)

    def test_half_time_counts_like_play(self):
        pause = {"status": "half_time", "status_short": "HT", "minute": 45}
        self.assertEqual(choose([match(1, 3.9, **pause), match(2, 2.1)]), "1")

    def test_nothing_is_coloured_when_nothing_can_be_bought(self):
        self.assertIsNone(choose([]))
        self.assertIsNone(choose([match(1, minute=60)]))


if __name__ == "__main__":
    unittest.main()
