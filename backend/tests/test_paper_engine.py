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
