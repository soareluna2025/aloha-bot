import unittest
from datetime import datetime, timezone
from decimal import Decimal

from backend.app.paper_trading import (
    DEFAULT_MAX_BUY_PRICE,
    DEFAULT_MIN_SELL_PRICE,
    evaluate_entry,
    settle_yes_position,
    simulate_buy,
    simulate_sell,
)


class PaperTradingRulesTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.match = {
            "status": "live",
            "status_short": "1H",
            "score": {"home": 0, "away": 0},
            "red_cards": {"home": 0, "away": 0},
            "elapsed_minute": 12,
            "updated_at_utc": self.now.isoformat().replace("+00:00", "Z"),
            "kickoff_utc": (self.now.replace(microsecond=0) - __import__("datetime").timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        }
        self.market = {
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "question": "Over 0.5 Goals",
            "quote_valid": True,
            "quote_confirmed_at_utc": self.now.isoformat().replace("+00:00", "Z"),
            "book": {
                "bids": [{"price": "0.98", "size": "20"}],
                "asks": [{"price": "0.84", "size": "20"}],
                "best_ask": "0.84",
            },
        }

    def test_entry_passes_only_when_all_preconditions_are_met(self):
        decision = evaluate_entry(
            self.match, self.market, bot_running=True, active_position_exists=False,
            available_capital=Decimal("50"), now=self.now,
        )
        self.assertTrue(decision["eligible"])
        self.assertEqual(decision["best_ask"], "0.84")
        self.assertEqual(DEFAULT_MAX_BUY_PRICE, Decimal("0.85"))

    def test_entry_blocks_goal_var_red_card_stale_quote_and_second_position(self):
        cases = []
        goal = dict(self.match, score={"home": 1, "away": 0})
        cases.append((goal, self.market, False, "score_not_zero_zero"))
        pending = dict(self.match, purchase_suspended=True)
        cases.append((pending, self.market, False, "goal_confirmation_pending"))
        red = dict(self.match, red_cards={"home": 1, "away": 0})
        cases.append((red, self.market, False, "red_card"))
        stale = dict(self.market, quote_confirmed_at_utc="2020-01-01T00:00:00Z")
        cases.append((self.match, stale, False, "quote_missing_or_stale"))
        cases.append((self.match, self.market, True, "one_global_active_position_limit"))
        for match, market, active, reason in cases:
            result = evaluate_entry(
                match, market, bot_running=True, active_position_exists=active,
                available_capital=Decimal("50"), now=self.now,
            )
            self.assertFalse(result["eligible"])
            self.assertEqual(result["reason"], reason)

    def test_entry_blocks_price_above_85_cents_and_minute_over_limit(self):
        expensive = dict(self.market, book={"asks": [{"price": "0.86", "size": "20"}], "best_ask": "0.86"})
        result = evaluate_entry(
            self.match, expensive, bot_running=True, active_position_exists=False,
            available_capital=Decimal("50"), now=self.now,
        )
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "ask_above_buy_limit_or_missing")

        live = dict(self.match, status_short="2H", elapsed_minute=70)
        result = evaluate_entry(
            live, self.market, bot_running=True, active_position_exists=False,
            available_capital=Decimal("50"), now=self.now,
        )
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "minute_limit_exceeded")

    def test_entry_blocks_stale_aloha_source_snapshot(self):
        stale_match = dict(self.match, updated_at_utc="2020-01-01T00:00:00Z")
        result = evaluate_entry(
            stale_match, self.market, bot_running=True, active_position_exists=False,
            available_capital=Decimal("50"), now=self.now,
        )
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "source_feed_stale")

    def test_buy_simulation_applies_fee_and_never_uses_asks_above_85_cents(self):
        result = simulate_buy({
            "asks": [
                {"price": "0.84", "size": "10"},
                {"price": "0.86", "size": "100"},
            ]
        }, Decimal("50"))
        self.assertEqual(result["mode"], "paper")
        self.assertFalse(result["real_order_submitted"])
        self.assertEqual(len(result["fills"]), 1)
        self.assertEqual(result["fills"][0]["price"], "0.84")
        self.assertGreater(Decimal(result["fees"]), Decimal(0))
        self.assertLessEqual(Decimal(result["invested"]), Decimal("50"))

    def test_sell_simulation_only_uses_bids_at_or_above_99_cents(self):
        result = simulate_sell({
            "bids": [
                {"price": "0.98", "size": "50"},
                {"price": "0.99", "size": "3"},
            ]
        }, Decimal("5"))
        self.assertEqual(DEFAULT_MIN_SELL_PRICE, Decimal("0.99"))
        self.assertEqual(Decimal(result["shares_sold"]), Decimal("3"))
        self.assertEqual(Decimal(result["remaining_shares"]), Decimal("2"))
        self.assertFalse(result["fully_filled"])
        self.assertFalse(result["real_order_submitted"])

    def test_yes_settlement_pays_one_usdc_per_share_after_any_goal(self):
        won = settle_yes_position(Decimal("10"), {"home": 1, "away": 0})
        lost = settle_yes_position(Decimal("10"), {"home": 0, "away": 0})
        self.assertEqual(won, {"outcome": "YES", "payout": "10", "shares": "10"})
        self.assertEqual(lost, {"outcome": "NO", "payout": "0", "shares": "10"})


    def test_pre_match_fixture_is_never_eligible(self):
        upcoming = dict(self.match, status="scheduled", status_short="NS", elapsed_minute=None,
                        kickoff_utc=(self.now + __import__("datetime").timedelta(hours=1)).isoformat().replace("+00:00", "Z"))
        result = evaluate_entry(upcoming, self.market, bot_running=True, active_position_exists=False,
                                available_capital=Decimal("50"), now=self.now)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "match_not_live")

    def test_minute_seventy_is_not_eligible_but_sixty_nine_is(self):
        below_limit = dict(self.match, elapsed_minute=69)
        below = evaluate_entry(below_limit, self.market, bot_running=True, active_position_exists=False,
                               available_capital=Decimal("50"), now=self.now)
        self.assertTrue(below["eligible"])

        at_limit = dict(self.match, elapsed_minute=70)
        result = evaluate_entry(at_limit, self.market, bot_running=True, active_position_exists=False,
                                available_capital=Decimal("50"), now=self.now)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "minute_limit_exceeded")
if __name__ == "__main__":
    unittest.main()
