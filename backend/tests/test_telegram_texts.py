"""BUY and SELL messages: wording, grouping of partial fills and the balance line."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

from backend.app import alerts, control_messages, notifications, telegram_texts
from backend.app.db import Database
from backend.app.telegram import TelegramRequestError, TelegramService
from backend.app.telegram_samples import samples
from backend.tests.boti import ready

T0 = datetime(2026, 12, 24, 8, 42, tzinfo=timezone.utc)


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


class TextTests(unittest.TestCase):
    def test_the_agreed_buy_text(self):
        self.assertEqual(samples("buy_filled", at(0))[0], "\n".join((
            "🟢 <b>Bot A · CUMPĂRARE</b>", "<b>Echipa A – Echipa B</b>", "Investit: <b>6,80 $</b>",
            "Preț: 92¢ · 7,39 shares", "Minut 23' · scor 0–0", "Ora 09:42")))

    def test_the_agreed_sell_text(self):
        self.assertEqual(samples("sell_filled", at(0))[0], "\n".join((
            "🔴 <b>Bot A · VÂNZARE</b>", "<b>Echipa A – Echipa B</b>", "Profit: <b>+0,52 $ (+7,6%)</b>",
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
        start, stop, stop_open, program = samples("live_control", at(0))
        self.assertEqual(program, "🛑 <b>Bot A · OPRIT</b>\n3 din 3 câștigate\nCumpără din nou doar după ce îl pornești tu.")
        self.assertEqual(start, "\n".join(("🟢 <b>BOT PORNIT</b>", "BUY 80¢–96¢ după λ · SELL 99¢",
                                           "Bot A: 20,00 $ liberi · miza tot soldul lui", "Bot B: 20,00 $ liberi · miza 5 $",
                                           "Cumpără între minutele 15 și 65 · 11 meciuri în listă", "Sold cont: <b>7,32 $</b>")))
        self.assertEqual(stop, "🛑 <b>BOT OPRIT</b>\nNicio poziție deschisă\nSold cont: <b>7,32 $</b>")
        self.assertIn("Ordinul de vânzare rămâne în Polymarket", stop_open)
        text = telegram_texts.start_message(buy_prices=[Decimal("0.8512")] * 6, sell_price=Decimal("0.995"), first_minute=15, minute=70,
                                            matches=25, bots=[], bets=[("Bot B", "A vs B"), (None, "C vs D")])
        self.assertIn("BUY 85,12¢ · SELL 99,5¢\nNiciun bot nu este pornit", text)
        self.assertIn("25 de meciuri", text)
        self.assertIn("Bot B · pariu deschis: <b>A – B</b>\npariu deschis: <b>C – D</b>", text)

    def test_samples_are_what_the_test_button_sends(self):
        for option in notifications.KEYS:
            text = notifications.sample_message(option)
            self.assertTrue(text.startswith("🧪 TEST\n\n"), option)
            self.assertNotIn("[[", text, option)
            self.assertLess(len(text), 4000, option)
            self.assert_valid_html(text)

    def assert_valid_html(self, text):
        root = ElementTree.fromstring("<m>" + text + "</m>")
        self.assertLessEqual({item.tag for item in root.iter()}, {"m", "b", "code"})

    def test_outside_values_cannot_break_the_formatting(self):
        nasty = "<b>&\"x</i>"
        for text in (telegram_texts.order_rejected("BUY", nasty, nasty), telegram_texts.no_event(nasty, [nasty]),
                     telegram_texts.name_learned(nasty, nasty), telegram_texts.order_uncertain("SELL", nasty, nasty),
                     telegram_texts.engine_error("safety_block", nasty, nasty, alerts.BOT_COMMANDS)):
            self.assert_valid_html(text)

    def test_commands_stay_exact_and_copyable(self):
        for commands in (alerts.BOT_COMMANDS, alerts.NGINX_COMMANDS, alerts.SSL_COMMANDS, alerts.SERVER_COMMANDS):
            text = telegram_texts.alert("x", "t", commands=commands)
            self.assertEqual([item.text for item in ElementTree.fromstring("<m>" + text + "</m>").iter("code")], list(commands))
            for command in commands:
                self.assertNotIn("\n", command)
                self.assertIn(command, telegram_texts.plain(text))

    def test_order_problem_texts(self):
        self.assertEqual(telegram_texts.order_rejected("BUY", "A vs B", "not enough balance", attempt=1), "\n".join((
            "❌ <b>ORDIN RESPINS · BUY</b>", "<b>A – B</b>", "Motiv: sold sau permisiune insuficientă (not enough balance)",
            "Încercarea 1 din 3, botul mai încearcă")))
        self.assertIn("trece la alt meci", telegram_texts.order_rejected("BUY", "A vs B", "x", attempt=3))
        self.assertIn("încearcă din nou singur", telegram_texts.order_rejected("SELL", "A vs B", "x"))
        self.assertIn("8,81 shares la 99¢", telegram_texts.order_uncertain("SELL", "A vs B", "x", shares="8.81", price="0.99"))
        self.assertNotIn("shares", telegram_texts.order_uncertain("SELL", "A vs B", "x"))

    def test_every_known_engine_reason_is_explained(self):
        text = telegram_texts.engine_error("safety_block", "untracked_open_orders", None, alerts.BOT_COMMANDS)
        self.assertIn("⛔ <b>AUTOMATIZARE BLOCATĂ</b>", text)
        self.assertNotIn("Comanda", text)  # only the owner can remove his own orders
        self.assertIn("Detaliu tehnic: preflight_TimeoutError",
                      telegram_texts.engine_error("safety_block", "preflight_TimeoutError", None, alerts.BOT_COMMANDS))


class GroupingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "a.sqlite3")
        self.db.initialize()
        ready(self.db, amount="100", mode="fixed", stake=100)
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            conn.execute("INSERT INTO selected_matches(source_match_id,selection_order,payload_json,source_updated_at_utc,"
                         "received_at_utc) VALUES('1',1,?,?,?)", (json.dumps(
                             {"status": "live", "minute": 23, "score": {"home": 0, "away": 0}}), at(0), at(0)))
            conn.execute("INSERT INTO match_eligibility(source_match_id,state,updated_at_utc) VALUES('1','eligible',?)", (at(0),))
        self.buy = self.db.prepare_live_buy_intent(
            bot_id="A", idempotency_key="b", source_match_id="1", match_name="Al Ittihad vs Masr", market="Over 0.5 Goals YES",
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
        self.db.update_bot_settings(at(0), buy_steps_x100=[8400] * 6, stake_mode="fixed", stake_amount_usdc=5, exclude_minute=65)
        self.assertIn("BUY 84¢ · SELL 99¢\nBot A: 100,00 $ liberi · miza 100 $\nCumpără între minutele 15 și 65", control_messages.started(self.db, T0))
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

    def test_a_lost_position_is_announced_with_its_result(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0, terminal_status="filled")
        self.db.mark_live_position_lost(self.buy["position_id"], at(3600))
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM telegram_outbox WHERE event_id LIKE 'notify:v1:sell_filled:lost:%'").fetchone()
        self.assertIn("🔻 <b>Bot A · POZIȚIE PIERDUTĂ</b>\n<b>Al Ittihad – Masr</b>\nRezultat: <b>−4,50 $ (−100%)</b>", row["message"])

    def test_a_won_position_is_announced_with_its_result(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0, terminal_status="filled")
        self.db.mark_live_redeem_started(self.buy["position_id"], at(1))
        self.db.mark_live_redeem_completed(self.buy["position_id"], "0x1", at(3600))
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM telegram_outbox WHERE event_id LIKE 'live-redeem:v1:%'").fetchone()
        self.assertIn("Profit: <b>+0,50 $ (+11,1%)</b>\nÎncasat: 5,00 $", row["message"])

    def test_a_rejected_order_counts_its_attempts_since_start(self):
        self.db.mark_live_order_submission(self.buy["order_id"], status="rejected", exchange_order_id=None,
                                           response={"message": "not enough balance"}, submitted_at_utc=at(5))
        with self.db.connection() as conn:
            row = conn.execute("SELECT message FROM telegram_outbox WHERE event_id LIKE '%:rejected'").fetchone()
        self.assertIn("Încercarea 1 din 3", row["message"])
        self.assertIn("Al Ittihad – Masr", row["message"])

    def test_the_match_behind_an_alert_is_found(self):
        for identity in (self.buy["order_id"], self.buy["position_id"]):
            self.assertEqual(self.db.match_name_for(identity), "Al Ittihad vs Masr")
        self.assertIsNone(self.db.match_name_for("execution-gate"))

    async def test_refused_formatting_is_sent_again_as_plain_text(self):
        service = TelegramService(self.db)
        self.addAsyncCleanup(service.close)
        sent = []

        async def request(method, payload=None):
            sent.append(dict(payload))
            if "parse_mode" in payload:
                raise TelegramRequestError("can't parse entities", 400)
            return {"ok": True, "result": {"message_id": 1}}
        with patch.object(service, "_request", request), self.assertLogs("backend.app.telegram"):
            self.assertEqual(await service.send_message("<b>A &amp; B</b>"), "1")
        self.assertEqual(sent[1]["text"], "A & B")
        self.assertNotIn("parse_mode", sent[1])

    def test_the_sale_asks_for_the_balance_that_the_books_expect(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0, terminal_status="filled")
        self.db.save_monitor_state("health_monitor", {"balance": {"wallet": "104.5", "booked": "0"}})
        self.outside_sale("s", "5", 10)  # 104.50 - 4.50 + 4.95
        self.assertIn("[[BALANCE:104.90]]", self.rows("sell")[0]["message"])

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
        self.assertEqual(self.db.claim_telegram_notifications(at(102))[0]["event_id"].split(":")[0], "live-buy")
        self.assertEqual(len(self.db.claim_telegram_notifications(at(104))), 1)

    def test_a_late_piece_sends_a_second_message_with_the_new_total(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0)
        self.db.claim_telegram_notifications(at(14))  # takes only the low-queue message
        self.assertEqual(self.rows("buy")[0]["status"], "pending")
        first = self.db.claim_telegram_notifications(at(15))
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
            self.fill(self.buy["order_id"], "BUY", f"b{index}", "1", "0.9", index * 10)
        self.assertEqual(len(self.rows("buy")), 1)
        self.assertLessEqual(self.rows("buy")[0]["next_attempt_at_utc"], at(110))

    def test_repeating_the_same_fill_sends_nothing_new(self):
        self.fill(self.buy["order_id"], "BUY", "b1", "5", "0.9", 0)
        self.db.claim_telegram_notifications(at(110))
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
