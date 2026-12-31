from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.app.db import Database
from backend.app.live_engine import reconcile_persisted_order, submit_persisted_order
from backend.tests.boti import ready


STAMP = "2026-12-17T10:00:00Z"


def create_buy_intent(db: Database, source_id: str = "7001") -> dict:
    with db.connection() as conn:
        conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        match = {
            "source_match_id": source_id,
            "source": {"fixture_id": int(source_id)},
            "status": "live", "status_short": "1H",
            "score": {"home": 0, "away": 0},
            "cards": {"home_red": 0, "away_red": 0},
            "minute": 20, "added_time": 0,
            "kickoff_utc": STAMP, "updated_at_utc": STAMP,
        }
        conn.execute(
            """INSERT INTO selected_matches
               (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
               VALUES (?,1,?,?,?)""",
            (source_id, json.dumps(match), STAMP, STAMP),
        )
        conn.execute(
            """INSERT INTO match_eligibility
               (source_match_id,state,reason,goal_detected_at_utc,updated_at_utc)
               VALUES (?,'eligible',NULL,NULL,?)""",
            (source_id, STAMP),
        )
    ready(db)
    return db.prepare_live_buy_intent(
        bot_id="A", idempotency_key=f"live-buy:{source_id}:test",
        source_match_id=source_id,
        match_name="Home vs Away",
        market="Over 0.5 Goals YES",
        market_id="market-7",
        condition_id="condition-7",
        asset_id="asset-7",
        match_payload={"source_match_id": source_id},
        request={"side": "BUY", "order_type": "FAK"},
        now_utc=STAMP,
    )


class FakeSDK:
    def __init__(self, response=None, post_error=None, signing_error=None,
                 trades=None, open_orders=None, exchange_order=None):
        self.response = response or {
            "ok": True, "order_id": "exchange-7001", "status": "matched",
            "making_amount": "10", "taking_amount": "20", "trade_ids": [],
        }
        self.post_error = post_error
        self.signing_error = signing_error
        self.trades = [] if trades is None else trades
        self.open_orders = [] if open_orders is None else open_orders
        self.exchange_order = exchange_order
        self.create_calls = 0
        self.post_calls = 0
        self.trade_calls = 0
        self.open_order_calls = 0
        self.get_order_calls = 0

    async def create_market_order(self, **kwargs):
        self.create_calls += 1
        if self.signing_error:
            raise self.signing_error
        return {"signed": True, "kwargs": kwargs}

    async def post_order(self, signed_order):
        self.post_calls += 1
        if self.post_error:
            raise self.post_error
        return self.response

    async def list_account_trades_all(self, *, market, asset_id=None):
        self.trade_calls += 1
        return self.trades

    async def list_wallet_open_orders_all(self):
        self.open_order_calls += 1
        return self.open_orders

    async def get_order(self, order_id):
        self.get_order_calls += 1
        return self.exchange_order


class LiveEnginePrimitiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tmp.name) / "live-engine.sqlite3")
        self.database.initialize()

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_accepted_order_is_signed_then_persisted_and_posted_once(self):
        intent = create_buy_intent(self.database)
        sdk = FakeSDK()
        result = await submit_persisted_order(
            self.database, sdk, order_id=intent["order_id"],
            order_arguments={"side": "BUY", "order_type": "FAK"},
            side="BUY", now_utc=STAMP,
        )
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(sdk.create_calls, 1)
        self.assertEqual(sdk.post_calls, 1)
        with self.database.connection() as conn:
            row = conn.execute(
                "SELECT status,exchange_order_id FROM orders WHERE id=?",
                (intent["order_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "submitted")
        self.assertEqual(row["exchange_order_id"], "exchange-7001")

    async def test_post_timeout_is_unknown_and_never_retried(self):
        intent = create_buy_intent(self.database)
        sdk = FakeSDK(post_error=TimeoutError("timeout"))
        result = await submit_persisted_order(
            self.database, sdk, order_id=intent["order_id"],
            order_arguments={"side": "BUY", "order_type": "FAK"},
            side="BUY", now_utc=STAMP,
        )
        self.assertEqual(result["status"], "submission_unknown")
        queued = self.database.live_orders_requiring_reconciliation()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["status"], "submission_unknown")
        reconciled = await reconcile_persisted_order(
            self.database, sdk, queued[0], reconciled_at_utc=STAMP,
        )
        self.assertEqual(reconciled["status"], "pending")
        self.assertEqual(reconciled["reason"], "waiting_for_polymarket")
        self.assertEqual(sdk.post_calls, 1)
        self.assertEqual(sdk.trade_calls, 0)

    async def test_signing_failure_is_definite_no_submit(self):
        intent = create_buy_intent(self.database)
        sdk = FakeSDK(signing_error=ValueError("invalid signing input"))
        result = await submit_persisted_order(
            self.database, sdk, order_id=intent["order_id"],
            order_arguments={"side": "BUY", "order_type": "FAK"},
            side="BUY", now_utc=STAMP,
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(sdk.post_calls, 0)
        with self.database.connection() as conn:
            row = conn.execute(
                "SELECT status FROM positions WHERE id=?", (intent["position_id"],)
            ).fetchone()
        self.assertEqual(row["status"], "closed")

    async def test_pending_submit_crash_before_post_boundary_is_released_safely(self):
        intent = create_buy_intent(self.database)
        queued = self.database.live_orders_requiring_reconciliation()
        self.assertEqual(queued[0]["status"], "pending_submit")
        sdk = FakeSDK()
        result = await reconcile_persisted_order(
            self.database, sdk, queued[0], reconciled_at_utc=STAMP,
        )
        self.assertEqual(result["status"], "no_fill")
        self.assertEqual(result["reason"], "crashed_before_post_boundary")
        self.assertEqual(self.database.live_orders_requiring_reconciliation(), [])

    async def test_order_404_without_fills_stays_pending_during_grace_period(self):
        intent = create_buy_intent(self.database)
        self.database.mark_live_order_submission(
            intent["order_id"], status="submitted",
            exchange_order_id="exchange-7001", response={"accepted": True},
            submitted_at_utc=STAMP,
        )
        queued = self.database.live_orders_requiring_reconciliation()
        sdk = FakeSDK(exchange_order=None)
        result = await reconcile_persisted_order(
            self.database, sdk, queued[0], reconciled_at_utc=STAMP,
        )
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["reason"], "exchange_order_not_found_within_grace_period")
        self.assertEqual(len(self.database.live_orders_requiring_reconciliation()), 1)

    async def test_missing_submitted_size_keeps_orphaned_fill_unresolved(self):
        intent = create_buy_intent(self.database)
        self.database.mark_live_order_submission(
            intent["order_id"], status="submitted",
            exchange_order_id="exchange-7001", response={"accepted": True},
            submitted_at_utc=STAMP,
        )
        queued = self.database.live_orders_requiring_reconciliation()
        sdk = FakeSDK(
            trades=[{
                "id": "trade-7001", "side": "BUY", "size": "2", "price": "0.5",
                "fee_rate_bps": "0", "trader_side": "TAKER",
                "matched_at": STAMP, "taker_order_id": "exchange-7001",
            }],
            exchange_order=None,
        )
        result = await reconcile_persisted_order(
            self.database, sdk, queued[0], reconciled_at_utc=STAMP,
        )
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["reason"], "submitted_order_amount_missing")
        self.assertEqual(len(self.database.live_orders_requiring_reconciliation()), 1)
        with self.database.connection() as conn:
            position = conn.execute(
                "SELECT filled_shares,status FROM positions WHERE id=?",
                (intent["position_id"],),
            ).fetchone()
        self.assertEqual(position["filled_shares"], "2")
        self.assertEqual(position["status"], "open")

    async def test_complete_wallet_absence_after_grace_confirms_no_fill(self):
        intent = create_buy_intent(self.database)
        self.database.mark_live_order_submission(
            intent["order_id"], status="submitted",
            exchange_order_id="exchange-7001", response={"accepted": True},
            submitted_at_utc=STAMP,
        )
        queued = self.database.live_orders_requiring_reconciliation()
        sdk = FakeSDK(exchange_order=None)
        result = await reconcile_persisted_order(
            self.database, sdk, queued[0], reconciled_at_utc="2026-12-17T10:03:00Z",
        )
        self.assertEqual(result["status"], "no_fill")
        self.assertEqual(sdk.trade_calls, 1)
        self.assertEqual(sdk.open_order_calls, 1)
        self.assertEqual(sdk.get_order_calls, 1)
        with self.database.connection() as conn:
            position = conn.execute(
                "SELECT status FROM positions WHERE id=?", (intent["position_id"],)
            ).fetchone()
            order = conn.execute(
                "SELECT status FROM orders WHERE id=?", (intent["order_id"],)
            ).fetchone()
        self.assertEqual(position["status"], "closed")
        self.assertEqual(order["status"], "no_fill")


    def _create_filled_buy_position(self, shares="10"):
        intent = create_buy_intent(self.database)
        self.database.record_live_order_fills(
            intent["order_id"],
            [{"trade_id": "buy-fill-1", "side": "BUY", "shares": shares,
              "price": "0.80", "fee": "0", "filled_at_utc": STAMP}],
            STAMP, terminal_status="filled",
        )
        return intent

    def _create_sell_intent(self, position_id, shares, key):
        return self.database.prepare_live_sell_intent(
            idempotency_key=key, position_id=position_id,
            request={"side": "SELL", "shares": shares, "asset_id": "asset-7"},
            now_utc=STAMP,
        )

    def test_sell_partial_fill_replay_is_idempotent_and_remaining_shares_can_be_sold(self):
        buy = self._create_filled_buy_position("10")
        sell = self._create_sell_intent(buy["position_id"], "4", "sell-partial-1")
        self.database.mark_live_order_submission(
            sell["order_id"], status="submitted", exchange_order_id="exchange-sell-1",
            response={"accepted": True}, submitted_at_utc=STAMP,
        )
        fill = [{"trade_id": "sell-fill-1", "side": "SELL", "shares": "4",
                 "price": "0.99", "fee": "0", "filled_at_utc": STAMP}]
        self.database.record_live_order_fills(
            sell["order_id"], fill, STAMP, terminal_status="cancelled",
        )
        self.database.record_live_order_fills(
            sell["order_id"], fill, STAMP, terminal_status="cancelled",
        )
        with self.database.connection() as conn:
            position = conn.execute(
                "SELECT status,filled_shares FROM positions WHERE id=?",
                (buy["position_id"],),
            ).fetchone()
        self.assertEqual(position["status"], "open")
        self.assertEqual(float(position["filled_shares"]), 6.0)
        next_sell = self._create_sell_intent(
            buy["position_id"], "6", "sell-remaining-1",
        )
        self.assertTrue(next_sell["created"])

    def test_sell_unknown_no_fill_restores_open_position_without_auto_retry(self):
        buy = self._create_filled_buy_position("10")
        sell = self._create_sell_intent(buy["position_id"], "4", "sell-unknown-1")
        self.database.mark_live_order_submission(
            sell["order_id"], status="submission_unknown", exchange_order_id=None,
            response=None, submitted_at_utc=STAMP, error="timeout", outcome_unknown=True,
        )
        with self.database.connection() as conn:
            position = conn.execute(
                "SELECT status,filled_shares FROM positions WHERE id=?",
                (buy["position_id"],),
            ).fetchone()
        self.assertEqual(position["status"], "open")
        self.assertEqual(float(position["filled_shares"]), 10.0)
        with self.assertRaisesRegex(RuntimeError, "already pending"):
            self._create_sell_intent(buy["position_id"], "10", "sell-must-stay-locked")
        self.database.mark_live_order_reconciled_without_fill(
            sell["order_id"], final_status="no_fill", reconciled_at_utc=STAMP,
        )
        with self.database.connection() as conn:
            position = conn.execute(
                "SELECT status,filled_shares FROM positions WHERE id=?",
                (buy["position_id"],),
            ).fetchone()
        self.assertEqual(position["status"], "open")
        self.assertEqual(float(position["filled_shares"]), 10.0)
        retry = self._create_sell_intent(
            buy["position_id"], "10", "sell-after-confirmed-no-fill",
        )
        self.assertTrue(retry["created"])


class ComplementaryMakerFillTests(unittest.IsolatedAsyncioTestCase):
    async def test_trades_are_not_filtered_by_our_asset(self):
        """A maker fill against a buyer of the other outcome carries the other asset id."""
        seen = {}

        class Stop(Exception):
            pass

        class Sdk:
            async def list_account_trades_all(self, **filters):
                seen.update(filters)
                raise Stop

        order = {"exchange_order_id": "o", "asset_id": "over", "condition_id": "c", "side": "BUY"}
        with self.assertRaises(Stop):
            await reconcile_persisted_order(None, Sdk(), order, reconciled_at_utc="2026-12-24T09:00:00Z")
        self.assertEqual(seen, {"market": "c"})

if __name__ == "__main__":
    unittest.main()
