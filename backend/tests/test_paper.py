from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backend.app.paper import (
    evaluate_entry_candidate,
    select_first_eligible,
    simulate_fok_buy,
    simulate_fok_buy_budget,
    polymarket_fee_calculator,
    simulate_resolution,
    simulate_take_profit_sell,
    withdrawal_due,
)


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def match(fixture_id=10, minute=12, score=(0, 0), red=(0, 0), status="live", updated=None):
    return {
        "source_match_id": str(fixture_id),
        "source": {"fixture_id": fixture_id},
        "kickoff_utc": "2026-12-15T10:00:00Z",
        "updated_at_utc": (updated or NOW).isoformat().replace("+00:00", "Z"),
        "status": status,
        "status_short": "1H",
        "minute": minute,
        "score": {"home": score[0], "away": score[1]},
        "cards": {"home_red": red[0], "away_red": red[1]},
    }


def market(ask="0.80", updated=None, scope="over_0_5_goals_yes", depth=True):
    stamp = (updated or NOW).isoformat().replace("+00:00", "Z")
    return {
        "status": "matched",
        "market_scope": scope,
        "quote_valid": True,
        "quote_connection": "websocket",
        "quote_confirmed_at_utc": stamp,
        "book": {
            "depth_valid": depth,
            "best_ask": ask,
            "asks": [{"price": ask, "size": "100"}],
        },
    }


