"""Trades that Polymarket cancels, amounts that differ by rounding, and a lost answer without a fee field.

None of them may lose money of a bot, lock it, or buy or sell the same bet twice.
"""
from __future__ import annotations

import sqlite3
import unittest
import unittest.mock
from decimal import Decimal
from types import SimpleNamespace

from backend.app import bots, main
from backend.app.db import Database
from backend.tests import money_world
from backend.tests.boti import books
from backend.tests.test_three_bots import WALLET

SIZE = "23.42"   # shares for 20 $ at 85 cents, fee included


class Story(money_world.MoneyWorld):
    def account(self, *args, **options):
        engine = super().account(*args, **options)
        fill = self.sdk.fill

        def now(*values, **more):
            fill(*values, **more)
            self.sdk.account_trades[-1]["matched_at"] = self.stamp()
        self.sdk.fill = now
        return engine

    async def quiet(self, engine, seconds=15, passes=2):
        """Only the books move; they need not agree with the account yet."""
        keep, self.assert_sum = self.assert_sum, lambda: None
        try:
            await self.book(engine, seconds, passes)
        finally:
            self.assert_sum = keep

    def begin(self, cash=60, bot="A", amount="20"):
        engine = self.account(cash, bot, amount=amount)
        self.api()
        return engine

    def rows(self, query, *values):
        with self.db.connection() as conn:
            return [dict(row) for row in conn.execute(query, values).fetchall()]

    def status(self, order_id, matched, size, status="MATCHED", **more):
        self.sdk.finished[order_id] = SimpleNamespace(size_matched=matched, original_size=size, status=status, **more)

    def position(self, match_id="2001"):
        return self.rows("SELECT * FROM positions WHERE source_match_id=?", match_id)[0]

    def waiting_sells(self):
        return [item for item in self.sdk.open_orders if item["side"] == "SELL"]

    def assert_books_are_true(self, **expected):
        for bot, amount in expected.items():
            self.assertAlmostEqual(float(books(self.db)[bot]), float(amount), 2)
        self.assert_sum()

    def messages(self):
        return self.telegram_says("live-sync:v1:failed-trade:")

    async def bought(self, engine, status="MATCHED"):
        """Bot A has its bet on 2001 and its SELL waits."""
        await self.step(engine)
        order = self.order_of("2001")
        size = next(item["size"] for item in self.sdk.open_orders if item["id"] == order)
        self.sdk.fill(order)
        self.sdk.account_trades[-1]["status"] = status
        self.status(order, size, size)
        await self.book(engine)
        self.assertEqual(len(self.waiting_sells()), 1)
        return self.sdk.account_trades[-1]["id"]

    async def sold(self, engine, status="MATCHED"):
        order = self.order_of("2001", "SELL")
        size = next(item["size"] for item in self.sdk.open_orders if item["id"] == order)
        self.sdk.fill(order)
        self.sdk.account_trades[-1]["status"] = status
        self.status(order, size, size)
        await self.book(engine)
        self.assertEqual(self.position()["status"], "closed")
        return self.sdk.account_trades[-1]["id"]


