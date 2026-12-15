import unittest

from backend.app.synthetic_paper import SyntheticPaperSimulator


class SyntheticPaperSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.simulator = SyntheticPaperSimulator()

    def test_start_creates_five_isolated_synthetic_events(self):
        result = self.simulator.start()
        status = self.simulator.status()

        self.assertTrue(result["ok"])
        self.assertEqual(result["events"], 5)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["mode"], "synthetic_only")
        self.assertFalse(status["real_data_access"])
        self.assertFalse(status["real_order_execution"])
        self.assertEqual(status["initial_balance"], "50")
        self.assertEqual(len(status["events"]), 5)

    def test_scenarios_evolve_and_only_qualifying_event_gets_virtual_buy(self):
        self.simulator.start()
        self.simulator._started_monotonic -= 120
        status = self.simulator.tick()

        events = {event["kind"]: event for event in status["events"]}
        self.assertEqual(events["odds_ladder"]["best_ask"], "0.85")
        self.assertEqual(events["odds_ladder"]["action"], "VIRTUAL_BUY")
        self.assertEqual(events["red_card"]["home_red"], 1)
        self.assertEqual(events["red_card"]["decision_reason"], "red_card_present")
        self.assertEqual(events["score_already_open"]["decision_reason"], "score_not_0_0")
        self.assertEqual(events["goal_after_start"]["home_score"], 1)
        self.assertEqual(events["goal_after_start"]["decision_reason"], "score_not_0_0")
        self.assertEqual(events["control"]["decision_reason"], "entry_price_above_85_cents")
        self.assertIsNotNone(status["open_position"])
        self.assertLess(float(status["available_balance"]), 50)
        self.assertGreater(float(status["locked_balance"]), 0)

    def test_stop_preserves_session_results_for_review(self):
        self.simulator.start()
        result = self.simulator.stop()
        status = self.simulator.status()

        self.assertTrue(result["ok"])
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(len(status["events"]), 5)
        self.assertTrue(status["logs"])

    def test_cannot_start_a_second_session_while_running(self):
        self.simulator.start()
        result = self.simulator.start()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "synthetic_session_already_running")


if __name__ == "__main__":
    unittest.main()
