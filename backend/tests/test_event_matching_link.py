"""AlohaScan sends the Polymarket event it found; the bot checks it before using it."""
import unittest

from backend.app.private_market_data import find_event_for_match, select_over_0_5_market

KICKOFF = "2026-12-27T14:00:00Z"
AREZZO = "itsb-are-vic-2026-12-27"


def match(home="Arezzo", away="Vicenza Virtus", slug=None, kickoff=KICKOFF):
    return {"home_team": {"name": home}, "away_team": {"name": away}, "kickoff_utc": kickoff, "polymarket_slug": slug}


def event(title, slug, start=KICKOFF, markets=None):
    return {"title": title, "slug": slug, "startTime": start, "markets": markets or []}


# The events in the Telegram message of 27.12.2026, 15:19.
LIVE = [event("SS Arezzo vs. L.R. Vicenza", AREZZO), event("Virtus Entella vs. Benevento Calcio", "itsb-ent-ben-2026-12-27"),
        event("AVS Futebol SAD vs. FC Porto B", "por2-avs-por-2026-12-27"), event("Coventry City FC vs. Chelsea FC", "epl-cov-che-2026-12-27"),
        event("FC Südtirol vs. Carrarese Calcio", "itsb-sud-car-2026-12-27")]


def slug_of(m, events=LIVE):
    found, why = find_event_for_match(m, events)
    return found["slug"] if found else why


class LinkedEventTests(unittest.TestCase):
    def test_arezzo_vicenza_is_found_without_a_link(self):
        self.assertEqual(slug_of(match()), AREZZO)

    def test_initials_do_not_make_other_teams_equal(self):
        self.assertEqual(slug_of(match("Arezzo", "Virtus Entella")), "event_not_found")
        self.assertEqual(slug_of(match("Arezzo B", "Vicenza Virtus")), "event_not_found")

    def test_a_link_finds_a_name_nobody_could_guess(self):
        events = LIVE + [event("Al Ittihad vs. ZED FC", "egy-itt-zed-2026-12-27")]
        self.assertEqual(slug_of(match("Al Ittihad", "Masr"), events), "event_not_found")
        self.assertEqual(slug_of(match("Al Ittihad", "Masr", "egy-itt-zed-2026-12-27"), events), "egy-itt-zed-2026-12-27")

    def test_a_link_to_other_teams_is_not_used(self):
        self.assertEqual(slug_of(match("Genk", "Lommel United", "epl-cov-che-2026-12-27")), "event_not_found")
        self.assertEqual(slug_of(match(slug="epl-cov-che-2026-12-27")), AREZZO)

    def test_names_and_link_that_disagree_give_no_price(self):
        events = [event("Coventry City FC vs. Chelsea FC", "epl-cov-che-2026-12-27"), event("Coventry vs. Leeds", "cup-cov-lee-2026-12-27")]
        self.assertEqual(slug_of(match("Coventry", "Chelsea", "cup-cov-lee-2026-12-27"), events), "event_ambiguous")

    def test_a_link_does_not_accept_another_squad_or_another_day(self):
        women = [event("Arezzo W vs. Vicenza W", "wom-are-vic-2026-12-27")]
        self.assertEqual(slug_of(match(slug="wom-are-vic-2026-12-27"), women), "event_not_found")
        later = [event("SS Arezzo vs. L.R. Vicenza", AREZZO, "2026-12-27T20:00:00Z")]
        self.assertEqual(slug_of(match(slug=AREZZO), later), "event_not_found")

    def test_a_link_chooses_between_two_equal_events(self):
        events = [event("Arezzo vs. Vicenza", "a-2026-12-27"), event("Arezzo vs. Vicenza", "b-2026-12-27")]
        self.assertEqual(slug_of(match("Arezzo", "Vicenza"), events), "event_ambiguous")
        self.assertEqual(slug_of(match("Arezzo", "Vicenza", "b-2026-12-27"), events), "b-2026-12-27")

    def test_the_market_in_the_more_markets_event_is_the_match_total(self):
        def total(question, token):
            return {"id": token, "question": question, "sports_market_type": "totals", "outcomes": {"yes": {"label": "Over", "token_id": token}}}
        events = [event("SS Arezzo vs. L.R. Vicenza", AREZZO),
                  event("SS Arezzo vs. L.R. Vicenza - More Markets", AREZZO + "-more-markets",
                        markets=[total("SS Arezzo vs. L.R. Vicenza: O/U 0.5", "1"), total("SS Arezzo O/U 0.5", "2"), total("SS Arezzo vs. L.R. Vicenza: O/U 1.5", "3")])]
        for slug in (None, AREZZO):
            found, _ = find_event_for_match(match(slug=slug), events)
            self.assertEqual(select_over_0_5_market(found, match())[1:], (["1"], "ok"))


if __name__ == "__main__":
    unittest.main()
