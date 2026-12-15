import asyncio
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from backend.app.db import Database
from backend.app.paper_engine import (
    active_position,
    apply_paper_sell,
    initialize_paper_account,
    open_paper_position,
    paper_account,
    settle_paper_position,
    run_paper_worker,
    set_bot_state,
)


class PaperEnginePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "paper.sqlite3")
        self.db.initialize()
        initialize_paper_account(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_initial_paper_account_is_fifty_usdc(self):
        account = paper_account(self.db)
        self.assertEqual(account["available"], Decimal("50"))
        self.assertEqual(account["locked"], Decimal("0"))
        self.assertEqual(account["net_profit"], Decimal("0"))

    def test_buy_partial_sell_and_yes_settlement_reconcile_capital(self):
        match = {
            "source_match_id": "fixture-1",
            "home_team": {"name": "Home FC"},
            "away_team": {"name": "Away FC"},
            "minute": 12,
        }
        buy = {
            "shares": "10", "gross_cost": "8.4", "fees": "0.1",
            "invested": "8.5", "average_entry_price": "0.84",
            "fills": [{"price": "0.84", "shares": "10", "fee": "0.1"}],
        }
        position_id = open_paper_position(self.db, match, buy)
        self.assertIsNotNone(position_id)
        position = active_position(self.db)
        self.assertEqual(position["id"], position_id)
        self.assertEqual(paper_account(self.db)["available"], Decimal("41.5"))
        self.assertEqual(paper_account(self.db)["locked"], Decimal("8.5"))

        sell = {
            "shares_sold": "5", "gross_proceeds": "4.95", "fees": "0.002",
            "net_proceeds": "4.948", "fills": [
                {"price": "0.99", "shares": "5", "fee": "0.002"}
            ],
        }
        self.assertTrue(apply_paper_sell(self.db, position, sell))
        remaining = active_position(self.db)
        self.assertEqual(Decimal(remaining["filled_shares"]), Decimal("5"))
        self.assertEqual(Decimal(remaining["invested"]), Decimal("4.25"))
        self.assertEqual(paper_account(self.db)["available"], Decimal("46.448"))
        self.assertEqual(paper_account(self.db)["locked"], Decimal("4.25"))

        self.assertTrue(settle_paper_position(self.db, remaining, {"home": 1, "away": 0}))
        self.assertIsNone(active_position(self.db))
        account = paper_account(self.db)
        self.assertEqual(account["available"], Decimal("51.448"))
        self.assertEqual(account["locked"], Decimal("0"))
        self.assertEqual(account["net_profit"], Decimal("1.448"))
        with self.db.connection() as conn:
            orders = conn.execute("SELECT side,status FROM orders ORDER BY created_at_utc").fetchall()
            fills = conn.execute("SELECT COUNT(*) FROM order_fills").fetchone()[0]
            ledger = conn.execute("SELECT COUNT(*) FROM capital_ledger").fetchone()[0]
            operations = conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        self.assertEqual([row["side"] for row in orders], ["BUY", "SELL"])
        self.assertEqual(fills, 2)
        self.assertEqual(ledger, 5)
        self.assertEqual(operations, 3)

    def test_purchased_fixture_moves_from_upcoming_queue_to_active_position(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        match = {
            "source_match_id": "fixture-moved",
            "home_team": {"name": "Home FC"}, "away_team": {"name": "Away FC"},
            "kickoff_utc": (now + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
            "status": "scheduled", "status_short": "NS",
            "score": {"home": 0, "away": 0}, "minute": None,
            "cards": {"home_red": 0, "away_red": 0},
            "updated_at_utc": now.isoformat().replace("+00:00", "Z"),
        }
        self.db.ingest_aloha_matches([match], now.isoformat().replace("+00:00", "Z"))
        open_paper_position(self.db, match, {
            "shares": "2", "gross_cost": "1.6", "fees": "0.02", "invested": "1.62",
            "average_entry_price": "0.8", "fills": [],
        })
        red_update = dict(match)
        red_update["cards"] = {"home_red": 1, "away_red": 0}
        red_update["updated_at_utc"] = (now + timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
        self.db.ingest_aloha_matches([red_update], (now + timedelta(seconds=10)).isoformat().replace("+00:00", "Z"))
        dashboard = self.db.dashboard()
        self.assertEqual(dashboard["selected_matches"], [])
        self.assertIsNone(dashboard["next_match"])
        self.assertEqual(dashboard["active_position"]["source_match_id"], "fixture-moved")
        self.assertEqual(dashboard["active_position"]["home_team"]["name"], "Home FC")
        self.assertEqual(dashboard["active_position"]["red_cards"], {"home": 1, "away": 0})

    def test_open_position_and_paper_capital_recover_after_database_reinitialization(self):
        match = {
            "source_match_id": "fixture-restart",
            "home_team": {"name": "Home FC"},
            "away_team": {"name": "Away FC"},
        }
        buy = {
            "shares": "4", "gross_cost": "3.2", "fees": "0.02",
            "invested": "3.22", "average_entry_price": "0.8", "fills": [],
        }
        position_id = open_paper_position(self.db, match, buy)
        reopened = Database(self.db.path)
        reopened.initialize()
        recovered = active_position(reopened)
        self.assertEqual(recovered["id"], position_id)
        self.assertEqual(recovered["source_match_id"], "fixture-restart")
        self.assertEqual(paper_account(reopened)["available"], Decimal("46.78"))
        self.assertEqual(paper_account(reopened)["locked"], Decimal("3.22"))

    def test_worker_opens_paper_position_only_when_running_and_entry_is_valid(self):
        now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        match = {
            "source_match_id": "fixture-worker",
            "home_team": {"id": 1, "name": "Home FC"},
            "away_team": {"id": 2, "name": "Away FC"},
            "competition": {"name": "Test League"},
            "kickoff_utc": (now + __import__("datetime").timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
            "status": "scheduled", "status_short": "NS",
            "score": {"home": 0, "away": 0}, "minute": None,
            "cards": {"home_red": 0, "away_red": 0},
            "updated_at_utc": now.isoformat().replace("+00:00", "Z"),
        }
        self.db.ingest_aloha_matches([match], now.isoformat().replace("+00:00", "Z"))
        set_bot_state(self.db, "running", "test running")

        class OneCycleEvent:
            stopped = False
            def is_set(self):
                return self.stopped
            async def wait(self):
                self.stopped = True
                return True

        class Market:
            @staticmethod
            def get_match_state(_source_id):
                return {
                    "status": "matched", "market_scope": "over_0_5_goals_yes",
                    "question": "Over 0.5 Goals", "quote_valid": True,
                    "quote_confirmed_at_utc": now.isoformat().replace("+00:00", "Z"),
                    "book": {"asks": [{"price": "0.84", "size": "100"}], "best_ask": "0.84"},
                }

        asyncio.run(run_paper_worker(self.db, Market(), OneCycleEvent()))
        position = active_position(self.db)
        self.assertIsNotNone(position)
        self.assertEqual(position["source_match_id"], "fixture-worker")
        self.assertEqual(paper_account(self.db)["available"], Decimal("0"))

    def test_stopped_worker_still_manages_open_position_but_does_not_open_new_ones(self):
        match = {
            "source_match_id": "fixture-stop",
            "home_team": {"name": "Home FC"}, "away_team": {"name": "Away FC"},
            "kickoff_utc": "2026-12-15T12:00:00Z",
            "status": "live", "status_short": "2H", "score": {"home": 0, "away": 0},
            "minute": 60, "cards": {"home_red": 0, "away_red": 0},
            "updated_at_utc": "2026-12-15T11:00:00Z",
        }
        self.db.ingest_aloha_matches([match], "2026-12-15T11:00:00Z")
        position_id = open_paper_position(self.db, match, {
            "shares": "10", "gross_cost": "8.4", "fees": "0.1", "invested": "8.5",
            "average_entry_price": "0.84", "fills": [],
        })
        self.assertIsNotNone(position_id)
        set_bot_state(self.db, "stopped", "STOP")

        class OneCycleEvent:
            stopped = False
            def is_set(self):
                return self.stopped
            async def wait(self):
                self.stopped = True
                return True

        class Market:
            @staticmethod
            def get_match_state(_source_id):
                return {
                    "status": "matched", "quote_valid": True,
                    "book": {"bids": [{"price": "0.99", "size": "10"}]},
                }

        asyncio.run(run_paper_worker(self.db, Market(), OneCycleEvent()))
        self.assertIsNone(active_position(self.db))
        account = paper_account(self.db)
        self.assertGreater(account["available"], Decimal("50"))
        self.assertEqual(account["locked"], Decimal("0"))

    def test_global_single_active_position_limit_is_atomic(self):
        match = {"source_match_id": "fixture-2", "home_team": {"name": "A"}, "away_team": {"name": "B"}}
        buy = {"shares": "2", "gross_cost": "1.6", "fees": "0", "invested": "1.6",
               "average_entry_price": "0.8", "fills": []}
        first = open_paper_position(self.db, match, buy)
        second = open_paper_position(self.db, {**match, "source_match_id": "fixture-3"}, buy)
        self.assertIsNotNone(first)
        self.assertIsNone(second)


if __name__ == "__main__":
    unittest.main()
