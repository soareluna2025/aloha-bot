from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from backend.app.live_trading import (
    build_fak_buy_arguments,
    build_fak_sell_arguments,
    collateral_usdc_from_base_units,
    is_trade_for_order,
    parse_account_trade,
    parse_order_response,
    plan_live_entry,
    resolve_stake_budget,
    resolve_sell_minimum_price,
)

NOW = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)


def match(minute: int = 20) -> dict:
    return {
        "source_match_id": "1001",
        "source": {"fixture_id": 1001},
        "kickoff_utc": "2026-12-17T09:00:00Z",
        "updated_at_utc": NOW.isoformat().replace("+00:00", "Z"),
        "status": "live",
        "status_short": "1H",
        "minute": minute,
        "added_time": 0,
        "score": {"home": 0, "away": 0},
        "cards": {"home_red": 0, "away_red": 0},
    }


def market(ask: str = "0.80", size: str = "1000", tick_size: str = "0.0001") -> dict:
    return {
        "status": "matched",
        "market_scope": "over_0_5_goals_yes",
        "yes_asset_id": "123456789",
        "quote_valid": True,
        "quote_connection": "websocket",
        "quote_confirmed_at_utc": NOW.isoformat().replace("+00:00", "Z"),
        "book": {
            "depth_valid": True,
            "tick_size": tick_size,
            "best_ask": ask,
            "asks": [{"price": ask, "size": size}],
        },
    }


