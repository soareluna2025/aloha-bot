"""A redemption whose answer was lost: settled from Polymarket's own records, never paid twice."""
from __future__ import annotations

import unittest
from datetime import timedelta
from decimal import Decimal

from backend.app.live_worker import HALF_CONFIRM_SECONDS, REDEEM_HELD_READS, REDEEM_RETRY_AFTER_SECONDS, _iso, _utc_now
from backend.tests.test_limit_orders import LimitFlowTests, RestingSDK

SHARES = "117.64"


class RedeemSDK(RestingSDK):
    lost_answers = 1
    redeemed = False
    activity_visible = True
    activity_error = None
    can_redeem = True

    async def redeem_positions(self, *, condition_id):
        self.redeem_calls.append(condition_id)
        if len(self.redeem_calls) <= self.lost_answers:
            raise TimeoutError("no answer")
        self.redeemed, self.positions = True, []
        return {"transaction_hash": "0xsecond"}

    async def list_market_redeems(self, condition_id):
        if self.activity_error:
            raise self.activity_error
        if not self.redeemed or not self.activity_visible:
            return []
        return [{"type": "REDEEM", "condition_id": condition_id, "amount": SHARES,
                 "transaction_hash": "0xfirst", "timestamp": _iso(_utc_now())}]


class RedeemRecoveryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = LimitFlowTests.asyncSetUp
    asyncTearDown = LimitFlowTests.asyncTearDown
    start = LimitFlowTests.start
    rows = LimitFlowTests.rows

    async def cycle(self, engine):
        engine._last_position_sync = None
        await LimitFlowTests.cycle(self, engine)

    async def lose_the_answer(self):
        """Buy, win, redeem; the answer to the redemption never arrives."""
        engine = self.start(min_sell_price_cents_x100=9950)
        self.sdk.__class__ = RedeemSDK
        await self.cycle(engine)
        self.sdk.fill("order-1", SHARES)
        self.sdk.positions = [{"asset_id": "111", "condition_id": "0xcond", "current_size": SHARES}]
        await self.cycle(engine)
        self.sdk.market = {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"},
                           "outcomes": {"yes": {"price": "1"}}}
        await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))
        self.assertEqual(self.sdk.redeem_calls, ["0xcond"])
        return engine

    def status(self):
        row = self.rows("""SELECT p.status,m.redeem_status FROM positions p
                           JOIN live_position_metadata m ON m.position_id=p.id""")[0]
        return row["status"], row["redeem_status"]

    def age(self, seconds):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_position_metadata SET updated_at_utc=?",
                         (_iso(_utc_now() - timedelta(seconds=seconds)),))

    def settlements(self):
        return [row["amount"] for row in self.rows(
            "SELECT amount FROM capital_ledger WHERE event_type='settlement'")]

    def assert_settled_once(self, tx_hash, calls):
        self.assertEqual(self.status(), ("closed", "redeemed"))
        self.assertEqual(self.rows("SELECT redeem_tx_hash AS tx FROM live_position_metadata"), [{"tx": tx_hash}])
        self.assertEqual(self.settlements(), [SHARES])
        self.assertEqual(len(self.rows("SELECT 1 FROM operations WHERE type='REDEEM'")), 1)
        self.assertEqual(len(self.rows(
            "SELECT 1 FROM telegram_outbox WHERE event_id LIKE 'live-redeem:v1:%'")), 1)
        self.assertEqual(len(self.sdk.redeem_calls), calls)

    async def test_money_arrived_closes_the_position_without_a_second_redemption(self):
        engine = await self.lose_the_answer()
        self.sdk.redeemed, self.sdk.positions = True, []
        for _ in range(3):
            await self.cycle(engine)
        self.assert_settled_once("0xfirst", calls=1)
        self.assertEqual(self.db.live_open_positions(), [])

    async def test_money_arrived_is_settled_while_the_bot_is_stopped(self):
        engine = await self.lose_the_answer()
        self.sdk.redeemed, self.sdk.positions = True, []
        await engine.request_stop(self.stamp)
        engine._sdk, engine._last_position_sync = self.sdk, None
        await engine.sync_while_stopped()
        self.assert_settled_once("0xfirst", calls=1)

    async def buy_then_cancelled_match(self, lost_answers):
        engine = self.start(min_sell_price_cents_x100=9950)
        self.sdk.__class__, self.sdk.lost_answers = RedeemSDK, lost_answers
        await self.cycle(engine)
        self.sdk.fill("order-1", SHARES)
        self.sdk.positions = [{"asset_id": "111", "condition_id": "0xcond", "current_size": SHARES}]
        await self.cycle(engine)
        self.sdk.market = {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"},
                           "outcomes": {"yes": {"price": "0.5"}}}
        for _ in range(3):
            await self.cycle(engine)
        # Half a dollar is believed only after it stays the same for a while; no alert and no money until then.
        self.assertEqual((self.status(), self.sdk.redeem_calls, self.settlements()), (("open", "not_started"), [], []))
        engine._half_since = {key: since - timedelta(seconds=HALF_CONFIRM_SECONDS) for key, since in engine._half_since.items()}
        await self.cycle(engine)
        return engine

    def assert_half_settled_once(self):
        half = str(Decimal(SHARES) / 2)
        self.assertEqual(self.status(), ("closed", "redeemed"))
        self.assertEqual([Decimal(amount) for amount in self.settlements()], [Decimal(half)])
        self.assertEqual([Decimal(row["amount"]) for row in self.rows("SELECT amount FROM operations WHERE type='REDEEM'")], [Decimal(half)])
        self.assertEqual([(row["bot_id"], Decimal(row["amount"])) for row in self.rows(
            "SELECT bot_id,amount FROM bot_ledger WHERE amount LIKE '58.82%'")], [("A", Decimal(half))])  # back to its own bot
        messages = self.rows("SELECT message FROM telegram_outbox WHERE event_id LIKE 'live-redeem:v1:%'")
        self.assertEqual(len(messages), 1)
        self.assertIn("MECI ANULAT", messages[0]["message"])
        self.assertEqual(self.db.live_open_positions(), [])

    async def test_a_cancelled_match_is_paid_half_and_the_bot_is_free_again(self):
        engine = await self.buy_then_cancelled_match(0)
        self.assert_half_settled_once()
        await self.cycle(engine)
        self.assertEqual(len(self.sdk.redeem_calls), 1)
        self.assertFalse(any("market_resolved_without_clear_winner" in event for event, _ in self.telegram.messages))

    async def test_a_cancelled_match_whose_answer_was_lost_is_still_booked_at_half(self):
        engine = await self.buy_then_cancelled_match(1)
        self.assertEqual((self.status(), self.settlements()), (("open", "reconciliation_required"), []))
        self.sdk.redeemed, self.sdk.positions = True, []
        self.sdk.market["outcomes"]["yes"]["price"] = None   # the result cannot be read now: no amount is guessed
        await self.cycle(engine)
        self.assertEqual((self.status(), self.settlements()), (("open", "reconciliation_required"), []))
        self.sdk.market["outcomes"]["yes"]["price"] = "0.5"
        for _ in range(3):
            await self.cycle(engine)
        self.assert_half_settled_once()
        self.assertEqual(len(self.sdk.redeem_calls), 1)

    async def test_any_other_price_is_never_paid_or_closed(self):
        engine = self.start(min_sell_price_cents_x100=9950)
        self.sdk.__class__, self.sdk.lost_answers = RedeemSDK, 0
        await self.cycle(engine)
        self.sdk.fill("order-1", SHARES)
        self.sdk.positions = [{"asset_id": "111", "condition_id": "0xcond", "current_size": SHARES}]
        await self.cycle(engine)
        for price in ("0.45", "0.51", "0.98", None):
            self.sdk.market = {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"}, "outcomes": {"yes": {"price": price}}}
            await self.cycle(engine)
            self.assertEqual(engine._half_since, {})
        self.assertEqual((self.status(), self.sdk.redeem_calls, self.settlements()), (("open", "not_started"), [], []))

    async def test_no_second_redemption_while_the_first_can_still_go_through(self):
        engine = await self.lose_the_answer()
        self.age(REDEEM_RETRY_AFTER_SECONDS - 30)
        for _ in range(10):
            await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))
        self.assertEqual(len(self.sdk.redeem_calls), 1)
        self.assertEqual(self.settlements(), [])

    async def test_expired_redemption_is_sent_again_and_booked_once(self):
        engine = await self.lose_the_answer()
        self.age(REDEEM_RETRY_AFTER_SECONDS + 1)
        for _ in range(REDEEM_HELD_READS - 1):
            await self.cycle(engine)
        self.assertEqual(len(self.sdk.redeem_calls), 1)
        for _ in range(3):
            await self.cycle(engine)
        self.assert_settled_once("0xsecond", calls=2)
        self.assertTrue(any(":redeem-retry:" in event for event, _ in self.telegram.messages))

    async def test_stopped_bot_never_sends_the_second_redemption(self):
        engine = await self.lose_the_answer()
        self.age(REDEEM_RETRY_AFTER_SECONDS + 1)
        await engine.request_stop(self.stamp)
        engine._sdk = self.sdk
        for _ in range(REDEEM_HELD_READS + 3):
            engine._last_position_sync = None
            await engine.sync_while_stopped()
        self.assertEqual(self.status(), ("open", "not_started"))
        self.assertEqual(len(self.sdk.redeem_calls), 1)

    async def test_missing_shares_without_a_record_stay_locked_and_raise_an_alert(self):
        engine = await self.lose_the_answer()
        self.sdk.redeemed, self.sdk.positions, self.sdk.activity_visible = True, [], False
        self.age(3600)
        for _ in range(6):
            await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))
        self.assertEqual(len(self.sdk.redeem_calls), 1)
        self.assertTrue(any(":redeem_unproven:" in event for event, _ in self.telegram.messages))
        self.sdk.activity_visible = True
        await self.cycle(engine)
        self.assert_settled_once("0xfirst", calls=1)

    async def test_unreadable_activity_is_never_taken_as_proof(self):
        engine = await self.lose_the_answer()
        self.age(3600)
        self.sdk.activity_error = ConnectionError("offline")
        for _ in range(6):
            await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))
        self.assertEqual(len(self.sdk.redeem_calls), 1)

    async def test_other_or_older_redemptions_are_not_proof(self):
        engine = await self.lose_the_answer()
        good = {"type": "REDEEM", "condition_id": "0xcond", "amount": SHARES,
                "transaction_hash": "0xother", "timestamp": _iso(_utc_now())}
        rows = [{**good, "condition_id": "0xelse"}, {**good, "amount": "0"}, {**good, "type": "MERGE"},
                {**good, "timestamp": _iso(_utc_now() - timedelta(days=2))}]

        async def unrelated(_condition_id):
            return rows

        self.sdk.list_market_redeems = unrelated
        await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))

    async def test_interrupted_submission_is_recovered_without_a_restart(self):
        engine = await self.lose_the_answer()
        with self.db.connection() as conn:
            conn.execute("UPDATE live_position_metadata SET redeem_status='submitting'")
        self.sdk.redeemed, self.sdk.positions = True, []
        await self.cycle(engine)
        self.assertEqual(self.status(), ("open", "reconciliation_required"))
        await self.cycle(engine)
        self.assert_settled_once("0xfirst", calls=1)
