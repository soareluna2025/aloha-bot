from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backend.app.paper import (
    PaperEngine,
    evaluate_entry_candidate,
    select_first_eligible,
    simulate_fok_buy,
    simulate_fok_buy_budget,
    polymarket_fee_calculator,
    simulate_resolution,
    simulate_take_profit_sell,
)


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def match(fixture_id=10, minute=12, score=(0, 0), red=(0, 0), status="live", updated=None, added_time=0):
    return {
        "source_match_id": str(fixture_id),
        "source": {"fixture_id": fixture_id},
        "kickoff_utc": "2026-12-15T10:00:00Z",
        "updated_at_utc": (updated or NOW).isoformat().replace("+00:00", "Z"),
        "status": status,
        "status_short": "1H",
        "minute": minute,
        "added_time": added_time,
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

    def test_paper_control_token_is_separate_and_fails_closed(self):
        import os
        from unittest.mock import patch
        from fastapi import HTTPException
        from backend.app.main import require_paper_control_token
        with patch.dict(os.environ, {"ALOHABOT_PAPER_CONTROL_TOKEN": "paper-secret"}):
            require_paper_control_token("paper-secret")
            with self.assertRaises(HTTPException) as invalid:
                require_paper_control_token("wrong-secret")
            self.assertEqual(invalid.exception.status_code, 401)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as missing:
                require_paper_control_token("paper-secret")
            self.assertEqual(missing.exception.status_code, 503)

    def test_paper_monitor_is_idle_until_account_is_running(self):
        from unittest.mock import patch
        from backend.app import main
        class IdlePaper:
            def status(self):
                return {"state": "stopped", "open_position": None}
        with patch.object(main, "PAPER", IdlePaper()):
            import asyncio
            asyncio.run(main.paper_monitor_once())


    def test_paper_monitor_stops_new_entries_when_control_token_is_missing(self):
        import os
        import asyncio
        from unittest.mock import patch
        from backend.app import main
        class RunningPaper:
            def __init__(self):
                self.stopped = False
            def status(self):
                return {"state": "running" if not self.stopped else "stopped", "open_position": None}
            def stop(self, event_key):
                self.stopped = True
                self.event_key = event_key
                return {"ok": True, "state": "stopped"}
        fake = RunningPaper()
        with patch.object(main, "PAPER", fake), patch.dict(os.environ, {}, clear=True):
            asyncio.run(main.paper_monitor_once())
        self.assertTrue(fake.stopped)
        self.assertTrue(fake.event_key.startswith("paper-control-token-missing:"))

    def test_rest_snapshot_is_allowed_when_quote_is_valid_and_fresh(self):
        current = datetime.now(timezone.utc)
        data = match(minute=20, updated=current)
        quote = market(updated=current)
        quote["quote_connection"] = "rest"
        self.assertTrue(evaluate_entry_candidate(data, quote, current).eligible)


    def test_telegram_paper_start_command_controls_paper_only(self):
        import asyncio
        from unittest.mock import patch
        from backend.app import main
        class FakePaper:
            def __init__(self):
                self.event_key = None
            def start(self, event_key):
                self.event_key = event_key
                return {"ok": True, "state": "running"}
        class FakeTelegram:
            def __init__(self):
                self.events = []
            def enqueue(self, event_id, message):
                self.events.append((event_id, message))
        paper, telegram = FakePaper(), FakeTelegram()
        with patch.object(main, "PAPER", paper), patch.object(main, "TELEGRAM", telegram):
            reply = asyncio.run(main.handle_telegram_command("/paper_start", "123", "123", 700))
        self.assertEqual(reply, "")
        self.assertEqual(paper.event_key, "telegram-command:700")
        self.assertEqual(telegram.events, [])

    def test_candidate_eligible_below_70(self):
        decision = evaluate_entry_candidate(match(minute=69), market(), NOW)
        self.assertTrue(decision.eligible)

    def test_minute_70_is_not_eligible(self):
        decision = evaluate_entry_candidate(match(minute=70), market(), NOW)
        self.assertEqual(decision.reason, "minute_limit_reached")

    def test_live_minute_cutoff_can_be_set_to_sixty_without_changing_paper_default(self):
        self.assertTrue(evaluate_entry_candidate(match(minute=59), market(), NOW, max_live_minute=60).eligible)
        self.assertEqual(
            evaluate_entry_candidate(match(minute=60), market(), NOW, max_live_minute=60).reason,
            "minute_limit_reached",
        )
        self.assertTrue(evaluate_entry_candidate(match(minute=69), market(), NOW).eligible)

    def test_live_max_buy_price_uses_saved_setting(self):
        self.assertTrue(
            evaluate_entry_candidate(match(), market("0.87"), NOW, max_entry_price=Decimal("0.90")).eligible
        )
        self.assertEqual(
            evaluate_entry_candidate(match(), market("0.87"), NOW).reason,
            "entry_price_above_85_cents",
        )

    def test_added_time_counts_toward_seventy_minute_cutoff(self):
        decision = evaluate_entry_candidate(match(minute=69, added_time=1), market(), NOW)
        self.assertEqual(decision.reason, "minute_limit_reached")
        below = evaluate_entry_candidate(match(minute=68, added_time=1), market(), NOW)
        self.assertTrue(below.eligible)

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


if __name__ == "__main__":
    unittest.main()


class PaperEnginePersistenceTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from backend.app.db import Database
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp.name) / "paper.sqlite3")
        self.database.initialize()
        self.engine = PaperEngine(self.database)
        self.fee = polymarket_fee_calculator(Decimal("0.05"), Decimal("1"))

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _match(fixture_id, now):
        stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return {
            "source_match_id": str(fixture_id),
            "source": {"fixture_id": fixture_id},
            "kickoff_utc": "2026-12-15T10:00:00Z",
            "updated_at_utc": stamp,
            "status": "live",
            "status_short": "1H",
            "minute": 15,
            "score": {"home": 0, "away": 0},
            "cards": {"home_red": 0, "away_red": 0},
            "match_name": f"Home {fixture_id} vs Away {fixture_id}",
        }

    @staticmethod
    def _market(now, asks=True):
        stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        book = {
            "depth_valid": True,
            "best_ask": "0.80",
            "asks": [{"price": "0.80", "size": "10000"}] if asks else [],
            "bids": [{"price": "0.99", "size": "10000"}],
        }
        return {
            "status": "matched",
            "market_scope": "over_0_5_goals_yes",
            "quote_valid": True,
            "quote_connection": "websocket",
            "quote_confirmed_at_utc": stamp,
            "book": book,
        }

    def test_paper_schema_and_balance_survive_restart_and_reconcile(self):
        from backend.app.db import Database
        configured = self.engine.configure_balance(Decimal("125"), "funding-1")
        self.assertTrue(configured["ok"])
        self.assertEqual(self.database.health()["schema_version"], 11)
        restarted = PaperEngine(Database(self.database.path))
        self.assertTrue(restarted.reconcile()["ok"])
        self.assertEqual(restarted.status()["available_balance"], "125")
        self.assertEqual(restarted.start("start-1")["state"], "running")


    def test_start_reconciles_ledger_and_latches_on_any_mismatch(self):
        self.engine.configure_balance(Decimal("125"), "funding-mismatch")
        with self.database.connection() as conn:
            conn.execute("UPDATE paper_account SET available_balance='124' WHERE id=1")
        result = self.engine.start("start-mismatch")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "reconciliation_required")
        self.assertEqual(self.engine.status()["state"], "reconciliation_required")


    def test_paper_queue_selects_first_observed_price_qualifier_before_kickoff_tiebreak(self):
        self.engine.configure_balance(Decimal("20"), "funding-first-eligible")
        self.engine.start("start-first-eligible")
        t0 = datetime.now(timezone.utc)
        t1 = t0 + timedelta(seconds=1)
        first = self._match(101, t0)
        second = self._match(102, t0)
        first["kickoff_utc"] = "2026-12-15T09:00:00Z"
        second["kickoff_utc"] = "2026-12-15T10:00:00Z"
        first_market = self._market(t0)
        first_market["book"]["best_ask"] = "0.86"
        first_market["book"]["asks"] = [{"price": "0.86", "size": "10000"}]
        second_market = self._market(t0)
        selected = self.engine.evaluate_queue(
            [first, second], {"101": first_market, "102": second_market}, t0
        )
        self.assertEqual(selected["selected"], "102")
        first["updated_at_utc"] = t1.isoformat().replace("+00:00", "Z")
        first_market = self._market(t1)
        second["updated_at_utc"] = t1.isoformat().replace("+00:00", "Z")
        second_market = self._market(t1)
        selected_again = self.engine.evaluate_queue(
            [first, second], {"101": first_market, "102": second_market}, t1
        )
        self.assertEqual(selected_again["selected"], "102")

    def test_simultaneous_first_eligibility_uses_kickoff_then_fixture_id(self):
        self.engine.configure_balance(Decimal("20"), "funding-simultaneous")
        self.engine.start("start-simultaneous")
        now = datetime.now(timezone.utc)
        later = self._match(110, now)
        earlier = self._match(105, now)
        later["kickoff_utc"] = "2026-12-15T10:00:00Z"
        earlier["kickoff_utc"] = "2026-12-15T09:00:00Z"
        result = self.engine.evaluate_queue(
            [later, earlier], {"110": self._market(now), "105": self._market(now)}, now
        )
        self.assertEqual(result["selected"], "105")

    def test_stop_keeps_open_paper_position_managed_until_exit(self):
        self.engine.configure_balance(Decimal("20"), "funding-2")
        self.engine.start("start-2")
        now = datetime.now(timezone.utc)
        match_data = self._match(21, now)
        market_data = self._market(now)
        opened = self.engine.open_position(match_data, market_data, self.fee, "buy-21", now)
        self.assertTrue(opened["ok"])
        self.assertEqual(self.engine.stop("stop-2")["state"], "stopping")
        self.assertFalse(self.engine.open_position(
            self._match(22, now), self._market(now), self.fee, "buy-22", now
        )["ok"])
        closed = self.engine.close_take_profit("21", market_data, self.fee, "sell-21")
        self.assertTrue(closed["ok"])
        self.assertEqual(closed["shares"], opened["shares"])
        self.assertEqual(closed["match_name"], "Home 21 vs Away 21")
        self.assertEqual(closed["sold_at_utc"][-1], "Z")
        self.assertGreaterEqual(Decimal(closed["average_exit_price"]), Decimal("0.99"))
        self.assertEqual(self.engine.status()["state"], "stopped")
        self.assertIsNone(self.engine.status()["open_position"])

    def test_loss_latch_survives_restart_and_requires_manual_reset(self):
        from backend.app.db import Database
        self.engine.configure_balance(Decimal("20"), "funding-3")
        self.engine.start("start-3")
        now = datetime.now(timezone.utc)
        opened = self.engine.open_position(
            self._match(31, now), self._market(now), self.fee, "buy-31", now
        )
        self.assertTrue(opened["ok"])
        lost = self.engine.resolve_position("31", "no", True, "resolve-31")
        self.assertTrue(lost["loss"])
        restarted = PaperEngine(Database(self.database.path))
        self.assertEqual(restarted.status()["state"], "loss_latched")
        self.assertFalse(restarted.start("start-blocked")["ok"])
        self.assertTrue(restarted.manual_reset_loss_latch(
            "manual-reset-31", "manual review completed", operator_confirmed=True
        )["ok"])
        self.assertEqual(restarted.start("start-after-reset")["state"], "running")

    def test_tenth_closed_trade_does_not_trigger_automatic_withdrawal(self):
        self.engine.configure_balance(Decimal("200"), "funding-4")
        self.engine.start("start-4")
        for fixture_id in range(40, 50):
            now = datetime.now(timezone.utc)
            match_data = self._match(fixture_id, now)
            market_data = self._market(now)
            opened = self.engine.open_position(
                match_data, market_data, self.fee, f"buy-{fixture_id}", now
            )
            self.assertTrue(opened["ok"], opened)
            closed = self.engine.close_take_profit(
                str(fixture_id), market_data, self.fee, f"sell-{fixture_id}"
            )
            self.assertTrue(closed["ok"], closed)
        status = self.engine.status()
        self.assertEqual(status["closed_trade_count"], 10)
        self.assertEqual(status["closed_since_checkpoint"], 10)
        self.assertGreater(Decimal(status["available_balance"]), Decimal("100"))
        self.assertEqual(status["withdrawn_balance"], "0")
        self.assertEqual(status["closed_since_checkpoint"], 10)
        self.assertIsNone(status["open_position"])
        self.assertTrue(self.engine.reconcile()["ok"])

    def test_paper_entry_refuses_unsupported_fee_model_and_records_decision(self):
        self.engine.configure_balance(Decimal("20"), "funding-5")
        self.engine.start("start-5")
        now = datetime.now(timezone.utc)
        result = self.engine.open_position(
            self._match(51, now), self._market(now), None, "buy-51", now
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "fee_model_unverified")
        self.assertEqual(self.engine.status()["available_balance"], "20")
        with self.database.connection() as conn:
            decision = conn.execute(
                "SELECT reason FROM paper_decisions WHERE source_match_id='51' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(decision["reason"], "fee_model_unverified")




class PaperTelegramNotificationPolicyTests(unittest.TestCase):
    def test_outbox_only_delivers_versioned_buy_and_sell_and_suppresses_legacy(self):
        import tempfile
        from pathlib import Path
        from backend.app.db import Database

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "notifications.sqlite3")
            database.initialize()
            now = "2026-12-15T20:00:00Z"
            self.assertTrue(database.enqueue_telegram_notification(
                "paper-buy:v2:fixture-1", "BUY", now
            ))
            self.assertTrue(database.enqueue_telegram_notification(
                "paper-sell:v2:fixture-1", "SELL", now
            ))
            self.assertFalse(database.enqueue_telegram_notification(
                "paper-start:fixture-1", "START", now
            ))
            self.assertFalse(database.enqueue_telegram_notification(
                "service:telegram:disconnected", "NETWORK", now
            ))
            with database.connection() as conn:
                conn.execute(
                    """INSERT INTO telegram_outbox
                       (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                       VALUES ('legacy-pending','OLD','pending',0,?,?)""",
                    (now, now),
                )
            claimed = database.claim_telegram_notifications(now)
            self.assertEqual(
                [item["event_id"] for item in claimed],
                ["paper-buy:v2:fixture-1", "paper-sell:v2:fixture-1"],
            )
            with database.connection() as conn:
                legacy = conn.execute(
                    "SELECT status,last_error FROM telegram_outbox WHERE event_id='legacy-pending'"
                ).fetchone()
            self.assertEqual(legacy["status"], "failed")
            self.assertIn("suppressed_by_transaction_only", legacy["last_error"])

    def test_buy_and_sell_messages_contain_only_transaction_details(self):
        from backend.app.main import _paper_buy_message, _paper_sell_message

        buy = _paper_buy_message("Cartagena vs Sevilla", {
            "average_entry_price": "0.85",
            "executed_at_utc": "2026-12-15T20:35:12Z",
            "minute": 67,
            "shares": "50",
            "invested_total": "42.50",
        })
        self.assertIn("Cartagena vs Sevilla", buy)
        self.assertIn("85¢", buy)
        self.assertIn("67'", buy)
        self.assertIn("50", buy)
        self.assertIn("42.5 USDC", buy)
        self.assertNotIn("Ref:", buy)

        sell = _paper_sell_message({
            "match_name": "Cartagena vs Sevilla",
            "shares": "50",
            "sold_at_utc": "2026-12-15T21:18:42Z",
            "net_profit": "5.00",
            "outcome": "yes",
        })
        self.assertIn("Cartagena vs Sevilla", sell)
        self.assertIn("Shares vândute: 50", sell)
        self.assertIn("PROFIT: +5 USDC", sell)
        self.assertIn("MECI CÂȘTIGAT", sell)
        self.assertNotIn("rezultat net", sell)
