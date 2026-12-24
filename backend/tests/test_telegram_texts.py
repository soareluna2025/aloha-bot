"""BUY and SELL messages: wording, grouping of partial fills and the balance line."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.app import control_messages, notifications, telegram_texts
from backend.app.db import Database
from backend.app.telegram import TelegramService

T0 = datetime(2026, 12, 24, 8, 42, tzinfo=timezone.utc)


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


class TextTests(unittest.TestCase):
    def test_the_agreed_buy_text(self):
        self.assertEqual(telegram_texts.sample_buy(at(0)), "\n".join((
            "🟢 <b>CUMPĂRARE · BUY</b>", "<b>Echipa A – Echipa B</b>", "Investit: <b>6,80 $</b>",
            "Preț: 92¢ · 7,39 shares", "Minut 23' · scor 0–0", "Ora 09:42")))

    def test_the_agreed_sell_text(self):
        self.assertEqual(telegram_texts.sample_sell(at(0)), "\n".join((
            "🔴 <b>VÂNZARE · SELL</b>", "<b>Echipa A – Echipa B</b>", "Profit: <b>+0,52 $ (+7,6%)</b>",
            "Cumpărat 92¢ → vândut 99¢", "Încasat: 7,32 $", "Sold cont: <b>7,32 $</b>", "Ora 09:42")))

    def test_loss_escaping_half_time_and_unknown_match(self):
        text = telegram_texts.sell_message(
            name="A & B vs <C>", received=Decimal("3"), price=Decimal("0.405"), shares=Decimal("7.4"), at_utc=at(0),
            cost=Decimal("6"), entry_price=Decimal("0.81"), remaining=Decimal("0"))
        self.assertIn("A &amp; B – &lt;C&gt;", text)
        self.assertIn("Profit: <b>−3,00 $ (−50%)</b>", text)
        self.assertIn("vândut 40,5¢", text)
        self.assertEqual(telegram_texts.match_moment({"status": "half_time", "minute": 45, "score": {"home": 0, "away": 0}}),
                         "Pauză · scor 0–0")
        self.assertIsNone(telegram_texts.match_moment(None))
        self.assertIsNone(telegram_texts.match_moment({"status": "scheduled", "minute": None}))

    def test_the_balance_line_is_dropped_when_missing_or_older_than_the_sale(self):
        text = "x\n[[BALANCE:7.31]]\ny"
        self.assertEqual(telegram_texts.with_balance(text, None), "x\ny")
        self.assertEqual(telegram_texts.with_balance(text, Decimal("0.02")), "x\ny")
        self.assertEqual(telegram_texts.with_balance(text, Decimal("7.32")), "x\nSold cont: <b>7,32 $</b>\ny")

    def test_the_withdrawal_text(self):
        self.assertEqual(telegram_texts.withdrawal_message("Wirex", Decimal("102"), arrived=False),
                         "💸💸💸 <b>Wirex</b> 🟢 <b>102$</b> 💸💸💸\n⏳ Trimis, aștept confirmarea")
        self.assertEqual(telegram_texts.withdrawal_message("Exodus", Decimal("25.5"), arrived=True),
                         "💸💸💸 <b>Exodus</b> 🟢 <b>25,50$</b> 💸💸💸\n✅ Banii au ajuns")

    def test_the_start_and_stop_texts(self):
        start, stop, stop_open = notifications.sample_message("live_control").removeprefix("TEST\n").split("\n\n")
        self.assertEqual(start, "\n".join(("🟢 <b>BOT PORNIT</b>", "BUY 84¢ · SELL 99¢ · STAKE 5 $",
                                           "Exclude la minutul 65 · 11 meciuri în listă", "Sold cont: <b>7,32 $</b>")))
        self.assertEqual(stop, "🛑 <b>BOT OPRIT</b>\nNicio poziție deschisă\nSold cont: <b>7,32 $</b>")
        self.assertIn("Ordinul de vânzare rămâne în Polymarket", stop_open)
        text = telegram_texts.start_message(buy_price=Decimal("0.8512"), sell_price=Decimal("0.995"), stake=None,
                                            minute=70, matches=25, position="A vs B")
        self.assertIn("BUY 85,12¢ · SELL 99,5¢ · STAKE tot soldul", text)
        self.assertIn("25 de meciuri", text)
        self.assertIn("Poziție deschisă: <b>A – B</b>", text)

    def test_samples_are_what_the_test_button_sends(self):
        self.assertTrue(notifications.sample_message("buy_filled").startswith("TEST\n🟢"))
        self.assertNotIn("[[", notifications.sample_message("sell_filled"))


class GroupingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "a.sqlite3")
        self.db.initialize()
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            conn.execute("INSERT INTO selected_matches(source_match_id,selection_order,payload_json,source_updated_at_utc,"
                         "received_at_utc) VALUES('1',1,?,?,?)", (json.dumps(
                             {"status": "live", "minute": 23, "score": {"home": 0, "away": 0}}), at(0), at(0)))
            conn.execute("INSERT INTO match_eligibility(source_match_id,state,updated_at_utc) VALUES('1','eligible',?)", (at(0),))
        self.buy = self.db.prepare_live_buy_intent(
            idempotency_key="b", source_match_id="1", match_name="Al Ittihad vs Masr", market="Over 0.5 Goals YES",
            market_id="m", condition_id="c", asset_id="a", match_payload={"source_match_id": "1"},
            request={"side": "BUY"}, now_utc=at(0))
        self.db.mark_live_order_submission(self.buy["order_id"], status="submitted", exchange_order_id="x",
                                           response={}, submitted_at_utc=at(0))

    def fill(self, order_id, side, trade, shares, price, seconds, **kwargs):
        self.db.record_live_order_fills(order_id, [{"trade_id": trade, "side": side, "shares": shares, "price": price,
                                                    "fee": "0", "filled_at_utc": at(seconds)}], at(seconds), **kwargs)

    def rows(self, side):
        with self.db.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM telegram_outbox WHERE event_id LIKE ? ORDER BY id", (f"live-{side}:v1:%",))]

    def outside_sale(self, trade, shares, seconds):
        intent = self.db.prepare_live_external_sell_intent(
            position_id=self.buy["position_id"], asset_id="a", now_utc=at(seconds),
            fill={"trade_id": trade, "side": "SELL", "shares": shares, "price": "0.99", "fee": "0"})
        self.fill(intent["order_id"], "SELL", trade, shares, "0.99", seconds, terminal_status="filled")

    def test_start_and_stop_describe_the_real_state(self):
        self.db.update_bot_settings(84, at(0), "fixed", 5, exclude_minute=65)
        self.assertIn("BUY 84¢ · SELL 99¢ · STAKE 5 $\nExclude la minutul 65", control_messages.started(self.db, T0))
        self.assertIn("Nicio poziție deschisă", control_messages.stopped(self.db))  # the BUY is not filled yet
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0, terminal_status="filled")
        self.assertIn("Nu există ordin de vânzare", control_messages.stopped(self.db))
        sell = self.db.prepare_live_sell_intent(idempotency_key="s", position_id=self.buy["position_id"],
                                                request={"side": "SELL", "size": "5", "asset_id": "a"}, now_utc=at(1))
        self.db.mark_live_order_submission(sell["order_id"], status="submitted", exchange_order_id="y",
                                           response={}, submitted_at_utc=at(1))
        text = control_messages.stopped(self.db)
        self.assertIn("Al Ittihad – Masr", text)
        self.assertIn("Ordinul de vânzare rămâne", text)

    def test_a_failure_keeps_the_headline(self):
        with patch.object(self.db, "live_open_positions", side_effect=RuntimeError("x")), self.assertLogs(level="ERROR"):
            self.assertEqual(control_messages.stopped(self.db), telegram_texts.STOP_TITLE)

    def test_three_sales_become_one_message_with_the_total(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "8.81", "0.9", 0, terminal_status="filled")
        for index, shares in enumerate(("2.989899", "2.020203", "3.799898")):
            self.outside_sale(f"s{index}", shares, 100 + index)
        rows = self.rows("sell")
        self.assertEqual(len(rows), 1)
        self.assertIn("Al Ittihad – Masr", rows[0]["message"])
        self.assertIn("Vândut în afara botului", rows[0]["message"])
        self.assertIn("Încasat: 8,72 $", rows[0]["message"])
        self.assertIn("Profit: <b>+0,79 $ (+10%)</b>", rows[0]["message"])
        self.assertNotIn("parțial", rows[0]["message"])
        self.assertEqual(self.db.claim_telegram_notifications(at(110))[0]["event_id"].split(":")[0], "live-buy")
        self.assertEqual(len(self.db.claim_telegram_notifications(at(117))), 1)

    def test_a_late_piece_sends_a_second_message_with_the_new_total(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0)
        self.db.claim_telegram_notifications(at(59))  # takes only the low-queue message
        self.assertEqual(self.rows("buy")[0]["status"], "pending")
        first = self.db.claim_telegram_notifications(at(60))
        self.assertIn("Investit: <b>4,50 $</b>", first[0]["message"])
        self.assertIn("Minut 23' · scor 0–0", first[0]["message"])
        self.db.mark_telegram_notification_sent(first[0]["id"], at(61))
        self.fill(self.buy["order_id"], "BUY", "b2", "5", "0.9", 600, terminal_status="filled")
        rows = self.rows("buy")
        self.assertEqual(len(rows), 2)
        self.assertIn("totalul poziției", rows[1]["message"])
        self.assertIn("Investit: <b>9,00 $</b>", rows[1]["message"])

    def test_a_steady_trickle_cannot_hold_the_message_back_forever(self):
        for index in range(12):
            self.fill(self.buy["order_id"], "BUY", f"b{index}", "1", "0.9", index * 30)
        self.assertEqual(len(self.rows("buy")), 1)
        self.assertLessEqual(self.rows("buy")[0]["next_attempt_at_utc"], at(330))

    def test_repeating_the_same_fill_sends_nothing_new(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0)
        self.db.claim_telegram_notifications(at(60))
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 120)
        self.assertEqual(len(self.rows("buy")), 1)

    async def test_the_balance_is_read_only_when_needed_and_a_failure_is_harmless(self):
        service = TelegramService(self.db)
        self.addAsyncCleanup(service.close)
        service.balance_reader = AsyncMock(return_value=Decimal("7.32"))
        self.assertEqual(await service._complete("plain"), "plain")
        service.balance_reader.assert_not_awaited()
        self.assertIn("Sold cont: <b>7,32 $</b>", await service._complete("a\n[[BALANCE:7]]\nb"))
        service.balance_reader = AsyncMock(side_effect=RuntimeError("down"))
        with self.assertLogs("backend.app.telegram"):
            self.assertEqual(await service._complete("a\n[[BALANCE:7]]\nb"), "a\nb")


if __name__ == "__main__":
    unittest.main()
