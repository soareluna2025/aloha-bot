from __future__ import annotations

import asyncio
import unittest

from backend.app.private_market_data import (
    DEFAULT_EVENT_FILTERS, PrivateMarketData, default_market_data,
    find_event_for_match, select_over_0_5_market,
)

KICKOFF = "2026-12-19T19:30:00Z"


def match(home, away, kickoff=KICKOFF):
    return {"source_match_id": "1", "home_team": {"name": home}, "away_team": {"name": away},
            "kickoff_utc": kickoff}


def market(mid, question, kind=None):
    return {"id": mid, "slug": mid, "question": question, "sports": {"sports_market_type": kind},
            "outcomes": {"yes": {"label": "Over", "token_id": "t" + mid, "position_id": "p" + mid},
                         "no": {"label": "Under", "token_id": "u" + mid, "position_id": "q" + mid}}}


def event(slug, title, markets=(), start=KICKOFF, **extra):
    return {"id": slug, "slug": slug, "title": title, "schedule": {"start_time": start},
            "markets": list(markets), **extra}


BASE = "sui-gcz-luz-2026-12-19"


def grasshoppers_events():
    return [
        event(BASE, "Grasshopper Club Zurich vs. FC Luzern", [market("ml", "Will Grasshopper win?")]),
        event(BASE + "-more-markets", "Grasshopper Club Zurich vs. FC Luzern - More Markets", [
            market("7800890", "Grasshopper Club Zurich vs. FC Luzern: O/U 0.5"),
            market("ou25", "Grasshopper Club Zurich vs. FC Luzern: O/U 2.5"),
            market("h1", "1st Half O/U 0.5"),
            market("lt", "FC Luzern O/U 0.5")]),
        event(BASE + "-halftime-result", "Grasshopper Club Zurich vs. FC Luzern - Halftime Result"),
        event(BASE + "-exact-score", "Grasshopper Club Zurich vs. FC Luzern - Exact Score"),
    ]


class RealTitleTests(unittest.TestCase):
    def test_four_events_for_one_match_resolve_to_the_single_match_total(self):
        found, reason = find_event_for_match(match("Grasshoppers", "Luzern"), grasshoppers_events())
        self.assertEqual(reason, "event_matched")
        chosen, assets, why = select_over_0_5_market(found, match("Grasshoppers", "Luzern"))
        self.assertEqual((chosen["id"], why), ("7800890", "ok"))
        self.assertEqual(assets[0], "t7800890")

    def test_swapped_home_away_still_matches(self):
        _, reason = find_event_for_match(match("Luzern", "Grasshoppers"), grasshoppers_events())
        self.assertEqual(reason, "event_matched")

    def test_brestois_matches_brest(self):
        evs = [event("cde-vc-sbr-2026-12-19", "Brest vs. Auxerre")]
        _, reason = find_event_for_match(match("Stade Brestois 29", "AJ Auxerre"), evs)
        self.assertEqual(reason, "event_matched")

    def test_diacritics_fcsb(self):
        ev = event("rou1-fcb-fcs-2026-12-19-more-markets", "FC Botoşani vs. FCSB",
                   [market("7862241", "FC Botoşani vs. FCSB: O/U 0.5"), market("t", "FC Botoşani O/U 0.5")])
        found, reason = find_event_for_match(match("Botosani", "FCSB"), [ev])
        self.assertEqual(reason, "event_matched")
        chosen, _, why = select_over_0_5_market(found, match("Botosani", "FCSB"))
        self.assertEqual((chosen["id"], why), ("7862241", "ok"))

    def test_wrong_team_or_day_not_found(self):
        _, reason = find_event_for_match(match("Chicago", "Luzern"), grasshoppers_events())
        self.assertEqual(reason, "event_not_found")
        _, reason = find_event_for_match(match("Grasshoppers", "Luzern", "2026-12-20T19:30:00Z"),
                                         grasshoppers_events())
        self.assertEqual(reason, "event_not_found")

    def test_two_different_matches_still_fail_closed(self):
        evs = [event(BASE, "Grasshopper Club Zurich vs. FC Luzern"),
               event("friendly-gcz-luz-2026-12-19", "Grasshopper Zurich vs. Luzern")]
        _, reason = find_event_for_match(match("Grasshoppers", "Luzern"), evs)
        self.assertEqual(reason, "event_ambiguous")

    def test_creation_date_never_masks_kickoff(self):
        ev = event(BASE, "Grasshopper Club Zurich vs. FC Luzern")
        ev["start_date"] = "2026-12-01T10:00:00Z"
        _, reason = find_event_for_match(match("Grasshoppers", "Luzern"), [ev])
        self.assertEqual(reason, "event_matched")


class FuzzyLimitsTests(unittest.TestCase):
    def test_numbered_names_stay_exact(self):
        evs = [event(f"e{i}-2026-12-19", f"Home{i} vs. Away{i}", [market(f"m{i}", f"Home{i} vs. Away{i}: O/U 0.5")])
               for i in range(200)]
        for i in (1, 10, 100, 199):
            found, reason = find_event_for_match(match(f"Home{i}", f"Away{i}"), evs)
            self.assertEqual((reason, found["id"]), ("event_matched", f"e{i}-2026-12-19"))

    def test_long_prefix_is_not_a_match(self):
        evs = [event("x-2026-12-19", "Internazionale vs. Napoli")]
        _, reason = find_event_for_match(match("Inter", "Napoli"), evs)
        self.assertEqual(reason, "event_not_found")


class DefaultFiltersTests(unittest.TestCase):
    def test_worker_default_discovery_is_football_and_open_only(self):
        seen = {}

        class Client:
            async def list_events(self, **filters):
                seen.update(filters)
                return []

        asyncio.run(default_market_data(Client()).refresh_events())
        self.assertEqual({k: seen[k] for k in ("tag_ids", "closed")}, {"tag_ids": 100350, "closed": False})
        self.assertEqual(DEFAULT_EVENT_FILTERS, {"tag_ids": 100350, "closed": False})


if __name__ == "__main__":
    unittest.main()
