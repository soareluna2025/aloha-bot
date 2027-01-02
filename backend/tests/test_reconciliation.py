from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from polymarket.errors import RequestRejectedError

from backend.app.db import Database
from backend.app.live_engine import reconcile_persisted_order, submit_persisted_order
from backend.app.live_worker import LiveTradingEngine
from backend.app.reconciliation import describe_error, is_definite_refusal
from backend.tests.boti import ready

WALLET = "0xWallet"


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def rejection(message: str, status: int) -> RequestRejectedError:
    """Built without the SDK constructor, whose signature differs between releases."""
    error = RequestRejectedError.__new__(RequestRejectedError)
    Exception.__init__(error, message)
    for name, value in (("status", status), ("code", None), ("restriction", None)):
        object.__setattr__(error, name, value)
    return error


class SDK:
    wallet_address = WALLET

    def __init__(self):
        self.trades, self.open_orders, self.positions = [], [], []
        self.post_error = None
        self.cancelled = []
        self.redeems, self.redeemed = [], []
        self.market = {"state": {"closed": False}}

    def resolve(self, yes, status="resolved"):
        self.market = {"state": {"closed": True}, "resolution": {"resolution_status": status},
                       "outcomes": {"yes": {"price": yes}}}

    async def get_market(self, *, id):
        return self.market

    async def list_market_redeems(self, condition_id):
        return list(self.redeems)

    async def redeem_positions(self, *, condition_id):
        self.redeemed.append(condition_id)

    async def create_limit_order(self, **kwargs):
        return {"signed": True}

    async def post_order(self, signed):
        raise self.post_error

    async def list_account_trades_all(self, **filters):
        return list(self.trades)

    async def list_wallet_open_orders_all(self):
        return list(self.open_orders)

    async def list_positions_all(self):
        return list(self.positions)

    async def get_order(self, order_id):
        return None

    async def cancel_wallet_orders(self, order_ids):
        self.cancelled.extend(order_ids)


class Telegram:
    def __init__(self):
        self.messages = []

    def enqueue(self, event_id, message):
        self.messages.append((event_id, message))
        return True


def sale(order_id: str, when: datetime, shares: str = "8.81", price: str = "0.99") -> dict:
    return {"id": "trade-" + order_id, "taker_order_id": order_id, "trader_side": "TAKER",
            "side": "SELL", "asset_id": "asset-1", "size": shares, "price": price,
            "fee_rate_bps": "0", "status": "CONFIRMED", "match_time": iso(when)}


class ReconciliationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "r.sqlite3")
        self.db.initialize()
        ready(self.db, amount="100", mode="fixed", stake=100)
        self.opened = datetime.now(timezone.utc) - timedelta(minutes=20)
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            conn.execute(
                """INSERT INTO selected_matches
                   (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES ('1',1,'{}',?,?)""", (iso(self.opened), iso(self.opened)))
            conn.execute(
                """INSERT INTO match_eligibility (source_match_id,state,updated_at_utc)
                   VALUES ('1','eligible',?)""", (iso(self.opened),))
        buy = self.db.prepare_live_buy_intent(
            bot_id="A", idempotency_key="buy-1", source_match_id="1", match_name="A vs B",
            market="Over 0.5 Goals YES", market_id="m", condition_id="c", asset_id="asset-1",
            match_payload={}, request={"side": "BUY", "size": "8.81"}, now_utc=iso(self.opened))
        self.db.mark_live_order_submission(
            buy["order_id"], status="submitted", exchange_order_id="entry",
            response={"accepted": True}, submitted_at_utc=iso(self.opened))
        self.db.record_live_order_fills(
            buy["order_id"], [{"trade_id": "t-buy", "side": "BUY", "shares": "8.81",
                               "price": "0.92", "fee": "0", "filled_at_utc": iso(self.opened)}],
            iso(self.opened), terminal_status="filled")
        self.position_id = self.db.live_open_positions()[0]["id"]
        self.sdk = SDK()
        self.sdk.positions = [{"asset_id": "asset-1", "condition_id": "c", "current_size": "8.81"}]
        self.telegram = Telegram()
        self.engine = LiveTradingEngine(self.db, None, self.telegram, execution_enabled=True)
        self.now = datetime.now(timezone.utc)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def post_sell(self, error):
        self.sdk.post_error = error
        arguments = {"asset_id": "asset-1", "side": "SELL", "price": "0.99", "size": "8.81"}
        intent = self.db.prepare_live_sell_intent(
            idempotency_key="sell-1", position_id=self.position_id, request=arguments,
            now_utc=iso(self.now))
        return await submit_persisted_order(
            self.db, self.sdk, order_id=intent["order_id"], order_arguments=arguments,
            side="SELL", now_utc=iso(self.now))

    async def reconcile(self, after_seconds):
        order = self.db.live_orders_requiring_reconciliation()[0]
        return await reconcile_persisted_order(
            self.db, self.sdk, order,
            reconciled_at_utc=iso(self.now + timedelta(seconds=after_seconds)))

    async def sync(self, after_seconds):
        now = self.now + timedelta(seconds=after_seconds)
        await self.engine._sync_positions(self.sdk, now, iso(now))

    async def test_http_400_is_a_rejection_and_keeps_the_reason(self):
        result = await self.post_sell(rejection("not enough balance / allowance", 400))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(self.db.live_orders_requiring_reconciliation(), [])
        with self.db.connection() as conn:
            saved = json.loads(conn.execute(
                "SELECT response_json FROM live_order_metadata WHERE response_json LIKE '%post%'"
            ).fetchone()[0])
        self.assertEqual(saved["status"], 400)
        self.assertIn("not enough balance", saved["message"])

    async def sell_attempts(self, answers):
        """The engine follows the bought position; ``answers``: what Polymarket says to each SELL, in turn."""
        sent = []

        async def create(**kwargs):
            return kwargs

        async def post(signed):
            sent.append(signed)
            raise answers[len(sent) - 1]

        async def book(*, asset_id):
            return {"tick_size": "0.01", "min_order_size": "5"}

        self.sdk.create_limit_order, self.sdk.post_order, self.sdk.get_order_book = create, post, book
        self.engine._trading_allowed = True

        async def at(second):
            now = self.now + timedelta(seconds=second)
            for position in self.db.live_open_positions():
                await self.engine._manage_position(
                    self.sdk, position, pending=self.db.live_orders_requiring_reconciliation(), now=now, now_utc=iso(now))
            return len(sent)
        return sent, at

    async def test_the_first_refused_sell_is_tried_again_after_a_few_seconds(self):
        sent, at = await self.sell_attempts([rejection("not enough balance / allowance", 400)] * 5)
        self.sdk.positions[0]["current_size"] = "5.5"  # part of the shares is still on its way to the wallet
        self.assertEqual([await at(second) for second in (0, 1, 2)], [1, 1, 1])
        self.assertEqual(await at(4), 2)
        self.assertEqual(str(sent[1]["size"]), "8.81")  # the quick retry never leaves shares behind
        # After the second refusal the pauses are the ones from before, and only what the wallet holds is offered.
        self.assertEqual([await at(second) for second in (8, 20, 33)], [2, 2, 2])
        self.assertEqual(await at(35), 3)
        self.assertEqual(Decimal(str(sent[2]["size"])), Decimal("5.5"))
        self.assertEqual([await at(second) for second in (66, 150, 156)], [3, 3, 4])

    async def test_an_unknown_answer_never_leads_to_a_second_sell(self):
        for error in (TimeoutError("timeout"), rejection("boom", 500), rejection("order is duplicated", 400)):
            with self.subTest(error=str(error)):
                await self.asyncTearDown()
                await self.asyncSetUp()
                sent, at = await self.sell_attempts([error] * 3)
                self.assertEqual([await at(second) for second in (0, 4, 31, 600)], [1, 1, 1, 1])
                self.assertEqual((await self.reconcile(130))["status"], "no_fill")  # cleared up: it never got there
                self.assertEqual(await at(631), 2)

    async def test_a_refusal_after_an_unknown_answer_was_cleared_up_starts_from_the_short_pause(self):
        sent, at = await self.sell_attempts([TimeoutError("timeout"), rejection("not enough balance", 400), rejection("x", 400)])
        self.assertEqual(await at(0), 1)
        await self.reconcile(130)
        self.assertEqual([await at(second) for second in (131, 132, 135)], [2, 2, 3])

    async def test_server_error_and_duplicate_are_not_definite(self):
        self.assertFalse(is_definite_refusal(rejection("boom", 500)))
        self.assertFalse(is_definite_refusal(rejection("order is duplicated", 400)))
        self.assertNotIn("a" * 64, describe_error(ValueError("key 0x" + "a" * 64))["message"])

    async def test_unknown_order_absent_from_polymarket_is_released(self):
        await self.post_sell(TimeoutError("timeout"))
        self.assertEqual((await self.reconcile(30))["status"], "pending")
        self.assertEqual((await self.reconcile(130))["status"], "no_fill")
        self.assertEqual(self.db.live_orders_requiring_reconciliation(), [])
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_unknown_order_that_filled_is_recovered(self):
        await self.post_sell(TimeoutError("timeout"))
        self.sdk.trades = [sale("lost-id", self.now + timedelta(seconds=1))]
        self.assertEqual((await self.reconcile(130))["reason"], "found_in_account_trades")
        await self.reconcile(131)
        self.assertEqual(self.db.live_open_positions(), [])

    async def test_unknown_order_still_resting_is_recovered(self):
        await self.post_sell(TimeoutError("timeout"))
        self.sdk.open_orders = [{"id": "resting", "created_at": iso(self.now), "asset_id": "asset-1", "side": "SELL",
                                 "price": "0.99", "original_size": "8.81"}]
        self.assertEqual((await self.reconcile(1))["reason"], "found_resting_on_polymarket")
        self.assertEqual(self.db.live_orders_requiring_reconciliation()[0]["exchange_order_id"], "resting")

    async def test_manual_sale_closes_the_position(self):
        self.sdk.trades = [sale("manual", self.now - timedelta(seconds=30))]
        await self.sync(0)
        await self.sync(20)
        self.assertEqual(self.db.live_open_positions(), [])
        with self.db.connection() as conn:
            texts = [row["message"] for row in conn.execute(
                "SELECT message FROM telegram_outbox WHERE event_id LIKE 'live-sell:v1:%'")]
        self.assertEqual(sum("în afara botului" in text for text in texts), 1)

    async def test_direct_sale_by_hand_pays_the_market_fee(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_order_metadata SET request_json=json_set(request_json,'$.fee',json(?))",
                         (json.dumps({"supported": True, "rate": "0.05", "exponent": "1", "taker_only": True}),))
        self.sdk.trades = [sale("manual", self.now - timedelta(seconds=30), price="0.90")]
        await self.sync(0)
        with self.db.connection() as conn:
            self.assertEqual(Decimal(conn.execute("SELECT fee FROM order_fills WHERE side='SELL'").fetchone()[0]), Decimal("0.03965"))

    async def test_stuck_sell_after_manual_sale_clears_by_itself(self):
        self.sdk.trades = [sale("manual", self.now - timedelta(seconds=30), price="0.98")]
        await self.post_sell(TimeoutError("timeout"))
        self.assertEqual((await self.reconcile(130))["status"], "no_fill")
        await self.sync(131)
        self.assertEqual(self.db.live_open_positions(), [])
        self.assertEqual(self.db.live_orders_requiring_reconciliation(), [])

    async def test_maker_sale_by_this_wallet_is_recorded(self):
        self.sdk.trades = [{
            "id": "t-maker", "trader_side": "MAKER", "side": "BUY", "status": "CONFIRMED",
            "match_time": iso(self.now), "maker_orders": [{
                "order_id": "manual", "maker_address": WALLET.lower(), "side": "SELL",
                "asset_id": "asset-1", "matched_amount": "8.81", "price": "0.99"}]}]
        await self.sync(0)
        self.assertEqual(self.db.live_open_positions(), [])

    # ---- shares gone from the wallet: the result of the market is always written down --------

    def saved(self):
        with self.db.connection() as conn:
            row = dict(conn.execute("""SELECT p.status,m.redeem_status FROM positions p
                                       JOIN live_position_metadata m ON m.position_id=p.id""").fetchone())
            row["operations"] = [tuple(item) for item in conn.execute(
                "SELECT type,amount FROM operations WHERE type IN ('LOST','REDEEM')")]
            row["messages"] = [item["message"] for item in conn.execute(
                "SELECT message FROM telegram_outbox WHERE message LIKE '%POZIȚIE%' OR message LIKE '%MECI ANULAT%'")]
            row["settled"] = [item["amount"] for item in conn.execute(
                "SELECT amount FROM capital_ledger WHERE event_type='settlement'")]
        return row

    async def gone(self, *seconds):
        self.sdk.positions = []
        for second in seconds or (0, 20, 200, 320):
            await self.sync(second)

    async def test_missing_shares_of_a_lost_market_are_a_loss(self):
        self.sdk.resolve("0")
        await self.gone(0, 20, 200)
        self.assertEqual(len(self.db.live_open_positions()), 1)
        await self.sync(320)
        saved = self.saved()
        self.assertEqual((saved["status"], saved["redeem_status"], saved["operations"]), ("closed", "lost", [("LOST", "0")]))
        self.assertIn("POZIȚIE PIERDUTĂ", saved["messages"][0])
        self.assertIn("−8,11", saved["messages"][0])

    async def test_win_redeemed_by_hand_is_recorded_as_a_win(self):
        self.sdk.resolve("1")
        self.sdk.redeems = [{"type": "REDEEM", "transaction_hash": "0xhand", "condition_id": "c", "amount": "8.81",
                             "timestamp": iso(self.now)}]
        await self.gone()
        saved = self.saved()
        self.assertEqual((saved["status"], saved["redeem_status"], saved["operations"], saved["settled"]),
                         ("closed", "redeemed", [("REDEEM", "8.81")], ["8.81"]))
        self.assertIn("POZIȚIE CÂȘTIGATĂ", saved["messages"][0])
        self.assertEqual(self.sdk.redeemed, [])

    async def test_a_cancelled_match_redeemed_by_hand_is_booked_at_half(self):
        self.sdk.resolve("0.5")
        self.sdk.redeems = [{"type": "REDEEM", "transaction_hash": "0xhand", "condition_id": "c", "amount": "4.405",
                             "timestamp": iso(self.now)}]
        await self.gone()
        saved = self.saved()
        self.assertEqual((saved["status"], saved["redeem_status"], saved["operations"], saved["settled"]),
                         ("closed", "redeemed", [("REDEEM", "4.405")], ["4.405"]))
        self.assertIn("MECI ANULAT", saved["messages"][0])

    async def test_unknown_result_is_to_verify_and_never_closed(self):
        for market in (("open", None), ("1", "resolved"), ("0.5", "resolved"), ("0", "proposed")):   # won, but no redemption found
            with self.subTest(market=market):
                await self.asyncTearDown()
                await self.asyncSetUp()
                if market[1]:
                    self.sdk.resolve(*market)
                with self.assertLogs("backend.app.live_worker", "WARNING"):
                    await self.gone()
                await self.sync(340)
                saved = self.saved()
                self.assertEqual((saved["status"], saved["redeem_status"], saved["operations"]), ("open", "not_started", []))
                self.assertTrue(any("rezultatul nu este cunoscut" in text for _, text in self.telegram.messages))
                with self.db.connection() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log WHERE event_type='live_position_check_needed'"
                                                  ).fetchone()[0], 1)
                self.sdk.resolve("0")   # the result appears later: recorded by itself
                await self.sync(360)
                self.assertEqual(self.saved()["redeem_status"], "lost")

    async def test_stopped_bot_records_the_result_without_orders_or_redemption(self):
        for yes, held, expected in (("0", True, "lost"), ("0", False, "lost"), ("1", True, "not_started")):
            with self.subTest(yes=yes, held=held):
                await self.asyncTearDown()
                await self.asyncSetUp()
                with self.db.connection() as conn:
                    conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
                self.sdk.resolve(yes)
                if not held:
                    self.sdk.positions = []
                await self.sync(0)
                saved = self.saved()
                self.assertEqual(saved["redeem_status"], expected)
                self.assertEqual(saved["status"], "closed" if expected == "lost" else "open")
                self.assertEqual((self.sdk.redeemed, self.sdk.cancelled), ([], []))

    async def test_short_data_lag_changes_nothing(self):
        held = self.sdk.positions
        self.sdk.positions = []
        await self.sync(0)
        self.sdk.positions = held
        await self.sync(100)
        self.sdk.positions = []
        await self.sync(320)
        self.assertEqual(len(self.db.live_open_positions()), 1)

    async def test_stopped_bot_still_syncs_without_orders(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        self.sdk.trades = [sale("manual", self.now)]
        self.engine._sdk = self.sdk
        self.assertTrue(await self.engine.sync_while_stopped())
        self.assertEqual(self.db.live_open_positions(), [])
        self.assertTrue(await self.engine.sync_while_stopped())      # the sale may still be cancelled
        with patch("backend.app.live_worker._utc_now", return_value=self.now + timedelta(hours=2)):
            self.assertFalse(await self.engine.sync_while_stopped())

    async def test_alignment_survives_a_later_order_event(self):
        self.db.align_live_position_shares(self.position_id, Decimal("5"), iso(self.now))
        arguments = {"asset_id": "asset-1", "side": "SELL", "price": "0.99", "size": "5"}
        intent = self.db.prepare_live_sell_intent(
            idempotency_key="sell-2", position_id=self.position_id, request=arguments,
            now_utc=iso(self.now))
        self.db.mark_live_order_reconciled_without_fill(
            intent["order_id"], final_status="no_fill", reconciled_at_utc=iso(self.now))
        self.assertEqual(Decimal(self.db.live_open_positions()[0]["filled_shares"]), Decimal("5"))

    async def test_failed_maker_trade_does_not_lock_the_order(self):
        await self.post_sell(TimeoutError("timeout"))
        self.sdk.trades = [{"id": "f", "trader_side": "MAKER", "status": "FAILED",
                            "match_time": iso(self.now)}]
        self.assertEqual((await self.reconcile(130))["status"], "no_fill")

    async def test_older_identical_order_is_not_adopted(self):
        await self.post_sell(TimeoutError("timeout"))
        self.sdk.open_orders = [{"id": "mine", "asset_id": "asset-1", "side": "SELL", "price": "0.99",
                                 "original_size": "8.81",
                                 "created_at": iso(self.now - timedelta(minutes=5))}]
        self.assertEqual((await self.reconcile(130))["status"], "no_fill")

    async def test_rounding_in_the_trade_price_still_matches_the_order(self):
        await self.post_sell(TimeoutError("timeout"))
        self.sdk.trades = [sale("lost-id", self.now, price="0.9899999947367008")]
        self.assertEqual((await self.reconcile(130))["reason"], "found_in_account_trades")

    async def test_sync_messages_reach_the_telegram_outbox(self):
        for kind in ("outside-sale", "aligned", "resolved"):
            self.assertTrue(self.db.enqueue_telegram_notification(
                f"live-sync:v1:{kind}:x", "mesaj", iso(self.now)))
        claimed = self.db.claim_telegram_notifications(iso(self.now + timedelta(seconds=1)), limit=50)
        self.assertEqual(sum(item["event_id"].startswith("live-sync:") for item in claimed), 3)


if __name__ == "__main__":
    unittest.main()
