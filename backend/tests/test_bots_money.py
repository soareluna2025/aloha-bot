"""The money of the bots: giving, taking, the unallocated rest and the first start."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from backend.app import bots
from backend.app.db import Database
from backend.tests.boti import books, ready


class MoneyTests(unittest.TestCase):
    """Giving and taking money, and the first start."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "money.sqlite3")
        self.db.initialize()
        self.now = datetime.now(timezone.utc)

    def stamp(self):
        return self.now.isoformat().replace("+00:00", "Z")

    def move(self, bot_id, amount, base="60"):
        bots.move_money(self.db, bot_id, Decimal(amount), None if base is None else Decimal(base), self.stamp())

    def test_the_first_start_has_three_bots_off_with_nothing(self):
        self.assertEqual([(item["name"], item["enabled"], item["free"], item["stake_mode"]) for item in bots.overview(self.db)],
                         [("Bot A", False, 0, "unlimited"), ("Bot B", False, 0, "unlimited"), ("Bot C", False, 0, "unlimited")])

    def test_only_unallocated_money_is_given_and_only_free_money_taken(self):
        self.move("A", "40")
        with self.assertRaisesRegex(bots.BotError, "20,00"):
            self.move("B", "20.01")
        self.move("B", "20")
        with self.assertRaisesRegex(bots.BotError, "0,00"):
            self.move("C", "1")
        with self.assertRaisesRegex(bots.BotError, "40,00"):
            self.move("A", "-40.01")
        self.move("A", "-15.50")
        self.assertEqual(books(self.db), {"A": "24.50", "B": "20.00", "C": "0.00"})
        with self.assertRaisesRegex(bots.BotError, "nu este citit"):
            self.move("C", "1", base=None)
        with self.db.connection() as conn:
            self.assertEqual([tuple(row) for row in conn.execute("SELECT bot_id,amount,reason FROM bot_money ORDER BY id")],
                             [("A", "40", "given"), ("B", "20", "given"), ("A", "-15.50", "taken")])

    def test_amounts_and_stakes_are_checked(self):
        for value in ("", "x", "0", "-5", "1.001", True, None, "nan", "Infinity"):
            with self.assertRaises(bots.BotError, msg=repr(value)):
                bots.parse_amount(value)
        self.assertEqual(bots.parse_amount("12,5"), Decimal("12.5"))
        for mode, amount in (("half", 5), ("fixed", 0), ("fixed", 5001), ("fixed", 2.5), ("fixed", True)):
            with self.assertRaises(bots.BotError):
                bots.set_stake(self.db, "A", mode, amount, self.stamp())
        with self.assertRaises(bots.BotError):
            bots.set_enabled(self.db, "Z", True, self.stamp())

    def test_a_deposit_appears_as_unallocated_and_a_trade_does_not(self):
        account = bots.Account()

        def read(cash, seconds):
            self.now += timedelta(seconds=seconds)
            with self.db.connection() as conn:
                account.observe(conn, cash, self.stamp())
                return account.unallocated(conn)
        ready(self.db, "A", amount="20")
        self.assertEqual(read(60, 0), 40)
        self.assertEqual(read(70, 10), 40)            # seen once: not believed yet
        self.assertTrue(account.settling)
        self.assertEqual(read(70, 10), 50)
        self.assertEqual(read(55, 10), 50)            # a BUY that the books do not have yet
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc,bot_id)
                            VALUES ('p','2001','m','m','closed','t','t','A')""")
            conn.execute("""INSERT INTO capital_ledger(event_type,amount,external_ref,created_at_utc)
                            VALUES ('buy_fill','-15','live-redeem:p',?)""", (self.stamp(),))
        self.assertEqual(read(55, 10), 50)
        self.assertFalse(account.settling)

    def test_more_bots_need_no_code(self):
        with self.db.connection() as conn:
            conn.execute("INSERT INTO bots(id,name,place,updated_at_utc) VALUES ('D','Bot D',4,'t')")
        ready(self.db, "D", amount="5")
        self.assertEqual(books(self.db)["D"], "5.00")
        self.db.initialize()
        self.assertEqual(len(bots.overview(self.db)), 4)


if __name__ == "__main__":
    unittest.main()
