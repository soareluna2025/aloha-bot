import unittest

from backend.app.bot_note import bot_note


def note(**changes):
    values = {
        "state": "running", "blockers": [], "gate_blocker": None, "decisions": {},
        "matches": [{"source_match_id": "1", "home": {"name": "A"}, "away": {"name": "B"}}],
        "orders": [], "has_position": False,
    }
    values.update(changes)
    return bot_note(**values)


class BotNoteTests(unittest.TestCase):
    def test_blocked_start_names_the_reason(self):
        self.assertEqual(
            note(state="stopped", blockers=["polymarket_available_balance_empty"]),
            "START blocat: nu sunt bani în cont.")
        self.assertEqual(note(state="stopped"), "")

    def test_the_match_that_waits_for_a_second_one_is_named(self):
        matches = [{"source_match_id": key, "home": {"name": key}, "away": {"name": "B"}, "action": {"last10": points, "played": 20}} for key, points in (("1", 9), ("2", 5))]
        self.assertEqual(note(matches=matches, decisions={"1": {"reason": "entry_price_above_configured_limit"}, "2": {"reason": "waiting_for_second_match"}}),
                         "2 – B: așteaptă al doilea meci (verificate 2 meciuri).")
        self.assertEqual(note(matches=matches, decisions={"1": {"reason": "no_action_now"}}), "1 – B: fără acțiune acum.")

    def test_running_explains_why_it_waits(self):
        self.assertEqual(note(decisions={"1": {"reason": "match_not_live"}}), "A – B: așteaptă să înceapă.")
        self.assertEqual(note(orders=[{"side": "BUY", "status": "submitted"}]),
                         "Ordinul de cumpărare este pus și așteaptă.")
        self.assertIn("incert", note(orders=[{"side": "BUY", "status": "submission_unknown"}]))
        self.assertIn("poziție deschisă", note(has_position=True))
        bet = {"home": {"name": "Chesham"}, "away": {"name": "Slough"}, "score": {"home": 0, "away": 0}}
        self.assertEqual(note(has_position=True, bet=bet), "Chesham – Slough: are pariu, așteaptă golul.")
        self.assertIn("așteaptă banii", note(has_position=True, bet={**bet, "score": {"home": 0, "away": 1}}))


if __name__ == "__main__":
    unittest.main()
