import unittest
from datetime import datetime, timezone

from backend.app.upcoming import MAX_MATCHES, UpcomingMatches

NOW = datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)


def match(number, kickoff, **more):
    return {"id": str(number), "home": {"name": "A", "logo": "https://x.test/a.png"}, "away": {"name": "B"},
            "competition": "Liga", "kickoff_utc": kickoff, "lambda_total": 3.1, "minute": None, **more}


class UpcomingMatchesTests(unittest.TestCase):
    def setUp(self):
        self.upcoming = UpcomingMatches()

    def test_unknown_until_alohascan_sends_a_list(self):
        self.assertIsNone(self.upcoming.current(NOW))
        self.upcoming.put(None)
        self.upcoming.put({"id": "1"})
        self.assertIsNone(self.upcoming.current(NOW))
        self.upcoming.put([])
        self.assertEqual(self.upcoming.current(NOW), [])

    def test_in_the_order_of_the_kickoff_without_the_old_ones(self):
        self.upcoming.put([match(1, "2026-12-31T18:00:00Z"), match(2, "2026-12-31T16:10:00+01:00"),
                           match(3, "2026-12-31T04:50:00.000Z", minute=9), match(4, "2026-12-31T04:00:00Z")])
        self.assertEqual([item["id"] for item in self.upcoming.current(NOW)], ["3", "2", "1"])
        self.assertEqual(self.upcoming.current(NOW)[1]["kickoff_utc"], "2026-12-31T15:10:00Z")
        self.upcoming.put(None)  # a message without the list keeps the last one
        self.assertEqual(len(self.upcoming.current(NOW)), 3)

    def test_what_cannot_be_used_is_left_out(self):
        self.upcoming.put(["x", None, match(1, "maine"), match(2, "2026-12-31T18:00:00"), match("", "2026-12-31T18:00:00Z"),
                           match(5, "2026-12-31T18:00:00Z", home="x", away={"name": 7, "logo": "javascript:alert(1)"},
                                 lambda_total="3", minute=True)])
        [item] = self.upcoming.current(NOW)
        self.assertEqual((item["home"]["name"], item["away"], item["lambda_total"], item["minute"]),
                         ("?", {"name": "?", "logo": None}, None, None))
        self.upcoming.put([match(n, "2026-12-31T18:00:00Z") for n in range(200)])
        self.assertEqual(len(self.upcoming.current(NOW)), MAX_MATCHES)
