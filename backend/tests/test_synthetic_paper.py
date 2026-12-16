import unittest
from decimal import Decimal
import time

from backend.app.synthetic_paper import SyntheticPaperSimulator


class SyntheticPaperSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.simulator = SyntheticPaperSimulator()

    def advance_to(self, elapsed_seconds):
        self.simulator._started_monotonic = time.monotonic() - elapsed_seconds
        return self.simulator.tick()

    def test_start_creates_eight_isolated_synthetic_events(self):
        result = self.simulator.start()
        status = self.simulator.status()

        self.assertTrue(result["ok"])
        self.assertEqual(result["events"], 8)
        self.assertEqual(result["max_trades"], 3)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["mode"], "synthetic_only")
        self.assertFalse(status["real_data_access"])
        self.assertFalse(status["real_order_execution"])
        self.assertEqual(status["initial_balance"], "50")
        self.assertEqual(status["duration_seconds"], 60)
        self.assertTrue(status["session_id"])
        self.assertEqual(len(status["events"]), 8)
        self.assertEqual(status["open_position"]["source_match_id"], "90001")

    def test_three_sequential_buy_sell_cycles_use_distinct_eligible_matches(self):
        self.simulator.start()

        first_sell = self.advance_to(8)
        self.assertIsNone(first_sell["open_position"])
        self.assertEqual(first_sell["closed_position"]["source_match_id"], "90001")

        second_buy = self.advance_to(18)
        self.assertEqual(second_buy["open_position"]["source_match_id"], "90002")

        second_sell = self.advance_to(26)
        self.assertIsNone(second_sell["open_position"])
        self.assertEqual(second_sell["closed_position"]["source_match_id"], "90002")

        third_buy = self.advance_to(36)
        self.assertEqual(third_buy["open_position"]["source_match_id"], "90003")

        third_sell = self.advance_to(44)
        self.assertIsNone(third_sell["open_position"])
        self.assertEqual(third_sell["closed_position"]["source_match_id"], "90003")

        final = self.advance_to(60)
        self.assertEqual(final["state"], "completed")
        self.assertIsNone(final["open_position"])
        self.assertEqual(final["completed_trades"], 3)
        self.assertEqual(final["locked_balance"], "0")
        self.assertEqual(final["available_balance"], final["total_balance"])
        self.assertAlmostEqual(
            float(final["total_balance"]),
            50.0 + float(final["realized_profit"]),
            places=6,
        )
        self.assertGreater(Decimal(final["realized_profit"]), Decimal("0"))

        history = final["trade_history"]
        self.assertEqual([item["type"] for item in history], ["BUY", "SELL", "BUY", "SELL", "BUY", "SELL"])
        self.assertEqual(
            [item["source_match_id"] for item in history if item["type"] == "BUY"],
            ["90001", "90002", "90003"],
        )
        self.assertEqual(
            [item["source_match_id"] for item in history if item["type"] == "SELL"],
            ["90001", "90002", "90003"],
        )
        self.assertEqual(len({item["sequence"] for item in history}), 3)
        self.assertEqual(sum(1 for item in final["logs"] if item["type"] == "VIRTUAL_SELL"), 3)
        self.assertFalse(final["real_data_access"])
        self.assertFalse(final["real_order_execution"])

    def test_filter_scenarios_remain_rejected(self):
        self.simulator.start()
        status = self.advance_to(36)
        events = {event["kind"]: event for event in status["events"]}

        self.assertEqual(events["red_card"]["decision_reason"], "red_card_present")
        self.assertEqual(events["score_already_open"]["decision_reason"], "score_not_0_0")
        self.assertEqual(events["goal_after_start"]["decision_reason"], "score_not_0_0")
        self.assertEqual(events["overprice"]["decision_reason"], "entry_price_above_85_cents")
        self.assertEqual(events["late_minute"]["decision_reason"], "minute_limit_reached")
        self.assertEqual(events["trade"]["best_ask"] if "trade" in events else "missing", "missing")

    def test_each_new_session_gets_a_unique_id_and_resets_history(self):
        self.simulator.start()
        first_session_id = self.simulator.status()["session_id"]
        self.advance_to(8)
        self.simulator.stop()
        self.simulator.start()
        second = self.simulator.status()

        self.assertNotEqual(first_session_id, second["session_id"])
        self.assertEqual(len(second["trade_history"]), 1)
        self.assertEqual(second["trade_history"][0]["type"], "BUY")
        self.assertEqual(second["trade_history"][0]["source_match_id"], "90001")

    def test_stop_preserves_session_results_for_review(self):
        self.simulator.start()
        result = self.simulator.stop()
        status = self.simulator.status()

        self.assertTrue(result["ok"])
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(len(status["events"]), 8)
        self.assertTrue(status["logs"])
        self.assertEqual(len(status["trade_history"]), 1)

    def test_completed_session_closes_open_position_without_opening_a_fourth_trade(self):
        self.simulator.start()
        final = self.advance_to(60)

        self.assertEqual(final["state"], "completed")
        self.assertIsNone(final["open_position"])
        self.assertEqual(final["completed_trades"], 1)
        self.assertEqual(len(final["trade_history"]), 2)
        self.assertEqual([item["type"] for item in final["trade_history"]], ["BUY", "SELL"])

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
