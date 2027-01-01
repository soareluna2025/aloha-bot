from __future__ import annotations

import asyncio
import unittest
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from backend.app import bots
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
        self.asks = []  # what the resting BUY is compared with
        self.finished = {}  # order id -> what get_order says after a cancel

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
        return {"tick_size": self.tick, "min_order_size": "5",
                "asks": [{"price": ask, "size": "500"} for ask in self.asks]}

    async def get_order(self, order_id):
        return self.finished.get(order_id)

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

    async def test_a_goal_pulls_the_buy_before_anything_else_in_the_pass(self):
        engine = self.start()
        await self.cycle(engine)
        seen = []

        async def gate(sdk, now, **_):
            seen.append(list(self.sdk.cancel_calls))
            return True

        engine._refresh_execution_gate = gate
        engine.score_blocker = lambda match: "score_not_0_0"
        await self.cycle(engine)
        self.assertEqual(1, len(seen[0]))                       # already asked for when the rest began
        self.assertEqual(1, len(self.sdk.cancel_calls))         # and only once
        self.assertEqual(1, len(self.sdk.post_calls))

    async def test_first_goal_or_red_card_from_alohascan_wakes_the_engine_once(self):
        engine = self.start()
        clean = {"source_match_id": "1", "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0}}
        goal = {**clean, "score": {"home": 1, "away": 0}}
        red = {**clean, "source_match_id": "2", "cards": {"home_red": 0, "away_red": 1}}
        for matches, woken in (([clean], False), ([goal], True), ([goal], False), ([goal, red], True),
                               ([clean], False), ([goal], True), ([{"source_match_id": "3", "score": None}], False)):
            engine._wake_event.clear()
            engine.note_scores(matches)
            self.assertEqual(woken, engine._wake_event.is_set(), matches)

    async def test_the_three_checks_before_a_buy_run_together_and_still_fail_closed(self):
        engine, running, most = self.start(), [0], [0]

        def slow(answer):
            async def read(*_):
                running[0] += 1
                most[0] = max(most[0], running[0])
                await asyncio.sleep(0.01)
                running[0] -= 1
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return read

        approvals = self.sdk.get_trading_approvals_state
        engine.geoblock_checker = slow({"blocked": False, "ip": "192.0.2.10"})
        self.sdk.get_closed_only_mode = slow(False)
        self.sdk.get_trading_approvals_state = slow(await approvals())
        self.assertTrue(await engine._refresh_execution_gate(self.sdk, self.now, force=True))
        self.assertEqual(3, most[0])
        self.sdk.get_closed_only_mode = slow(True)
        self.assertFalse(await engine._refresh_execution_gate(self.sdk, self.now, force=True))
        self.sdk.get_closed_only_mode = slow(RuntimeError("down"))
        self.assertFalse(await engine._refresh_execution_gate(self.sdk, self.now, force=True))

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

    async def test_unsellable_rest_closes_at_once_and_frees_the_bot(self):
        engine = self.start()
        await self.cycle(engine)
        self.sdk.fill("order-1", "117.639999")
        self.sdk.open_orders.clear()
        with self.db.connection() as conn:  # past the settling time of the BUY
            conn.execute("UPDATE live_order_metadata SET submitted_at_utc=?",
                         ((self.now - timedelta(hours=1)).isoformat(),))
        for _ in range(3):
            await self.cycle(engine)
        self.assertEqual((self.sdk.post_calls[-1]["side"], self.sdk.post_calls[-1]["size"]), ("SELL", "117.63"))
        self.sdk.fill("order-2", "117.63")
        for _ in range(2):
            await self.cycle(engine)
        self.assertEqual(self.rows("SELECT status,filled_shares FROM positions"),
                         [{"status": "closed", "filled_shares": "0"}])
        self.assertEqual(self.db.live_open_positions(), [])
        self.assertEqual(len(self.sdk.post_calls), 2)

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

    async def test_started_match_follows_the_slider_even_when_it_is_raised_later(self):
        engine = self.start()
        self.db.update_bot_settings(85, self.stamp, exclude_minute=60)
        self.set_match(minute=65, status_short="2H")
        await self.cycle(engine)
        self.assertEqual(self.sdk.post_calls, [])
        self.db.update_bot_settings(85, self.stamp, exclude_minute=70)
        engine._last_entry_scan_at = None
        await self.cycle(engine)
        self.assertEqual([call["side"] for call in self.sdk.post_calls], ["BUY"])
        self.set_match(minute=70)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])

    async def test_match_under_the_first_minute_is_bought_only_from_that_minute(self):
        engine = self.start()
        self.set_match(minute=14)
        await self.scan(engine)
        self.assertEqual((self.sdk.post_calls, engine.last_entry_decisions["1001"]["reason"]), ([], "minute_too_early"))
        self.set_match(minute=15)
        await self.scan(engine)
        self.assertEqual([call["side"] for call in self.sdk.post_calls], ["BUY"])
        self.db.update_bot_settings(85, self.stamp, min_minute=16)   # moved over the match: its order goes out
        await self.scan(engine)
        self.assertEqual((self.sdk.cancel_calls, self.cancel_reasons()), ([["order-1"]], ["minute_too_early"]))

    async def test_first_minute_is_checked_again_right_before_the_order(self):
        engine = self.start()
        self.set_match(minute=14)
        engine._match_blocker = lambda match, now: None
        with patch("backend.app.live_worker.plan_limit_entry", side_effect=lambda match, *rest: plan_limit_entry({**match, "minute": 20}, *rest)):
            await self.scan(engine)
        self.assertEqual(self.sdk.post_calls, [])

    async def test_connection_alert_only_after_a_minute_of_failures(self):
        from unittest.mock import patch
        engine = self.start()
        for seconds, alerts in ((0, 0), (30, 0), (61, 1), (400, 1), (430, 1), (470, 2)):
            with patch("backend.app.live_worker._utc_now", return_value=self.now + timedelta(seconds=seconds)):
                with patch.object(engine.telegram, "enqueue") as sent:
                    engine._enqueue_error("order-1", "TransportError")
                self.alerts = getattr(self, "alerts", 0) + sent.call_count
                self.assertEqual(self.alerts, alerts, seconds)
        with patch.object(engine.telegram, "enqueue") as sent:
            engine._enqueue_error("order-1", "ValueError")
        self.assertEqual(sent.call_count, 1)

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
        bots.set_stake(self.db, "A", "fixed", 50, self.stamp)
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

    async def test_better_price_is_bought_at_once_then_sold_at_the_limit(self):
        engine = self.start()
        engine.market_data_factory = lambda sdk: FakeMarketData({"1001": matched_market(self.stamp, ask="0.80")})
        await self.cycle(engine)
        order = self.sdk.create_calls[0]
        self.assertEqual((order["side"], order["price"], order["post_only"]), ("BUY", "0.81", False))
        self.sdk.account_trades.append({
            "id": "t-1", "status": "CONFIRMED", "taker_order_id": "order-1", "trader_side": "TAKER",
            "side": "BUY", "size": order["size"], "price": "0.80", "fee_rate_bps": "0",
            "matched_at": "2026-12-21T10:00:00Z", "maker_orders": []})
        self.sdk.open_orders.clear()
        for _ in range(3):
            await self.cycle(engine)
        self.assertEqual(len(self.sdk.post_calls), 2)
        self.assertEqual((self.sdk.post_calls[1]["side"], self.sdk.post_calls[1]["size"]), ("SELL", order["size"]))
        invested = Decimal(self.rows("SELECT original_invested FROM live_position_metadata")[0]["original_invested"])
        self.assertLessEqual(invested, Decimal("100"))
        self.assertGreater(invested, Decimal("98"))   # one cent of margin stays in the wallet
        fee = (Decimal(order["size"]) * Decimal("0.03") * Decimal("0.80") * Decimal("0.20")).quantize(Decimal("0.00001"))
        self.assertEqual(invested, Decimal(order["size"]) * Decimal("0.80") + fee)   # from the rule: the trade says 0
        self.assertEqual([row["amount"] for row in self.rows("SELECT amount FROM capital_ledger WHERE event_type='fee'")], [str(-fee)])

    # ---- an order under the slider: kept, moved up or cancelled -----------------------------

    def cancelled(self, order_id="order-1", matched="0"):
        """Polymarket confirms the cancel, with the quantity that was filled before it."""
        size = self.sdk.post_calls[int(order_id.split("-")[1]) - 1]["size"]
        self.sdk.finished[order_id] = SimpleNamespace(status="CANCELED", size_matched=matched, original_size=size)

    async def cheaper(self, ask="0.80"):
        """A BUY taken at once at ask + 1 cent, whose offer vanished: it rests under the slider."""
        engine = self.start()
        self.ask = ask
        engine.market_data_factory = lambda sdk: FakeMarketData({"1001": matched_market(self.stamp, ask=self.ask)})
        await self.cycle(engine)
        return engine

    async def scan(self, engine):
        """One cycle with every pause still running, as on the server."""
        engine._last_entry_scan_at = None
        await engine.run_once(sdk=self.sdk)

    def cancel_reasons(self):
        import json
        return [json.loads(row["detail"])["reason"] for row in
                self.rows("SELECT detail FROM audit_log WHERE event_type='live_order_cancelled'")]

    async def test_order_under_the_slider_is_kept(self):
        engine = await self.cheaper()
        for asks in ([], ["0.81"], ["0.80"], ["0.95"], ["0.87"]):   # unknown, at our price, below it, far above the slider
            self.sdk.asks = asks
            await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        self.assertEqual(len(self.sdk.post_calls), 1)

    async def test_market_moved_up_order_follows_it_at_once(self):
        engine = await self.cheaper()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 5, "2001": 9})   # a better one appeared meanwhile
        engine.market_data_factory = lambda sdk: self.markets(m1001=self.ask, m2001="0.80")
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        with self.assertLogs("uvicorn.error", "INFO") as journal:
            await self.scan(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])
        self.assertIn("price_moved_up", journal.output[0])
        self.assertEqual(self.cancel_reasons(), ["price_moved_up"])
        for _ in range(3):   # Polymarket has not confirmed yet: nothing new is sent
            await self.scan(engine)
        self.assertEqual(len(self.sdk.post_calls), 1)
        self.cancelled()
        await self.scan(engine)
        self.assertEqual([(call["asset_id"], call["price"]) for call in self.sdk.post_calls], [("111", "0.81"), ("1001", "0.84")])
        for _ in range(3):
            await self.scan(engine)
        self.assertEqual(len(self.sdk.post_calls), 2)

    async def test_market_back_down_while_the_cancel_is_confirmed_keeps_the_same_match(self):
        engine = await self.cheaper()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 5, "2001": 9})
        engine.market_data_factory = lambda sdk: self.markets(m1001=self.ask, m2001="0.80")
        self.sdk.asks = ["0.83"]
        await self.scan(engine)
        self.sdk.asks, self.ask = ["0.80"], "0.80"
        await self.scan(engine)
        self.cancelled()
        await self.scan(engine)
        self.assertEqual([(call["asset_id"], call["price"]) for call in self.sdk.post_calls], [("111", "0.81"), ("1001", "0.81")])

    async def test_moved_order_never_passes_the_slider(self):
        engine = await self.cheaper()
        self.sdk.asks, self.ask = ["0.86"], "0.86"   # one cent above the slider
        await self.scan(engine)
        self.cancelled()
        await self.scan(engine)
        self.assertEqual((self.sdk.post_calls[1]["price"], self.sdk.post_calls[1]["post_only"]), ("0.85", True))

    async def test_part_filled_before_the_cancel_is_kept_and_never_bought_twice(self):
        engine = await self.cheaper()
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        await self.scan(engine)
        order = {**self.sdk.post_calls[0], "id": "order-1"}
        self.sdk.open_orders.append(order)
        self.sdk.fill("order-1", "20")   # filled while the cancel was on its way
        self.sdk.open_orders.clear()
        self.cancelled(matched="20")
        for _ in range(4):
            await self.scan(engine)
        self.assertEqual([(call["side"], call["size"]) for call in self.sdk.post_calls][1:], [("SELL", "20.00")])

    async def test_partly_filled_order_is_not_moved(self):
        engine = await self.cheaper()
        self.sdk.fill("order-1", "20")
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        for _ in range(3):
            await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        self.assertEqual(len(self.sdk.post_calls), 1)

    async def test_lost_answer_to_the_cancel(self):
        engine = await self.cheaper()
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        really, tries = self.sdk.cancel_wallet_orders, []

        async def lost(order_ids):
            tries.append(order_ids)
            if len(tries) > 1:   # the first request never arrived, the second did
                await really(order_ids)
            raise TimeoutError("no answer")

        self.sdk.cancel_wallet_orders = lost
        await self.scan(engine)
        self.assertEqual((len(tries), len(self.sdk.post_calls)), (1, 1))
        await self.scan(engine)
        self.assertEqual((len(tries), len(self.sdk.post_calls)), (2, 1))
        self.cancelled()
        await self.scan(engine)
        self.assertEqual([call["price"] for call in self.sdk.post_calls], ["0.81", "0.84"])
        self.assertEqual(self.cancel_reasons(), ["price_moved_up"])

    async def test_lost_answer_to_the_new_order_sends_no_third_one(self):
        engine = await self.cheaper()
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        await self.scan(engine)
        self.cancelled()
        really = self.sdk.post_order

        async def lost(signed):
            await really(signed)
            raise TimeoutError("no answer")

        self.sdk.post_order = lost
        for _ in range(4):
            await self.scan(engine)
        self.assertEqual([call["price"] for call in self.sdk.post_calls], ["0.81", "0.84"])

    async def test_goal_during_the_move_stops_it(self):
        engine = await self.cheaper()
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        await self.scan(engine)
        self.cancelled()
        self.set_match(score={"home": 1, "away": 0})
        for _ in range(2):
            await self.scan(engine)
        self.assertEqual(len(self.sdk.post_calls), 1)

    async def test_direct_order_is_cancelled_only_when_the_stake_really_changes(self):
        engine = await self.cheaper()
        self.sdk.balance = "250000000"   # money added: the stake is still the 100 chosen before
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        bots.set_stake(self.db, "A", "fixed", 50, self.stamp)
        await self.cycle(engine)
        self.assertEqual((self.sdk.cancel_calls, self.cancel_reasons()), ([["order-1"]], ["stake_changed"]))

    async def test_slider_lowered_under_the_order_cancels_it(self):
        engine = await self.cheaper()
        self.db.update_bot_settings(81, self.stamp)
        await self.cycle(engine)
        self.assertEqual(self.sdk.cancel_calls, [])
        self.db.update_bot_settings(80, self.stamp)
        await self.cycle(engine)
        self.assertEqual((self.sdk.cancel_calls, self.cancel_reasons()), ([["order-1"]], ["price_above_slider"]))

    async def test_every_cancel_is_written_down(self):
        for change, reason in ((dict(score={"home": 0, "away": 1}), "goal"), (dict(cards={"home_red": 1, "away_red": 0}), "red_card"),
                               (dict(minute=80), "minute_limit"), (dict(updated_at_utc="2026-01-01T00:00:00Z"), "match_data_stale")):
            with self.subTest(reason=reason):
                await self.asyncTearDown()
                await self.asyncSetUp()
                engine = await self.cheaper()
                self.set_match(**change)
                with self.assertLogs("uvicorn.error", "INFO") as journal:
                    await self.scan(engine)
                    await self.scan(engine)
                self.assertEqual(self.cancel_reasons(), [reason])
                self.assertEqual(sum(reason in line for line in journal.output), 1)

    async def test_stop_writes_its_cancel_down(self):
        engine = await self.cheaper()
        await engine.request_stop(self.stamp)
        await self.cycle(engine)
        self.assertEqual((self.sdk.cancel_calls, self.cancel_reasons()), ([["order-1"]], ["stop"]))

    def add_matches(self, lambdas, points=None, played=None):
        """Set lambda (and the points of the last 10 minutes) on match 1001 and add copies of it, one per extra id."""
        import json
        with self.db.connection() as conn:
            row = dict(conn.execute("SELECT * FROM selected_matches").fetchone())
            state = dict(conn.execute("SELECT * FROM match_eligibility WHERE source_match_id='1001'").fetchone())
            base = json.loads(row["payload_json"])
            for number, value in lambdas.items():
                payload = {**base, "source_match_id": number, "lambda_total": value,
                           "source": {**base["source"], "fixture_id": int(number)}}
                payload["action"] = {"points": 10, "last10": (points or {}).get(number, 5), "played": (played or {}).get(number, 20)}
                if number == "1001":
                    conn.execute("UPDATE selected_matches SET payload_json=? WHERE source_match_id='1001'",
                                 (json.dumps(payload),))
                    continue
                copy = {**row, "source_match_id": number, "payload_json": json.dumps(payload)}
                copy.pop("id", None)
                for table, values in (("selected_matches", copy),
                                      ("match_eligibility", {**state, "source_match_id": number})):
                    conn.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                                 tuple(values.values()))

    def markets(self, **asks):
        return FakeMarketData({key[1:]: {**matched_market(self.stamp, ask=ask), "yes_asset_id": key[1:]}
                               for key, ask in asks.items()})

    def choices(self):
        import json
        return {item["source_match_id"]: item for item in (
            json.loads(row["detail"]) for row in
            self.rows("SELECT detail FROM audit_log WHERE event_type='live_match_choice'"))}

    async def test_most_points_win_over_lambda_and_price(self):
        engine = self.start()
        self.add_matches({"1001": 3.9, "2001": 2.95, "2002": 3.5, "2003": 4.2},
                         {"1001": 3, "2001": 7, "2002": 0, "2003": None})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.70", m2001="0.84", m2002="0.75", m2003="0.60")
        await self.cycle(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["2001"])
        saved = self.choices()
        self.assertEqual({key: item["reason"] for key, item in saved.items()}, {
            "1001": "fewer_points_last_10_minutes", "2001": "chosen"})
        self.assertEqual((saved["2001"]["last10"], saved["1001"]["last10"], saved["2001"]["played"]), (7, 3, 20))
        self.assertEqual([engine.last_entry_decisions[key]["reason"] for key in ("2002", "2003")], ["no_action_now", "action_collecting"])

    async def test_early_action_that_stopped_loses_to_a_younger_active_match(self):
        """Minute 60, busy at the start and quiet now, against minute 16, active now."""
        engine = self.start()
        self.add_matches({"1001": 3.9, "2001": 2.8}, {"1001": 2, "2001": 9}, {"1001": 60, "2001": 16})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.80")
        await self.cycle(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["2001"])

    # ---- the best match has no fresh price -------------------------------------------------

    async def two_matches(self, best):
        """2001 has more points; ``best`` is its market. Returns scan(seconds after the start)."""
        from unittest.mock import patch
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 5, "2001": 9})
        self.best = {**self.markets(m2001="0.80").results["2001"], **best}

        async def scan(seconds):
            now = self.now + timedelta(seconds=seconds)
            fresh = {"quote_confirmed_at_utc": now.isoformat().replace("+00:00", "Z")}
            engine.market_data_factory = lambda sdk: FakeMarketData({
                "1001": {**self.markets(m1001="0.80").results["1001"], **fresh}, "2001": {**fresh, **self.best}})
            with self.db.connection() as conn:   # AlohaScan keeps sending both matches
                conn.execute("UPDATE selected_matches SET payload_json=json_set(payload_json,'$.updated_at_utc',?)",
                             (now.isoformat().replace("+00:00", "Z"),))
            with patch("backend.app.live_worker._utc_now", return_value=now):
                await engine.run_once(sdk=self.sdk)
            return [call["asset_id"] for call in self.sdk.create_calls]
        return scan

    NO_PRICE = {"quote_valid": False, "quote_connection": None, "quote_reason": "ask_not_confirmed"}

    async def test_best_match_gets_its_price_back_and_is_bought(self):
        scan = await self.two_matches(self.NO_PRICE)
        self.assertEqual([await scan(second) for second in (0, 1.5, 3)], [[], [], []])
        self.best = self.markets(m2001="0.80").results["2001"]
        self.best.pop("quote_confirmed_at_utc")
        self.assertEqual(await scan(4.5), ["2001"])

    async def test_after_five_seconds_the_next_one_is_bought(self):
        scan = await self.two_matches(self.NO_PRICE)
        self.assertEqual([await scan(second) for second in (0, 2, 4)], [[], [], []])
        self.assertEqual(await scan(5), ["1001"])

    async def test_a_market_that_could_not_be_read_is_waited_for_too(self):
        scan = await self.two_matches({"status": "not_matched", "reason": "market_data_unavailable:TimeoutError"})
        self.assertEqual((await scan(0), await scan(5)), ([], ["1001"]))

    async def test_too_expensive_or_without_a_market_is_not_waited_for(self):
        for best in ({"book": {"depth_valid": True, "tick_size": "0.01", "best_ask": "0.97", "min_order_size": "5",
                               "asks": [{"price": "0.97", "size": "500"}]}},
                     {"status": "not_matched", "reason": "event_not_found"}):
            for quote in ({}, self.NO_PRICE):
                with self.subTest(best=best, quote=quote):
                    await self.asyncTearDown()
                    await self.asyncSetUp()
                    self.assertEqual(await (await self.two_matches({**best, **quote}))(0), ["1001"])

    async def test_the_same_match_is_waited_for_once_a_minute(self):
        engine = self.start()
        at = lambda seconds, match="2001": engine._waits_for_price(match, None, None, self.now + timedelta(seconds=seconds))
        self.assertEqual([at(second) for second in (0, 4, 5, 30, 59, 60, 64, 65)],
                         [True, True, False, False, False, True, True, False])
        self.assertTrue(at(30, "2002"))

    async def test_only_one_wait_before_buying(self):
        """Both better matches without a price: five seconds in total, not five for each."""
        scan = await self.two_matches(self.NO_PRICE)
        self.add_matches({"2002": 3.5}, {"2002": 7})
        self.assertEqual((await scan(0), await scan(5)), ([], ["1001"]))

    async def test_equal_points_are_decided_by_the_younger_match_then_by_lambda(self):
        engine = self.start()
        self.add_matches({"1001": 3.15, "2001": 3.85, "2002": 4.5, "2003": 4.2}, {"1001": 6, "2001": 6, "2002": 5, "2003": 6}, {"2003": 40})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.70", m2001="0.84", m2002="0.70", m2003="0.80")
        await self.cycle(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["2001"])
        self.assertEqual({key: item["reason"] for key, item in self.choices().items()}, {
            "2001": "chosen", "1001": "same_points_lower_lambda", "2003": "same_points_older_match", "2002": "fewer_points_last_10_minutes"})

    async def test_most_points_never_skip_a_rule(self):
        """Too expensive, or with a red card: the next one is bought instead."""
        import json
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9, "2002": 3.9}, {"1001": 2, "2001": 15, "2002": 12})
        with self.db.connection() as conn:
            row = conn.execute("SELECT payload_json FROM selected_matches WHERE source_match_id='2002'").fetchone()
            payload = json.loads(row["payload_json"])
            payload["cards"] = {**payload["cards"], "home_red": 1}
            conn.execute("UPDATE selected_matches SET payload_json=? WHERE source_match_id='2002'", (json.dumps(payload),))
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.97", m2002="0.80")
        await self.cycle(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["1001"])

    async def test_at_equal_points_highest_lambda_wins_over_the_lowest_price_and_the_earlier_match(self):
        engine = self.start()
        self.add_matches({"1001": 3.15, "2001": 3.85, "2002": 3.0})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.84", m2002="0.70")
        await self.cycle(engine)
        self.assertEqual([(c["asset_id"], c["price"]) for c in self.sdk.create_calls], [("2001", "0.85")])

    async def test_highest_lambda_above_the_price_limit_is_skipped(self):
        engine = self.start()
        self.add_matches({"1001": 3.15, "2001": 3.85})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.97")
        await self.cycle(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["1001"])
        self.assertEqual(self.choices()["2001"]["reason"], "entry_price_above_configured_limit")

    async def test_every_compared_match_is_saved_with_its_reason(self):
        engine = self.start()
        self.add_matches({"1001": 3.15, "2001": 3.85, "2002": 3.85, "2003": 3.5})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.80", m2002="0.84")
        await self.cycle(engine)
        saved = self.choices()
        self.assertEqual({key: item["reason"] for key, item in saved.items()}, {
            "1001": "same_points_lower_lambda", "2001": "chosen",
            "2002": "same_points_and_lambda_not_first",
            "2003": "market_not_resolved"})
        self.assertEqual((saved["2001"]["lambda"], saved["2001"]["ask"]), ("3.85", "0.80"))
        self.assertTrue(all(item["chosen_match_id"] == "2001" for item in saved.values()))

    async def test_a_failed_choice_record_never_disturbs_the_order(self):
        engine = self.start()
        self.db.record_match_choices = lambda *args: 1 / 0
        with self.assertLogs("backend.app.live_worker", "ERROR"):
            await self.cycle(engine)
        self.assertEqual(len(self.sdk.post_calls), 1)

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


