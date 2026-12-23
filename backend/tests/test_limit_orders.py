from __future__ import annotations

import unittest
from datetime import timedelta
from decimal import Decimal

from backend.app.live_trading import parse_order_fill, plan_limit_entry
from backend.app.live_worker import LiveTradingEngine
from backend.tests.test_live_worker import FakeSDK, FakeTelegram
from backend.tests.test_live_worker_market_data import (
    FakeMarketData, WorkerMarketDataTests, matched_market,
)


class RestingSDK(FakeSDK):
    """An exchange where posted orders rest until the test fills or cancels them."""

    def __init__(self):
        super().__init__()
        self.tick = "0.01"
        self.market = {"state": {"closed": False}}
        self.counter = 0
        self.signed = None

    async def create_limit_order(self, **kwargs):
        self.create_calls.append(kwargs)
        return dict(kwargs)

    async def post_order(self, signed):
        self.counter += 1
        order_id = f"order-{self.counter}"
        self.post_calls.append(signed)
        self.open_orders.append({"id": order_id, **signed})
        return {"ok": True, "order_id": order_id, "status": "live",
                "making_amount": "0", "taking_amount": "0", "trade_ids": []}

    def fill(self, order_id, shares):
        order = next(item for item in self.open_orders if item["id"] == order_id)
        self.account_trades.append({
            "id": f"trade-{len(self.account_trades) + 1}", "status": "CONFIRMED",
            "taker_order_id": "someone-else", "side": "SELL", "size": "999", "price": "0.5",
            "matched_at": "2026-12-21T10:00:00Z",
            "maker_orders": [{"order_id": order_id, "side": order["side"],
                              "matched_amount": shares, "price": order["price"]}],
        })
        if Decimal(shares) >= Decimal(order["size"]):
            self.open_orders.remove(order)

    async def get_order_book(self, *, asset_id):
        return {"tick_size": self.tick, "min_order_size": "5"}

    async def get_market(self, *, id):
        return self.market


class LimitFlowTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = WorkerMarketDataTests.asyncSetUp
    asyncTearDown = WorkerMarketDataTests.asyncTearDown

    def start(self, **settings):
        self.sdk = RestingSDK()
        if settings:
            self.db.update_bot_settings(85, self.stamp, **settings)

        async def geo():
            return {"blocked": False, "ip": "192.0.2.10"}

        engine = LiveTradingEngine(
            self.db, None, self.telegram, geoblock_checker=geo, execution_enabled=True,
            market_data_factory=lambda sdk: FakeMarketData({"1001": matched_market(self.stamp)}))
        return engine

    async def cycle(self, engine):
        engine._last_attempt.clear()
        engine._last_stop_cancel_at = None
        await engine.run_once(sdk=self.sdk)

    def rows(self, query):
        with self.db.connection() as conn:
            return [dict(row) for row in conn.execute(query).fetchall()]

    def set_match(self, **changes):
        import json
        with self.db.connection() as conn:
            payload = json.loads(conn.execute("SELECT payload_json FROM selected_matches").fetchone()[0])
            payload.update(changes)
            conn.execute("UPDATE selected_matches SET payload_json=?", (json.dumps(payload),))

    async def test_places_post_only_buy_at_slider_price(self):
        engine = self.start()
        await self.cycle(engine)
        self.assertEqual(self.sdk.create_calls, [{
            "asset_id": "111", "side": "BUY", "price": "0.85", "size": "117.64", "post_only": True}])

    async def test_full_buy_then_sell_rests_only_when_tick_allows_995(self):
        engine = self.start(min_sell_price_cents_x100=9950)
        await self.cycle(engine)
        self.sdk.fill("order-1", "117.64")
        await self.cycle(engine)
        await self.cycle(engine)
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.sdk.tick = "0.001"
        await self.cycle(engine)
        self.assertEqual(self.sdk.post_calls[-1], {
            "asset_id": "111", "side": "SELL", "price": "0.995", "size": "117.64", "post_only": False})

    async def test_sell_fills_in_parts_and_closes_position(self):
        engine = self.start()
        await self.cycle(engine)
        self.sdk.fill("order-1", "117.64")
        await self.cycle(engine)
        await self.cycle(engine)
        self.assertEqual(self.sdk.post_calls[-1]["side"], "SELL")
        self.sdk.fill("order-2", "50")
        await self.cycle(engine)
        self.assertEqual(len(self.sdk.post_calls), 2)
        self.sdk.fill("order-2", "67.64")
        self.sdk.open_orders.clear()
        self.sdk.account_trades[-1]["maker_orders"][0]["matched_amount"] = "67.64"
        await self.cycle(engine)
        self.assertEqual([row["status"] for row in self.rows("SELECT status FROM positions")][:1], ["closed"])

    async def test_partial_buy_keeps_resting_and_no_sell_until_finished(self):
        engine = self.start()
        await self.cycle(engine)
        self.sdk.fill("order-1", "20")
        await self.cycle(engine)
        await self.cycle(engine)
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.assertEqual(self.sdk.cancel_calls, [])

    async def test_goal_cancels_unfilled_buy_and_releases_match(self):
        engine = self.start()
        await self.cycle(engine)
        self.set_match(score={"home": 1, "away": 0})
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])
        with self.db.connection() as conn:
            conn.execute("UPDATE live_order_metadata SET submitted_at_utc=?",
                         ((self.now - timedelta(hours=1)).isoformat(),))
        await self.cycle(engine)
        self.assertEqual(self.rows("SELECT status FROM positions"), [{"status": "closed"}])
        self.assertIn("#unfilled:", self.rows("SELECT source_match_id FROM live_position_metadata")[0]["source_match_id"])

    async def test_exclusion_minute_setting_cancels_resting_buy(self):
        engine = self.start()
        await self.cycle(engine)
        self.db.update_bot_settings(85, self.stamp, exclude_minute=20)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])

    async def test_fractional_slider_price_does_not_loop_on_a_one_cent_market(self):
        engine = self.start()
        self.db.update_bot_settings(85, self.stamp, max_buy_price_cents_x100=8550)
        for _ in range(4):
            await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        self.assertEqual(len(self.sdk.post_calls), 1)

    async def test_lower_buy_slider_cancels_unfilled_buy(self):
        engine = self.start()
        await self.cycle(engine)
        self.db.update_bot_settings(80, self.stamp)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])

    async def test_lower_buy_slider_cancels_rest_of_partial_buy(self):
        engine = self.start()
        await self.cycle(engine)
        self.sdk.fill("order-1", "20")
        await self.cycle(engine)
        self.db.update_bot_settings(80, self.stamp)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])

    async def test_stake_change_cancels_unfilled_buy(self):
        engine = self.start()
        await self.cycle(engine)
        self.db.update_bot_settings(85, self.stamp, stake_amount_usdc=50)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])

    async def test_exclusion_minute_applies_on_save_in_both_directions(self):
        self.start()
        self.db.update_bot_settings(85, self.stamp, exclude_minute=20)
        self.assertEqual(self.db.eligible_selected_matches(), [])
        self.db.update_bot_settings(85, self.stamp, exclude_minute=80)
        self.assertEqual(len(self.db.eligible_selected_matches()), 1)

    async def test_raising_the_minute_does_not_revive_a_red_card_match(self):
        self.start()
        self.db.update_bot_settings(85, self.stamp, exclude_minute=20)
        self.set_match(cards={"home_red": 1, "away_red": 0})
        self.db.update_bot_settings(85, self.stamp, exclude_minute=80)
        self.assertEqual(self.db.eligible_selected_matches(), [])

    async def test_earliest_kickoff_is_considered_first(self):
        engine = self.start()
        first = self.db.eligible_selected_matches()[0]
        later = {**first, "source_match_id": "2001", "source": {"fixture_id": 2001},
                 "kickoff_utc": "2999-01-01T00:00:00Z"}
        seen = []

        class Recording:
            async def resolve_markets(self, matches):
                seen.extend(item["source_match_id"] for item in matches)
                return {}

        engine.market_data_factory = lambda sdk: Recording()
        self.db.eligible_selected_matches = lambda: [
            {**later, "status_short": "1H"}, first]
        await self.cycle(engine)
        self.assertEqual(seen, [first["source_match_id"], "2001"])

    async def test_rejected_buy_is_tried_three_times_thirty_seconds_apart(self):
        engine = self.start()

        async def reject(signed):
            self.sdk.post_calls.append(signed)
            return {"ok": False, "code": "rejected", "message": "no"}

        self.sdk.post_order = reject

        async def scan(seconds_passed):
            for key, (used, at) in list(engine._rejected_buys.items()):
                engine._rejected_buys[key] = (used, at - timedelta(seconds=seconds_passed))
            engine._last_entry_scan_at = None
            await self.cycle(engine)

        await scan(0)
        await scan(5)
        self.assertEqual(len(self.sdk.post_calls), 1)
        await scan(31)
        await scan(31)
        await scan(31)
        self.assertEqual(len(self.sdk.post_calls), 3)

    async def test_stop_cancels_buy_and_leaves_sell(self):
        engine = self.start()
        await self.cycle(engine)
        self.sdk.fill("order-1", "117.64")
        await self.cycle(engine)
        await self.cycle(engine)
        await engine.request_stop(self.stamp)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        self.assertEqual(len(self.sdk.post_calls), 2)
        self.assertEqual(engine._bot_state(), "stopped")

    async def test_resolved_market_redeems_win_and_writes_off_loss(self):
        for price, status in (("1", "closed"), ("0", "closed")):
            with self.subTest(price=price):
                await self.asyncTearDown()
                await self.asyncSetUp()
                engine = self.start(min_sell_price_cents_x100=9950)
                await self.cycle(engine)
                self.sdk.fill("order-1", "117.64")
                await self.cycle(engine)
                self.sdk.market = {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"},
                                   "outcomes": {"yes": {"price": price}}}
                await self.cycle(engine)
                self.assertEqual(self.sdk.redeem_calls, ["0xcond"] if price == "1" else [])
                self.assertEqual(self.rows("SELECT status FROM positions"), [{"status": status}])


