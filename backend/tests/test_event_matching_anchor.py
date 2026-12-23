import tempfile
import unittest
from pathlib import Path

from backend.app.private_market_data import find_event_for_match, normalize_team, select_over_0_5_market
from backend.app.team_aliases import AliasStore

KICKOFF = "2026-12-24T08:30:00Z"


def match(home="Pusamania Borneo", away="Arema FC"):
    return {"home_team": {"name": home}, "away_team": {"name": away}, "kickoff_utc": KICKOFF}


def event(title="Borneo Samarinda vs. Arema FC", slug="a-2026-12-24", start=KICKOFF, markets=None):
    return {"title": title, "slug": slug, "startTime": start, "markets": markets or []}


def reason(m, *events, aliases=None):
    return find_event_for_match(m, list(events), aliases)[1]


class AnchorRuleTests(unittest.TestCase):
    def test_one_exact_team_and_a_shared_word(self):
        found, why = find_event_for_match(match(), [event()])
        self.assertEqual(why, "event_matched")
        self.assertEqual(found["learned_names"],
                         [(normalize_team("Pusamania Borneo"), normalize_team("Borneo Samarinda"))])

    def test_no_shared_word_is_rejected(self):
        self.assertEqual(reason(match(), event("Persib Bandung vs. Arema FC")), "event_not_found")

    def test_generic_word_is_not_enough(self):
        self.assertEqual(reason(match("Leeds United", "Nacional"), event("Newcastle United vs. Nacional")),
                         "event_not_found")

    def test_kickoff_must_be_close(self):
        self.assertEqual(reason(match(), event(start="2026-12-24T09:00:00Z")), "event_not_found")

    def test_youth_and_women_sides_are_rejected(self):
        for title in ("Borneo Samarinda U20 vs. Arema FC U20", "Borneo Samarinda W vs. Arema FC"):
            self.assertEqual(reason(match(), event(title)), "event_not_found", title)

    def test_two_candidates_are_ambiguous(self):
        self.assertEqual(reason(match(), event(), event("Borneo Utara vs. Arema FC", "b-2026-12-24")),
                         "event_ambiguous")

    def test_full_match_wins_over_anchor(self):
        found, _ = find_event_for_match(match(), [event(), event("Pusamania Borneo vs. Arema FC", "b-2026-12-24")])
        self.assertEqual(found["slug"], "b-2026-12-24")

    def test_team_total_is_still_excluded(self):
        total = {"question": "Borneo Samarinda vs. Arema FC: O/U 0.5", "sports_market_type": "totals",
                 "outcomes": {"yes": {"label": "Over", "token_id": "1"}}}
        team = {"question": "Borneo Samarinda O/U 0.5", "outcomes": {"yes": {"label": "Over", "token_id": "2"}}}
        found, _ = find_event_for_match(match(), [event(markets=[total, team])])
        _, tokens, why = select_over_0_5_market(found, match())
        self.assertEqual((tokens, why), (["1"], "ok"))

    def test_saved_name_works_without_an_anchor(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AliasStore(Path(folder) / "a.sqlite3")
            self.assertTrue(store.remember(normalize_team("Pusamania Borneo"), normalize_team("Borneo Samarinda")))
            self.assertEqual(reason(match(away="Persik"), event("Borneo Samarinda vs. Persik"), aliases=store.load()),
                             "event_matched")


if __name__ == "__main__":
    unittest.main()
