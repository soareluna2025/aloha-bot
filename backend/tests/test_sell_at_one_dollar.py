"""A sale that Polymarket reports at 1 $ is recorded (1 January 2027, Bot B, Norwich - Lincoln)."""
from __future__ import annotations

import unittest
from decimal import Decimal

from backend.app.live_trading import collect_fills_for_order, parse_account_trade
from backend.tests import test_live_engine as engine_tests

STAMP = engine_tests.STAMP
RULE = {"supported": True, "rate": "0.05", "exponent": "1", "taker_only": True}
ORDER = {"request_json": {"price": "0.997", "size": "8.69", "fee": RULE}, "response_json": {"shares": "0", "average_price": "0"}}
ANSWERED = {**ORDER, "response_json": {"shares": "8.69", "average_price": "0.999"}}


def trade(**changes):
    return {"id": "sold", "side": "SELL", "size": "8.69", "price": "1", "fee_rate_bps": "0", "status": "CONFIRMED",
            "trader_side": "TAKER", "matched_at": STAMP, "taker_order_id": "mine", "maker_orders": [], **changes}


def maker(side, price, amount="8.69"):
    return {"order_id": "other", "side": side, "price": price, "matched_amount": amount}


class SellAtOneDollarTests(unittest.TestCase):
    def fill(self, order=ORDER, **changes):
        return collect_fills_for_order([trade(**changes)], "mine", "SELL", RULE, order)[0]

    def test_exact_price_from_the_matched_orders(self):
        for other in (maker("BUY", "0.999"), maker("SELL", "0.001")):  # a YES buyer, or a NO seller
            fill = self.fill(maker_orders=[other])
            self.assertEqual((fill.price, fill.fee), (Decimal("0.999"), Decimal("0.00043")))

    def test_exact_price_from_the_answer_to_our_order(self):
        self.assertEqual(self.fill(ANSWERED).price, Decimal("0.999"))

    def test_price_that_breaks_our_limit_is_not_used(self):
        self.assertEqual(self.fill(maker_orders=[maker("SELL", "0.999")]).price, Decimal("1"))

    def test_matched_orders_that_do_not_cover_the_trade_are_not_used(self):
        self.assertEqual(self.fill(maker_orders=[maker("BUY", "0.998", "2")]).price, Decimal("1"))

    def test_one_dollar_is_accepted_when_nothing_better_is_known(self):
        fill = self.fill()
        self.assertEqual((fill.price, fill.fee), (Decimal("1"), Decimal("0")))

    def test_missing_fee_field_does_not_matter_when_the_market_rule_is_known(self):
        self.assertEqual(self.fill(price="0.999", fee_rate_bps=None).fee, Decimal("0.00043"))
        with self.assertRaisesRegex(ValueError, "fee is invalid"):
            parse_account_trade(trade(price="0.999", fee_rate_bps=None))

    def test_price_without_meaning_is_still_refused_and_named(self):
        for price in ("99.9", "0", None):
            with self.assertRaisesRegex(ValueError, "price is invalid: " + str(price)):
                self.fill(price=price)
            self.assertEqual(self.fill(ANSWERED, price=price).price, Decimal("0.999"))

    def test_ordinary_price_is_never_replaced(self):
        self.assertEqual(self.fill(ANSWERED, price="0.998", maker_orders=[maker("BUY", "0.997")]).price, Decimal("0.998"))

    def test_buy_at_one_dollar_is_refused(self):
        with self.assertRaises(ValueError):
            parse_account_trade(trade(side="BUY"), RULE)

    def test_resting_sale_at_one_dollar(self):
        ours = {**maker("SELL", "1"), "order_id": "mine"}
        self.assertEqual(self.fill(taker_order_id="x", side="BUY", trader_side="MAKER", maker_orders=[ours]).price, Decimal("1"))


class StuckSaleTests(unittest.IsolatedAsyncioTestCase):
    """The order that was stuck closes its position in the real database, once."""

    asyncSetUp = engine_tests.LiveEnginePrimitiveTests.asyncSetUp
    asyncTearDown = engine_tests.LiveEnginePrimitiveTests.asyncTearDown
    _create_filled_buy_position = engine_tests.LiveEnginePrimitiveTests._create_filled_buy_position

    async def check(self, makers, proceeds):
        buy = self._create_filled_buy_position("8.69")
        sell = self.database.prepare_live_sell_intent(
            idempotency_key="sell-b", position_id=buy["position_id"], now_utc=STAMP,
            request={"side": "SELL", "size": "8.69", "price": "0.997", "asset_id": "asset-7", "fee": RULE})
        self.database.mark_live_order_submission(
            sell["order_id"], status="submitted", exchange_order_id="mine",
            response={"accepted": True, "shares": "0", "average_price": "0"}, submitted_at_utc=STAMP)
        sdk = engine_tests.FakeSDK(trades=[trade(maker_orders=makers)])
        for _ in range(2):
            for order in self.database.live_orders_requiring_reconciliation():
                result = await engine_tests.reconcile_persisted_order(self.database, sdk, order, reconciled_at_utc=STAMP)
                self.assertEqual(result["reason"], "filled")
        self.assertEqual(self.database.live_orders_requiring_reconciliation(), [])
        self.assertEqual(self.database.live_open_positions(), [])
        with self.database.connection() as conn:
            row = conn.execute("SELECT sold_shares,sell_proceeds FROM live_position_metadata WHERE position_id=?",
                               (buy["position_id"],)).fetchone()
        self.assertEqual((Decimal(row["sold_shares"]), Decimal(row["sell_proceeds"])), (Decimal("8.69"), Decimal(proceeds)))

    async def test_closes_with_the_exact_amount(self):
        await self.check([maker("BUY", "0.999")], "8.68131")

    async def test_closes_at_one_dollar(self):
        await self.check([], "8.69")


if __name__ == "__main__":
    unittest.main()
