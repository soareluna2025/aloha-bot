"""Three bots in one account: every story ends with "sum of the bots + unallocated = the account"."""
from __future__ import annotations

import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from backend.app import bots, bots_screen, withdrawal
from backend.app.db import Database
from backend.app.live_worker import LiveTradingEngine
from backend.tests.boti import books, ready
from backend.tests.test_limit_orders import RestingSDK
from backend.tests.test_live_worker import FakeTelegram
from backend.tests.test_live_worker_market_data import FakeMarketData, matched_market
from backend.tests.test_withdrawal import RECIPIENT, SETTINGS, WALLET, Bridge, Handle

MATCHES = ("2001", "2002", "2003", "2004", "2005", "2006")   # in the order AlohaScan ranks them


class Exchange(RestingSDK):
    """Keeps real money and shares, so the books can be compared with the wallet at any moment."""

    wallet_address = WALLET
    can_redeem = True

    def __init__(self, cash):
        super().__init__()
        self.cash, self.held, self.results, self.lose_answer, self.sent = Decimal(cash), {}, {}, False, []

    @property
    def balance(self):
        return str(int(self.cash * 1_000_000))

    @balance.setter
    def balance(self, _value):
        pass

    @property
    def positions(self):
        return [{"asset_id": asset, "condition_id": "c" + asset, "current_size": str(shares),
                 "current_value": str(shares * Decimal("0.80"))} for asset, shares in self.held.items() if shares > 0]

    @positions.setter
    def positions(self, _value):
        pass

    async def list_wallet_open_orders_all(self):
        return [{key: value for key, value in item.items() if key != "left"} for item in self.open_orders]

    async def post_order(self, signed):
        answer = await super().post_order(signed)
        self.open_orders[-1].update(left=Decimal(signed["size"]), size_matched="0", original_size=signed["size"],
                                    created_at=self.clock())
        if self.lose_answer:
            self.lose_answer = False
            raise TimeoutError("no answer")
        return answer

    def fill(self, order_id, shares=None, fee_rate=None):
        order = next(item for item in self.open_orders if item["id"] == order_id)
        shares, price = Decimal(shares or order["left"]), Decimal(order["price"])
        trade = {"id": f"trade-{len(self.account_trades) + 1}", "status": "CONFIRMED", "matched_at": "2026-12-21T10:00:00Z"}
        fee = Decimal("0")
        if fee_rate:   # taken at once from the other side of the book: this one pays the fee
            fee = Decimal(fee_rate)
            trade.update(taker_order_id=order_id, side=order["side"], size=str(shares), price=str(price), fee=str(fee))
        else:
            trade.update(taker_order_id="someone-else", side="SELL", size="999", price="0.5", maker_orders=[{
                "order_id": order_id, "side": order["side"], "matched_amount": str(shares), "price": str(price)}])
        self.account_trades.append(trade)
        sign = 1 if order["side"] == "BUY" else -1
        self.cash -= sign * shares * price + fee
        asset = order["asset_id"]
        self.held[asset] = self.held.get(asset, Decimal("0")) + sign * shares
        order["left"] -= shares
        order["size_matched"] = str(Decimal(order["size"]) - order["left"])
        if order["left"] <= 0:
            self.open_orders.remove(order)

    async def get_market(self, *, id):
        won = self.results.get(id)
        if won is None:
            return {"state": {"closed": False}}
        return {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"}, "outcomes": {"yes": {"price": "1" if won else "0"},
                                                        "no": {"price": "0" if won else "1"}}}

    async def redeem_positions(self, *, condition_id):
        self.redeem_calls.append(condition_id)
        self.cash += self.held.pop(condition_id[1:])
        return {"transaction_hash": "0x" + condition_id}

    async def transfer_erc20(self, **kwargs):
        self.sent.append(kwargs)
        self.cash -= Decimal(kwargs["amount"]) / 1_000_000
        return Handle(None)


class ThreeBotsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import tempfile
        from datetime import datetime, timezone
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bots.sqlite3"
        self.db = Database(self.path)
        self.db.initialize()
        self.db.update_bot_settings(85, "2026-01-01T00:00:00Z")
        self.now = datetime.now(timezone.utc)
        self.telegram, self.engines = FakeTelegram(), []
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        self.asks = {}
        self.send_list()

    async def asyncTearDown(self):
        for engine in self.engines:
            await engine._stop_market_stream()

    # ---- the world around the bots ------------------------------------------------------------

    def send_list(self, **changes):
        """AlohaScan sends its list (all matches live, 0-0, best action first)."""
        stamp = self.stamp()
        with self.db.connection() as conn:
            for order, source_id in enumerate(MATCHES, 1):
                match = {"source_match_id": source_id, "source": {"fixture_id": int(source_id)},
                         "home": {"name": f"Home {source_id}"}, "away": {"name": f"Away {source_id}"},
                         "kickoff_utc": stamp, "updated_at_utc": stamp, "status": "live", "status_short": "1H",
                         "minute": 20, "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
                         "lambda_total": 3, "action": {"last10": 20 - order, "played": 20}, **changes.get("m" + source_id, {})}
                conn.execute("""INSERT INTO selected_matches(source_match_id,selection_order,payload_json,
                                source_updated_at_utc,received_at_utc) VALUES (?,?,?,?,?)
                                ON CONFLICT(source_match_id) DO UPDATE SET payload_json=excluded.payload_json""",
                             (source_id, order, json.dumps(match), stamp, stamp))
                conn.execute("""INSERT OR IGNORE INTO match_eligibility(source_match_id,state,updated_at_utc)
                                VALUES (?,'eligible',?)""", (source_id, stamp))
            conn.execute("""INSERT INTO service_checks(service,status,checked_at_utc) VALUES('aloha_api','connected',?)
                            ON CONFLICT(service) DO UPDATE SET checked_at_utc=excluded.checked_at_utc""", (stamp,))

    def stamp(self):
        return self.now.isoformat().replace("+00:00", "Z")

    def engine(self, db=None):
        async def geo():
            return {"blocked": False, "ip": "192.0.2.10"}

        def markets(sdk):
            return FakeMarketData({item: {
                **matched_market(self.stamp(), ask=self.asks.get(item, "0.86")), "market_id": item, "yes_asset_id": item,
                "condition_id": "c" + item} for item in MATCHES})
        engine = LiveTradingEngine(db or self.db, None, self.telegram, geoblock_checker=geo, execution_enabled=True,
                                   market_data_factory=markets)
        self.engines.append(engine)
        return engine

    def account(self, cash, *names, **options):
        self.sdk = Exchange(cash)
        self.sdk.clock = self.stamp
        self.start_cash = Decimal(cash)
        if names:
            ready(self.db, *names, **options)
        return self.engine()

    async def step(self, engine, seconds=1, fresh=True, passes=1):
        """Time goes on; ``fresh``: AlohaScan sent its list meanwhile."""
        for _ in range(passes):
            self.now += timedelta(seconds=seconds)
            if fresh:
                self.send_list()
            engine._last_attempt.clear()
            engine._last_stop_cancel_at = None
            with patch("backend.app.live_worker._utc_now", return_value=self.now):
                await engine.run_once(sdk=self.sdk)
        self.assert_sum()

    def assert_sum(self):
        """Sum of the bots + unallocated = the account; the shares of a bet belong to its bot."""
        with self.db.connection() as conn:
            amounts = bots.money(conn)
            given = sum((item["given"] for item in amounts.values()), Decimal("0"))
            unallocated = self.start_cash - self.withdrawn() - given
            self.assertEqual(sum((item["free"] for item in amounts.values()), Decimal("0")) + unallocated, self.sdk.cash)
            register = {row[0]: Decimal(str(row[1])) for row in conn.execute(
                "SELECT bot_id,SUM(CAST(amount AS REAL)) FROM bot_ledger GROUP BY bot_id")}
        for bot_id, item in amounts.items():
            self.assertAlmostEqual(register.get(bot_id, Decimal("0")), item["free"], 6)

    def withdrawn(self):
        return sum((Decimal(item["amount"]) / 1_000_000 for item in self.sdk.sent), Decimal("0"))

    def bets(self):
        with self.db.connection() as conn:
            return {row["bot_id"]: row["source_match_id"] for row in conn.execute(
                f"SELECT bot_id,source_match_id FROM positions WHERE status IN {bots.ACTIVE} ORDER BY created_at_utc")}

    def buys(self):
        return [item["asset_id"] for item in self.sdk.post_calls if item["side"] == "BUY"]

    def order_of(self, match_id, side="BUY"):
        return next(item["id"] for item in self.sdk.open_orders if item["asset_id"] == match_id and item["side"] == side)

    async def buy_and_fill(self, engine):
        """One bot buys; its order is executed and booked."""
        before = len(self.buys())
        await self.step(engine)
        self.assertEqual(len(self.buys()), before + 1)
        self.sdk.fill(self.order_of(self.buys()[-1]))
        await self.step(engine)

    async def three_bets(self, engine):
        for number in range(3):
            await self.buy_and_fill(engine)
            if number < 2:
                await self.step(engine, 59)

    def screen(self, engine):
        account = {"connection": {"checked_at_utc": self.stamp()},
                   "account_data": {"balance": {"total": self.sdk.cash}, "positions": {"items": self.sdk.positions}}}
        money = bots.Account()
        for _ in range(2):
            self.now += timedelta(seconds=30)
            account["connection"]["checked_at_utc"] = self.stamp()
            data = bots_screen.screen(self.db, account, money, self.now, running=True, blocker=engine.wallet_blocker,
                                      unfilled_since=engine._unfilled_since, bet_matches=self.db.dashboard()["bet_matches"],
                                      sell_cents=99, lone=False)
        everything = self.sdk.cash + sum((Decimal(item["current_value"]) for item in self.sdk.positions), Decimal("0"))
        shown = sum(item["balance_usdc"] for item in data["bots"]) + data["split"]["unallocated_usdc"] + data["split"]["outside_usdc"]
        self.assertAlmostEqual(shown, float(everything), 4)
        return data

    # ---- the stories the owner asked for ------------------------------------------------------

    async def test_60_dollars_in_three_give_three_matches_a_minute_apart(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        times = []
        for _ in range(200):
            count = len(self.buys())
            await self.step(engine)
            if len(self.buys()) > count:
                self.sdk.fill(self.order_of(self.buys()[-1]))
                times.append(self.now)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002", "C": "2003"})
        self.assertEqual(len(times), 3)
        self.assertTrue(all((later - before).total_seconds() >= 60 for before, later in zip(times, times[1:])))
        costs = [Decimal(item["price"]) * Decimal(item["size"]) for item in self.sdk.post_calls if item["side"] == "BUY"]
        self.assertTrue(all(Decimal("19.9") < cost <= 20 for cost in costs), costs)
        data = self.screen(engine)
        self.assertEqual([item["state"] for item in data["bots"]], ["bet"] * 3)
        self.assertEqual([item["bet"]["match"]["source_match_id"] for item in data["bots"]], ["2001", "2002", "2003"])

    async def test_after_a_buy_the_next_one_also_needs_a_new_list(self):
        engine = self.account(60, "A", "B", amount="20")
        await self.step(engine)
        self.sdk.fill("order-1")
        await self.step(engine, fresh=False)
        await self.step(engine, 80, fresh=False)      # a minute passed, but AlohaScan sent nothing since
        self.assertEqual(self.buys(), ["2001"])
        await self.step(engine)
        self.assertEqual(self.buys(), ["2001", "2002"])

    async def test_a_wins_and_b_loses_and_c_keeps_its_money(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        await self.three_bets(engine)
        paid = {bot_id: Decimal("20") - Decimal(value) for bot_id, value in books(self.db).items()}
        shares = {asset: held for asset, held in self.sdk.held.items()}
        bots.set_enabled(self.db, "A", False, self.stamp())   # no new bet: only the results are followed here
        bots.set_enabled(self.db, "B", False, self.stamp())
        self.sdk.open_orders = [item for item in self.sdk.open_orders if item["asset_id"] == "2003"]
        with self.db.connection() as conn:
            conn.execute("UPDATE live_order_metadata SET submitted_at_utc=?", ((self.now - timedelta(hours=1)).isoformat(),))
        self.sdk.results, before = {"2001": True, "2002": False}, books(self.db)["C"]
        self.sdk.held.pop("2002")
        await self.step(engine, 60, passes=4)
        self.assertEqual(self.bets(), {"C": "2003"})
        after = books(self.db)
        self.assertAlmostEqual(Decimal(after["A"]), 20 - paid["A"] + shares["2001"], 1)
        self.assertGreater(Decimal(after["A"]), 23)
        self.assertEqual(Decimal(after["B"]), 20 - paid["B"])
        self.assertEqual(after["C"], before)
        self.assertEqual(self.sdk.redeem_calls, ["c2001"])

    async def test_with_a_fixed_stake_the_profit_leaves_the_bot_after_the_bet(self):
        engine = self.account(60, "A", "B", amount="20", mode="fixed", stake=20)
        bots.set_enabled(self.db, "B", False, self.stamp())
        await self.buy_and_fill(engine)
        bots.set_enabled(self.db, "A", False, self.stamp())
        release = lambda: bots.release_profit(self.db, self.stamp())
        self.now += timedelta(seconds=60)
        self.assertEqual(release(), {})               # never while the bet is open
        with self.db.connection() as conn:
            conn.execute("UPDATE live_order_metadata SET submitted_at_utc=?", ((self.now - timedelta(hours=1)).isoformat(),))
        self.sdk.open_orders, self.sdk.results = [], {"2001": True}
        await self.step(engine, 60, passes=4)
        won = Decimal(books(self.db)["A"])
        self.assertGreater(won, 20)
        self.now += timedelta(seconds=bots.SETTLE_SECONDS)
        self.assertAlmostEqual(release()["A"], won - 20, 1)
        self.assertIn(books(self.db)["A"], ("20.00", "20.01"))  # less than a cent stays behind
        self.assertEqual(release(), {})               # once
        self.assert_sum()                             # the account is the same, only whose money it is changed
        bots.set_enabled(self.db, "A", True, self.stamp())
        await self.step(engine, 90, passes=2)
        self.assertEqual(self.bets().get("A"), "2002")  # its stake is whole: it plays on

    async def test_the_sell_order_of_a_does_not_stop_b(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine)
        self.assertEqual([item["side"] for item in self.sdk.open_orders], ["SELL"])
        await self.step(engine, 60)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002"})
        self.assertIsNone(engine.wallet_blocker)
        self.assertFalse([text for _, text in self.telegram.messages if "BLOCAT" in text])

    async def test_a_part_sold_goes_back_to_its_own_bot(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine)
        free = Decimal(books(self.db)["A"])
        self.sdk.fill(self.order_of("2001", "SELL"), "10")
        await self.step(engine)
        self.assertEqual(Decimal(books(self.db)["A"]), free + Decimal("9.90"))
        self.assertEqual(books(self.db)["B"], "20.00")
        await self.step(engine, 60)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002"})

    async def test_a_bot_switched_off_finishes_its_bet_and_buys_no_more(self):
        engine = self.account(40, "A", amount="20")
        await self.buy_and_fill(engine)
        bots.set_enabled(self.db, "A", False, self.stamp())
        await self.step(engine)
        self.sdk.fill(self.order_of("2001", "SELL"))
        await self.step(engine, 60, passes=4)
        self.assertEqual((self.bets(), self.buys()), ({}, ["2001"]))
        self.assertGreater(Decimal(books(self.db)["A"]), 23)
        bots.set_enabled(self.db, "A", True, self.stamp())
        await self.step(engine)
        self.assertEqual(self.buys(), ["2001", "2002"])

    async def test_switching_off_pulls_the_waiting_buy(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.step(engine)
        bots.set_enabled(self.db, "A", False, self.stamp())
        await self.step(engine)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])
        with self.db.connection() as conn:
            conn.execute("UPDATE live_order_metadata SET submitted_at_utc=?", ((self.now - timedelta(hours=1)).isoformat(),))
        await self.step(engine, 60, passes=2)
        self.assertEqual(self.bets(), {"B": "2001"})
        self.assertEqual(books(self.db), {"A": "20.00", "B": "20.00", "C": "0.00"})

    async def test_a_waiting_order_holds_the_others_a_minute_at_most(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.step(engine)
        await self.step(engine, 30)
        self.assertEqual(self.bets(), {"A": "2001"})
        await self.step(engine, 31)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002"})
        self.assertEqual(self.sdk.cancel_calls, [])

    async def test_c_without_enough_money_stops_alone_and_is_told_once(self):
        engine = self.account(45, "A", "B", amount="20")
        ready(self.db, "C", amount="5", mode="fixed", stake=10)
        await self.step(engine, 61, passes=2)
        for _ in range(4):
            if self.sdk.open_orders and self.sdk.open_orders[-1]["side"] == "BUY":
                self.sdk.fill(self.sdk.open_orders[-1]["id"])
            await self.step(engine, 61)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002"})
        told = [text for _, text in self.telegram.messages if "Bot C" in text]
        self.assertEqual(len(told), 1)
        self.assertIn("5,00 $", told[0])
        data = self.screen(engine)
        self.assertEqual((data["bots"][2]["state"], data["bots"][2]["note"], data["bots"][2]["problem"]),
                         ("waiting", "Banii lui nu ajung pentru miză.", True))
        self.assertEqual(books(self.db)["C"], "5.00")

    async def test_two_bots_never_get_the_same_match(self):
        self.account(40, "A", "B", amount="20")
        gate, results = threading.Barrier(2), {}

        def buy(bot_id):
            gate.wait()
            try:
                results[bot_id] = self.db.prepare_live_buy_intent(
                    idempotency_key="k" + bot_id, source_match_id="2001", match_name="H vs A", market="Over 0.5 Goals YES",
                    market_id="2001", condition_id="c2001", asset_id="2001", match_payload={}, bot_id=bot_id,
                    request={"side": "BUY", "price": "0.85", "size": "10"}, now_utc=self.stamp())["created"]
            except Exception as exc:
                results[bot_id] = type(exc).__name__
        threads = [threading.Thread(target=buy, args=(bot_id,)) for bot_id in "AB"]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        self.assertEqual(sorted(results.values(), key=str), [False, True])
        self.assertEqual(len(self.bets()), 1)
        self.assert_sum()
        # The database itself refuses, whatever the code does: a second bet of one bot, a second bet on one match.
        import sqlite3
        holder = next(iter(self.bets()))
        with self.assertRaises(sqlite3.IntegrityError), self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc,bot_id)
                            VALUES ('x','2002','m','m','open','t','t',?)""", (holder,))
        with self.assertRaises(sqlite3.IntegrityError), self.db.connection() as conn:
            conn.execute("""INSERT INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,
                            match_payload_json,updated_at_utc) VALUES ('x','2001','m','c','a','{}','t')""")

    async def test_a_restart_with_three_bets_gives_each_back_to_its_bot(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        await self.three_bets(engine)
        await self.step(engine)
        held, posted = self.bets(), len(self.sdk.post_calls)
        self.assertEqual(posted, 6)                            # three BUY and three SELL
        self.db = Database(self.path)                          # a new process
        self.db.initialize()
        with self.db.connection() as conn:                     # the owner presses START again
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        engine = self.engine()
        await self.step(engine, 61, passes=3)
        self.assertEqual((self.bets(), len(self.sdk.post_calls)), (held, posted))
        self.assertTrue(all(item["enabled"] for item in bots.overview(self.db)))
        self.sdk.fill(self.order_of("2002", "SELL"))
        await self.step(engine)
        self.assertNotIn("B", {key for key, value in self.bets().items() if value == "2002"})
        self.assertGreater(Decimal(books(self.db)["B"]), 23)
        self.assertLess(Decimal(books(self.db)["A"]), 1)

    async def test_the_automatic_withdrawal_takes_only_unallocated_money(self):
        engine = self.account(75, "A", "B", "C", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine)
        self.assertEqual([item["side"] for item in self.sdk.open_orders], ["SELL"])
        before = books(self.db)
        with patch.dict("os.environ", {"ALOHABOT_WITHDRAW_ADDRESS_EXODUS": RECIPIENT}):
            withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="4", interval_hours=1), self.now)
            await withdrawal.run_once(self.db, self.sdk, self.now + timedelta(hours=1), lambda *_: None, bridge_api=Bridge())
        self.assertEqual([item["amount"] for item in self.sdk.sent], [11_000_000])
        self.assertEqual(books(self.db), before)
        self.assert_sum()

    # ---- when something goes wrong --------------------------------------------------------------

    async def test_money_that_left_the_account_stops_every_bot(self):
        engine = self.account(40, "A", "B", amount="20")
        self.sdk.cash = Decimal("35")
        await_sum, self.assert_sum = self.assert_sum, lambda: None
        await self.step(engine, 61, passes=2)
        self.assertEqual((self.buys(), engine.wallet_blocker), ([], "bots_money_short"))
        self.assertEqual(books(self.db)["A"], "20.00")
        bots.move_money(self.db, "B", Decimal("-5"), None, self.stamp())     # the owner puts it right
        await self.step(engine, 61)
        self.assertEqual(self.buys(), ["2001"])
        self.assertIsNone(engine.wallet_blocker)
        self.start_cash, self.assert_sum = Decimal("35"), await_sum
        self.assert_sum()

    async def test_only_an_order_placed_by_hand_blocks(self):
        engine = self.account(60, "A", "B", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine)
        self.sdk.open_orders.append({"id": "by-hand", "asset_id": "other", "side": "BUY", "price": "0.5", "size": "10"})
        await self.step(engine, 61)
        self.assertEqual((self.buys(), engine.wallet_blocker), (["2001"], "untracked_open_orders"))
        self.sdk.open_orders.pop()
        await self.step(engine, 2)
        self.assertEqual(self.buys(), ["2001", "2002"])

    async def test_a_lost_answer_of_a_neither_stops_b_nor_buys_twice(self):
        engine = self.account(40, "A", "B", amount="20")
        self.sdk.lose_answer = True
        await self.step(engine)
        await self.step(engine, 61, passes=2)
        self.assertEqual(self.bets(), {"A": "2001", "B": "2002"})
        self.assertEqual(self.buys(), ["2001", "2002"])
        self.sdk.fill(self.order_of("2001"))
        await self.step(engine, 15, passes=2)
        self.assertLess(Decimal(books(self.db)["A"]), 1)
        self.assertEqual(books(self.db)["B"], "20.00")

    async def test_a_goal_pulls_only_the_buy_on_that_match(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.step(engine)
        await self.step(engine, 61)
        self.assertEqual(len(self.sdk.open_orders), 2)
        self.send_list(m2001={"score": {"home": 1, "away": 0}})
        await self.step(engine, 1, fresh=False)
        self.assertEqual(self.sdk.cancel_calls, [["order-1"]])
        self.assertEqual([item["asset_id"] for item in self.sdk.open_orders], ["2002"])

    async def test_stop_pulls_every_buy_and_leaves_every_sell(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine)
        await self.step(engine, 61)
        await self.step(engine, 61)
        self.assertEqual(sorted(item["side"] for item in self.sdk.open_orders), ["BUY", "BUY", "SELL"])
        with patch("backend.app.live_worker._utc_now", return_value=self.now):
            await engine.request_stop(self.stamp())
            await engine.run_once(sdk=self.sdk)
        self.assertEqual([item["side"] for item in self.sdk.open_orders], ["SELL"])
        self.assert_sum()

    async def test_the_answer_to_alohascan_names_every_match_with_a_bet_or_an_order(self):
        engine = self.account(40, "A", "B", amount="20")
        await self.buy_and_fill(engine)
        await self.step(engine, 61)
        self.assertEqual(set(self.db.held_match_ids()), {"2001", "2002"})
        self.assertEqual({item["bot"]: item["source_match_id"] for item in self.db.dashboard()["bet_matches"]},
                         {"Bot A": "2001", "Bot B": "2002"})

    async def test_the_bot_that_bought_longest_ago_goes_first(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        await self.three_bets(engine)
        await self.step(engine)
        for match_id in ("2003", "2001"):                     # C ends first, then A; A bought longest ago
            self.sdk.fill(self.order_of(match_id, "SELL"))
        await self.step(engine, 61)
        self.assertEqual(self.bets()["A"], "2004")
        self.assertNotIn("C", self.bets())

    async def test_a_fraction_of_a_cent_missing_makes_the_stake_smaller_and_sends_nothing(self):
        engine = self.account("19.99999", "A", "B", amount="10", mode="fixed", stake=10)
        await self.step(engine, passes=3)
        self.assertEqual(self.buys(), ["2001"])
        order = self.sdk.post_calls[0]
        self.assertTrue(Decimal("9.9") < Decimal(order["price"]) * Decimal(order["size"]) <= Decimal("9.99"))
        self.assertFalse([item for item in self.telegram.messages if "NU POATE" in str(item)])
        self.assertEqual([item["alert"] for item in bots.overview(self.db)], [None] * 3)

    async def test_a_dollar_missing_still_stops_the_buying(self):
        engine = self.account("19", "A", "B", amount="10", mode="fixed", stake=10)
        await self.step(engine, passes=3)
        self.assertEqual((self.buys(), engine.wallet_blocker), ([], "bots_money_short"))

    async def test_a_trade_booked_while_a_withdrawal_is_prepared_postpones_it(self):
        engine = self.account(75, "A", "B", "C", amount="20")
        await self.step(engine)
        original = self.sdk.list_wallet_open_orders_all

        async def meanwhile():
            self.sdk.list_wallet_open_orders_all = original
            self.sdk.fill("order-1")
            await self.step(engine)
            return await original()

        with patch.dict("os.environ", {"ALOHABOT_WITHDRAW_ADDRESS_EXODUS": RECIPIENT}):
            withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="4", interval_hours=1), self.now)
            self.sdk.list_wallet_open_orders_all = meanwhile
            said = await withdrawal.run_once(self.db, self.sdk, self.now + timedelta(hours=1), lambda *_: None, bridge_api=Bridge())
            self.assertEqual((said, self.sdk.sent), (withdrawal.MOVED, []))
            await withdrawal.run_once(self.db, self.sdk, self.now + timedelta(hours=3), lambda *_: None, bridge_api=Bridge())
        self.assertEqual([int(item["amount"]) for item in self.sdk.sent], [11_000_000])

    async def test_a_reason_that_is_gone_leaves_the_screen_without_a_match(self):
        engine = self.account(20, "A", amount="20")
        self.sdk.open_orders = [{"id": "by-hand", "asset_id": "x", "side": "BUY", "price": "0.5", "size": "5"}]
        await self.step(engine)
        self.assertEqual(engine.wallet_blocker, "untracked_open_orders")
        over = {"m" + item: {"score": {"home": 1, "away": 0}} for item in MATCHES}
        self.send_list(**over)
        self.sdk.open_orders = []
        self.now += timedelta(seconds=31)
        self.send_list(**over)
        await self.step(engine, 0, fresh=False)
        self.assertEqual((engine.wallet_blocker, self.buys()), (None, []))

    async def test_the_match_left_starts_from_zero_when_it_stopped_passing_in_the_pause(self):
        for broken in ({"m2002": {"action": {"last10": 0, "played": 20}}}, None):   # no action, or too expensive
            with self.subTest(broken=broken):
                self.setUp()
                engine = self.account(60, "A", "B", "C", amount="20")
                good = {item: "0.99" for item in MATCHES[2:]}
                self.asks = dict(good)
                await self.buy_and_fill(engine)
                self.now += timedelta(seconds=20)
                self.send_list(**(broken or {}))
                self.asks = good if broken else {**good, "2002": "0.99"}
                await self.step(engine, 0, fresh=False)
                self.asks = good
                await self.step(engine, 41)
                await self.step(engine, 40)
                self.assertEqual(self.buys(), ["2001"])
                await self.step(engine, 21)
                self.assertEqual(self.buys(), ["2001", "2002"])

    async def test_the_match_left_by_one_bot_goes_to_the_next_after_60_seconds(self):
        engine = self.account(60, "A", "B", "C", amount="20")
        self.asks = {item: "0.99" for item in MATCHES[2:]}    # only two matches have a good price
        await self.buy_and_fill(engine)
        await self.step(engine, 30)
        self.assertEqual(self.buys(), ["2001"])
        await self.step(engine, 31)
        self.assertEqual(self.buys(), ["2001", "2002"])       # alone since the first BUY

    async def test_a_new_single_match_waits_its_own_60_seconds(self):
        engine = self.account(60, "A", "B", amount="20")
        self.asks = {item: "0.99" for item in MATCHES[2:]}
        await self.buy_and_fill(engine)
        self.asks = {item: "0.99" for item in MATCHES if item != "2003"}   # the one left is too expensive now
        await self.step(engine, 61)
        await self.step(engine, 40)
        self.assertEqual(self.buys(), ["2001"])
        await self.step(engine, 21)
        self.assertEqual(self.buys(), ["2001", "2003"])

    async def test_the_fee_stays_inside_the_stake_of_the_bot(self):
        engine = self.account(60, "A", amount="20")
        self.asks = {item: "0.80" for item in MATCHES}        # under the limit: bought at once, with a fee
        await self.step(engine)
        with self.db.connection() as conn:
            request = json.loads(conn.execute("SELECT request_json FROM live_order_metadata").fetchone()[0])
        order = self.sdk.post_calls[0]
        self.assertGreater(Decimal(request["budget"]), Decimal(order["price"]) * Decimal(order["size"]))
        self.assertLessEqual(Decimal(request["budget"]), 20)

    async def test_money_promised_to_an_order_cannot_be_taken(self):
        engine = self.account(60, "A", amount="20")
        await self.step(engine)                                # its BUY waits, nothing is spent yet
        self.assertEqual(books(self.db)["A"], "20.00")
        with self.assertRaisesRegex(bots.BotError, "0,0"):
            bots.move_money(self.db, "A", Decimal("-1"), None, self.stamp())

    async def test_a_bet_from_before_the_bots_ends_in_the_unallocated_money(self):
        engine = self.account(60, "A", amount="20")
        await self.buy_and_fill(engine)
        with self.db.connection() as conn:                     # as if the old version had bought it
            conn.execute("UPDATE positions SET bot_id=NULL")
        self.assertEqual(books(self.db)["A"], "20.00")
        self.start_cash = self.sdk.cash
        await self.step(engine)
        cash = self.sdk.cash
        self.sdk.fill(self.order_of("2001", "SELL"))
        self.start_cash += self.sdk.cash - cash
        await self.step(engine)
        self.assertEqual(books(self.db)["A"], "20.00")
        self.assertIsNone(self.db.dashboard()["operations"][0]["bot"])

    # ---- the program of a bot: its hours, and the won bets after which it stops ----------------

    def bot(self, bot_id="A"):
        return next(item for item in bots.overview(self.db) if item["id"] == bot_id)

    def program(self, begins=None, ends=None, wins=None, start=False, bot_id="A"):
        bots.set_program(self.db, bot_id, begins, ends, wins, start, self.stamp())

    def sweden(self, hour, minute=0):
        self.now = datetime(2027, 1, 4, hour, minute, tzinfo=timezone.utc) - timedelta(hours=1)

    async def win(self, engine):
        """One whole bet: bought, filled, sold at a profit."""
        for _ in range(4):
            if self.bets().get("A"):
                break
            await self.step(engine, 61)
        match_id = self.bets()["A"]
        self.sdk.fill(self.order_of(match_id))
        await self.step(engine, passes=2)
        self.sdk.fill(self.order_of(match_id, "SELL"))

    async def test_program_stops_after_the_wins_and_stays_off(self):
        engine = self.account(20, "A", amount="20")
        bots.set_enabled(self.db, "A", False, self.stamp())
        self.program(wins=2, start=True)
        await self.win(engine)
        await self.step(engine)
        self.assertEqual((self.bot()["wins"], self.bot()["enabled"]), (1, True))
        await self.win(engine)
        await self.step(engine, 61, passes=5)
        self.assertEqual(len(self.buys()), 2)
        bot = self.bot()
        self.assertEqual((bot["enabled"], bot["wins"], bot["stopped_why"]), (False, 0, "2 din 2 câștigate"))
        self.assertEqual(sum("2 din 2 câștigate" in str(item) for item in self.telegram.messages), 1)
        await self.step(engine, 86400)
        self.assertEqual(len(self.buys()), 2)                 # not the next day either
        bots.set_enabled(self.db, "A", True, self.stamp())    # the owner: from zero, with the same program
        self.assertEqual((self.bot()["wins"], self.bot()["stop_wins"], self.bot()["stopped_why"]), (0, 2, None))
        await self.step(engine, 61)
        self.assertEqual(len(self.buys()), 3)

    async def test_program_waits_for_its_hour_and_stops_at_the_other(self):
        self.sweden(15, 50)
        engine = self.account(20, "A", amount="20")
        bots.set_enabled(self.db, "A", False, self.stamp())
        self.program("16:00", "19:00", start=True)
        await self.step(engine, 60)
        self.assertEqual(self.buys(), [])
        self.assertEqual(self.screen(engine)["bots"][0]["note"], "Pornește la 16:00")
        self.sweden(16)
        await self.step(engine)
        self.assertEqual(len(self.buys()), 1)
        self.sweden(18, 59)
        await self.step(engine)
        self.assertTrue(self.bot()["enabled"])
        self.sweden(19)
        await self.step(engine, 0)
        self.assertEqual((self.bot()["enabled"], self.bot()["stopped_why"]), (False, "ora 19:00"))
        before = len(self.buys())
        await self.step(engine, 21 * 3600)                    # the next day at 16:00
        self.assertEqual((self.bot()["enabled"], len(self.buys())), (False, before))

    async def test_program_open_bet_goes_on_after_the_hour(self):
        self.sweden(18, 50)
        engine = self.account(20, "A", amount="20")
        self.program("16:00", "19:00")
        await self.buy_and_fill(engine)
        self.sweden(19)
        await self.step(engine, passes=2)
        self.assertFalse(self.bot()["enabled"])
        self.assertEqual(self.bets(), {"A": "2001"})
        self.sdk.fill(self.order_of("2001", "SELL"))
        await self.step(engine, 11)
        self.assertEqual(self.bets(), {})
        self.assertGreater(Decimal(self.bot()["free"]), 20)
        self.assertTrue(any("merge până la capăt" in str(item) for item in self.telegram.messages))

    async def test_program_without_a_program_it_never_stops(self):
        engine = self.account(20, "A", amount="20")
        for _ in range(3):
            await self.win(engine)
            await self.step(engine)
        self.assertTrue(self.bot()["enabled"])
        self.assertEqual(self.bot()["wins"], 3)

    async def test_program_changing_it_while_on_keeps_the_wins(self):
        engine = self.account(20, "A", amount="20")
        bots.set_enabled(self.db, "A", False, self.stamp())
        self.program(wins=3, start=True)
        await self.win(engine)
        await self.step(engine)
        self.program(wins=5)
        self.assertEqual((self.bot()["wins"], self.bot()["stop_wins"]), (1, 5))

    def test_program_hours(self):
        def hours(now_hour, begins, ends):
            self.sweden(now_hour)
            bots.set_enabled(self.db, "A", False, self.stamp())
            self.program(begins, ends, start=True)
            return tuple((datetime.fromisoformat(self.bot()[key].replace("Z", "+00:00")) + timedelta(hours=1)).strftime("%d %H:%M")
                         for key in ("run_from_utc", "run_until_utc"))
        self.assertEqual(hours(12, "16:00", "19:00"), ("04 16:00", "04 19:00"))
        self.assertEqual(hours(17, "16:00", "19:00"), ("04 16:00", "04 19:00"))
        self.assertEqual(hours(20, "16:00", "19:00"), ("05 16:00", "05 19:00"))
        self.assertEqual(hours(1, "22:00", "02:00"), ("03 22:00", "04 02:00"))
        self.assertEqual(hours(12, "22:00", "02:00"), ("04 22:00", "05 02:00"))

    def test_program_refusals(self):
        for begins, ends, wins in (("16:00", None, None), ("16:00", "16:00", None), ("24:00", "19:00", None), ("4", "19:00", None),
                                   (None, None, 0), (None, None, 101), (None, None, True), (None, None, "3")):
            with self.subTest(begins=begins, ends=ends, wins=wins), self.assertRaises(bots.BotError):
                self.program(begins, ends, wins)



if __name__ == "__main__":
    unittest.main()
