import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database


def mark_live_eligible(db: Database, source_match_id: str, stamp: str) -> None:
    with db.connection() as conn:
        match = {
            "source_match_id": source_match_id,
            "source": {"fixture_id": int(source_match_id)},
            "status": "live", "status_short": "1H",
            "score": {"home": 0, "away": 0},
            "cards": {"home_red": 0, "away_red": 0},
            "minute": 20, "added_time": 0,
            "kickoff_utc": stamp, "updated_at_utc": stamp,
        }
        conn.execute(
            """INSERT OR IGNORE INTO selected_matches
               (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
               VALUES (?,(SELECT COALESCE(MAX(selection_order),0)+1 FROM selected_matches),?,?,?)""",
            (source_match_id, json.dumps(match), stamp, stamp),
        )
        conn.execute(
            """INSERT INTO match_eligibility
               (source_match_id,state,reason,goal_detected_at_utc,updated_at_utc)
               VALUES (?,'eligible',NULL,NULL,?)""",
            (source_match_id, stamp),
        )


class DatabaseFoundationTests(unittest.TestCase):
    def test_initialization_creates_empty_truthful_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            db.initialize()
            self.assertEqual(db.health()["status"], "connected")
            snapshot = db.dashboard()
            self.assertEqual(snapshot["bot"]["state"], "stopped")
            self.assertFalse(snapshot["bot"]["can_start"])
            self.assertIsNone(snapshot["capital"]["available"])
            self.assertIsNone(snapshot["capital"]["locked"])
            self.assertIsNone(snapshot["capital"]["net_profit"])
            self.assertIsNone(snapshot["active_position"])
            self.assertIsNone(snapshot["next_match"])
            self.assertEqual(snapshot["selected_matches"], [])
            self.assertEqual(snapshot["operations"], [])
            self.assertEqual(snapshot["connectivity"]["sqlite"]["status"], "connected")
            self.assertIsNotNone(snapshot["connectivity"]["sqlite"]["checked_at_utc"])

    def test_stop_remains_disabled_without_execution_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stop.sqlite3")
            db.initialize()
            with db.connection() as conn:
                conn.execute("UPDATE bot_state SET state='running' WHERE id=1")
            snapshot = db.dashboard()
            self.assertEqual(snapshot["bot"]["state"], "running")
            self.assertFalse(snapshot["bot"]["can_stop"])


    def test_paper_open_matches_returns_entry_snapshot_until_position_closes(self):
        from backend.app.paper import PaperEngine, polymarket_fee_calculator
        from decimal import Decimal
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "paper-open.sqlite3")
            db.initialize()
            engine = PaperEngine(db)
            engine.configure_balance(Decimal("20"), "paper-fund")
            self.assertTrue(engine.start("paper-start")["ok"])
            now = datetime.now(timezone.utc)
            stamp = now.isoformat().replace("+00:00", "Z")
            match = {
                "source_match_id": "991", "source": {"fixture_id": 991},
                "kickoff_utc": "2026-12-15T10:00:00Z", "updated_at_utc": stamp,
                "status": "live", "status_short": "1H", "minute": 10,
                "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
            }
            market = {
                "status": "matched", "market_scope": "over_0_5_goals_yes",
                "quote_valid": True, "quote_connection": "websocket", "quote_confirmed_at_utc": stamp,
                "book": {"depth_valid": True, "best_ask": "0.80", "asks": [{"price": "0.80", "size": "100"}]},
            }
            fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))
            opened = engine.open_position(match, market, fee, "paper-buy", now)
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(db.paper_open_matches()[0]["source_match_id"], "991")

    def test_initialization_is_idempotent_and_adds_aloha_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            db.initialize()
            db.initialize()
            self.assertEqual(db.health()["schema_version"], 11)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("order_fills", tables)
            self.assertIn("capital_ledger", tables)
            self.assertIn("selected_matches", tables)

    def test_database_uses_wal_for_concurrent_dashboard_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "wal.sqlite3")
            db.initialize()
            with db.connection() as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(mode).casefold(), "wal")
            self.assertEqual(db.health()["journal_mode"], "wal")

    def test_live_position_snapshot_survives_selected_match_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-position.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            payload = {"source_match_id": "1001", "minute": 30, "status": "live"}
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO positions
                       (id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                       VALUES (?,?,?,?,?,?,?)""",
                    ("position-1", "1001", "Home vs Away", "Over 0.5", "open", stamp, stamp),
                )
                conn.execute(
                    """INSERT INTO live_position_metadata
                       (position_id,source_match_id,market_id,condition_id,asset_id,
                        match_payload_json,updated_at_utc)
                       VALUES (?,?,?,?,?,?,?)""",
                    ("position-1", "1001", "market-1", "condition-1", "asset-1",
                     json.dumps(payload), stamp),
                )
                conn.execute("DELETE FROM selected_matches WHERE source_match_id='1001'")
            self.assertEqual(db.active_position_match_ids(), {"1001"})
            self.assertEqual(db.live_open_matches(), [{
                **payload,
                "eligibility_state": "eligible",
                "eligibility_reason": None,
                "goal_detected_at_utc": None,
                "purchase_suspended": False,
            }])

    def test_live_open_matches_uses_latest_aloha_snapshot_and_var_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-latest-snapshot.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            original = {"source_match_id": "1002", "minute": 20, "score": {"home": 0, "away": 0}}
            latest = {"source_match_id": "1002", "minute": 35, "score": {"home": 1, "away": 0}}
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO positions
                       (id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                       VALUES (?,?,?,?,?,?,?)""",
                    ("position-2", "1002", "Home vs Away", "Over 0.5", "open", stamp, stamp),
                )
                conn.execute(
                    """INSERT INTO live_position_metadata
                       (position_id,source_match_id,market_id,condition_id,asset_id,
                        match_payload_json,updated_at_utc)
                       VALUES (?,?,?,?,?,?,?)""",
                    ("position-2", "1002", "market-2", "condition-2", "asset-2",
                     json.dumps(original), stamp),
                )
                conn.execute(
                    """INSERT INTO match_feed_snapshots
                       (source,source_match_id,payload_json,source_updated_at_utc,received_at_utc)
                       VALUES ('aloha',?,?,?,?)""",
                    ("1002", json.dumps(latest), stamp, stamp),
                )
                conn.execute(
                    """INSERT INTO match_eligibility
                       (source_match_id,state,reason,goal_detected_at_utc,updated_at_utc)
                       VALUES (?,'goal_pending','goal_confirmation_pending',?,?)""",
                    ("1002", stamp, stamp),
                )
            matches = db.live_open_matches()
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["minute"], 35)
            self.assertEqual(matches[0]["score"]["home"], 1)
            self.assertEqual(matches[0]["eligibility_state"], "goal_pending")
            self.assertTrue(matches[0]["purchase_suspended"])

    def test_live_buy_intent_is_atomic_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-intent.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "1001", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            args = {
                "idempotency_key": "live-buy:1001:entry-1",
                "source_match_id": "1001", "match_name": "Home vs Away",
                "market": "Over 0.5 Goals YES", "market_id": "market-1",
                "condition_id": "condition-1", "asset_id": "asset-1",
                "match_payload": {"source_match_id": "1001", "minute": 20},
                "request": {"side": "BUY", "amount": "10", "order_type": "FAK"},
                "now_utc": stamp,
            }
            first = db.prepare_live_buy_intent(**args)
            second = db.prepare_live_buy_intent(**args)
            self.assertTrue(first["created"])
            self.assertFalse(second["created"])
            self.assertEqual(first["order_id"], second["order_id"])
            with db.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
                metadata = conn.execute(
                    "SELECT request_json,reconcile_status FROM live_order_metadata WHERE order_id=?",
                    (first["order_id"],),
                ).fetchone()
            self.assertEqual(json.loads(metadata["request_json"])["amount"], "10")
            self.assertEqual(metadata["reconcile_status"], "pending")

    def test_live_buy_intent_refuses_second_active_position_and_stopped_bot(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-guard.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "1001", stamp)
            args = {
                "idempotency_key": "live-buy:1001:entry-1",
                "source_match_id": "1001", "match_name": "Home vs Away",
                "market": "Over 0.5 Goals YES", "market_id": "market-1",
                "condition_id": "condition-1", "asset_id": "asset-1",
                "match_payload": {"source_match_id": "1001"},
                "request": {"side": "BUY"}, "now_utc": stamp,
            }
            with self.assertRaisesRegex(RuntimeError, "not explicitly armed"):
                db.prepare_live_buy_intent(**args)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            db.prepare_live_buy_intent(**args)
            second = dict(args, idempotency_key="live-buy:1002:entry-1", source_match_id="1002")
            with self.assertRaisesRegex(RuntimeError, "another LIVE position"):
                db.prepare_live_buy_intent(**second)

    def test_live_buy_fill_triggers_queue_warning_without_new_aloha_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-queue-fill-alert.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
                for index in range(1, 12):
                    source_id = str(8100 + index)
                    payload = {
                        "source_match_id": source_id, "status": "live",
                        "status_short": "LIVE", "minute": 10,
                        "score": {"home": 0, "away": 0},
                    }
                    conn.execute(
                        """INSERT INTO selected_matches
                           (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                           VALUES (?,?,?,?,?)""",
                        (source_id, index, json.dumps(payload), stamp, stamp),
                    )
                    conn.execute(
                        """INSERT INTO match_eligibility
                           (source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)""",
                        (source_id, stamp),
                    )
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:queue-fill-alert",
                source_match_id="8101", match_name="Home vs Away",
                market="Over 0.5 Goals YES", market_id="market-queue",
                condition_id="condition-queue", asset_id="asset-queue",
                match_payload={"source_match_id": "8101"},
                request={"side": "BUY", "order_type": "FAK"}, now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="submitted",
                exchange_order_id="exchange-queue",
                response={"accepted": True, "shares": "10"},
                submitted_at_utc=stamp,
            )
            db.record_live_order_fills(
                intent["order_id"],
                [{"trade_id": "fill-queue", "side": "BUY", "shares": "10",
                  "price": "0.5", "fee": "0", "filled_at_utc": stamp}],
                stamp,
            )
            with db.connection() as conn:
                rows = conn.execute(
                    "SELECT event_id,message FROM telegram_outbox WHERE event_id LIKE 'live-queue-low:v1:%'"
                ).fetchall()
                buy_alerts = conn.execute(
                    "SELECT COUNT(*) FROM telegram_outbox WHERE event_id LIKE 'live-buy:v1:%'"
                ).fetchone()[0]
            self.assertEqual(len(rows), 1)
            self.assertIn("au rămas 10 meciuri", rows[0]["message"])
            self.assertEqual(buy_alerts, 1)

    def test_live_redemption_is_one_shot_until_ambiguous_result_is_reconciled(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-redemption.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            mark_live_eligible(db, "9101", stamp)
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:redemption-test",
                source_match_id="9101", match_name="Home vs Away",
                market="Over 0.5 Goals YES", market_id="market-redeem",
                condition_id="condition-redeem", asset_id="asset-redeem",
                match_payload={"source_match_id": "9101"},
                request={"side": "BUY", "order_type": "FAK"}, now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="submitted",
                exchange_order_id="exchange-redeem", response={"accepted": True},
                submitted_at_utc=stamp,
            )
            db.record_live_order_fills(
                intent["order_id"],
                [{"trade_id": "fill-redeem", "side": "BUY", "shares": "5",
                  "price": "0.5", "fee": "0", "filled_at_utc": stamp}],
                stamp,
            )
            position = db.live_open_positions()[0]
            self.assertEqual(position["redeem_status"], "not_started")
            self.assertEqual(position["condition_id"], "condition-redeem")
            db.mark_live_redeem_started(position["id"], stamp)
            with self.assertRaisesRegex(RuntimeError, "already submitted"):
                db.mark_live_redeem_started(position["id"], stamp)
            self.assertEqual(db.recover_live_redeem_submissions(stamp), 1)
            with self.assertRaisesRegex(RuntimeError, "unresolved"):
                db.mark_live_redeem_started(position["id"], stamp)
            db.mark_live_redeem_reconciled(position["id"], "not_started", stamp)
            db.mark_live_redeem_started(position["id"], stamp)
            db.mark_live_redeem_completed(position["id"], "0xredeemtx", stamp)
            with db.connection() as conn:
                row = conn.execute(
                    """SELECT m.redeem_status,m.redeem_tx_hash,p.status AS position_status
                       FROM live_position_metadata m JOIN positions p ON p.id=m.position_id
                       WHERE m.position_id=?""",
                    (position["id"],),
                ).fetchone()
                settlement = conn.execute(
                    "SELECT amount FROM capital_ledger WHERE external_ref=?",
                    ("live-redeem:" + position["id"],),
                ).fetchone()
                alerts = conn.execute(
                    "SELECT COUNT(*) FROM telegram_outbox WHERE event_id=?",
                    (f"live-redeem:v1:{position['id']}",),
                ).fetchone()[0]
            self.assertEqual(row["redeem_status"], "redeemed")
            self.assertEqual(row["redeem_tx_hash"], "0xredeemtx")
            self.assertEqual(row["position_status"], "closed")
            self.assertEqual(settlement["amount"], "5")
            self.assertEqual(alerts, 1)

    def test_live_queue_telegram_alert_fires_at_ten_remaining_once_per_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-queue-alert.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
                for index in range(1, 13):
                    source_id = str(8000 + index)
                    payload = {"source_match_id": source_id, "status_short": "LIVE",
                               "updated_at_utc": stamp}
                    conn.execute(
                        """INSERT INTO selected_matches
                           (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                           VALUES (?,?,?,?,?)""",
                        (source_id, index, json.dumps(payload), stamp, stamp),
                    )
                    eligibility_state = "goal_pending" if index == 12 else "eligible"
                    conn.execute(
                        """INSERT INTO match_eligibility
                           (source_match_id,state,updated_at_utc) VALUES (?,?,?)""",
                        (source_id, eligibility_state, stamp),
                    )
                # A fixture without explicit eligibility must not inflate the remaining queue.
                source_id = "8020"
                payload = {"source_match_id": source_id, "status_short": "LIVE",
                           "updated_at_utc": stamp}
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    (source_id, 20, json.dumps(payload), stamp, stamp),
                )
                for index in range(1, 3):
                    source_id = str(8000 + index)
                    conn.execute(
                        """INSERT INTO positions
                           (id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                           VALUES (?,?,?,?,?,?,?)""",
                        (f"processed-{index}", source_id, "Home vs Away",
                         "Over 0.5", "open", stamp, stamp),
                    )
            first = db.maybe_enqueue_live_queue_low_notification(stamp)
            self.assertEqual(first["remaining"], 10)
            self.assertTrue(first["notified"])
            second = db.maybe_enqueue_live_queue_low_notification(stamp)
            self.assertEqual(second["remaining"], 10)
            self.assertFalse(second["notified"])
            with db.connection() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM telegram_outbox WHERE event_id LIKE 'live-queue-low:v1:%'"
                ).fetchone()[0]
            self.assertEqual(count, 1)

            with db.connection() as conn:
                source_id = "8013"
                payload = {"source_match_id": source_id, "status_short": "LIVE",
                           "updated_at_utc": stamp}
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    (source_id, 13, json.dumps(payload), stamp, stamp),
                )
                conn.execute(
                    """INSERT INTO match_eligibility
                       (source_match_id,state,updated_at_utc) VALUES (?,'eligible',?)""",
                    (source_id, stamp),
                )
            above = db.maybe_enqueue_live_queue_low_notification(stamp)
            self.assertEqual(above["remaining"], 11)
            self.assertFalse(above["notified"])
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO positions
                       (id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc)
                       VALUES (?,?,?,?,?,?,?)""",
                    ("processed-3", "8003", "Home vs Away", "Over 0.5",
                     "open", stamp, stamp),
                )
            next_cycle = db.maybe_enqueue_live_queue_low_notification(stamp)
            self.assertEqual(next_cycle["remaining"], 10)
            self.assertTrue(next_cycle["notified"])
            with db.connection() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM telegram_outbox WHERE event_id LIKE 'live-queue-low:v1:%'"
                ).fetchone()[0]
            self.assertEqual(count, 2)

    def test_legacy_bot_running_state_never_arms_live_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "legacy-state-is-not-live.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE bot_state SET state='running' WHERE id=1")
            alert = db.maybe_enqueue_live_queue_low_notification(stamp)
            self.assertFalse(alert["notified"])
            self.assertEqual(alert["reason"], "live_engine_not_running")
            with self.assertRaisesRegex(RuntimeError, "not explicitly armed"):
                db.prepare_live_buy_intent(
                    idempotency_key="live-buy:legacy-state",
                    source_match_id="5099", match_name="Home vs Away",
                    market="Over 0.5 Goals YES", market_id="market-legacy",
                    condition_id="condition-legacy", asset_id="asset-legacy",
                    match_payload={"source_match_id": "5099"},
                    request={"side": "BUY"}, now_utc=stamp,
                )

    def test_live_buy_intent_requires_explicit_eligible_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-eligibility.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            args = {
                "idempotency_key": "live-buy:missing-eligibility",
                "source_match_id": "5001", "match_name": "Home vs Away",
                "market": "Over 0.5 Goals YES", "market_id": "market-5",
                "condition_id": "condition-5", "asset_id": "asset-5",
                "match_payload": {"source_match_id": "5001"},
                "request": {"side": "BUY"}, "now_utc": stamp,
            }
            with self.assertRaisesRegex(RuntimeError, "not eligible"):
                db.prepare_live_buy_intent(**args)
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO match_eligibility
                       (source_match_id,state,updated_at_utc)
                       VALUES (?,'goal_pending',?)""",
                    ("5001", stamp),
                )
            with self.assertRaisesRegex(RuntimeError, "not eligible"):
                db.prepare_live_buy_intent(**args)
            mark_live_eligible(db, "5002", stamp)
            eligible_args = dict(args, idempotency_key="live-buy:eligible",
                                 source_match_id="5002",
                                 match_payload={"source_match_id": "5002"})
            self.assertTrue(db.prepare_live_buy_intent(**eligible_args)["created"])

    def test_definite_rejected_live_buy_closes_empty_pending_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-rejected.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            mark_live_eligible(db, "5003", stamp)
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:rejected", source_match_id="5003",
                match_name="Home vs Away", market="Over 0.5 Goals YES",
                market_id="market-5", condition_id="condition-5", asset_id="asset-5",
                match_payload={"source_match_id": "5003"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="rejected", exchange_order_id=None,
                response={"ok": False, "code": "unmatched"},
                submitted_at_utc=stamp, error="unmatched",
            )
            with db.connection() as conn:
                position = conn.execute(
                    "SELECT status,closed_at_utc FROM positions WHERE id=?",
                    (intent["position_id"],),
                ).fetchone()
                meta = conn.execute(
                    "SELECT reconcile_status FROM live_order_metadata WHERE order_id=?",
                    (intent["order_id"],),
                ).fetchone()
            self.assertEqual(position["status"], "closed")
            with db.connection() as conn:
                alert = conn.execute(
                    "SELECT COUNT(*) FROM telegram_outbox WHERE event_id LIKE 'live-error:v1:%:rejected'"
                ).fetchone()[0]
            self.assertEqual(alert, 1)
            self.assertEqual(position["closed_at_utc"], stamp)
            self.assertEqual(meta["reconcile_status"], "no_fill")

    def test_stop_blocks_a_buy_before_the_persisted_post_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stop-before-post.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
                conn.execute(
                    """INSERT INTO match_eligibility
                       (source_match_id,state,updated_at_utc)
                       VALUES ('5100','eligible',?)""",
                    (stamp,),
                )
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:stop-before-post",
                source_match_id="5100", match_name="Home vs Away",
                market="Over 0.5 Goals YES", market_id="market-5100",
                condition_id="condition-5100", asset_id="asset-5100",
                match_payload={"source_match_id": "5100"},
                request={"side": "BUY"}, now_utc=stamp,
            )
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
            with self.assertRaisesRegex(RuntimeError, "engine is stopped"):
                db.mark_live_order_submission_started(intent["order_id"], stamp)
            with db.connection() as conn:
                row = conn.execute(
                    "SELECT status FROM orders WHERE id=?", (intent["order_id"],)
                ).fetchone()
            self.assertEqual(row["status"], "pending_submit")

    def test_goal_or_var_update_blocks_buy_at_pre_post_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "eligibility-before-post.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            mark_live_eligible(db, "5101", stamp)
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:eligibility-changed",
                source_match_id="5101", match_name="Home vs Away",
                market="Over 0.5 Goals YES", market_id="market-5101",
                condition_id="condition-5101", asset_id="asset-5101",
                match_payload={"source_match_id": "5101"},
                request={"side": "BUY"}, now_utc=stamp,
            )
            with db.connection() as conn:
                conn.execute(
                    "UPDATE match_eligibility SET state='goal_pending',reason='goal_confirmation_pending' WHERE source_match_id='5101'"
                )
            with self.assertRaisesRegex(RuntimeError, "eligibility changed before POST"):
                db.mark_live_order_submission_started(intent["order_id"], stamp)
            with db.connection() as conn:
                row = conn.execute(
                    "SELECT status FROM orders WHERE id=?", (intent["order_id"],)
                ).fetchone()
            self.assertEqual(row["status"], "pending_submit")

    def test_minute_60_or_red_card_update_blocks_buy_at_pre_post_boundary(self):
        for changed_field, changed_value in (
            ("minute", 60),
            ("cards", {"home_red": 1, "away_red": 0}),
        ):
            with self.subTest(changed_field=changed_field), tempfile.TemporaryDirectory() as tmp:
                db = Database(Path(tmp) / f"changed-{changed_field}.sqlite3")
                db.initialize()
                stamp = "2026-12-17T10:00:00Z"
                with db.connection() as conn:
                    conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
                mark_live_eligible(db, "5102", stamp)
                intent = db.prepare_live_buy_intent(
                    idempotency_key=f"live-buy:changed-{changed_field}",
                    source_match_id="5102", match_name="Home vs Away",
                    market="Over 0.5 Goals YES", market_id="market-5102",
                    condition_id="condition-5102", asset_id="asset-5102",
                    match_payload={"source_match_id": "5102"},
                    request={"side": "BUY"}, now_utc=stamp,
                )
                with db.connection() as conn:
                    row = conn.execute(
                        "SELECT payload_json FROM selected_matches WHERE source_match_id='5102'"
                    ).fetchone()
                    match = json.loads(row["payload_json"])
                    match[changed_field] = changed_value
                    conn.execute(
                        "UPDATE selected_matches SET payload_json=? WHERE source_match_id='5102'",
                        (json.dumps(match),),
                    )
                with self.assertRaisesRegex(RuntimeError, "latest match is no longer"):
                    db.mark_live_order_submission_started(intent["order_id"], stamp)
                with db.connection() as conn:
                    order = conn.execute(
                        "SELECT status FROM orders WHERE id=?", (intent["order_id"],)
                    ).fetchone()
                self.assertEqual(order["status"], "pending_submit")

    def test_live_submission_boundary_is_persisted_before_post(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-submitting.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            mark_live_eligible(db, "5004", stamp)
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:submission-boundary", source_match_id="5004",
                match_name="Home vs Away", market="Over 0.5 Goals YES",
                market_id="market-5", condition_id="condition-5", asset_id="asset-5",
                match_payload={"source_match_id": "5004"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission_started(intent["order_id"], stamp)
            with db.connection() as conn:
                row = conn.execute(
                    """SELECT o.status,m.reconcile_status,m.submitted_at_utc
                       FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                       WHERE o.id=?""", (intent["order_id"],)
                ).fetchone()
            self.assertEqual(row["status"], "submitting")
            self.assertEqual(row["reconcile_status"], "reconciliation_required")
            self.assertEqual(row["submitted_at_utc"], stamp)
            queued = db.live_orders_requiring_reconciliation()
            self.assertEqual([item["id"] for item in queued], [intent["order_id"]])

    def test_unknown_live_submission_is_marked_for_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-unknown.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "1001", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:1001:entry-1", source_match_id="1001",
                match_name="Home vs Away", market="Over 0.5 Goals YES",
                market_id="market-1", condition_id="condition-1", asset_id="asset-1",
                match_payload={"source_match_id": "1001"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="submission_unknown", exchange_order_id=None,
                response=None, submitted_at_utc=stamp, error="network timeout",
                outcome_unknown=True,
            )
            with db.connection() as conn:
                row = conn.execute(
                    """SELECT o.status,m.reconcile_status,m.last_error
                       FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                       WHERE o.id=?""", (intent["order_id"],)
                ).fetchone()
            self.assertEqual(row["status"], "submission_unknown")
            self.assertEqual(row["reconcile_status"], "reconciliation_required")
            self.assertEqual(row["last_error"], "network timeout")

    def test_live_fill_recording_is_idempotent_and_updates_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-fills.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "2001", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:fill-test", source_match_id="2001",
                match_name="Home vs Away", market="Over 0.5 YES",
                market_id="market-1", condition_id="condition-1", asset_id="asset-1",
                match_payload={"source_match_id": "2001"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="submitted", exchange_order_id="exchange-1",
                response={"ok": True}, submitted_at_utc=stamp,
            )
            fill = {"trade_id": "trade-1", "side": "BUY", "shares": "10",
                    "price": "0.80", "fee": "0.01600", "filled_at_utc": stamp}
            first = db.record_live_order_fills(intent["order_id"], [fill], stamp)
            second = db.record_live_order_fills(intent["order_id"], [fill], stamp)
            self.assertEqual(first["inserted_fills"], 1)
            self.assertEqual(second["inserted_fills"], 0)
            self.assertEqual(first["remaining_shares"], "10")
            self.assertEqual(first["position_status"], "open")
            self.assertEqual(len(db.live_orders_requiring_reconciliation()), 1)
            db.record_live_order_fills(
                intent["order_id"], [fill], stamp, terminal_status="filled",
            )
            self.assertEqual(db.live_orders_requiring_reconciliation(), [])
            with db.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM order_fills").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM capital_ledger").fetchone()[0], 2)
                pos = conn.execute("SELECT filled_shares,status FROM positions").fetchone()
            self.assertEqual(pos["filled_shares"], "10")
            self.assertEqual(pos["status"], "open")

    def test_live_sell_intent_is_bounded_by_open_position_and_fills_close_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-sell.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "4001", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            buy = db.prepare_live_buy_intent(
                idempotency_key="live-buy:sell-test", source_match_id="4001",
                match_name="Home vs Away", market="Over 0.5 YES",
                market_id="market-4", condition_id="condition-4", asset_id="asset-4",
                match_payload={"source_match_id": "4001"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission(
                buy["order_id"], status="submitted", exchange_order_id="buy-exchange",
                response={"ok": True}, submitted_at_utc=stamp,
            )
            db.record_live_order_fills(buy["order_id"], [{
                "trade_id": "buy-fill", "side": "BUY", "shares": "10",
                "price": "0.80", "fee": "0.016",
            }], stamp, terminal_status="filled")
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            request = {"asset_id": "asset-4", "side": "SELL", "shares": "10", "min_price": "0.99"}
            sell = db.prepare_live_sell_intent(
                idempotency_key="live-sell:sell-test", position_id=buy["position_id"],
                request=request, now_utc=stamp,
            )
            self.assertTrue(sell["created"])
            with self.assertRaisesRegex(ValueError, "exceed available"):
                db.prepare_live_sell_intent(
                    idempotency_key="live-sell:too-much", position_id=buy["position_id"],
                    request=dict(request, shares="10.01"), now_utc=stamp,
                                    )
            db.mark_live_order_submission_started(
                sell["order_id"], stamp,
            )
            db.mark_live_order_submission(
                sell["order_id"], status="submitted", exchange_order_id="sell-exchange",
                response={"ok": True}, submitted_at_utc=stamp,
            )
            result = db.record_live_order_fills(sell["order_id"], [{
                "trade_id": "sell-fill", "side": "SELL", "shares": "10",
                "price": "0.99", "fee": "0.00099",
            }], stamp, terminal_status="filled")
            self.assertEqual(result["position_status"], "closed")
            self.assertEqual(result["remaining_shares"], "0")
            with db.connection() as conn:
                pos = conn.execute("SELECT status,filled_shares FROM positions").fetchone()
            self.assertEqual(pos["status"], "closed")
            self.assertEqual(pos["filled_shares"], "0")

    def test_live_sell_intent_is_rejected_after_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-sell-stopped.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "2003", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            buy = db.prepare_live_buy_intent(
                idempotency_key="live-buy:stopped-sell", source_match_id="2003",
                match_name="Home vs Away", market="Over 0.5 YES",
                market_id="market-1", condition_id="condition-1", asset_id="asset-1",
                match_payload={"source_match_id": "2003"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            db.mark_live_order_submission(
                buy["order_id"], status="submitted", exchange_order_id="entry",
                response={"ok": True}, submitted_at_utc=stamp,
            )
            db.record_live_order_fills(buy["order_id"], [{
                "trade_id": "entry-fill", "side": "BUY", "shares": "2",
                "price": "0.80", "fee": "0",
            }], stamp, terminal_status="filled")
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
            sell = db.prepare_live_sell_intent(
                idempotency_key="live-sell:created-before-stop",
                position_id=buy["position_id"],
                request={"asset_id": "asset-1", "side": "SELL", "shares": "2", "min_price": "0.99"},
                now_utc=stamp,
            )
            with self.assertRaisesRegex(RuntimeError, "engine is stopped"):
                db.mark_live_order_submission_started(sell["order_id"], stamp)
            with db.connection() as conn:
                row = conn.execute("SELECT status FROM orders WHERE id=?", (sell["order_id"],)).fetchone()
            self.assertEqual(row["status"], "pending_submit")
            with self.assertRaisesRegex(RuntimeError, "explicitly running"):
                db.prepare_live_sell_intent(
                    idempotency_key="live-sell:blocked-after-stop",
                    position_id=buy["position_id"],
                    request={"asset_id": "asset-1", "side": "SELL", "shares": "2", "min_price": "0.99"},
                    now_utc=stamp,
                )

    def test_live_fill_side_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-fill-side.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "2002", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:side-test", source_match_id="2002",
                match_name="Home vs Away", market="Over 0.5 YES",
                market_id="market-1", condition_id="condition-1", asset_id="asset-1",
                match_payload={"source_match_id": "2002"}, request={"side": "BUY"},
                now_utc=stamp,
            )
            with self.assertRaisesRegex(ValueError, "does not match"):
                db.record_live_order_fills(intent["order_id"], [{
                    "trade_id": "wrong-side", "side": "SELL", "shares": "1",
                    "price": "0.99", "fee": "0",
                }], stamp)

    def test_reconciliation_queue_includes_unknown_submission_and_decodes_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-reconcile.sqlite3")
            db.initialize()
            stamp = "2026-12-17T10:00:00Z"
            mark_live_eligible(db, "3001", stamp)
            with db.connection() as conn:
                conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            intent = db.prepare_live_buy_intent(
                idempotency_key="live-buy:reconcile", source_match_id="3001",
                match_name="Home vs Away", market="Over 0.5 YES",
                market_id="market-3", condition_id="condition-3", asset_id="asset-3",
                match_payload={"source_match_id": "3001"},
                request={"asset_id": "asset-3", "side": "BUY"}, now_utc=stamp,
            )
            db.mark_live_order_submission(
                intent["order_id"], status="submission_unknown", exchange_order_id=None,
                response=None, submitted_at_utc=stamp, error="timeout", outcome_unknown=True,
            )
            pending = db.live_orders_requiring_reconciliation()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["id"], intent["order_id"])
            self.assertEqual(pending[0]["request_json"]["asset_id"], "asset-3")
            self.assertEqual(pending[0]["reconcile_status"], "reconciliation_required")

    def test_live_execution_metadata_tables_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "live-metadata.sqlite3")
            db.initialize()
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("live_order_metadata", tables)
            self.assertIn("live_position_metadata", tables)

    def test_upgrade_from_stockholm_schema_v2_preserves_selected_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stockholm-v2.sqlite3")
            db.initialize()
            payload = {
                "source_match_id": "production-fixture-42",
                "home": {"name": "Home FC"},
                "away": {"name": "Away FC"},
                "lambda_total": 2.15,
                "updated_at_utc": "2026-12-15T10:00:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("production-fixture-42", 1, json.dumps(payload),
                     payload["updated_at_utc"], "2026-12-15T10:00:01Z"),
                )
                # Reproduce the Stockholm v2 shape: the original production tables
                # remain, while PAPER and the Telegram outbox do not yet exist.
                for table in ("paper_decisions", "paper_ledger", "paper_positions",
                              "paper_account", "telegram_outbox"):
                    conn.execute(f"DROP TABLE {table}")
                conn.execute("PRAGMA user_version = 2")

            db.initialize()

            self.assertEqual(db.health()["schema_version"], 11)
            self.assertEqual(db.selected_matches()[0]["source_match_id"], "production-fixture-42")
            self.assertEqual(db.selected_matches()[0]["lambda_total"], 2.15)
            with db.connection() as conn:
                tables = {row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertTrue({
                "paper_account", "paper_positions", "paper_ledger",
                "paper_decisions", "telegram_outbox",
            }.issubset(tables))

    def test_max_buy_price_setting_defaults_persists_and_is_audited(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "settings.sqlite3")
            db.initialize()
            self.assertEqual(db.get_bot_settings()["max_buy_price_cents"], 85)
            saved = db.update_bot_settings(91, "2026-12-16T12:00:00Z")
            self.assertEqual(saved["max_buy_price_cents"], 91)
            db.initialize()
            self.assertEqual(db.get_bot_settings()["max_buy_price_cents"], 91)
            self.assertEqual(db.dashboard()["bot_settings"]["max_buy_price_cents"], 91)
            with db.connection() as conn:
                event = conn.execute("SELECT detail FROM audit_log WHERE event_type='bot_setting_updated'").fetchone()
            self.assertEqual(json.loads(event["detail"]), {"max_buy_price_cents": 91, "max_buy_price_cents_x100": 9100, "max_buy_price_cents_exact": "91.00", "min_sell_price_cents_x100": 9900, "min_sell_price_cents_exact": "99.00", "stake_mode": "fixed", "stake_amount_usdc": 100})

    def test_schema_v10_migration_preserves_legacy_settings_and_adds_sell_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "schema-v10.sqlite3"
            conn = sqlite3.connect(path)
            conn.execute(
                """CREATE TABLE bot_settings (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    max_buy_price_cents INTEGER NOT NULL DEFAULT 85
                        CHECK (max_buy_price_cents BETWEEN 60 AND 95),
                    stake_mode TEXT NOT NULL DEFAULT 'fixed'
                        CHECK (stake_mode IN ('fixed','unlimited')),
                    stake_amount_usdc INTEGER NOT NULL DEFAULT 100
                        CHECK (stake_amount_usdc BETWEEN 1 AND 5000),
                    updated_at_utc TEXT NOT NULL
                )"""
            )
            conn.execute(
                "INSERT INTO bot_settings VALUES (1,88,'fixed',1,'2026-12-17T12:00:00Z')"
            )
            conn.execute("PRAGMA user_version=10")
            conn.commit()
            conn.close()

            db = Database(path)
            db.initialize()
            settings = db.get_bot_settings()
            self.assertEqual(settings["max_buy_price_cents_x100"], 8800)
            self.assertEqual(settings["max_buy_price_cents_exact"], "88.00")
            self.assertEqual(settings["min_sell_price_cents_x100"], 9900)
            self.assertEqual(settings["min_sell_price_cents_exact"], "99.00")
            self.assertEqual(settings["stake_mode"], "fixed")
            self.assertEqual(settings["stake_amount_usdc"], 1)
            self.assertEqual(db.health()["schema_version"], 11)

    def test_precise_buy_and_sell_thresholds_persist_across_initialization(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "precise-settings.sqlite3")
            db.initialize()
            saved = db.update_bot_settings(
                85, "2026-12-17T12:00:00Z",
                max_buy_price_cents_x100=8512,
                min_sell_price_cents_x100=9912,
            )
            self.assertEqual(saved["max_buy_price_cents_exact"], "85.12")
            self.assertEqual(saved["min_sell_price_cents_exact"], "99.12")
            db.initialize()
            persisted = db.get_bot_settings()
            self.assertEqual(persisted["max_buy_price_cents_x100"], 8512)
            self.assertEqual(persisted["min_sell_price_cents_x100"], 9912)

    def test_max_buy_price_setting_rejects_out_of_range_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "settings-range.sqlite3")
            db.initialize()
            for value in (59, 96):
                with self.assertRaises(ValueError):
                    db.update_bot_settings(value, "2026-12-16T12:00:00Z")
            self.assertEqual(db.get_bot_settings()["max_buy_price_cents"], 85)
            for value in (85.5, True):
                with self.assertRaises(ValueError):
                    db.update_bot_settings(value, "2026-12-16T12:00:00Z")

    def test_stake_mode_and_amount_persist_across_initialization(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stake-settings.sqlite3")
            db.initialize()
            defaults = db.get_bot_settings()
            self.assertEqual(defaults["stake_mode"], "fixed")
            self.assertEqual(defaults["stake_amount_usdc"], 100)
            saved = db.update_bot_settings(88, "2026-12-17T10:00:00Z", "unlimited", 100)
            self.assertEqual(saved["stake_mode"], "unlimited")
            self.assertEqual(saved["stake_amount_usdc"], 100)
            db.initialize()
            persisted = db.get_bot_settings()
            self.assertEqual(persisted["stake_mode"], "unlimited")
            self.assertEqual(persisted["stake_amount_usdc"], 100)
            self.assertEqual(persisted["max_buy_price_cents"], 88)

    def test_stake_settings_reject_invalid_mode_and_amount(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stake-settings-range.sqlite3")
            db.initialize()
            for mode in ("", "unlimited-ish"):
                with self.assertRaises(ValueError):
                    db.update_bot_settings(85, "2026-12-17T10:00:00Z", mode, 100)
            for amount in (0, 5001, 1.5, True):
                with self.assertRaises(ValueError):
                    db.update_bot_settings(85, "2026-12-17T10:00:00Z", "fixed", amount)

    def test_dashboard_remains_compatible_with_legacy_sqlite_match_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "legacy.sqlite3")
            db.initialize()
            legacy = {
                "source_match_id": "legacy-123",
                "competition": "MLS",
                "competition_id": "253",
                "home": {"name": "Inter Miami", "logo_url": "https://example.test/home.png"},
                "away": {"name": "Orlando City", "logo_url": None},
                "kickoff_utc": "2026-12-15T00:00:00Z",
                "status": "live",
                "elapsed_minute": 31,
                "score": {"home": 0, "away": 0},
                "red_cards": {"home": 0, "away": 1},
                "yellow_cards": {"home": 1, "away": 2},
                "goal_events": [],
                "updated_at_utc": "2026-12-14T23:59:00Z",
            }
            with db.connection() as conn:
                conn.execute(
                    """INSERT INTO selected_matches
                       (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES (?,?,?,?,?)""",
                    ("legacy-123", 1, json.dumps(legacy), legacy["updated_at_utc"], "2026-12-14T23:59:01Z"),
                )
            match = db.dashboard()["next_match"]
            self.assertEqual(match["home"]["name"], "Inter Miami")
            self.assertEqual(match["away"]["name"], "Orlando City")
            self.assertEqual(match["competition"], "MLS")
            self.assertEqual(match["elapsed_minute"], 31)
            self.assertEqual(match["red_cards"], {"home": 0, "away": 1})
            self.assertEqual(match["yellow_cards"], {"home": 1, "away": 2})


if __name__ == "__main__":
    unittest.main()
