from __future__ import annotations

import asyncio
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from backend.app import polymarket_bridge, withdrawal
from backend.app.db import Database
from backend.tests.boti import books, ready

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SETTINGS = {"reserve_usdc": "1000", "interval_hours": 2, "wallet": "Exodus"}
WALLET, RECIPIENT, TARGET = "0x" + "1" * 40, "0x" + "2" * 40, "0x" + "3" * 40


class TransactionFailedError(Exception):
    pass


class Handle:
    transaction_id = "relay-1"

    def __init__(self, error):
        self.error = error

    async def wait(self):
        if self.error:
            raise self.error
        return type("Outcome", (), {"transaction_hash": "0xhash"})()


class Sdk:
    wallet_address = WALLET
    can_redeem = True

    def __init__(self, usdc, orders=(), error=None):
        self.usdc, self.orders, self.error, self.sent = usdc, list(orders), error, []

    async def get_collateral_balance_allowance(self):
        return {"balance": str(int(self.usdc * 1_000_000))}

    async def list_wallet_open_orders_all(self):
        return self.orders

    async def transfer_erc20(self, **kwargs):
        self.sent.append(kwargs)
        return Handle(self.error)


class Bridge:
    def __init__(self, error=None):
        self.found, self.error = [], error

    async def usdc_minimum_usd(self):
        return 2

    async def withdrawal_address(self, wallet, recipient):
        if self.error:
            raise self.error
        return TARGET

    async def transactions(self, address):
        return self.found


class WithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.directory.name) / "t.sqlite3")
        self.db.initialize()
        self.messages = []
        self.bridge = Bridge()
        environment = mock.patch.dict(os.environ, {"ALOHABOT_WITHDRAW_ADDRESS_EXODUS": RECIPIENT})
        environment.start()
        self.addCleanup(environment.stop)

    def tearDown(self):
        self.directory.cleanup()

    def notify(self, *message):
        self.messages.append(message)

    def run_at(self, sdk, hours):
        return asyncio.run(withdrawal.run_once(
            self.db, sdk, NOW + timedelta(hours=hours), self.notify, bridge_api=self.bridge))

    def follow_at(self, hours):
        return asyncio.run(withdrawal.follow_transfers(
            self.db, NOW + timedelta(hours=hours), self.notify, bridge_api=self.bridge))

    def test_sends_only_the_surplus_and_waits_for_the_bridge(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        sdk = Sdk(1250)
        self.assertIsNone(self.run_at(sdk, 1))
        self.run_at(sdk, 2)
        self.assertEqual(sdk.sent, [{"token_address": polymarket_bridge.PUSD_TOKEN,
                                     "recipient_address": TARGET, "amount": 250_000_000}])
        self.assertIn("nu este încă încheiată", self.run_at(sdk, 4))
        self.assertEqual(len(sdk.sent), 1)
        old = {"status": "COMPLETED", "fromAmountBaseUnit": "250000000", "createdTimeMs": 1}
        self.bridge.found = [old]
        self.assertFalse(self.follow_at(4))
        self.bridge.found = [old, dict(old, createdTimeMs=int((NOW + timedelta(hours=3)).timestamp() * 1000))]
        self.assertTrue(self.follow_at(4))
        self.assertEqual(withdrawal.transfers(self.db)[0]["status"], "completed")

    def test_every_wallet_on_the_card_goes_to_its_own_address(self):
        page = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'data-wallet="([^"]+)"', page), list(withdrawal.WALLETS))
        for number, wallet in enumerate(withdrawal.WALLETS, start=4):
            address = "0x" + str(number) * 40
            name = "ALOHABOT_WITHDRAW_ADDRESS_" + wallet.upper()
            with mock.patch.dict(os.environ):
                os.environ.pop(name, None)
                with self.assertRaisesRegex(ValueError, wallet):
                    withdrawal.save(self.db, dict(SETTINGS, wallet=wallet), NOW)
                os.environ[name] = address
                withdrawal.save(self.db, dict(SETTINGS, wallet=wallet), NOW)
                self.assertEqual(withdrawal._address(wallet), address)
                self.assertEqual(withdrawal.status(self.db)["wallets"][wallet], address[:6] + "…" + address[-4:])

    def test_the_card_learns_which_wallets_have_no_address(self):
        wallets = withdrawal.status(self.db)["wallets"]
        self.assertEqual(list(wallets), list(withdrawal.WALLETS))
        self.assertEqual([name for name, address in wallets.items() if address], ["Exodus"])

    def test_old_simulation_settings_never_send(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        with self.db.connection() as conn:
            conn.execute("UPDATE withdrawal_settings SET armed_mode=NULL")
        self.assertIsNone(self.run_at(Sdk(5000), 10))
        self.assertFalse(withdrawal.status(self.db)["enabled"])

    def test_nothing_is_sent_when_blocked_low_or_stopped(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        for sdk, hours, text in ((Sdk(5000, ["order"]), 2, "Amânat"), (Sdk(1001.99), 4, "Nimic")):
            self.assertIn(text, self.run_at(sdk, hours))
            self.assertEqual(sdk.sent, [])
        withdrawal.stop(self.db)
        self.assertIsNone(self.run_at(Sdk(5000), 10))

    def test_the_money_of_the_bots_is_never_withdrawn(self):
        withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="10"), NOW)
        ready(self.db, "A", "B", "C", amount="20")
        sdk = Sdk(75)                      # 60 $ belong to the bots, 15 $ to nobody, 10 $ is the reserve
        self.run_at(sdk, 2)
        self.assertEqual([item["amount"] for item in sdk.sent], [5_000_000])
        self.assertEqual(books(self.db), {"A": "20.00", "B": "20.00", "C": "20.00"})
        self.assertEqual(70, 60 + 10)      # the bots + unallocated = what is left in the account

    def test_nothing_leaves_when_everything_is_given_to_the_bots(self):
        withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="0"), NOW)
        ready(self.db, "A", amount="75")
        sdk = Sdk(75)
        self.assertIn("neîmpărțit 0.00", self.run_at(sdk, 2))
        self.assertEqual(sdk.sent, [])

    def test_money_given_while_the_transfer_is_prepared_stays(self):
        withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="0"), NOW)
        sdk, address = Sdk(75), self.bridge.withdrawal_address

        async def given_meanwhile(wallet, recipient):
            ready(self.db, "A", amount="75")
            return await address(wallet, recipient)
        self.bridge.withdrawal_address = given_meanwhile
        self.assertIn("dați unui bot", self.run_at(sdk, 2))
        self.assertEqual((sdk.sent, withdrawal.transfers(self.db)), ([], []))

    def test_a_waiting_order_or_a_bet_of_a_bot_does_not_hold_it_back(self):
        withdrawal.save(self.db, dict(SETTINGS, reserve_usdc="0"), NOW)
        ready(self.db, "A", amount="50")
        order = {"id": "x", "exchange_order_id": "x", "filled_shares": "2", "status": "partially_filled"}
        for matched, sent in (("2", 1), ("3", 0)):   # 3: a fill the books do not have yet
            sdk = Sdk(75, [{"id": "x", "size_matched": matched}])
            with self.db.connection() as conn:
                conn.execute("DROP TABLE IF EXISTS withdrawal_transfers")
                conn.execute("UPDATE withdrawal_settings SET next_run_at_utc='2026-12-23T12:00:00Z'")
            with mock.patch.object(self.db, "live_orders_requiring_reconciliation", return_value=[order]), \
                    mock.patch.object(self.db, "live_exchange_order_ids", return_value={"x"}), \
                    mock.patch.object(self.db, "live_open_positions", return_value=[{"redeem_status": "not_started"}]):
                self.run_at(sdk, 2)
            self.assertEqual(len(sdk.sent), sent, matched)

    def test_amount_is_capped(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        sdk = Sdk(100_000)
        self.run_at(sdk, 2)
        self.assertEqual(sdk.sent[0]["amount"], 5_000_000_000)

    def test_bridge_failure_before_sending_moves_nothing_and_waits_an_interval(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        self.bridge.error = RuntimeError("down")
        sdk = Sdk(1250)
        self.assertIn("Nu s-a mutat", self.run_at(sdk, 2))
        self.assertEqual(sdk.sent, [])
        self.assertIsNone(self.run_at(sdk, 3))

    def test_uncertain_transfer_stops_and_is_never_retried(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        sdk = Sdk(1250, error=TimeoutError())
        self.run_at(sdk, 2)
        self.assertFalse(withdrawal.status(self.db)["enabled"])
        withdrawal.save(self.db, SETTINGS, NOW)
        self.run_at(sdk, 2)
        self.assertEqual(len(sdk.sent), 1)
        self.assertTrue(withdrawal.resolve(self.db, 1))

    def test_rejected_transfer_is_closed_and_stops_the_automation(self):
        withdrawal.save(self.db, SETTINGS, NOW)
        self.run_at(Sdk(1250, error=TransactionFailedError()), 2)
        self.assertEqual(withdrawal.transfers(self.db)[0]["status"], "failed")
        self.assertFalse(withdrawal.status(self.db)["enabled"])

    def test_bad_settings_are_rejected(self):
        for change in ({"reserve_usdc": "-1"}, {"wallet": "Wirex"}):
            with mock.patch.dict(os.environ, {"ALOHABOT_WITHDRAW_ADDRESS_WIREX": "abc"}):
                with self.assertRaises(ValueError):
                    withdrawal.save(self.db, dict(SETTINGS, **change), NOW)

    def test_telegram_message_is_delivered_by_the_outbox(self):
        stamp = "2026-12-23T12:00:00Z"
        self.assertTrue(self.db.enqueue_telegram_notification("withdraw:v1:x", "m", stamp))
        self.assertEqual(len(self.db.claim_telegram_notifications(stamp)), 1)
