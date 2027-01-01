import unittest

from backend.app.bot_note import bot_note


def bot(name, **changes):
    return {"name": f"Bot {name}", "enabled": True, "bet": None, "state": "free", "note": "Compară meciurile",
            "problem": False, **changes}


def note(**changes):
    values = {
        "state": "running", "blockers": [], "gate_blocker": None, "decisions": {},
        "matches": [{"source_match_id": "1", "home": {"name": "A"}, "away": {"name": "B"}}],
        "orders": [], "bots": [bot("A"), bot("B", enabled=False)],
    }
    values.update(changes)
    return bot_note(**values)


class BotNoteTests(unittest.TestCase):
    def test_blocked_start_names_the_reason(self):
        self.assertEqual(
            note(state="stopped", blockers=["polymarket_available_balance_empty"]),
            "START blocat: nu sunt bani în cont.")
        self.assertEqual(note(state="stopped"), "")

    def test_the_match_with_the_highest_lambda_is_named_with_its_reason(self):
        matches = [{"source_match_id": key, "home": {"name": key}, "away": {"name": "B"}, "lambda_total": value}
                   for key, value in (("1", 2.6), ("2", 3.8))]
        self.assertEqual(note(matches=matches, decisions={key: {"reason": "entry_price_above_configured_limit"} for key in "12"}),
                         "2 – B: încă prea scump pentru λ lui (verificate 2 meciuri).")
        self.assertEqual(note(matches=matches, decisions={"1": {"reason": "lambda_missing"}}), "1 – B: AlohaScan nu a trimis λ.")

    def test_running_explains_why_it_waits(self):
        self.assertEqual(note(decisions={"1": {"reason": "match_not_live"}}), "A – B: așteaptă să înceapă.")
        self.assertIn("Bot B: ordin incert", note(orders=[{"side": "BUY", "status": "submission_unknown", "bot_name": "Bot B"}]))
        self.assertIn("mai puțini bani", note(wallet_blocker="bots_money_short"))
        self.assertIn("niciun bot", note(wallet_blocker="untracked_open_orders"))

    def test_the_bots_and_their_bets(self):
        self.assertIn("Niciun bot nu este pornit", note(bots=[bot("A", enabled=False)]))
        self.assertEqual(note(bots=[bot("A", problem=True, note="Banii lui nu ajung pentru miză.")]),
                         "Bot A: Banii lui nu ajung pentru miză.")
        match = {"home": {"name": "Chesham"}, "away": {"name": "Slough"}, "score": {"home": 0, "away": 0}}
        busy = bot("A", state="bet", bet={"name": "Chesham vs Slough", "match": match})
        self.assertEqual(note(bots=[busy]), "Chesham – Slough: are pariu, așteaptă golul.")
        self.assertIn("ordin pus", note(bots=[{**busy, "state": "order"}]))
        self.assertIn("2 pariuri", note(bots=[busy, busy]))
        goal = bot("A", state="bet", bet={"match": {**match, "score": {"home": 0, "away": 1}}})
        self.assertIn("așteaptă banii", note(bots=[goal]))
        # A free bot still chooses: the line speaks about the matches, the bets are on their own cards.
        self.assertIn("așteaptă să înceapă", note(bots=[busy, bot("B")], decisions={"1": {"reason": "match_not_live"}}))


if __name__ == "__main__":
    unittest.main()
