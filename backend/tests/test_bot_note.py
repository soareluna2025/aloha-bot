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