class CompareTests(LimitFlowTests):
    """Two matches are compared at once; a single one waits 60 seconds and needs 3 points."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        two = patch("backend.app.live_worker.COMPARE_AT_LEAST", 2)
        two.start()
        self.addCleanup(two.stop)

    async def again(self, engine):
        engine._last_entry_scan_at = None
        await self.cycle(engine)

    async def test_one_good_match_waits_and_the_first_of_two_is_bought(self):
        engine = self.start()
        with self.assertLogs("uvicorn.error", "INFO") as journal:
            for _ in range(4):
                await self.scan(engine)
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(engine.last_entry_decisions["1001"]["reason"], "waiting_for_second_match")
        self.assertEqual(sum("asteapta al doilea meci" in line for line in journal.output), 1)
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 9, "2001": 5})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.80")
        await self.scan(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["1001"])
        self.assertEqual({key: (item["reason"], item["last10"]) for key, item in self.choices().items()},
                         {"1001": ("chosen", 9), "2001": ("fewer_points_last_10_minutes", 5)})

    async def test_the_second_match_must_pass_every_rule_with_a_fresh_price(self):
        import json
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 9, "2001": 5})
        good = self.markets(m1001="0.80", m2001="0.80").results
        for second in ({**good["2001"], **self.NO_PRICE}, {**good["2001"], "quote_confirmed_at_utc": "2026-01-01T00:00:00Z"},
                       self.markets(m2001="0.97").results["2001"], {"status": "not_matched", "reason": "event_not_found"}):
            engine.market_data_factory = lambda sdk: FakeMarketData({"1001": good["1001"], "2001": second})
            await self.again(engine)
        engine.market_data_factory = lambda sdk: FakeMarketData(good)
        with self.db.connection() as conn:
            saved = conn.execute("SELECT payload_json FROM selected_matches WHERE source_match_id='2001'").fetchone()[0]
            for change in ({"minute": 14}, {"minute": 80}, {"score": {"home": 1, "away": 0}}, {"cards": {"home_red": 1, "away_red": 0}},
                           {"action": {"last10": 0, "played": 20}}, {"action": {"last10": None, "played": 8}}):
                conn.execute("UPDATE selected_matches SET payload_json=? WHERE source_match_id='2001'", (json.dumps({**json.loads(saved), **change}),))
                conn.commit()
                await self.again(engine)
            conn.execute("UPDATE selected_matches SET payload_json=? WHERE source_match_id='2001'", (saved,))
        self.assertEqual(self.sdk.post_calls, [])
        await self.again(engine)   # the same match, whole again: now there is a choice
        self.assertEqual([c["asset_id"] for c in self.sdk.create_calls], ["1001"])

    def alone(self, engine, points=9):
        """scan(seconds, **asks): one pass at that moment, with fresh AlohaScan data and prices."""
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": points, "2001": 2})

        async def scan(seconds, points=None, **asks):
            now = self.now + timedelta(seconds=seconds)
            stamp = now.isoformat().replace("+00:00", "Z")
            engine.market_data_factory = lambda sdk: FakeMarketData(
                {key: {**value, "quote_confirmed_at_utc": stamp} for key, value in self.markets(**asks).results.items()})
            with self.db.connection() as conn:
                conn.execute("UPDATE selected_matches SET payload_json=json_set(payload_json,'$.updated_at_utc',?)", (stamp,))
                if points is not None:
                    conn.execute("UPDATE selected_matches SET payload_json=json_set(payload_json,'$.action.last10',?)"
                                 " WHERE source_match_id='1001'", (points,))
            engine._last_entry_scan_at = None
            with patch("backend.app.live_worker._utc_now", return_value=now):
                await engine.run_once(sdk=self.sdk)
            return [call["asset_id"] for call in self.sdk.create_calls]
        return scan

    async def test_a_single_match_is_bought_after_60_seconds(self):
        engine = self.start()
        scan = self.alone(engine, points=3)
        for seconds in (0, 30, 59):
            self.assertEqual(await scan(seconds, m1001="0.80"), [])
        self.assertEqual(engine.last_entry_decisions["1001"]["reason"], "waiting_for_second_match")
        self.assertEqual(await scan(60, m1001="0.80"), ["1001"])

    async def test_a_second_match_ends_the_wait_at_once(self):
        scan = self.alone(self.start())
        self.assertEqual(await scan(0, m1001="0.80"), [])
        self.assertEqual(await scan(10, m1001="0.80", m2001="0.80"), ["1001"])

    async def test_a_single_match_with_little_action_waits_for_3_points(self):
        engine = self.start()
        scan = self.alone(engine, points=2)
        for seconds in (0, 40, 61, 90):
            self.assertEqual(await scan(seconds, m1001="0.80"), [])
        self.assertEqual(engine.last_entry_decisions["1001"]["reason"], "alone_without_enough_action")
        self.assertEqual(await scan(91, points=3, m1001="0.80"), ["1001"])

    async def test_the_60_seconds_start_again_after_the_match_stopped_passing(self):
        scan = self.alone(self.start())
        for seconds, ask in ((0, "0.80"), (40, "0.80"), (50, "0.97"), (55, "0.80"), (90, "0.80"), (114, "0.80")):
            self.assertEqual(await scan(seconds, m1001=ask), [])
        self.assertEqual(await scan(115, m1001="0.80"), ["1001"])

    async def test_stop_or_a_long_gap_starts_the_60_seconds_again(self):
        engine = self.start()
        scan = self.alone(engine)
        for seconds in (0, 100, 130):   # not looked at for 100 seconds
            self.assertEqual(await scan(seconds, m1001="0.80"), [])
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        await scan(140, m1001="0.80")
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        self.assertEqual(await scan(165, m1001="0.80"), [])
        self.assertEqual(await scan(200, m1001="0.80"), [])
        self.assertEqual(await scan(225, m1001="0.80"), ["1001"])

    async def test_the_match_left_by_another_bot_waits_since_that_buy(self):
        engine, match = self.start(), {"source_match_id": "2001", "action": {"last10": 3}}
        bot, at = {"id": "B", "name": "Bot B"}, lambda seconds: self.now + timedelta(seconds=seconds)
        engine._left_over = ("2001", self.now)
        self.assertIsNone(engine._alone_blocker(bot, match, at(61)))
        engine._forget_alone("B")   # it stopped passing: from zero
        self.assertEqual(engine._alone_blocker(bot, match, at(70)), "waiting_for_second_match")
        scan = self.alone(engine)
        engine._forget_alone()
        self.assertEqual(await scan(0, m1001="0.80", m2001="0.80"), ["1001"])
        self.assertEqual(engine._left_over, ("2001", self.now))

    async def test_moving_an_order_needs_no_second_match(self):
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 9, "2001": 5})
        self.ask = "0.80"
        engine.market_data_factory = lambda sdk: self.markets(m1001=self.ask, m2001="0.80" if self.ask == "0.80" else "0.97")
        await self.scan(engine)
        self.sdk.asks, self.ask = ["0.83"], "0.83"
        await self.scan(engine)
        self.cancelled()
        await self.scan(engine)
        self.assertEqual([(c["asset_id"], c["price"]) for c in self.sdk.post_calls], [("1001", "0.81"), ("1001", "0.84")])

    async def test_a_refused_buy_waits_for_a_second_match(self):
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9}, {"1001": 9, "2001": 5})
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.80")
        really = self.sdk.post_order

        async def reject(signed):
            return {"ok": False, "code": "rejected", "message": "no"}

        self.sdk.post_order = reject
        await self.scan(engine)
        self.sdk.post_order = really
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.97")
        engine._rejected_buys[("A", "1001")] = (1, self.now - timedelta(seconds=31))
        await self.again(engine)
        self.assertEqual(self.sdk.post_calls, [])
        self.assertEqual(engine._rejected_buys[("A", "1001")][0], 1)  # waiting spends no attempt
        # A second good match is back, even a better one: the refused match is bought, once.
        with self.db.connection() as conn:
            conn.execute("""UPDATE selected_matches SET payload_json=json_set(payload_json,'$.action.last10',12)
                            WHERE source_match_id='2001'""")
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.80", m2001="0.80")
        await self.again(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.post_calls], ["1001"])

    async def test_a_refused_buy_that_no_longer_passes_spends_its_attempts(self):
        engine = self.start()
        self.add_matches({"1001": 3.0, "2001": 3.9, "2002": 3.1}, {"1001": 9, "2001": 5, "2002": 4})
        engine._rejected_buys[("A", "1001")] = (2, self.now - timedelta(seconds=31))
        engine.market_data_factory = lambda sdk: self.markets(m1001="0.97", m2001="0.80", m2002="0.80")
        await self.scan(engine)
        self.assertEqual((self.sdk.post_calls, engine._rejected_buys[("A", "1001")][0]), ([], 3))
        await self.again(engine)
        self.assertEqual([c["asset_id"] for c in self.sdk.post_calls], ["2001"])


# The flows of one match run once, in LimitFlowTests; here only the tests above.
for _name in [name for name in dir(LimitFlowTests) if name.startswith("test_")]:
    if _name not in CompareTests.__dict__:
        setattr(CompareTests, _name, None)


class LimitPlanningTests(unittest.TestCase):
    settings = {"max_buy_price_cents_x100": 9000, "stake_mode": "fixed",
                "stake_amount_usdc": 10, "exclude_minute": 70, "min_minute": 15}

    def plan(self, ask, minute=20, stake=10, fee_info=..., score=None, cards=None, **settings):
        stamp = "2026-12-21T10:00:00Z"
        from datetime import datetime
        match = {"source_match_id": "1", "source": {"fixture_id": 1}, "kickoff_utc": stamp,
                 "updated_at_utc": stamp, "status": "live", "status_short": "1H", "minute": minute,
                 "home": {"name": "A"}, "away": {"name": "B"},
                 "score": score or {"home": 0, "away": 0}, "cards": cards or {"home_red": 0, "away_red": 0}}
        market = matched_market(stamp, ask=ask)
        if fee_info is not ...:
            market["fee_info"] = fee_info
        return plan_limit_entry(
            match, market,
            {**self.settings, "stake_amount_usdc": stake, **settings}, Decimal("100"),
            datetime.fromisoformat("2026-12-21T10:00:01+00:00"))

    def test_slider_90_is_armed_at_91(self):
        self.assertFalse(self.plan("0.92").decision.eligible)
        self.assertEqual(self.plan("0.91").price, Decimal("0.90"))
        self.assertTrue(self.plan("0.91").decision.eligible)
        self.assertTrue(self.plan("0.91").post_only)

    def test_better_price_is_ordered_one_cent_above_the_ask_fee_included(self):
        for ask, ordered in (("0.90", "0.90"), ("0.89", "0.90"), ("0.77", "0.78"), ("0.30", "0.31")):
            with self.subTest(ask=ask):
                plan = self.plan(ask)
                self.assertTrue(plan.decision.eligible)
                self.assertFalse(plan.post_only)
                self.assertEqual(plan.price, Decimal(ordered))
                fee = Decimal("0.03") * plan.price * (1 - plan.price)
                self.assertLessEqual(plan.size * (plan.price + fee), Decimal("10"))
                self.assertGreater((plan.size + Decimal("0.01")) * (plan.price + fee), Decimal("10"))

    def test_better_price_still_obeys_minute_goal_and_red_card(self):
        self.assertFalse(self.plan("0.77", minute=70).decision.eligible)
        self.assertFalse(self.plan("0.77", score={"home": 1, "away": 0}).decision.eligible)
        self.assertFalse(self.plan("0.77", cards={"home_red": 0, "away_red": 1}).decision.eligible)

    def test_unknown_fee_takes_nothing_but_the_resting_order_still_works(self):
        self.assertEqual(self.plan("0.86", fee_info=None).decision.reason, "fee_schedule_unknown")
        self.assertTrue(self.plan("0.91", fee_info=None).decision.eligible)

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
