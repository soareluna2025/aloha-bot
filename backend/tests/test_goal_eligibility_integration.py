import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database


class GoalEligibilityIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "goal-flow.sqlite3")
        self.db.initialize()
        self.base = {
            "source_match_id": "goal-fixture-1",
            "competition": {"name": "Test League"},
            "home_team": {"name": "Home FC"},
            "away_team": {"name": "Away FC"},
            "kickoff_utc": "2026-12-15T09:00:00Z",
            "status": "live",
            "status_short": "1H",
            "minute": 20,
            "added_time": 0,
            "score": {"home": 1, "away": 0},
            "cards": {"home_red": 0, "away_red": 0},
            "updated_at_utc": "2026-12-15T10:00:00Z",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, received_at, *, score=None, minute=20, red_cards=None):
        match = dict(self.base)
        match["score"] = score if score is not None else {"home": 1, "away": 0}
        match["minute"] = minute
        match["cards"] = red_cards or {"home_red": 0, "away_red": 0}
        match["updated_at_utc"] = received_at
        return self.db.ingest_aloha_matches([match], received_at)

    def test_goal_pending_remains_visible_but_cannot_be_purchased_until_five_minutes(self):
        self.ingest("2026-12-15T10:00:00Z")
        pending = self.db.dashboard()
        self.assertEqual(len(pending["selected_matches"]), 1)
        self.assertEqual(pending["next_match"]["eligibility_state"], "goal_pending")
        stored = self.db.selected_matches()[0]
        self.assertTrue(stored["purchase_suspended"])

        self.ingest("2026-12-15T10:04:59Z")
        before_deadline = self.db.dashboard()
        self.assertEqual(len(before_deadline["selected_matches"]), 1)
        self.assertEqual(before_deadline["next_match"]["eligibility_state"], "goal_pending")
        self.assertTrue(self.db.selected_matches()[0]["purchase_suspended"])

        self.ingest("2026-12-15T10:05:00Z")
        after_deadline = self.db.dashboard()
        self.assertEqual(after_deadline["selected_matches"], [])
        self.assertIsNone(after_deadline["next_match"])

    def test_var_annulment_restores_match_and_a_later_goal_gets_a_new_timer(self):
        self.ingest("2026-12-15T10:00:00Z")
        self.ingest("2026-12-15T10:02:00Z", score={"home": 0, "away": 0})
        restored = self.db.dashboard()
        self.assertEqual(len(restored["selected_matches"]), 1)
        self.assertEqual(restored["next_match"]["eligibility_state"], "eligible")
        self.assertFalse(self.db.selected_matches()[0]["purchase_suspended"])

        self.ingest("2026-12-15T10:03:00Z", score={"home": 0, "away": 1})
        second_goal = self.db.selected_matches()[0]
        self.assertEqual(second_goal["eligibility_state"], "goal_pending")
        self.assertEqual(second_goal["goal_detected_at_utc"], "2026-12-15T10:03:00Z")

        self.ingest("2026-12-15T10:07:59Z", score={"home": 0, "away": 1})
        self.assertEqual(len(self.db.dashboard()["selected_matches"]), 1)
        self.ingest("2026-12-15T10:08:00Z", score={"home": 0, "away": 1})
        self.assertEqual(self.db.dashboard()["selected_matches"], [])

    def test_red_card_and_minute_seventy_override_goal_confirmation_window(self):
        self.ingest("2026-12-15T10:00:00Z")
        self.ingest(
            "2026-12-15T10:00:10Z",
            red_cards={"home_red": 0, "away_red": 1},
        )
        self.assertEqual(self.db.dashboard()["selected_matches"], [])

        second = dict(self.base)
        second["source_match_id"] = "goal-fixture-2"
        second["updated_at_utc"] = "2026-12-15T10:01:00Z"
        self.db.ingest_aloha_matches([second], "2026-12-15T10:01:00Z")
        late = dict(second)
        late["minute"] = 70
        late["updated_at_utc"] = "2026-12-15T10:01:10Z"
        self.db.ingest_aloha_matches([late], "2026-12-15T10:01:10Z")
        visible_ids = {
            item["source_match_id"] for item in self.db.dashboard()["selected_matches"]
        }
        self.assertNotIn("goal-fixture-2", visible_ids)


if __name__ == "__main__":
    unittest.main()