class LimitPlanningTests(unittest.TestCase):
    settings = {"max_buy_price_cents_x100": 9000, "stake_mode": "fixed",
                "stake_amount_usdc": 10, "exclude_minute": 70}

    def plan(self, ask, minute=20, stake=10, **settings):
        stamp = "2026-12-21T10:00:00Z"
        from datetime import datetime
        match = {"source_match_id": "1", "source": {"fixture_id": 1}, "kickoff_utc": stamp,
                 "updated_at_utc": stamp, "status": "live", "status_short": "1H", "minute": minute,
                 "home": {"name": "A"}, "away": {"name": "B"},
                 "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0}}
        return plan_limit_entry(
            match, matched_market(stamp, ask=ask),
            {**self.settings, "stake_amount_usdc": stake, **settings}, Decimal("100"),
            datetime.fromisoformat("2026-12-21T10:00:01+00:00"))

    def test_slider_90_is_armed_at_91(self):
        self.assertFalse(self.plan("0.92").decision.eligible)
        self.assertEqual(self.plan("0.91").price, Decimal("0.90"))
        self.assertTrue(self.plan("0.91").decision.eligible)
        self.assertFalse(self.plan("0.90").decision.eligible)

    def test_exclusion_minute_comes_from_settings(self):
        self.assertTrue(self.plan("0.91", minute=65).decision.eligible)
        self.assertFalse(self.plan("0.91", minute=65, exclude_minute=60).decision.eligible)

    def test_stake_below_exchange_minimum_sends_nothing(self):
        self.assertEqual(self.plan("0.91", stake=1).decision.reason, "stake_below_polymarket_minimum")

    def test_maker_fill_uses_our_side_of_the_trade(self):
        fill = parse_order_fill({
            "id": "t", "taker_order_id": "x", "side": "SELL", "size": "500", "price": "0.1",
            "maker_orders": [{"order_id": "mine", "side": "BUY", "matched_amount": "7", "price": "0.85"}],
        }, "mine")
        self.assertEqual((fill.side, fill.shares, fill.price, fill.fee),
                         ("BUY", Decimal("7"), Decimal("0.85"), Decimal("0")))


if __name__ == "__main__":
    unittest.main()
