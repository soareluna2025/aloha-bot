import unittest

from backend.app.private_market_data import _sets_match, find_event_for_match, normalize_team


def _find(home, away, kickoff, slug, title):
    match = {"home_team": {"name": home}, "away_team": {"name": away}, "kickoff_utc": kickoff}
    return find_event_for_match(match, [{"slug": slug, "title": title, "start_time": kickoff}])


class EventMatchingAliasesYears(unittest.TestCase):
    def assert_matches(self, home, away, kickoff, slug, title):
        event, reason = _find(home, away, kickoff, slug, title)
        self.assertEqual(reason, "event_matched")
        self.assertEqual(event["slug"], slug)

    def assert_not_found(self, home, away, kickoff, slug, title):
        event, reason = _find(home, away, kickoff, slug, title)
        self.assertIsNone(event)
        self.assertEqual(reason, "event_not_found")

    def test_lyon_matches_lyonnais(self):
        self.assert_matches("Lyon", "Nancy", "2026-12-20T13:45:00Z", "cde-lyo-asn-2026-12-20", "Olympique Lyonnais vs. AS Nancy-Lorraine")

    def test_servette_young_boys_with_bsc_prefix(self):
        self.assert_matches("Servette FC", "BSC Young Boys", "2026-12-20T15:30:00Z", "sui-ser-yb-2026-12-20", "Servette Geneva vs. Young Boys Bern")

    def test_panathinaikos_iraklis_founding_year_optional(self):
        self.assert_matches("Panathinaikos", "Iraklis 1908", "2026-12-20T15:30:00Z", "gre1-pan-tri-2026-12-20", "Panathinaikos Athens vs. POT Iraklis")

    def test_hapoel_beer_sheva_backtick(self):
        self.assert_matches("Hapoel Beer Sheva", "Hapoel Ramat Gan", "2026-12-20T18:15:00Z", "isr-hbs-rgg-2026-12-20", "Hapoel Be`er Sheva FC vs. Hapoel Ramat Gan Givatayim FC")

    def test_union_sg_brugge_not_union_berlin(self):
        self.assert_not_found("Union St. Gilloise", "Club Brugge KV", "2026-12-20T17:30:00Z", "bun-uni-hof-2026-12-20", "1. FC Union Berlin vs. TSG 1899 Hoffenheim")

    def test_deportivo_real_madrid_not_rayo_malaga(self):
        self.assert_not_found("Deportivo La Coruna", "Real Madrid", "2026-12-20T20:00:00Z", "lal-ray-mala-2026-12-20", "Rayo Vallecano de Madrid vs. Malaga CF")

    def test_different_founding_years_do_not_match(self):
        self.assertFalse(_sets_match(frozenset({"iraklis", "1908"}), frozenset({"iraklis", "1920"})))

    def test_apostrophe_variants_normalize_equal(self):
        self.assertEqual(normalize_team("Hapoel Be`er Sheva FC"), normalize_team("Hapoel Beer Sheva"))
        self.assertEqual(normalize_team("Hapoel Be\u2019er Sheva FC"), normalize_team("Hapoel Beer Sheva"))


if __name__ == "__main__":
    unittest.main()
