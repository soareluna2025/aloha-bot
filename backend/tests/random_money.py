"""Random stories about the money of the bots: late or missing lists, restarts, withdrawals, deposits, lost answers.

The truth is kept apart, from what happened on the exchange, and compared with the screen and the books at every step.

    python -m backend.tests.random_money FIRST_SEED HOW_MANY good|late|chain

"chain" is "late" and more: trades that are retried, cancelled or confirmed later, amounts that differ by rounding,
trades without the fee field.
"""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import random
import sys
import traceback
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.app import main
from backend.tests import money_world
from backend.tests.boti import books
from backend.tests.test_three_bots import MATCHES, WALLET

CENTS = Decimal("0.02")
EVENTS = {"step": 22, "look": 10, "fill": 14, "part": 8, "cancel": 3, "lost": 2, "restart": 4, "deposit": 3, "hand_out": 3,
          "auto_out": 4, "give": 8, "take": 4, "two": 4, "result": 8, "toggle": 3, "stake": 2}


class RandomStory(money_world.MoneyWorld):
    def runTest(self):
        pass

    def assert_sum(self):
        pass

    async def play(self, seed, late, chain=False, steps=45):
        self.ink = random.Random(f"chain-{seed}") if chain else None   # its own dice: the older stories stay the same
        self.chance, self.more, self.late = random.Random(seed), random.Random(f"more-{seed}"), late
        chance = self.chance
        mode = {bot: chance.choice(["fixed", "unlimited"]) for bot in "ABC"}
        cash = chance.choice([30, 60, 90, 200])
        engine = self.account(cash)
        self.api()
        self.truth, self.nobody = {bot: Decimal(0) for bot in "ABC"}, Decimal(cash)   # what each one really has
        self.uncounted = collections.Counter()
        self.owner, self.waiting_owner, self.released_until = {}, [], 0
        self.problems, self.log, self.seen, self.late_list = [], [], collections.Counter(), []
        self.asks = {match: chance.choice(["0.55", "0.70", "0.80", "0.85", "0.90"]) for match in MATCHES}
        self.exchange()
        with patch.object(main, "_bots_answer", AsyncMock(return_value={})):
            for bot in "ABC":
                self.client.put(f"/api/v1/bots/{bot}", json={"stake_mode": mode[bot], "stake_amount_usdc": chance.choice([5, 10, 20])})
            self.read()
            self.read()
            for bot in "ABC":
                self.try_to_give(bot)
                self.client.put(f"/api/v1/bots/{bot}", json={"enabled": True})
            for _ in range(steps):
                event = chance.choices(list(EVENTS), list(EVENTS.values()))[0]
                self.log.append(event)
                engine = await self.happens(event, engine, mode) or engine
                if self.ink and self.ink.random() < .45:
                    self.the_chain_moves()
                self.compare()
                if self.problems:
                    break
            else:
                await self.settle(engine)
        for item in self.engines:
            await item._stop_market_stream()
        return self.problems

    def exchange(self):
        """What this exchange does beyond the one of the three bots: half results, redemptions, trades by market."""
        sdk, real = self.sdk, self.sdk.get_market

        async def market(*, id):
            if sdk.results.get(id) != "half":
                return await real(id=id)
            return {"state": {"closed": True}, "resolution": {"resolution_status": "resolved"},
                    "outcomes": {"yes": {"price": "0.5"}, "no": {"price": "0.5"}}}

        async def redeem(*, condition_id):
            asset = condition_id[1:]
            if any(sdk.moved[item["id"]][0] == asset and item["status"] in ("MATCHED", "RETRYING") for item in sdk.account_trades):
                self.problem("paid out while a trade was not settled", asset)
            paid = sdk.held.pop(asset) * (Decimal("0.5") if sdk.results.get(asset) == "half" else 1)
            sdk.cash += paid
            self.flow("held" + asset, paid)
            sdk.redeem_calls.append(condition_id)
            return {"transaction_hash": "0x" + condition_id}

        async def trades(*, asset_id=None, market=None, after=None):
            return [item for item in sdk.account_trades
                    if market is None or "c" + (item.get("asset_id") or item["maker_orders"][0]["asset_id"]) == market]

        async def redeems(_condition):
            return []
        sdk.get_market, sdk.redeem_positions, sdk.list_account_trades_all, sdk.list_market_redeems = market, redeem, trades, redeems

    async def happens(self, event, engine, mode):
        chance, sdk = self.chance, self.sdk
        if event == "step":
            await self.step(engine, chance.choice([1, 5, 15, 61]), passes=chance.choice([1, 1, 2]))
        elif event == "look":
            self.read()
        elif event in ("fill", "part"):
            self.fill_something(event)
        elif event == "cancel" and sdk.open_orders:
            self.finish(chance.choice(sdk.open_orders), "CANCELED")
        elif event == "lost":
            sdk.lose_answer = True
        elif event == "restart":
            engine = self.engine()
            self.restart()
            self.read(missing=self.late)
        elif event == "deposit":
            amount = Decimal(chance.randint(5, 40))
            sdk.cash += amount
            self.nobody += amount
        elif event == "hand_out":
            amount = min(Decimal(chance.randint(1, 10)), self.nobody)
            if amount > 1 and (not self.ink or amount <= sdk.cash):
                sdk.cash -= amount
                self.nobody -= amount
                self.read()
        elif event == "auto_out":
            await self.automatic_withdrawal()
        elif event == "give":
            self.try_to_give(chance.choice("ABC"))
        elif event == "two":
            self.read()
            for bot in chance.sample("ABC", 2):
                self.try_to_give(bot)
        elif event == "take":
            bot, amount = chance.choice("ABC"), Decimal(chance.randint(1, 20))
            with self.db.connection() as conn:
                item = main.bots.money(conn)[bot]
            free, answer = item["free"] - item["reserved"], self.give(bot, amount, "take")
            if (answer.status_code == 200) != (amount <= free):
                self.problem("free money not given back", f"{bot}: {amount} of {free}, {answer.text}")
            if answer.status_code == 200:
                self.truth[bot] -= amount
                self.nobody += amount
                self.seen["taken"] += 1
        elif event == "result":
            running = [asset for asset in sdk.held if asset not in sdk.results]
            if running:
                asset = chance.choice(running)
                sdk.results[asset] = chance.choice([True, True, False, "half"])
                for order in [item for item in sdk.open_orders if item["asset_id"] == asset]:
                    self.finish(order, "CANCELED")
                if sdk.results[asset] is False:
                    sdk.held.pop(asset)
        elif event == "toggle":
            self.client.put(f"/api/v1/bots/{chance.choice('ABC')}", json={"enabled": chance.random() < .7})
        elif event == "stake":
            bot = chance.choice("ABC")
            mode[bot] = chance.choice(["fixed", "unlimited"])
            self.client.put(f"/api/v1/bots/{bot}", json={"stake_mode": mode[bot], "stake_amount_usdc": chance.choice([5, 10, 20])})
        return engine

    def finish(self, order, status):
        if order in self.sdk.open_orders:
            self.sdk.open_orders.remove(order)
        self.sdk.finished[order["id"]] = SimpleNamespace(
            size_matched=order["size_matched"], original_size=order["size"], status=status)

    def fill_something(self, event):
        sdk, chance = self.sdk, self.chance
        mine = [item for item in sdk.open_orders if item["asset_id"] in MATCHES]
        if not mine:
            return
        order = chance.choice(mine)
        shares = order["left"] if event == "fill" else (order["left"] * Decimal(chance.randint(5, 90)) / 100).quantize(Decimal("0.01"))
        price, before = Decimal(order["price"]), sdk.cash
        if shares <= 0 or (order["side"] == "BUY" and sdk.cash < shares * price):
            return
        if self.ink:
            if order["side"] == "SELL" and sdk.held.get(order["asset_id"], 0) < shares:
                return   # Polymarket does not sell what is not there
            if event == "fill" and self.ink.random() < .25:
                shares -= Decimal("0.000001")
                self.seen["rounded"] += 1
        self.owners()
        sdk.fill(order["id"], str(shares), fee_rate=chance.choice(
            [None, None, str((Decimal("0.03") * shares * price * (1 - price)).quantize(Decimal("0.00001")))]))
        trade = sdk.account_trades[-1]
        trade["matched_at"] = self.stamp()
        if self.ink and event == "fill":
            sdk.open_orders[:] = [item for item in sdk.open_orders if item is not order]
        if "fee" in trade:
            trade.update(trader_side="TAKER", asset_id=order["asset_id"], fee_rate_bps="0")
        else:
            trade.update(trader_side="MAKER")
            trade["maker_orders"][0].update(maker_address=WALLET, asset_id=order["asset_id"])
        if sdk.held.get(order["asset_id"]) == 0:
            sdk.held.pop(order["asset_id"])
        self.flow(order["id"], sdk.cash - before)
        self.seen["filled " + order["side"]] += 1
        sdk.finished[order["id"]] = SimpleNamespace(
            size_matched=order["size_matched"], original_size=order["size"], status="MATCHED")
        if self.ink:
            if event == "fill":
                matched = Decimal(order["size"]) + self.ink.choice([0, 0, Decimal("0.000001"), Decimal("-0.000001")])
                sdk.finished[order["id"]].size_matched = str(max(Decimal(0), matched - self.uncounted[order["id"]]))
            if self.ink.random() < .6:
                trade["status"] = "MATCHED"
            if "fee" in trade and self.ink.random() < .5:
                del trade["fee_rate_bps"]
                self.seen["no fee field"] += 1

    def the_chain_moves(self, end=False):
        """One trade that is not confirmed goes on: confirmed, retried (nothing has moved yet) or cancelled."""
        sdk = self.sdk
        open_trades = [item for item in sdk.account_trades if item["status"] in ("MATCHED", "RETRYING")]
        if not open_trades:
            return False
        trade = self.ink.choice(open_trades)
        asset, cash, shares, moved = sdk.moved[trade["id"]]
        status = self.ink.choice(["CONFIRMED", "FAILED"] if end else ["CONFIRMED", "RETRYING", "FAILED"])
        if status == "CONFIRMED" and not moved and (sdk.cash + cash < 0 or sdk.held.get(asset, 0) + shares < 0):
            status = "FAILED"
        paid = "c" + asset in sdk.redeem_calls
        if status != "CONFIRMED" and moved and (sdk.cash < cash or sdk.held.get(asset, 0) < shares or paid):
            status = "CONFIRMED"   # what it moved is already spent: it has happened
        if status == "CONFIRMED" and not moved and paid:
            status = "FAILED"
        self.owners()
        before = sdk.cash
        sdk.chain(trade["id"], status)
        if sdk.results.get(asset) is False or sdk.held.get(asset) == 0:
            sdk.held.pop(asset, None)
        order_id = next(iter(item["order_id"] for item in trade.get("maker_orders", ())), trade["taker_order_id"])
        self.flow(order_id, sdk.cash - before)
        self.seen[status] += 1
        if status == "FAILED" and self.ink.random() < .5:   # sometimes it is also taken out of what is matched
            self.uncounted[order_id] += abs(shares)
            for order in sdk.open_orders:
                if order["id"] == order_id:
                    order["size_matched"] = str(Decimal(order["size_matched"]) - abs(shares))
            if order_id in sdk.finished:
                sdk.finished[order_id].size_matched = str(max(Decimal(0), Decimal(sdk.finished[order_id].size_matched) - abs(shares)))
        return True

    async def automatic_withdrawal(self):
        really = self.nobody
        said, sent = await self.withdraw(reserve=self.chance.choice([0, 10]))
        self.nobody -= sent
        if sent:
            self.seen["withdrawals"] += 1
            if self.more.random() < .5:   # the Bridge ends it before the next reading of the account
                self.withdrawal_ends()
        if sent > really + CENTS:
            self.problem("withdrawal above the unallocated money", f"{sent:.2f} of {really:.2f}: {said}")

    def withdrawal_ends(self):
        with self.db.connection() as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='withdrawal_transfers'").fetchone():
                conn.execute("UPDATE withdrawal_transfers SET status='completed'")

    def read(self, missing=False):
        positions = orders = "wallet"
        if self.late:
            part = self.chance.random()
            positions = None if missing or part < .3 else self.late_list if part < .6 else self.sdk.positions
            orders = None if self.more.random() < .15 else "wallet"
        self.late_list = self.sdk.positions
        self.screen_data = self.look(self.chance.choice([20, 60]), positions, orders)
        self.withdrawal_ends()            # never before the account shows it
        split = self.screen_data["split"]
        self.seen["readings"] += 1
        self.seen["readings with money held"] += split["held_usdc"] > 0
        if bool(split["held_usdc"]) != bool(split["held_why"]):
            self.problem("money held without a reason", json.dumps(split))
        if Decimal(str(split["unallocated_usdc"])) > max(Decimal(0), self.nobody) + CENTS:
            self.problem("the screen shows too much", f"{json.dumps(split, ensure_ascii=False)}, really {self.nobody:.2f}")
        if split["short"]:
            self.problem("money said to be missing", json.dumps(split))

    def try_to_give(self, bot):
        amount, really = Decimal(self.chance.choice([5, 10, 20, 33, 47])), self.nobody
        if self.chance.random() >= .6:
            amount = max(Decimal("0.01"), (really + self.chance.choice([Decimal("0.01"), Decimal("-0.01"), Decimal(3)])).quantize(Decimal("0.01")))
        answer = self.give(bot, amount)
        self.seen[f"given: {answer.status_code}"] += 1
        if answer.status_code == 200:
            self.truth[bot] += amount
            self.nobody -= amount
            if amount > really + CENTS:
                self.problem("given more than unallocated", f"{bot} got {amount}, really {really:.2f}")

    def problem(self, kind, text):
        self.problems.append((kind, text))

    def flow(self, key, amount):
        if key in self.owner:
            self.truth[self.owner[key]] += amount
        else:
            self.waiting_owner.append((key, amount))

    def owners(self):
        """Whose order or bet it is, and what a fixed stake gave back by itself."""
        with self.db.connection() as conn:
            for row in conn.execute("""SELECT o.exchange_order_id,p.source_match_id,p.bot_id,p.filled_shares FROM orders o
                                       JOIN positions p ON p.id=o.position_id WHERE p.bot_id IS NOT NULL"""):
                if row[0]:
                    self.owner[row[0]] = row[2]
                if Decimal(str(row[3] or 0)) > 0 and self.owner.setdefault("held" + row[1], row[2]) != row[2]:
                    self.problem("two bots with shares of one match", str(tuple(row)))
            released = conn.execute("SELECT id,detail FROM audit_log WHERE event_type='bot_profit_released' AND id>?",
                                    (self.released_until,)).fetchall()
        for key, amount in list(self.waiting_owner):
            if key in self.owner:
                self.waiting_owner.remove((key, amount))
                self.truth[self.owner[key]] += amount
        for row in released:
            self.released_until, detail = row[0], json.loads(row[1])
            self.truth[detail["bot"]] -= Decimal(detail["amount"])
            self.nobody += Decimal(detail["amount"])

    def compare(self):
        self.owners()
        total = sum(self.truth.values()) + self.nobody + sum(amount for _, amount in self.waiting_owner)
        if abs(total - self.sdk.cash) > CENTS:
            self.problem("the test itself lost money", f"{total} {self.sdk.cash}")
        for name, items in (("bet", list(self.bets().values())),
                            ("BUY", [item["asset_id"] for item in self.sdk.open_orders if item["side"] == "BUY"]),
                            ("SELL", [item["asset_id"] for item in self.sdk.open_orders if item["side"] == "SELL"]),
                            ("purchase", self.purchases())):
            if len(items) != len(set(items)):
                self.problem(f"two of a {name} on one match", str(items))

    def purchases(self):
        """The match of every BUY that ever traded, also one that was cancelled afterwards."""
        traded = {order["order_id"] for item in self.sdk.account_trades for order in item.get("maker_orders", ())}
        traded |= {item["taker_order_id"] for item in self.sdk.account_trades}
        sent = [f"order-{count}" for count in range(1, len(self.sdk.post_calls) + 1)]
        return [call["asset_id"] for order, call in zip(sent, self.sdk.post_calls) if call["side"] == "BUY" and order in traded]

    async def settle(self, engine):
        """Nothing new happens: the books and the screen must arrive at the truth by themselves, with nothing held."""
        for bot in "ABC":
            self.client.put(f"/api/v1/bots/{bot}", json={"enabled": False})
        self.log.append("SETTLE")
        while self.ink and self.the_chain_moves(end=True):
            pass
        for _ in range(8):
            await self.step(engine, 61)
            self.owners()
        for count in range(60):   # half an hour at most; a list that is only late confirms a bet after ten minutes
            self.read()
            if count > 2 and not self.screen_data["split"]["held_usdc"]:
                break
        self.compare()
        booked = {bot: Decimal(value) for bot, value in books(self.db).items()}
        for bot in "ABC":
            if abs(booked[bot] - self.truth[bot]) > CENTS:
                self.problem("the books of a bot are wrong", f"{bot}: {booked[bot]}, really {self.truth[bot]:.2f}")
        split = self.screen_data["split"]
        if split["held_usdc"] or abs(Decimal(str(split["unallocated_usdc"])) - self.nobody) > CENTS:
            self.problem("the screen stays wrong", f"{json.dumps(split, ensure_ascii=False)}, really {self.nobody:.2f}")


async def one(seed, late, chain=False):
    story = RandomStory()
    story.setUp()
    try:
        problems = await story.play(seed, late, chain)
    except Exception as exc:
        problems = [("exception", f"{type(exc).__name__}: {exc} {traceback.format_exc()[-700:]}")]
    finally:
        story.doCleanups()
    return story, problems


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    first, many, late, chain = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] != "good", sys.argv[3] == "chain"
    seen, failed, steps = collections.Counter(), 0, 0
    for number in range(first, first + many):
        told, wrong = asyncio.run(one(number, late, chain))
        seen += told.seen
        steps += len(told.log)
        if wrong:
            failed += 1
            print("WRONG", number, wrong[0], told.log[-7:], flush=True)
    print(f"{sys.argv[3]} {first}-{first + many - 1}: {many} stories, {steps} steps, {failed} wrong; {dict(seen)}")
