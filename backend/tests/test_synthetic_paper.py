import unittest
from decimal import Decimal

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
        self.assertEqual(status["duration_seconds"], 60)
        self.assertTrue(status["session_id"])
        self.assertEqual(len(status["events"]), 5)

    def test_scenarios_evolve_and_only_qualifying_event_gets_virtual_buy(self):
        self.simulator.start()
        self.simulator._started_monotonic -= 48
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

    def test_each_new_session_gets_a_unique_id(self):
        self.simulator.start()
        first_session_id = self.simulator.status()["session_id"]
        self.simulator.stop()
        self.simulator.start()
        second_session_id = self.simulator.status()["session_id"]

        self.assertNotEqual(first_session_id, second_session_id)

    def test_stop_preserves_session_results_for_review(self):
        self.simulator.start()
        result = self.simulator.stop()
        status = self.simulator.status()

        self.assertTrue(result["ok"])
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(len(status["events"]), 5)
        self.assertTrue(status["logs"])


    def test_completed_session_automatically_closes_and_reconciles_balance_and_profit(self):
        self.simulator.start()
        self.simulator._started_monotonic -= 60
        after = self.simulator.tick()

        self.assertEqual(after["state"], "completed")
        self.assertIsNone(after["open_position"])
        self.assertEqual(after["closed_position"]["status"], "closed")
        self.assertEqual(after["closed_position"]["exit_price"], "0.99")
        self.assertEqual(after["available_balance"], after["total_balance"])
        self.assertEqual(after["locked_balance"], "0")
        self.assertAlmostEqual(float(after["total_balance"]), 50.0 + float(after["realized_profit"]), places=6)
        self.assertGreater(Decimal(after["realized_profit"]), Decimal("0"))
        self.assertEqual(after["closed_position"]["realized_profit"], after["realized_profit"])
        self.assertEqual(sum(1 for item in after["logs"] if item["type"] == "VIRTUAL_SELL"), 1)

        second_tick = self.simulator.tick()
        self.assertEqual(second_tick["closed_position"], after["closed_position"])
        self.assertEqual(sum(1 for item in second_tick["logs"] if item["type"] == "VIRTUAL_SELL"), 1)

    def test_close_is_refused_while_session_is_running(self):
        self.simulator.start()
        result = self.simulator.close_position()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "synthetic_session_must_finish_before_close")

    def test_cannot_start_a_second_session_while_running(self):
        self.simulator.start()
        result = self.simulator.start()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "synthetic_session_already_running")


if __name__ == "__main__":
    unittest.main()
