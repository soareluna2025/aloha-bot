"""Money that may belong to a bet nobody has confirmed yet: counted in one place, never given twice, never stuck."""
from __future__ import annotations

import asyncio
import threading
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from backend.app import bots, main, withdrawal
from backend.tests import money_world
from backend.tests.boti import books, ready
from backend.tests.money_world import number


class Story(money_world.MoneyWorld):
    async def sold_but_not_booked(self):
        """A (20 of 60 $) has bought and sold everything; the sale is not in the books. Really unallocated: 40 $."""
        engine = self.account(60, "A", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        await self.step(engine)
        for _ in range(3):
            self.look()
        self.sdk.fill(self.order_of("2001", "SELL"))
        return engine

    def assert_covered(self):
        self.assertLessEqual(self.cash_of_bots(), self.sdk.cash + bots.CENT)


class FiveWaysTests(Story):
    """The five ways in which the sale of a bot became "unallocated" and could be given or sent away."""

    async def refuses(self, positions, before=lambda: None):
        engine = await self.sold_but_not_booked()
        before()
        for _ in range(3):
            split = self.look(positions=positions)["split"]
            self.assertLessEqual(split["unallocated_usdc"], 40.001)
            self.assertGreater(split["unallocated_usdc"], 39)        # the rest stays free to give
            self.assertGreater(split["held_usdc"], 20)
            self.assertIn("pariul lui Bot A", split["held_why"])
        refused = self.give("B", 45)
        self.assertEqual(refused.status_code, 422)
        self.assertIn("pariul lui Bot A", refused.json()["detail"])
        self.assertEqual(self.give("B", 39).status_code, 200)
        await self.book(engine)
        self.assert_covered()
        split = [self.look() for _ in range(2)][-1]["split"]           # recorded: all of it is known again
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"], split["held_why"]), (1, 0, None))

    async def test_1_the_list_of_positions_is_missing(self):
        await self.refuses(None)

    async def test_2_the_list_of_positions_is_late(self):
        await self.refuses([{"asset_id": "2001", "condition_id": "c2001", "current_size": "23.52", "current_value": "23.4"}])

    async def test_3_the_list_of_positions_is_cut(self):
        await self.refuses([{"asset_id": f"old{item}", "current_size": "5", "current_value": "0"} for item in range(21)])

    async def test_4_a_restart_in_the_middle(self):
        await self.refuses(None, self.restart)

    async def test_4b_a_restart_while_the_list_still_shows_the_shares(self):
        await self.refuses([{"asset_id": "2001", "current_size": "23.52", "current_value": "23.4"}], self.restart)

    async def test_5_the_automatic_withdrawal(self):
        engine = self.account(60, "A", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        self.look()
        size = self.sdk.held.pop("2001")                      # sold by hand on Polymarket, before the bot put its SELL
        self.sdk.cash += size * Decimal("0.90")
        _, sent = await self.withdraw()
        self.assertTrue(16 < sent <= 40, sent)


class RequirementTests(Story):
    async def test_one_function_answers_the_screen_the_api_the_withdrawal_the_alarm_and_mcp(self):
        await self.sold_but_not_booked()
        monitor = self.monitor()
        for _ in range(3):
            shown = number(self.look(positions=None)["split"]["unallocated_usdc"])
            monitor.check()
        with patch.object(bots.Account, "split", side_effect=AssertionError("asked")) as asked:
            with self.assertRaises(AssertionError):
                self.shown()
            with self.assertRaises(AssertionError):
                self.give("B", 1)
            with self.assertLogs("backend.app.health_monitor", "ERROR"):
                monitor.check()
            with patch.object(withdrawal, "_money_moving", return_value=False):   # or it waits for the sale
                said, sent = await self.withdraw()
            self.assertEqual((asked.call_count, sent), (4, 0))
            self.assertIn("nereușită", said)
        self.assertAlmostEqual(number(self.mcp()["unallocated_usdc"]), shown, 2)
        over, exact = self.give("B", shown + 1), self.give("B", shown.quantize(bots.CENT, rounding="ROUND_DOWN"))
        self.assertEqual((over.status_code, exact.status_code), (422, 200))

    async def test_unknown_positions_hold_only_what_the_open_bet_can_be_worth(self):
        """Restart right after a BUY, no SELL waiting yet, no list: neither zero held nor everything blocked."""
        engine = self.account(60, "A", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        self.restart()
        split = self.look(positions=None, orders=[])["split"]
        self.assertAlmostEqual(split["held_usdc"], float(self.sdk.held["2001"]), 1)
        self.assertAlmostEqual(split["held_usdc"] + split["unallocated_usdc"], 40, 2)
        self.assertEqual(self.give("B", 15).status_code, 200)
        self.assertEqual(self.give("B", 15).status_code, 422)
        await self.step(engine)                                # the SELL waits whole: the bet is confirmed
        split = self.look(positions=None)["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (25, 0))

    async def test_money_taken_from_a_bot_can_be_given_to_another_while_bets_are_not_confirmed(self):
        """Nothing is left beside the bots, so their bets cannot have paid anything that is not seen."""
        engine = self.account(60, "A", "B", "C", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        await self.buy_and_fill(engine)
        split = self.look(positions=None, orders=[])["split"]         # the first reading after a restart
        self.assertEqual((split["unallocated_usdc"], split["spare_usdc"], split["held_usdc"]), (0, 0, 0))
        self.now += timedelta(seconds=1)
        self.assertEqual(self.give("C", 20, "take").status_code, 200)
        self.assertEqual(self.shown()["split"]["spare_usdc"], 20)
        self.assertEqual(self.give("A", "20.01").status_code, 422)
        self.assertEqual(self.give("A", 20).status_code, 200)

    async def test_nothing_open_means_nothing_held(self):
        self.account(60, "A", amount="20")
        self.api()
        split = self.look(positions=None, orders=None)["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (40, 0))
        self.assertEqual(self.give("B", 40).status_code, 200)

    async def test_free_money_is_taken_back_whatever_is_not_known(self):
        engine = await self.sold_but_not_booked()
        ready(self.db, "B", amount="10")
        self.look(positions=None)
        self.assertEqual(self.give("B", 4, "take").status_code, 200)                    # a sale is being recorded
        self.restart()
        self.reading = {"connection": {"status": "error"}, "safety": {}, "account_data": {}}
        self.assertIsNone(self.shown()["split"]["unallocated_usdc"])
        self.assertEqual(self.give("B", 5, "take").status_code, 200)                    # nothing was ever read
        with patch.object(main.withdrawal, "in_progress", return_value=True):
            self.assertEqual(self.give("B", "0.5", "take").status_code, 200)            # a withdrawal is going on
        self.assertEqual(books(self.db)["B"], "0.50")
        self.assertEqual(self.give("B", 1, "take").status_code, 422)                    # only what is free
        await self.book(engine)

    async def test_a_deposit_during_an_open_bet_ends_by_itself(self):
        """The bet has no SELL (too small to be sold): the list alone confirms it, once it has said so for ten minutes."""
        engine = self.account(60, "A", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        self.look()
        self.sdk.cash += 30
        for _ in range(2):
            split = self.look(orders=[])["split"]
        self.assertGreater(split["held_usdc"], 20)
        self.assertEqual(split["held_usdc"] + split["unallocated_usdc"], 70)
        for _ in range(11):
            split = self.look(orders=[])["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"], split["held_why"]), (70, 0, None))

    async def test_an_unfinished_redemption_does_not_hide_a_deposit_for_ever(self):
        engine = self.account(60, "A", amount="20")
        self.api()
        await self.buy_and_fill(engine)
        self.look()
        with self.db.connection() as conn:
            conn.execute("UPDATE live_position_metadata SET redeem_status='reconciliation_required'")
        self.restart()
        self.sdk.cash += 30
        for _ in range(2):
            split = self.look(orders=[])["split"]
        shares = float(self.sdk.held["2001"])
        self.assertAlmostEqual(split["unallocated_usdc"], 70 - shares, 2)
        self.assertAlmostEqual(split["held_usdc"], shares, 2)
        self.assertEqual(self.give("B", 40).status_code, 200)

    async def test_a_deposit_seen_once_says_that_the_account_is_read_again(self):
        self.account(60, "A", amount="20")
        self.api()
        self.look()
        self.sdk.cash += 25
        split = self.look()["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"], split["held_why"]), (40, 25, "se recitește contul"))
        self.assertEqual(self.give("B", 40).status_code, 200)
        split = self.look()["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (25, 0))

    async def test_a_withdrawal_and_money_given_meet_in_one_transaction(self):
        """The withdrawal leaves exactly while the money is being given: only one of them may have it."""
        self.account(60)
        self.api()
        for _ in range(2):
            self.look()
        real = bots.move_money

        def meanwhile(*args):
            thread = threading.Thread(target=lambda: asyncio.run(self.withdraw()))
            thread.start()
            thread.join()
            return real(*args)
        with patch.object(bots, "move_money", side_effect=meanwhile):
            answer = self.give("A", 50)
        self.assertEqual(answer.status_code, 422)
        self.assertIn("O retragere este în curs", answer.json()["detail"])
        self.assertEqual((self.withdrawn(), self.cash_of_bots()), (60, 0))

    async def test_a_finished_withdrawal_that_the_reading_does_not_show_yet(self):
        self.account(60)
        self.api()
        for _ in range(2):
            self.look()
        await self.withdraw(reserve=25)
        with self.db.connection() as conn:
            conn.execute("UPDATE withdrawal_transfers SET status='completed'")
        split = self.shown()["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (25, 35))
        self.assertIn("retragere", split["held_why"])
        self.assertEqual(self.give("A", 30).status_code, 422)
        self.assertEqual(self.give("A", 20).status_code, 200)
        for _ in range(2):
            split = self.look()["split"]
        self.assertEqual((split["unallocated_usdc"], split["held_usdc"]), (5, 0))


class BuyOnTheWayTests(Story):
    async def test_a_recorded_buy_takes_nothing_from_the_unallocated_money(self):
        """The list of positions does not have the new shares yet; the cash already matches the books."""
        engine = self.account(60, "A", amount="20")
        self.api()
        for _ in range(2):
            self.look()
        await self.buy_and_fill(engine)
        for positions in ([], None, "wallet"):
            split = self.look(positions=positions)["split"]
            self.assertAlmostEqual(split["unallocated_usdc"], 40, 2)
            self.assertEqual(split["held_usdc"], 0)

    async def test_a_buy_not_recorded_yet_is_not_missing_money(self):
        engine = self.account(20, "A", amount="20")
        self.api()
        monitor = self.monitor()
        for _ in range(2):
            self.look()
        await self.step(engine)
        self.sdk.fill(self.order_of("2001"))
        for _ in range(4):
            data = self.look()
            monitor.check()
            self.assertEqual((data["split"]["short"], data["split"]["unallocated_usdc"]), (False, 0))
            self.assertNotIn("nu mai acoperă", data["bots"][0]["note"])
        self.assertEqual(self.telegram_says("bots-short"), [])

    async def test_a_buy_on_the_way_is_told_and_comes_back(self):
        engine = self.account(60, "A", amount="20")
        self.api()
        for _ in range(2):
            self.look()
        await self.step(engine)
        self.sdk.fill(self.order_of("2001"))
        for _ in range(3):
            split = self.look()["split"]
            self.assertAlmostEqual(split["unallocated_usdc"] + split["held_usdc"], 40, 2)
            self.assertIn("cumpărarea lui Bot A", split["held_why"])
        await self.book(engine)
        for _ in range(2):
            split = self.look()["split"]
        self.assertAlmostEqual(split["unallocated_usdc"], 40, 2)
        self.assertEqual(split["held_usdc"], 0)

    async def test_money_that_really_left_is_still_told(self):
        self.account(40, "A", "B", amount="20")
        self.api()
        monitor = self.monitor()
        self.look()
        self.sdk.cash = Decimal("35")
        for _ in range(5):
            split = self.look()["split"]
            monitor.check()
        self.assertEqual((split["short"], split["unallocated_usdc"], split["held_usdc"]), (True, -5, 0))
        self.assertEqual(len(self.telegram_says("bots-short")), 1)
        self.assertIn("5", self.telegram_says("bots-short")[0])


class McpTests(Story):
    async def test_mcp_tells_what_the_screen_tells(self):
        engine = await self.sold_but_not_booked()
        monitor = self.monitor()
        for positions in (None, "wallet", []):
            split = self.look(positions=positions)["split"]
            monitor.check()
            told = self.mcp()
            self.assertAlmostEqual(number(told["unallocated_usdc"]), number(split["unallocated_usdc"]), 2)
            self.assertAlmostEqual(number(told["held_usdc"]), number(split["held_usdc"]), 2)
            self.assertEqual(told["held_why"], split["held_why"])
        self.give("B", 30)                                  # before the next check of the monitor
        self.assertAlmostEqual(number(self.mcp()["unallocated_usdc"]), number(self.shown()["split"]["unallocated_usdc"]), 2)
        await self.book(engine)


if __name__ == "__main__":
    unittest.main()