class LiveTradingPlanningTests(unittest.TestCase):
    def test_fixed_stake_is_exact_and_never_scales_down(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 100}
        self.assertEqual(resolve_stake_budget(settings, Decimal("150.00")), Decimal("100"))
        with self.assertRaisesRegex(ValueError, "below the saved fixed stake"):
            resolve_stake_budget(settings, Decimal("99.99"))

    def test_unlimited_stake_uses_all_available_balance_without_rounding_up(self):
        self.assertEqual(
            resolve_stake_budget({"stake_mode": "unlimited"}, Decimal("123.456789")),
            Decimal("123.45"),
        )

    def test_collateral_balance_uses_six_decimal_base_units(self):
        self.assertEqual(collateral_usdc_from_base_units(6728), Decimal("0.006728"))
        with self.assertRaises(ValueError):
            collateral_usdc_from_base_units(True)

    def test_live_entry_cutoff_is_sixty_minutes(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 10, "max_buy_price_cents": 85}
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        self.assertTrue(plan_live_entry(match(59), market(), settings, Decimal("20"), fee, NOW).decision.eligible)
        rejected = plan_live_entry(match(60), market(), settings, Decimal("20"), fee, NOW)
        self.assertFalse(rejected.decision.eligible)
        self.assertEqual(rejected.decision.reason, "minute_limit_reached")

    def test_fak_entry_accepts_partial_depth_but_keeps_full_stake_cap(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 10, "max_buy_price_cents": 90}
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        plan = plan_live_entry(match(), market("0.87"), settings, Decimal("20"), fee, NOW)
        self.assertTrue(plan.decision.eligible)
        self.assertEqual(plan.max_price, Decimal("0.90"))
        shallow = plan_live_entry(match(), market("0.87", "1"), settings, Decimal("20"), fee, NOW)
        self.assertTrue(shallow.decision.eligible)
        self.assertEqual(shallow.bankroll_budget, Decimal("10"))
        self.assertEqual(shallow.gross_order_amount, Decimal("10"))
        self.assertEqual(shallow.estimated_total, Decimal("0.87"))
        args = build_fak_buy_arguments(shallow)
        self.assertEqual(args["amount"], "10")
        self.assertEqual(args["max_spend"], "10")

    def test_fak_entry_rejects_when_no_ask_is_within_saved_price_limit(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 10, "max_buy_price_cents": 85}
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        rejected = plan_live_entry(match(), market("0.87", "100"), settings, Decimal("20"), fee, NOW)
        self.assertFalse(rejected.decision.eligible)
        self.assertEqual(rejected.decision.reason, "entry_price_above_85_cents")

    def test_missing_authoritative_fee_schedule_fails_closed(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 10, "max_buy_price_cents": 85}
        with self.assertRaisesRegex(ValueError, "fee schedule is not verified"):
            plan_live_entry(match(), market(), settings, Decimal("20"), {"supported": False}, NOW)

    def test_buy_order_is_signed_then_posted_separately_with_fak_and_caps(self):
        settings = {"stake_mode": "fixed", "stake_amount_usdc": 10, "max_buy_price_cents": 85}
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        plan = plan_live_entry(match(), market(), settings, Decimal("20"), fee, NOW)
        args = build_fak_buy_arguments(plan)
        self.assertEqual(args["side"], "BUY")
        self.assertEqual(args["order_type"], "FAK")
        self.assertEqual(args["max_price"], "0.85")
        self.assertEqual(args["max_spend"], "10")
        self.assertEqual(args["asset_id"], "123456789")

    def test_fractional_cent_buy_limit_is_used_in_live_entry_plan(self):
        settings = {
            "stake_mode": "fixed", "stake_amount_usdc": 10,
            "max_buy_price_cents_x100": 8512,
        }
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        plan = plan_live_entry(match(), market("0.8512", tick_size="0.0001"), settings, Decimal("20"), fee, NOW)
        self.assertTrue(plan.decision.eligible)
        self.assertEqual(plan.max_price, Decimal("0.8512"))
        rejected = plan_live_entry(match(), market("0.8513", tick_size="0.0001"), settings, Decimal("20"), fee, NOW)
        self.assertFalse(rejected.decision.eligible)

    def test_sell_floor_respects_market_tick_and_never_rounds_down(self):
        self.assertEqual(
            resolve_sell_minimum_price(Decimal("0.9912"), Decimal("0.001")),
            Decimal("0.992"),
        )
        self.assertEqual(
            resolve_sell_minimum_price(Decimal("0.9999"), Decimal("0.0001")),
            Decimal("0.9999"),
        )
        self.assertIsNone(
            resolve_sell_minimum_price(Decimal("0.9999"), Decimal("0.001")),
        )
        self.assertEqual(
            resolve_sell_minimum_price(Decimal("0.99"), Decimal("0.01")),
            Decimal("0.99"),
        )

    def test_buy_ceiling_rounds_down_to_market_tick(self):
        settings = {
            "stake_mode": "fixed", "stake_amount_usdc": 10,
            "max_buy_price_cents_x100": 8512,
        }
        fee = {"supported": True, "rate": "0", "exponent": "1"}
        plan = plan_live_entry(
            match(), market("0.851", tick_size="0.001"),
            settings, Decimal("20"), fee, NOW,
        )
        self.assertEqual(plan.max_price, Decimal("0.851"))
        rejected = plan_live_entry(
            match(), market("0.8511", tick_size="0.001"),
            settings, Decimal("20"), fee, NOW,
        )
        self.assertFalse(rejected.decision.eligible)

    def test_sell_order_uses_configured_fractional_cent_minimum(self):
        args = build_fak_sell_arguments(
            "123456789", Decimal("12.5"), min_price=Decimal("0.9912"),
        )
        self.assertEqual(args["min_price"], "0.9912")
        with self.assertRaisesRegex(ValueError, "minimum SELL price"):
            build_fak_sell_arguments("123456789", Decimal("1"), min_price=Decimal("1.0"))

    def test_sell_order_is_fak_with_minimum_price_ninety_nine_cents(self):
        args = build_fak_sell_arguments("123456789", Decimal("12.5"))
        self.assertEqual(args["side"], "SELL")
        self.assertEqual(args["order_type"], "FAK")
        self.assertEqual(args["min_price"], "0.99")
        self.assertEqual(args["shares"], "12.5")

    def test_sdk_buy_response_amounts_are_mapped_to_spend_and_shares(self):
        response = SimpleNamespace(
            ok=True, order_id="order-1", status="matched",
            making_amount=Decimal("10"), taking_amount=Decimal("12.5"),
            trade_ids=("trade-1",),
        )
        parsed = parse_order_response(response, "BUY")
        self.assertTrue(parsed["accepted"])
        self.assertEqual(parsed["gross_collateral"], Decimal("10"))
        self.assertEqual(parsed["shares"], Decimal("12.5"))

    def test_sdk_sell_response_amounts_are_mapped_to_shares_and_proceeds(self):
        response = SimpleNamespace(
            ok=True, order_id="order-2", status="matched",
            making_amount=Decimal("12.5"), taking_amount=Decimal("12.375"),
            trade_ids=("trade-2",),
        )
        parsed = parse_order_response(response, "SELL")
        self.assertEqual(parsed["shares"], Decimal("12.5"))
        self.assertEqual(parsed["gross_collateral"], Decimal("12.375"))

    def test_rejected_sdk_response_is_not_treated_as_a_fill(self):
        parsed = parse_order_response(
            SimpleNamespace(ok=False, code="unmatched", message="no match"),
            "BUY",
        )
        self.assertFalse(parsed["accepted"])
        self.assertEqual(parsed["code"], "unmatched")

    def test_maker_trade_has_no_protocol_fee(self):
        trade = {
            "id": "trade-maker", "side": "BUY", "size": "10", "price": "0.80",
            "fee_rate_bps": "500", "trader_side": "MAKER",
            "matched_at": "2026-12-17T10:00:01Z",
            "taker_order_id": "other-order", "maker_orders": [],
        }
        self.assertEqual(parse_account_trade(trade).fee, Decimal("0"))

    def test_trade_fee_uses_symmetric_price_curve_and_five_decimal_precision(self):
        trade = {
            "id": "trade-curve", "side": "BUY", "size": "100", "price": "0.30",
            "fee_rate_bps": "500", "trader_side": "TAKER",
            "matched_at": "2026-12-17T10:00:01Z",
            "taker_order_id": "order-curve", "maker_orders": [],
        }
        self.assertEqual(parse_account_trade(trade).fee, Decimal("1.05000"))

    # The five direct purchases of 29-30 December 2026: Polymarket sends fee_rate_bps 0 for them.
    REAL = {"Norwich": ("42.94", "0.88"), "Watford": ("49.57", "0.85"), "Ironi": ("34.56", "0.86"),
            "Palace": ("27.76", "0.93"), "St Johnstone": ("37.77", "0.712")}
    RULE = {"supported": True, "rate": "0.05", "exponent": "1", "taker_only": True}

    def real_trade(self, name, **changes):
        shares, price = self.REAL[name]
        return {"id": name, "side": "BUY", "size": shares, "price": price, "fee_rate_bps": "0", "status": "CONFIRMED",
                "trader_side": "TAKER", "matched_at": "2026-12-29T20:20:31Z", "taker_order_id": "mine", "maker_orders": [], **changes}

    def test_fee_of_the_real_purchases_comes_from_the_market_rule(self):
        from backend.app.live_trading import collect_fills_for_order
        fees = {name: collect_fills_for_order([self.real_trade(name)], "mine", "BUY", self.RULE)[0].fee for name in self.REAL}
        self.assertEqual({name: str(fee) for name, fee in fees.items()}, {
            "Norwich": "0.22672", "Watford": "0.31601", "Ironi": "0.20805", "Palace": "0.09036", "St Johnstone": "0.38725"})
        self.assertEqual((fees["Norwich"] + fees["Watford"]).quantize(Decimal("0.01")), Decimal("0.54"))

    def test_resting_order_pays_only_if_the_rule_says_so(self):
        from backend.app.live_trading import collect_fills_for_order
        shares, price = self.REAL["Norwich"]
        trade = self.real_trade("Norwich", side="SELL", taker_order_id="other", maker_orders=[
            {"order_id": "mine", "side": "BUY", "matched_amount": shares, "price": price}])
        for rule, fee in ((self.RULE, "0"), (None, "0"), ({**self.RULE, "taker_only": False}, "0.22672")):
            self.assertEqual(collect_fills_for_order([trade], "mine", "BUY", rule)[0].fee, Decimal(fee))

    def test_collect_fills_uses_only_exact_order_associations_and_deduplicates(self):
        from backend.app.live_trading import collect_fills_for_order
        trade = {
            "id": "trade-a", "side": "BUY", "size": "5", "price": "0.80",
            "fee_rate_bps": "100", "trader_side": "TAKER",
            "matched_at": "2026-12-17T10:00:01Z",
            "taker_order_id": "order-a", "maker_orders": [],
        }
        unrelated = dict(trade, id="trade-b", taker_order_id="other-order")
        fills = collect_fills_for_order([trade, unrelated, trade], "order-a", "BUY")
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0].trade_id, "trade-a")
        self.assertEqual(fills[0].fee, Decimal("0.00800"))

    def test_collect_fills_rejects_side_mismatch(self):
        from backend.app.live_trading import collect_fills_for_order
        trade = {
            "id": "trade-sell", "side": "SELL", "size": "1", "price": "0.99",
            "fee_rate_bps": "100", "trader_side": "TAKER",
            "matched_at": "2026-12-17T10:00:01Z",
            "taker_order_id": "order-buy", "maker_orders": [],
        }
        with self.assertRaisesRegex(ValueError, "side does not match"):
            collect_fills_for_order([trade], "order-buy", "BUY")

    def test_trade_fee_and_order_association_are_parsed(self):
        trade = {
            "id": "trade-1", "side": "BUY", "size": "10", "price": "0.80",
            "fee_rate_bps": "100", "trader_side": "TAKER",
            "matched_at": "2026-12-17T10:00:01Z",
            "taker_order_id": "order-1", "maker_orders": [],
        }
        fill = parse_account_trade(trade)
        self.assertEqual(fill.fee, Decimal("0.01600"))
        self.assertTrue(is_trade_for_order(trade, "order-1"))
        self.assertFalse(is_trade_for_order(trade, "other-order"))


if __name__ == "__main__":
    unittest.main()
