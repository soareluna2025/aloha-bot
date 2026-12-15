import unittest

from datetime import datetime, timezone

from backend.app.match_eligibility import advance_eligibility, within_selection_window


class MatchEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.match = {
            "status": "live", "status_short": "1H", "minute": 12,
            "score": {"home": 0, "away": 0},
            "cards": {"home_red": 0, "away_red": 0, "home_yellow": 3, "away_yellow": 2},
        }

    def test_selection_window_keeps_live_matches_and_upcoming_matches_within_36_hours(self):
        now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        live = {"status_short": "1H", "kickoff_utc": "2026-12-15T08:00:00Z"}
        upcoming = {"status_short": "NS", "kickoff_utc": "2026-12-16T21:00:00Z"}
        too_far = {"status_short": "NS", "kickoff_utc": "2026-12-17T23:00:00Z"}
        too_old = {"status_short": "NS", "kickoff_utc": "2026-12-15T08:00:00Z"}
        self.assertTrue(within_selection_window(live, now))
        self.assertTrue(within_selection_window(upcoming, now))
        self.assertFalse(within_selection_window(too_far, now))
        self.assertFalse(within_selection_window(too_old, now))

    def test_yellow_cards_do_not_disqualify_match(self):
        state = advance_eligibility(self.match, None, "2026-12-15T10:00:00Z")
        self.assertEqual(state["state"], "eligible")

    def test_first_goal_stays_visible_and_suspends_purchase_for_five_minutes(self):
        goal = dict(self.match, score={"home": 1, "away": 0})
        first = advance_eligibility(goal, None, "2026-12-15T10:00:00Z")
        self.assertEqual(first["state"], "goal_pending")
        self.assertEqual(first["reason"], "goal_confirmation_pending")
        after_four_minutes = advance_eligibility(goal, first, "2026-12-15T10:04:59Z")
        self.assertEqual(after_four_minutes["state"], "goal_pending")
        self.assertEqual(after_four_minutes["goal_detected_at_utc"], first["goal_detected_at_utc"])
        confirmed = advance_eligibility(goal, after_four_minutes, "2026-12-15T10:05:00Z")
        self.assertEqual(confirmed["state"], "disqualified")
        self.assertEqual(confirmed["reason"], "goal_confirmed_after_grace_period")

    def test_explicit_goal_confirmation_does_not_bypass_five_minute_window(self):
        confirmed_event = dict(
            self.match,
            score={"home": 1, "away": 0},
            goal_confirmation_status="confirmed",
        )
        first = advance_eligibility(confirmed_event, None, "2026-12-15T10:00:00Z")
        self.assertEqual(first["state"], "goal_pending")
        before_deadline = advance_eligibility(confirmed_event, first, "2026-12-15T10:04:59Z")
        self.assertEqual(before_deadline["state"], "goal_pending")
        at_deadline = advance_eligibility(confirmed_event, before_deadline, "2026-12-15T10:05:00Z")
        self.assertEqual(at_deadline["state"], "disqualified")

    def test_annulled_goal_returning_to_zero_zero_restores_eligibility(self):
        goal = dict(self.match, score={"home": 1, "away": 0})
        first = advance_eligibility(goal, None, "2026-12-15T10:00:00Z")
        annulled = dict(self.match, score={"home": 0, "away": 0}, goal_confirmation_status="annulled")
        restored = advance_eligibility(annulled, first, "2026-12-15T10:02:00Z")
        self.assertEqual(restored["state"], "eligible")
        self.assertIsNone(restored["goal_detected_at_utc"])

    def test_annulled_goal_can_restore_match_if_score_returns_to_zero_zero_after_confirmation(self):
        goal = dict(self.match, score={"home": 1, "away": 0})
        first = advance_eligibility(goal, None, "2026-12-15T10:00:00Z")
        confirmed = advance_eligibility(goal, first, "2026-12-15T10:05:00Z")
        self.assertEqual(confirmed["state"], "disqualified")
        annulled = dict(self.match, score={"home": 0, "away": 0})
        restored = advance_eligibility(annulled, confirmed, "2026-12-15T10:05:10Z")
        self.assertEqual(restored["state"], "eligible")

    def test_second_goal_after_annulment_starts_a_fresh_five_minute_window(self):
        first_goal = dict(self.match, score={"home": 1, "away": 0})
        pending = advance_eligibility(first_goal, None, "2026-12-15T10:00:00Z")
        annulled = advance_eligibility(
            dict(self.match, score={"home": 0, "away": 0}), pending, "2026-12-15T10:02:00Z"
        )
        second_goal = advance_eligibility(
            dict(self.match, score={"home": 0, "away": 1}), annulled, "2026-12-15T10:03:00Z"
        )
        self.assertEqual(second_goal["state"], "goal_pending")
        self.assertEqual(second_goal["goal_detected_at_utc"], "2026-12-15T10:03:00Z")

    def test_missing_score_does_not_clear_active_goal_timer(self):
        goal = dict(self.match, score={"home": 1, "away": 0})
        first = advance_eligibility(goal, None, "2026-12-15T10:00:00Z")
        partial = dict(self.match, score={"home": None, "away": None})
        result = advance_eligibility(partial, first, "2026-12-15T10:02:00Z")
        self.assertEqual(result["state"], "goal_pending")
        self.assertEqual(result["goal_detected_at_utc"], first["goal_detected_at_utc"])

    def test_upcoming_fixture_without_score_remains_eligible(self):
        upcoming = {
            "status": "not_started", "status_short": "NS", "minute": None,
            "score": {"home": None, "away": None},
            "cards": {"home_red": 0, "away_red": 0},
        }
        state = advance_eligibility(upcoming, None, "2026-12-15T10:00:00Z")
        self.assertEqual(state["state"], "eligible")

    def test_red_card_disqualifies_immediately_and_is_terminal(self):
        red = dict(self.match, cards={"home_red": 0, "away_red": 1})
        first = advance_eligibility(red, None, "2026-12-15T10:00:00Z")
        self.assertEqual(first["state"], "disqualified")
        self.assertEqual(first["reason"], "red_card")
        corrected = advance_eligibility(self.match, first, "2026-12-15T10:01:00Z")
        self.assertEqual(corrected["state"], "disqualified")
        self.assertEqual(corrected["reason"], "red_card")

    def test_minute_seventy_with_zero_zero_disqualifies(self):
        at_seventy = dict(self.match, minute=70)
        state = advance_eligibility(at_seventy, None, "2026-12-15T10:00:00Z")
        self.assertEqual(state["state"], "disqualified")
        self.assertEqual(state["reason"], "minute_limit_exceeded")

    def test_minute_seventy_with_goal_pending_keeps_five_minute_var_window(self):
        goal = dict(self.match, score={"home": 1, "away": 0}, minute=69)
        pending = advance_eligibility(goal, None, "2026-12-15T10:00:00Z")
        at_seventy = dict(goal, minute=70)
        result = advance_eligibility(at_seventy, pending, "2026-12-15T10:00:10Z")
        self.assertEqual(result["state"], "goal_pending")

    def test_stoppage_time_counts_toward_seventy_minute_limit_at_zero_zero(self):
        stoppage = dict(self.match, minute=69, added_time=1)
        state = advance_eligibility(stoppage, None, "2026-12-15T10:00:00Z")
        self.assertEqual(state["state"], "disqualified")
        self.assertEqual(state["reason"], "minute_limit_exceeded")

    def test_finished_match_is_terminal(self):
        finished = dict(self.match, status_short="FT")
        state = advance_eligibility(finished, None, "2026-12-15T10:00:00Z")
        self.assertEqual(state["state"], "disqualified")
        self.assertEqual(state["reason"], "match_finished")


if __name__ == "__main__":
    unittest.main()
