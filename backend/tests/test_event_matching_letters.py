import unittest

from backend.app.private_market_data import find_event_for_match, normalize_team

KICKOFF = "2026-12-24T10:00:00Z"


class LetterAndClubNameTests(unittest.TestCase):
    def test_real_titles_from_2026_12_24(self):
        cases = [
            ("Karvan", "S\u0259bail", "FK Karvan Yevlakh vs. Sabail FK"),
            ("Baku Sportinq", "C\u0259bray\u0131l", "Baku Sporting vs. Cabrayil"),
            ("Raja Casablanca", "Wydad AC", "Raja Club Athletic vs. Wydad Athletic Club"),
        ]
        for home, away, title in cases:
            with self.subTest(title=title):
                match = {"home_team": {"name": home}, "away_team": {"name": away}, "kickoff_utc": KICKOFF}
                event = {"title": title, "slug": "x-2026-12-24", "start_time": KICKOFF}
                self.assertEqual(find_event_for_match(match, [event])[1], "event_matched")

    def test_athletic_club_alone_keeps_its_name(self):
        self.assertIn("athletic", normalize_team("Athletic Club Bilbao"))


if __name__ == "__main__":
    unittest.main()