class FailedTradeTests(Story):
    async def test_a_failed_purchase_gives_the_money_back_once(self):
        for status in ("MATCHED", "CONFIRMED"):
            with self.subTest(status=status):
                self.setUp()
                engine = self.begin()
                trade = await self.bought(engine, status)
                self.sdk.chain(trade, "FAILED")
                for _ in range(4):
                    await self.book(engine)
                self.assert_books_are_true(A=20)
                self.assertEqual((self.position()["status"], self.bets()), ("closed", {}))
                self.assertEqual(self.waiting_sells(), [])            # no SELL of shares that never came
                self.assertEqual(len(self.messages()), 1)
                self.assertIn("Bot A", self.messages()[0])
                await self.step(engine, 61, passes=3)
                self.assertEqual(self.buys(), ["2001", "2002"])       # goes on, and never twice on the same match

    async def test_an_old_answer_does_not_book_it_again(self):
        engine = self.begin()
        trade = await self.bought(engine)
        self.sdk.chain(trade, "FAILED")
        await self.book(engine)
        for _ in range(3):                                            # a server that is behind, then the truth again
            self.sdk.account_trades[0]["status"] = "CONFIRMED"
            engine._last_trade_check = None
            await self.book(engine)
            self.sdk.account_trades[0]["status"] = "FAILED"
            await self.book(engine)
        self.assert_books_are_true(A=20)
        self.assertEqual(len(self.messages()), 1)

    async def test_a_retried_trade_is_waited_for(self):
        engine = self.begin()
        trade = await self.bought(engine)
        before = books(self.db)["A"]
        self.sdk.chain(trade, "RETRYING")
        for _ in range(40):                                           # twenty minutes
            await self.quiet(engine)
        self.assertEqual((books(self.db)["A"], self.position()["status"]), (before, "open"))
        self.assertEqual(self.buys(), ["2001"])
        self.sdk.chain(trade, "CONFIRMED")
        await self.book(engine)
        self.assert_books_are_true(A=before)
        self.assertEqual((self.messages(), len(self.waiting_sells())), ([], 1))

    async def test_a_trade_already_retried_when_first_seen_is_not_booked_yet(self):
        for end in ("CONFIRMED", "FAILED"):
            for known in (True, False):
                with self.subTest(end=end, known=known):
                    self.setUp()
                    engine = self.begin()
                    await self.step(engine)
                    order = self.order_of("2001")
                    self.sdk.fill(order)
                    trade = self.sdk.account_trades[-1]["id"]
                    if known:
                        self.status(order, SIZE, SIZE)
                    self.sdk.chain(trade, "RETRYING")
                    await self.quiet(engine, 15, 12)
                    self.assertEqual((self.rows("SELECT * FROM order_fills"), self.buys()), ([], ["2001"]))
                    self.sdk.chain(trade, end)
                    await self.book(engine)
                    self.assertEqual(self.position()["status"], "open" if end == "CONFIRMED" else "closed")
                    self.assert_books_are_true(A=20 if end == "FAILED" else 20 - Decimal(self.position()["invested"]))
                    await self.step(engine, 61, passes=2)
                    self.assertEqual(self.buys(), ["2001"] if end == "CONFIRMED" else ["2001", "2002"])

    async def test_a_failed_sale_puts_the_shares_back(self):
        engine = self.begin()
        await self.bought(engine, "CONFIRMED")
        paid, trade = books(self.db)["A"], await self.sold(engine)
        self.sdk.chain(trade, "FAILED")
        for _ in range(4):
            await self.book(engine)
        self.assert_books_are_true(A=paid)
        self.assertEqual(self.position()["status"], "open")
        self.assertEqual(Decimal(self.position()["filled_shares"]), self.sdk.held["2001"])
        self.assertEqual(len(self.waiting_sells()), 1)                # one SELL again, for exactly these shares
        self.assertEqual(len(self.messages()), 1)
        self.sdk.fill(self.waiting_sells()[0]["id"])
        await self.book(engine)
        self.assertEqual((self.position()["status"], self.sdk.held["2001"]), ("closed", 0))
        self.assert_sum()

    async def test_a_failed_sale_while_the_bot_has_already_bought_again(self):
        engine = self.begin()
        await self.bought(engine, "CONFIRMED")
        trade = await self.sold(engine)
        await self.step(engine, 15)
        self.sdk.fill(self.order_of("2002"))
        await self.book(engine)
        self.sdk.chain(trade, "FAILED")
        for _ in range(4):
            await self.book(engine)
        self.assertEqual({(row["source_match_id"], row["bot_id"]) for row in self.rows(
            "SELECT * FROM positions WHERE status='open'")}, {("2001", "A"), ("2002", "A")})
        self.assert_sum()
        self.assertEqual(sorted(item["asset_id"] for item in self.waiting_sells()), ["2001", "2002"])
        for _ in range(3):
            shown = self.look()
        self.assertFalse(shown["split"]["short"])
        balance = sum(item["balance_usdc"] for item in shown["bots"])  # both bets count in the balance of the bot
        self.assertAlmostEqual(balance + shown["split"]["unallocated_usdc"],
                               float(self.sdk.cash + sum(self.sdk.held.values()) * Decimal("0.80")), 2)
        await self.step(engine, 61, passes=3)
        self.assertEqual(self.buys(), ["2001", "2002"])                # nothing new before both are over
        for order in self.waiting_sells():
            self.sdk.fill(order["id"])
        await self.book(engine)
        self.assertEqual(self.bets(), {})
        await self.step(engine, 61)
        self.assertEqual(self.buys(), ["2001", "2002", "2003"])

    async def test_the_order_still_in_the_market_is_pulled_when_its_money_is_gone(self):
        engine = self.begin()
        await self.bought(engine, "CONFIRMED")
        trade = await self.sold(engine)
        await self.step(engine, 15)
        self.assertEqual(self.buys(), ["2001", "2002"])
        self.sdk.chain(trade, "FAILED")
        await self.step(engine, 15, passes=2)
        self.assertIn(self.sdk.open_orders and "order-3", [item for call in self.sdk.cancel_calls for item in call])

    async def test_one_of_two_trades_failed(self):
        for side in ("BUY", "SELL"):
            for counted in (True, False):       # does Polymarket still count it in size_matched?
                with self.subTest(side=side, counted=counted):
                    self.setUp()
                    engine = self.begin()
                    if side == "SELL":
                        await self.bought(engine, "CONFIRMED")
                    else:
                        await self.step(engine)
                    order, before = self.order_of("2001", side), Decimal(self.position()["filled_shares"] or 0)
                    size = next(Decimal(item["size"]) for item in self.sdk.open_orders if item["id"] == order)
                    self.sdk.fill(order, "10")
                    first = self.sdk.account_trades[-1]
                    self.sdk.fill(order)
                    self.status(order, str(size), str(size))
                    await self.book(engine)
                    self.sdk.chain(first["id"], "FAILED")
                    self.status(order, str(size if counted else size - 10), str(size))
                    for _ in range(4):
                        await self.book(engine)
                    left = size - 10 if side == "BUY" else before - size + 10
                    self.assertEqual((Decimal(self.position()["filled_shares"]), self.position()["status"]), (left, "open"))
                    self.assert_sum()
                    self.assertEqual([Decimal(item["size"]) for item in self.waiting_sells()],
                                     [left.quantize(Decimal("0.01"), rounding="ROUND_DOWN")])

    async def test_it_failed_before_it_was_ever_booked(self):
        for counted in (True, False):
            with self.subTest(counted=counted):
                self.setUp()
                engine = self.begin()
                await self.step(engine)
                order = self.order_of("2001")
                self.sdk.fill(order, "10")
                one = self.sdk.account_trades[-1]["id"]
                self.sdk.fill(order)
                two = self.sdk.account_trades[-1]["id"]
                self.sdk.chain(one, "FAILED")
                self.sdk.chain(two, "FAILED")
                self.status(order, SIZE if counted else "0", SIZE)
                await self.step(engine, 15, passes=3)
                self.assert_books_are_true(A=20)
                self.assertEqual((self.position()["status"], self.buys()), ("closed", ["2001", "2002"]))

    async def test_the_only_part_that_traded_failed_and_the_rest_was_cancelled(self):
        for status in ("CANCELED", "MATCHED"):
            with self.subTest(status=status):
                self.setUp()
                engine = self.begin()
                await self.step(engine)
                order = self.order_of("2001")
                self.sdk.fill(order, "5")
                self.sdk.chain("trade-1", "FAILED")
                self.sdk.open_orders.clear()
                self.status(order, "0", SIZE, status)
                await self.book(engine)
                self.assertEqual(self.position()["status"], "closed")
                self.assert_books_are_true(A=20)

    async def test_a_trade_not_seen_yet_is_not_taken_for_the_failed_one(self):
        for named in (("trade-1", "trade-2"), ()):       # Polymarket may leave out the names of the trades
            with self.subTest(named=named):
                self.setUp()
                engine = self.begin()
                await self.step(engine)
                order = self.order_of("2001")
                self.sdk.fill(order, "10")
                self.sdk.fill(order, "10")
                self.sdk.chain("trade-1", "FAILED")
                self.status(order, "10", SIZE, "CANCELED", associate_trades=named)   # the failed one is not counted
                self.sdk.open_orders.clear()
                hidden = self.sdk.account_trades.pop()
                with unittest.mock.patch.object(type(self.sdk), "positions", []):    # and the list of positions is late
                    await self.quiet(engine, 30, 3)
                self.assertEqual((self.position()["status"], self.buys()), ("pending_entry", ["2001"]))
                self.sdk.account_trades.append(hidden)
                await self.book(engine)
                self.assertEqual((self.position()["status"], Decimal(self.position()["filled_shares"])), ("open", 10))

    async def test_a_lost_answer_and_then_a_failed_trade(self):
        engine = self.begin()
        self.sdk.lose_answer = True
        await self.step(engine)
        self.sdk.fill(self.order_of("2001"))
        self.sdk.account_trades[-1].update(trader_side="MAKER", matched_at=self.stamp())
        self.sdk.account_trades[-1]["maker_orders"][0].update(maker_address=WALLET, asset_id="2001")
        self.sdk.chain("trade-1", "FAILED")
        for _ in range(12):
            await self.step(engine, 30)
        self.assert_books_are_true(A=20)
        self.assertEqual((self.position()["status"], self.buys()), ("closed", ["2001", "2002"]))

    async def test_a_lost_answer_and_a_failed_trade_that_names_nobody(self):
        engine = self.begin()
        self.sdk.lose_answer = True
        await self.step(engine)
        self.sdk.open_orders.clear()
        self.sdk.account_trades.append({"id": "x", "status": "FAILED", "trader_side": "MAKER", "matched_at": self.stamp()})
        for _ in range(12):
            await self.step(engine, 30)
        self.assert_books_are_true(A=20)
        self.assertEqual(self.buys(), ["2001", "2002"])

    async def test_a_sale_that_failed_before_the_match_ended(self):
        for won, paid in ((True, 1), (False, 0)):
            with self.subTest(won=won):
                self.setUp()
                engine = self.begin()
                await self.bought(engine, "CONFIRMED")
                free, order = Decimal(books(self.db)["A"]), self.order_of("2001", "SELL")
                shares = Decimal(self.position()["filled_shares"])
                self.sdk.fill(order, "10")
                self.sdk.account_trades[-1]["status"] = "MATCHED"
                await self.book(engine, 5, passes=1)
                self.sdk.chain("trade-2", "FAILED")                    # and nobody has looked since
                engine._last_trade_check = engine._last_position_sync = self.now
                self.sdk.open_orders.clear()
                self.status(order, "10", SIZE, "CANCELED")
                with self.db.connection() as conn:                     # the order was over before the trade failed
                    conn.execute("UPDATE orders SET status='cancelled' WHERE exchange_order_id=?", (order,))
                    conn.execute("""UPDATE live_order_metadata SET reconcile_status='complete' WHERE order_id=
                                    (SELECT id FROM orders WHERE exchange_order_id=?)""", (order,))
                    # Booked by the version before, which did not write down where a trade is: the payout does not wait.
                    conn.execute("UPDATE order_fills SET status=NULL")
                self.sdk.results["2001"] = won
                if not won:
                    self.sdk.held.pop("2001")
                await self.quiet(engine, 5, passes=1)
                self.assertEqual(self.position()["status"], "closed")
                await self.book(engine, passes=3)
                self.assertEqual(self.position()["status"], "closed")
                self.assert_books_are_true(A=free + shares * paid)

    async def test_the_screen_gives_nothing_that_a_failed_purchase_brings_back(self):
        engine = self.begin()
        trade = await self.bought(engine)
        for _ in range(3):
            self.look()
        self.sdk.chain(trade, "RETRYING")
        for _ in range(3):
            split = self.look()["split"]
            self.assertLessEqual(split["unallocated_usdc"], 40.001)
            self.assertIn("lui Bot A", split["held_why"])
        self.assertEqual(self.give("B", 45).status_code, 422)
        self.sdk.chain(trade, "FAILED")
        await self.book(engine)
        split = [self.look() for _ in range(3)][-1]["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (40, 0))

    async def test_the_last_reading_is_older_than_the_end_of_the_trade(self):
        for end in ("CONFIRMED", "FAILED"):
            with self.subTest(end=end):
                self.setUp()
                engine = self.begin()
                trade = await self.bought(engine)
                for _ in range(3):
                    self.look()
                self.sdk.chain(trade, "RETRYING")
                for _ in range(3):
                    self.look()                              # the price is in the account and in the bet: counted twice
                self.sdk.chain(trade, end)
                await self.quiet(engine)                     # the books know the end, the account was not read since
                split = self.shown()["split"]
                self.assertLessEqual(split["unallocated_usdc"], 40.001)
                self.assertIn("lui Bot A", split["held_why"])
                self.assertEqual(self.give("B", 45).status_code, 422)
                split = [self.look() for _ in range(3)][-1]["split"]
                self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (40, 0))

    async def test_the_last_reading_is_older_than_the_end_of_the_sale(self):
        for end in ("CONFIRMED", "FAILED"):
            with self.subTest(end=end):
                self.setUp()
                engine = self.begin()
                await self.bought(engine, "CONFIRMED")
                for _ in range(3):
                    self.look()
                trade = await self.sold(engine)
                self.sdk.chain(trade, "RETRYING")
                for _ in range(3):
                    self.look()
                self.sdk.chain(trade, end)
                await self.quiet(engine)
                split = self.shown()["split"]
                self.assertFalse(split["short"])             # no false alarm
                self.assertLessEqual(split["unallocated_usdc"], 40.001)
                split = [self.look() for _ in range(3)][-1]["split"]
                self.assertEqual((split["unallocated_usdc"], split["held_usdc"], split["short"]), (40, 0, False))

    async def test_a_sale_that_is_retried_is_not_missing_money(self):
        engine = self.begin()
        await self.bought(engine, "CONFIRMED")
        for _ in range(3):
            self.look()
        trade = await self.sold(engine)
        self.sdk.chain(trade, "RETRYING")
        monitor = self.monitor()
        for _ in range(4):
            split = self.look()["split"]
            self.assertFalse(split["short"])
            self.assertLessEqual(split["unallocated_usdc"], 40.001)
            self.assertIn("vânzarea lui Bot A", split["held_why"])
            monitor._check_bots_money(monitor_state := {}, self.now.timestamp())
            self.assertFalse(monitor_state["money"]["short"])
        self.sdk.chain(trade, "CONFIRMED")
        await self.book(engine)
        split = [self.look() for _ in range(3)][-1]["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (40, 0))

    async def test_the_payout_waits_for_a_trade_that_is_retried(self):
        for side in ("BUY", "SELL"):
            for end in ("CONFIRMED", "FAILED"):
                with self.subTest(side=side, end=end):
                    self.setUp()
                    engine = self.begin()
                    await self.step(engine)
                    order = self.order_of("2001")
                    self.sdk.fill(order, "10")
                    self.sdk.fill(order)                        # 10 and 13.42 shares
                    self.sdk.account_trades[-1]["status"] = "MATCHED"
                    self.status(order, SIZE, SIZE)
                    await self.book(engine)
                    trade = "trade-2"
                    if side == "SELL":
                        self.sdk.fill(self.order_of("2001", "SELL"), "5")
                        self.sdk.account_trades[-1]["status"], trade = "MATCHED", "trade-3"
                        self.sdk.account_trades[1]["status"] = "CONFIRMED"
                    await self.book(engine)
                    self.sdk.chain(trade, "RETRYING")
                    for item in list(self.sdk.open_orders):
                        self.sdk.open_orders.remove(item)
                        self.status(item["id"], item["size_matched"], item["size"], "CANCELED")
                    self.sdk.results["2001"] = True
                    await self.quiet(engine, 15, 8)
                    self.assertEqual((self.sdk.redeem_calls, self.position()["status"]), ([], "open"))
                    self.sdk.chain(trade, end)
                    await self.quiet(engine, 15, 12)   # two minutes for another trade of the order to appear
                    self.assertEqual((len(self.sdk.redeem_calls), self.position()["status"]), (1, "closed"))
                    self.assert_sum()                           # the books got exactly what was paid

    async def test_followed_while_the_bot_is_stopped(self):
        from unittest.mock import AsyncMock, patch
        engine = self.begin()
        await self.bought(engine, "CONFIRMED")
        paid, trade = books(self.db)["A"], await self.sold(engine)
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")
        sent = len(self.sdk.post_calls)
        self.sdk.chain(trade, "FAILED")
        with patch.object(engine, "_connect_sdk", AsyncMock(return_value=self.sdk)):
            for _ in range(3):
                self.now += bots.timedelta(seconds=15)
                with patch("backend.app.live_worker._utc_now", return_value=self.now):
                    await engine.sync_while_stopped()
        self.assert_books_are_true(A=paid)
        self.assertEqual((self.position()["status"], len(self.sdk.post_calls)), ("open", sent))

    def test_a_database_of_the_version_before(self):
        with self.db.connection() as conn:
            conn.execute("DROP INDEX idx_positions_one_per_bot")
            conn.execute("""CREATE UNIQUE INDEX idx_positions_one_per_bot ON positions(bot_id) WHERE bot_id IS NOT NULL
                            AND status IN ('pending_entry','open','partially_filled','closing')""")
        for _ in range(2):
            Database(self.path).initialize()
        insert = """INSERT INTO positions(id,match_name,market,status,created_at_utc,updated_at_utc,bot_id,returned_at_utc)
                    VALUES (?,'m','m','open','x','x','A',?)"""
        with self.db.connection() as conn:
            conn.execute(insert, ("1", None))
            conn.execute(insert, ("2", "x"))                            # came back with a failed sale
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(insert, ("3", None))                       # still one bet or BUY per bot


class RoundingTests(Story):
    async def amounts(self, side, difference, loops=20):
        """The order says ``difference`` more than its trades."""
        engine = self.begin()
        if side == "SELL":
            await self.bought(engine, "CONFIRMED")
        else:
            await self.step(engine)
        order = self.order_of("2001", side)
        size = next(Decimal(item["size"]) for item in self.sdk.open_orders if item["id"] == order)
        self.sdk.fill(order, str(size - max(Decimal(0), Decimal(difference))))
        self.sdk.open_orders[:] = [item for item in self.sdk.open_orders if item["id"] != order]
        self.status(order, str(size + min(Decimal(0), Decimal(difference))), str(size))
        for _ in range(loops):
            await self.quiet(engine, 60, passes=1)
        return engine

    async def test_a_difference_of_rounding_does_not_lock_the_bot(self):
        for side in ("BUY", "SELL"):
            for difference in ("0.000001", "-0.000001", "0.004"):
                with self.subTest(side=side, difference=difference):
                    self.setUp()
                    await self.amounts(side, difference, loops=3)
                    self.assertEqual(self.position()["status"], "open" if side == "BUY" else "closed")
                    self.assertEqual(len(self.waiting_sells()), side == "BUY")
                    self.assert_sum()

    async def test_a_real_difference_is_still_told(self):
        for difference in ("0.01", "0.5"):
            with self.subTest(difference=difference):
                self.setUp()
                engine = await self.amounts("BUY", difference)
                self.assertEqual(self.waiting_sells(), [])               # not taken as finished
                waiting = self.db.live_orders_requiring_reconciliation()
                self.assertEqual(len(waiting), 1)
                self.assertEqual(self.buys(), ["2001"])
        self.setUp()
        await self.amounts("BUY", "-0.01")
        self.assertTrue([item for item in self.telegram.messages if "uncertain" in item[0]])

    async def test_rounding_when_polymarket_no_longer_has_the_order(self):
        engine = self.begin()
        await self.step(engine)
        order = self.order_of("2001")
        size = next(Decimal(item["size"]) for item in self.sdk.open_orders if item["id"] == order)
        self.sdk.fill(order, str(size - Decimal("0.000001")))
        self.sdk.open_orders.clear()
        await self.book(engine, 5, passes=1)
        self.assertEqual(self.rows("SELECT status FROM orders")[0]["status"], "filled")


class LostAnswerTests(Story):
    async def test_a_trade_without_the_fee_field(self):
        for side in ("BUY", "SELL"):
            with self.subTest(side=side):
                self.setUp()
                engine = self.begin()
                if side == "SELL":
                    await self.step(engine)
                    self.sdk.fill(self.order_of("2001"))
                self.sdk.lose_answer = True
                await self.step(engine, 15)
                order = self.order_of("2001", side)
                item = next(item for item in self.sdk.open_orders if item["id"] == order)
                shares, price = Decimal(item["size"]), Decimal(item["price"])
                fee = (Decimal("0.03") * shares * price * (1 - price)).quantize(Decimal("0.00001"))
                self.sdk.fill(order, fee_rate=str(fee))
                trade = self.sdk.account_trades[-1]
                trade.update(trader_side="TAKER", asset_id="2001", matched_at=self.stamp())
                trade.pop("fee_rate_bps", None)
                await self.quiet(engine, 30, passes=10)
                fills = self.rows("SELECT * FROM order_fills WHERE side=?", side)
                self.assertEqual([Decimal(row["fee"]) for row in fills], [fee])
                self.assertEqual(self.position()["status"], "open" if side == "BUY" else "closed")
                self.assert_sum()
                self.assertEqual(len([call for call in self.sdk.post_calls if call["side"] == side]), 1)
                self.look()
                self.assertEqual(self.give("B", 10).status_code, 200)     # the rings move again


if __name__ == "__main__":
    unittest.main()
