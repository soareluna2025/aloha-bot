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
                split = account.split(conn, bots.Reading(Decimal(cash), self.now), self.now)
                return (split.unallocated, split.held)
        ready(self.db, "A", amount="20")
        self.assertEqual(read(60, 0), (40, 0))
        self.assertEqual(read(70, 10), (40, 10))      # seen once: not believed yet
        self.assertTrue(account.settling)
        self.assertEqual(read(70, 10), (50, 0))
        self.assertEqual(read(55, 10), (35, 15))      # a BUY that the books do not have yet
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc,bot_id)
                            VALUES ('p','2001','m','m','closed','t','t','A')""")
            conn.execute("""INSERT INTO capital_ledger(event_type,amount,external_ref,created_at_utc)
                            VALUES ('buy_fill','-15','live-redeem:p',?)""", (self.stamp(),))
        self.assertEqual(read(55, 10), (50, 0))
        self.assertFalse(account.settling)

    def test_only_a_fixed_stake_gives_up_what_is_above_it(self):
        ready(self.db, "A", amount="12.345", mode="fixed", stake=10)
        ready(self.db, "B", amount="12", mode="unlimited")
        ready(self.db, "C", amount="7", mode="fixed", stake=10)
        self.assertEqual(bots.release_profit(self.db, self.stamp()), {"A": Decimal("2.34")})
        self.assertEqual(books(self.db), {"A": "10.00", "B": "12.00", "C": "7.00"})
        self.assertEqual(bots.release_profit(self.db, self.stamp()), {})
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log WHERE event_type='bot_profit_released'").fetchone()[0], 1)

    def test_a_movement_just_booked_is_left_to_settle(self):
        bots.set_stake(self.db, "A", "unlimited", None, self.stamp())
        self.move("A", "15")
        bots.set_stake(self.db, "A", "fixed", 10, self.stamp())
        self.assertEqual(bots.release_profit(self.db, self.stamp()), {})
        self.now += timedelta(seconds=bots.SETTLE_SECONDS)
        self.assertEqual(bots.release_profit(self.db, self.stamp()), {"A": Decimal("5.00")})

    def test_a_fixed_bot_is_not_given_more_than_its_stake(self):
        bots.set_stake(self.db, "A", "fixed", 10, self.stamp())
        self.move("A", "4")
        with self.assertRaisesRegex(bots.BotError, "cel mult 6,00"):
            self.move("A", "6.01")
        self.move("A", "6")
        self.assertEqual(books(self.db)["A"], "10.00")

    def test_the_bots_together_never_hold_more_than_the_account(self):
        """32 $: two bots with a fixed 10 $, the third one may get 12 $ and not a cent more."""
        for bot in "AB":
            bots.set_stake(self.db, bot, "fixed", 10, self.stamp())
            self.move(bot, "10", base="32")
        bots.set_stake(self.db, "C", "unlimited", None, self.stamp())
        with self.assertRaisesRegex(bots.BotError, "neîmpărțită: 12,00"):
            self.move("C", "12.01", base="32")
        self.move("C", "12", base="32")
        self.assertEqual(books(self.db), {"A": "10.00", "B": "10.00", "C": "12.00"})

    def bet(self, shares="8.69", redeem="not_started"):
        with self.db.connection() as conn:
            conn.execute("""INSERT OR IGNORE INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc,bot_id)
                            VALUES ('p','2001','m','m','open','t','t','A')""")
            conn.execute("""INSERT OR IGNORE INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,updated_at_utc)
                            VALUES ('p','2001','x','x','x','t')""")
            conn.execute("UPDATE positions SET filled_shares=?", (shares,))
            conn.execute("UPDATE live_position_metadata SET redeem_status=?", (redeem,))

    def test_what_confirms_an_open_bet(self):
        """Its SELL still waiting, in the reading of the cash; anything else holds back what it may have paid."""
        ready(self.db, "A", amount="0")

        def held(orders=None, shares=None, redeem="not_started", size="8.69"):
            self.bet(size, redeem)
            with self.db.connection() as conn:
                split = bots.Account().split(conn, bots.Reading(Decimal("60"), self.now, orders, shares), self.now)
            self.assertEqual(split.unallocated + split.held, 60)
            return split.held
        sell = {"asset_id": "x", "side": "SELL", "original_size": "8.68", "size_matched": "0"}
        self.assertEqual(held(), Decimal("8.69"))                                       # nothing is known
        self.assertEqual(held([], {}), Decimal("8.69"))                                 # gone
        self.assertEqual(held([], {"x": Decimal("8.69")}), Decimal("8.69"))             # the list may be late
        self.assertEqual(held([sell]), 0)                                               # its size is rounded down
        self.assertEqual(held([{**sell, "size_matched": "4"}]), Decimal("4.01"))        # a part of it was sold
        self.assertEqual(held([{**sell, "asset_id": "y"}]), Decimal("8.69"))
        self.assertEqual(held([{**sell, "side": "BUY"}]), Decimal("8.69"))
        self.assertEqual(held([sell], redeem="submitting"), Decimal("8.69"))            # being paid right now
        self.assertEqual(held(size="0"), 0)                                             # only an order, nothing bought

    def test_a_list_that_is_cut_or_missing_is_never_an_empty_one(self):
        account = {"connection": {"checked_at_utc": self.stamp()}, "account_data": {
            "balance": {"total": 60}, "positions": {"status": "not_synced", "items": []}, "open_orders": {"items": [{"id": "1"}]}}}
        seen = bots.reading(account)
        self.assertEqual((seen.cash, seen.shares, seen.orders), (60, None, [{"id": "1"}]))
        self.assertEqual(bots.reading({}), bots.Reading(None, None))
        self.assertEqual(bots.shares_of([{"asset_id": "a", "current_size": "2"}, {"token_id": "b", "size": 3}, {"asset_id": "c"}]),
                         {"a": 2, "b": 3})

    def test_more_bots_need_no_code(self):
        with self.db.connection() as conn:
            conn.execute("INSERT INTO bots(id,name,place,updated_at_utc) VALUES ('D','Bot D',4,'t')")
        ready(self.db, "D", amount="5")
        self.assertEqual(books(self.db)["D"], "5.00")
        self.db.initialize()
        self.assertEqual(len(bots.overview(self.db)), 4)


if __name__ == "__main__":
    unittest.main()