class PaperRulesTests(unittest.TestCase):
    def test_candidate_eligible_below_70(self):
        decision = evaluate_entry_candidate(match(minute=69), market(), NOW)
        self.assertTrue(decision.eligible)

    def test_minute_70_is_not_eligible(self):
        decision = evaluate_entry_candidate(match(minute=70), market(), NOW)
        self.assertEqual(decision.reason, "minute_limit_reached")

    def test_score_or_red_card_blocks_entry(self):
        self.assertEqual(evaluate_entry_candidate(match(score=(1, 0)), market(), NOW).reason, "score_not_0_0")
        self.assertEqual(evaluate_entry_candidate(match(red=(0, 1)), market(), NOW).reason, "red_card_present")

    def test_stale_match_or_quote_blocks_entry(self):
        old = NOW - timedelta(seconds=31)
        self.assertEqual(evaluate_entry_candidate(match(updated=old), market(), NOW).reason, "match_data_stale_or_unsynchronized")
        self.assertEqual(evaluate_entry_candidate(match(), market(updated=NOW - timedelta(seconds=16)), NOW).reason, "market_quote_stale_or_unsynchronized")

    def test_non_over_half_market_and_incomplete_book_block_entry(self):
        self.assertEqual(evaluate_entry_candidate(match(), market(scope="team_total"), NOW).reason, "authorized_over_0_5_yes_market_not_matched")
        self.assertEqual(evaluate_entry_candidate(match(), market(depth=False), NOW).reason, "full_order_book_depth_missing")

    def test_entry_price_ceiling_is_inclusive(self):
        self.assertTrue(evaluate_entry_candidate(match(), market("0.85"), NOW).eligible)
        self.assertEqual(evaluate_entry_candidate(match(), market("0.8501"), NOW).reason, "entry_price_above_85_cents")

    def test_deterministic_candidate_order_uses_kickoff_then_fixture_id(self):
        later = match(12)
        earlier_high_id = match(11)
        earlier_low_id = match(3)
        for item in (later, earlier_high_id, earlier_low_id):
            item["kickoff_utc"] = "2026-12-15T09:00:00Z" if item["source_match_id"] != "12" else "2026-12-15T10:00:00Z"
        selected, decisions = select_first_eligible(
            [later, earlier_high_id, earlier_low_id],
            {item["source_match_id"]: market() for item in (later, earlier_high_id, earlier_low_id)},
            NOW,
        )
        self.assertEqual(selected.fixture_id, 3)
        self.assertEqual(len(decisions), 3)

    def test_fok_buy_requires_fee_model_and_full_depth(self):
        asks = [{"price": "0.80", "size": "2"}]
        self.assertEqual(simulate_fok_buy(Decimal("1"), asks, None).reason, "fee_model_unverified")
        self.assertFalse(simulate_fok_buy(Decimal("3"), asks, lambda p, q: Decimal("0")).accepted)

    def test_fok_buy_rejects_any_partial_fill(self):
        result = simulate_fok_buy(
            Decimal("3"),
            [{"price": "0.80", "size": "2"}, {"price": "0.86", "size": "2"}],
            lambda p, q: Decimal("0"),
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "fok_depth_or_price_limit_insufficient")

    def test_fok_buy_simulates_complete_depth_and_fees(self):
        result = simulate_fok_buy(
            Decimal("3"),
            [{"price": "0.80", "size": "2"}, {"price": "0.82", "size": "2"}],
            lambda p, q: (p * q * Decimal("0.01")),
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.gross_amount, Decimal("2.42"))
        self.assertEqual(result.total_amount, Decimal("2.4442"))


    def test_dynamic_polymarket_fee_uses_market_rate_and_exponent(self):
        fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
        self.assertEqual(fee(Decimal("0.80"), Decimal("100")), Decimal("0.80000"))

    def test_budget_fok_includes_dynamic_fees_and_uses_available_balance(self):
        fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
        result = simulate_fok_buy_budget(
            Decimal("2.44"),
            [{"price": "0.80", "size": "2"}, {"price": "0.82", "size": "2"}],
            fee,
        )
        self.assertTrue(result.accepted)
        self.assertLessEqual(result.total_amount, Decimal("2.44"))
        self.assertLessEqual(Decimal("2.44") - result.total_amount, Decimal("0.00001"))
        self.assertGreater(result.gross_amount, Decimal("0"))

    def test_budget_fok_refuses_insufficient_liquidity_under_price_cap(self):
        fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
        result = simulate_fok_buy_budget(
            Decimal("10"),
            [{"price": "0.80", "size": "2"}, {"price": "0.86", "size": "100"}],
            fee,
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "fok_depth_or_price_limit_insufficient")

    def test_take_profit_only_sells_full_position_at_99_cents_or_more(self):
        hold = simulate_take_profit_sell(
            Decimal("3"), [{"price": "0.98", "size": "10"}], lambda p, q: Decimal("0")
        )
        self.assertFalse(hold.accepted)
        sold = simulate_take_profit_sell(
            Decimal("3"), [{"price": "0.99", "size": "2"}, {"price": "1.00", "size": "1"}],
            lambda p, q: Decimal("0"),
        )
        self.assertTrue(sold.accepted)
        self.assertEqual(sold.gross_amount, Decimal("2.98"))

    def test_resolution_only_closes_confirmed_yes_or_no(self):
        self.assertFalse(simulate_resolution(Decimal("10"), Decimal("8"), "pending")["closed"])
        win = simulate_resolution(Decimal("10"), Decimal("8"), "yes")
        self.assertTrue(win["closed"])
        self.assertEqual(win["net_profit"], Decimal("2"))
        loss = simulate_resolution(Decimal("10"), Decimal("10.2"), "no")
        self.assertTrue(loss["loss"])
        self.assertTrue(loss["stop_latch_required"])

    def test_withdrawal_only_at_each_tenth_close_with_no_open_position(self):
        self.assertEqual(withdrawal_due(9, Decimal("150"), False, False), Decimal("0"))
        self.assertEqual(withdrawal_due(20, Decimal("150"), False, False), Decimal("0"))
        self.assertEqual(withdrawal_due(10, Decimal("100"), False, False), Decimal("0"))
        self.assertEqual(withdrawal_due(10, Decimal("150"), True, False), Decimal("0"))
        self.assertEqual(withdrawal_due(10, Decimal("150"), False, True), Decimal("0"))
        self.assertEqual(withdrawal_due(10, Decimal("150"), False, False), Decimal("50"))


if __name__ == "__main__":
    unittest.main()
