import unittest

from backend.app.private_market_data import find_event_for_match


def _find(home, away, kickoff, slug, title):
    match = {"home_team": {"name": home}, "away_team": {"name": away}, "kickoff_utc": kickoff}
    return find_event_for_match(match, [{"slug": slug, "title": title, "start_time": kickoff}])


class SaintDeportivoMatching(unittest.TestCase):
    def check(self, home, away, kickoff, slug, title, expected):
        event, reason = _find(home, away, kickoff, slug, title)
        if expected:
            self.assertEqual(reason, "event_matched")
            self.assertEqual(event["slug"], slug)
        else:
            self.assertIsNone(event)
            self.assertEqual(reason, "event_not_found")

    def test_union_st_gilloise_matches_saint_gilloise(self):
        self.check("Union St. Gilloise", "Club Brugge KV", "2026-12-20T17:30:00Z", "bel1-usg-bru-2026-12-20", "Union Saint-Gilloise vs. Club Brugge", True)

    def test_deportivo_la_coruna_matches_rc_deportivo_a_coruna(self):
        self.check("Deportivo La Coruna", "Real Madrid", "2026-12-20T20:00:00Z", "lal-dep-rea-2026-12-20", "RC Deportivo A Coru\u00f1a vs. Real Madrid CF", True)

    def test_union_sg_not_union_berlin(self):
        self.check("Union St. Gilloise", "Club Brugge KV", "2026-12-20T17:30:00Z", "bun-uni-hof-2026-12-20", "1. FC Union Berlin vs. TSG 1899 Hoffenheim", False)

    def test_deportivo_la_coruna_not_deportivo_alaves(self):
        self.check("Deportivo La Coruna", "Real Madrid", "2026-12-20T20:00:00Z", "lal-ala-elc-2026-12-20", "Deportivo Alav\u00e9s vs. Elche CF", False)

    def test_deportivo_real_madrid_not_huesca_castilla(self):
        self.check("Deportivo La Coruna", "Real Madrid", "2026-12-20T20:00:00Z", "es3-hue-rma-2026-12-20", "SD Huesca vs. Real Madrid Castilla", False)


if __name__ == "__main__":
    unittest.main()
