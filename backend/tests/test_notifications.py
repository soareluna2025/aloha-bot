"""Notification switches, the delivery gate, incident timing, bot health checks and the watchdog."""
import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from backend.app import bots, incidents, notifications, watchdog
from backend.app.db import Database
from backend.app.health_monitor import HealthMonitor, watchdog_status
from backend.tests.boti import books, ready

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-24T20:00:00Z"


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "aloha.sqlite3")
        self.db.initialize()

    def outbox(self):
        with self.db.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM telegram_outbox ORDER BY id")]


class CatalogueTests(unittest.TestCase):
    def test_the_dashboard_card_has_exactly_the_catalogue(self):
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        found = re.findall(r'data-notify="([a-z_]+)"( data-critical)? checked disabled><span>([^<]+)</span>', html)
        self.assertEqual(found, [(key, " data-critical" if item[2] else "", item[1])
                                 for key, item in notifications.OPTIONS.items()])
        self.assertEqual(len(found), 21)
        self.assertEqual(re.findall(r'data-notify-test="([a-z_]+)"', html), list(notifications.KEYS))

    def test_every_real_event_has_the_right_switch(self):
        expected = {
            "live-buy:v1:o:f": "buy_filled", "live-sell:v1:o:f": "sell_filled", "live-redeem:v1:p": "sell_filled",
            "live-stop:v1:x": "live_control", "notify:v1:live_control:start:x": "live_control",
            "live-sync:v1:outside-sale:p:t": "sell_filled", "live-sync:v1:aligned:p:t": "position_blocked",
            "live-sync:v1:resolved:o": "order_uncertain", "withdraw:v1:1:sent": "withdrawal",
            "live-error:v1:uncertain:o": "order_uncertain", "live-error:v1:o:submission_unknown": "order_uncertain",
            "live-error:v1:p:2026-12-24T20:rejected": "order_failed", "live-error:v1:o:rejected": "order_failed",
            "live-error:v1:o:cancel_TimeoutError:2026-12-24T20": "order_failed",
            "live-error:v1:execution-gate:closed_only_mode:2026-12-24T20": "safety_block",
            "live-error:v1:wallet:untracked_open_orders:2026-12-24T20": "safety_block",
            "live-error:v1:p:redeem_outcome_unknown:2026-12-24T20": "position_blocked",
            "live-error:v1:nomatch:9": None,
            "service:telegram:disconnected": notifications.UNKNOWN, "notify:v1:nothing:x": notifications.UNKNOWN,
        }
        for event, option in expected.items():
            self.assertEqual(notifications.option_for(event), option, event)

    def test_validation_refuses_unknown_options_and_non_booleans(self):
        self.assertEqual(notifications.validate({"settings": {"master": False}}), {"master": False})
        for payload in (None, {}, {"settings": {}}, {"settings": {"nope": True}}, {"settings": {"websocket": 1}}):
            with self.assertRaises(ValueError):
                notifications.validate(payload)


class GateTests(DatabaseCase):
    def claimed(self):
        return [item["event_id"] for item in self.db.claim_telegram_notifications(NOW)]

    def test_everything_is_on_by_default_and_changes_survive_a_restart(self):
        self.assertTrue(all(self.db.get_notification_settings().values()))
        self.db.update_notification_settings({"buy_filled": False}, NOW)
        self.db.initialize()
        self.assertFalse(self.db.get_notification_settings()["buy_filled"])
        self.assertTrue(self.db.get_notification_settings()["sell_filled"])

    def test_a_switched_off_option_is_dropped_and_the_rest_is_delivered(self):
        self.db.update_notification_settings({"buy_filled": False}, NOW)
        for event in ("live-buy:v1:o:f", "live-sell:v1:o:f"):
            self.assertTrue(self.db.enqueue_telegram_notification(event, "m", NOW))
        self.assertEqual(self.claimed(), ["live-sell:v1:o:f"])
        self.assertEqual(self.outbox()[0]["last_error"], "disabled_in_notification_settings")
        self.db.update_notification_settings({"buy_filled": True}, NOW)
        self.assertEqual(self.claimed(), [])  # an old message does not come back later

    def test_the_general_switch_stops_everything_except_a_requested_test(self):
        self.db.update_notification_settings({"master": False}, NOW)
        for event in ("live-error:v1:uncertain:o", "live-error:v1:nomatch:1", "notify-test:v1:websocket:1"):
            self.db.enqueue_telegram_notification(event, "m", NOW)
        self.assertEqual(self.claimed(), ["notify-test:v1:websocket:1"])

    def test_the_claim_limit_and_the_retry_time_still_apply(self):
        for index in range(4):
            self.db.enqueue_telegram_notification(f"live-buy:v1:o:{index}", "m", NOW if index else "2026-12-24T21:00:00Z")
        self.assertEqual([item["event_id"] for item in self.db.claim_telegram_notifications(NOW, limit=2)],
                         ["live-buy:v1:o:1", "live-buy:v1:o:2"])


class IncidentTests(unittest.TestCase):
    def test_short_faults_are_silent_and_long_ones_give_two_messages(self):
        state = {}
        self.assertIsNone(incidents.observe(state, "x", False, 0))
        self.assertIsNone(incidents.observe(state, "x", True, 60))
        self.assertEqual(state, {})
        events = [incidents.observe(state, "x", healthy, at) for healthy, at in
                  ((False, 100), (False, 219), (False, 220), (False, 900), (True, 1000), (True, 1029), (True, 1030))]
        self.assertEqual([item for item in events if item], [("down", 120), ("up", 900)])
        self.assertEqual(state, {})

    def test_flapping_does_not_repeat_the_messages(self):
        state = {}
        events = [incidents.observe(state, "x", (at // 20) % 2 == 0 and at > 200, at) for at in range(0, 2000, 10)]
        self.assertEqual([item[0] for item in events if item], ["down"])

    def test_an_unknown_reading_changes_nothing_that_was_announced(self):
        state = {}
        incidents.observe(state, "x", False, 0)
        incidents.observe(state, "x", False, 130)
        self.assertIsNone(incidents.observe(state, "x", None, 500))
        self.assertIn("x", state)

    def test_durations_are_readable(self):
        self.assertEqual([incidents.duration(item) for item in (5, 130, 3600, 3900)],
                         ["1 min", "2 min", "1 h", "1 h 5 min"])


class HealthMonitorTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.now = 1_800_000_000.0
        self.account = {"connection": {"authenticated": True, "status": "connected"},
                        "account_data": {"balance": {"total": 100.0}}}
        self.polymarket, self.prices, self.stream, self.engine = "connected", "connected", True, "stopped"
        self.monitor = HealthMonitor(
            self.db, account_status=lambda: self.account, polymarket_status=lambda: {"status": self.polymarket},
            prices_status=lambda: {"status": self.prices}, stream_connected=lambda: self.stream,
            engine_state=lambda: self.engine, clock=lambda: self.now)

    def run_for(self, seconds):
        for _ in range(seconds // 10):
            self.now += 10
            self.monitor.check()

    def sent(self):
        return [(item["event_id"].split(":")[2], item["message"]) for item in self.outbox()]

    def test_healthy_connections_send_nothing(self):
        self.run_for(600)
        self.assertEqual(self.sent(), [])

    def test_polymarket_outage_gives_one_down_and_one_restored_message(self):
        self.polymarket, self.stream = "error", False
        self.run_for(400)
        self.monitor.check()
        self.polymarket, self.stream = "connected", True
        self.run_for(100)
        self.assertEqual([item[0] for item in self.sent()], ["polymarket_api", "polymarket_api"])
        self.assertIn("POLYMARKET · CĂZUT", self.sent()[0][1])
        self.assertIn("POLYMARKET · RESTABILIT", self.sent()[1][1])

    def test_websocket_alone_and_no_matches(self):
        self.stream = None
        self.run_for(300)
        self.assertEqual(self.sent(), [])
        self.stream = False
        self.run_for(300)
        self.assertEqual([item[0] for item in self.sent()], ["websocket"])

    def test_telegram_outage_is_reported_only_after_it_ends(self):
        def status(value):
            with self.db.connection() as conn:
                conn.execute("INSERT INTO service_checks(service,status) VALUES('telegram',?) "
                             "ON CONFLICT(service) DO UPDATE SET status=excluded.status", (value,))
        status("degraded")
        self.run_for(600)
        self.assertEqual(self.sent(), [])
        status("connected")
        self.run_for(60)
        self.assertEqual([item[0] for item in self.sent()], ["telegram_api"])

    def test_aloha_silence_is_told_once_with_or_without_matches(self):
        def during(status, seconds, matches=()):
            services = {"aloha_api": {"status": status}, "telegram": {"status": "connected"}}
            with patch.object(self.db, "dashboard", return_value={"connectivity": services, "selected_matches": list(matches)}):
                self.run_for(seconds)
            return [item[0] for item in self.sent()]
        self.assertEqual(during("waiting", 600), [])  # AlohaScan was never connected: nothing is missing
        self.assertEqual(during("disconnected", 60), [])  # a restart of AlohaScan is not an outage
        self.assertEqual(during("connected", 60), [])
        self.assertEqual(during("disconnected", 900), ["aloha_scan"])  # no match at all, told once
        self.assertEqual(during("disconnected", 600, [{"id": 1}]), ["aloha_scan"])
        self.assertEqual(during("connected", 60), ["aloha_scan", "aloha_scan"])
        self.assertIn("ALOHA SCAN · CĂZUT", self.sent()[0][1])
        self.assertIn("ALOHA SCAN · RESTABILIT", self.sent()[1][1])

    def read(self, total=None):
        """A new reading of the wallet at every check, as in the application."""
        if total is not None:
            self.account["account_data"]["balance"]["total"] = total
        for _ in range(30):
            self.now += 10
            self.account["connection"]["checked_at_utc"] = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
            self.monitor.check()

    def test_an_account_that_no_longer_covers_the_bots_is_told_once(self):
        ready(self.db, "A", "B", amount="30")
        self.read()
        self.assertEqual([item for item in self.sent() if item[0] == "insufficient_funds"], [])
        self.read(54.5)                    # 45,50 $ left the account: the bots have 60 $
        self.read()
        short = [item[1] for item in self.sent() if item[0] == "insufficient_funds"]
        self.assertEqual(len(short), 1)
        self.assertIn("5,50 $", short[0])
        self.assertEqual(books(self.db), {"A": "30.00", "B": "30.00", "C": "0.00"})  # nothing is taken by itself
        bots.move_money(self.db, "B", Decimal("-10"), None, NOW)
        self.read()
        self.assertEqual(len([item for item in self.sent() if item[0] == "insufficient_funds"]), 2)

    def test_a_waiting_order_does_not_stop_the_comparison(self):
        waiting = [{"exchange_order_id": "x", "status": "submitted"}]
        with patch.object(self.db, "live_orders_requiring_reconciliation", return_value=waiting):
            self.assertFalse(self.monitor._money_in_motion())
            waiting[0]["status"] = "submission_unknown"
            self.assertTrue(self.monitor._money_in_motion())

    def book(self, amount):
        with self.db.connection() as conn:
            conn.execute("INSERT INTO capital_ledger(event_type,amount,created_at_utc) VALUES('buy_fill',?,?)", (amount, NOW))

    def test_the_bots_own_trades_are_not_a_balance_difference(self):
        self.run_for(30)
        self.account["account_data"]["balance"]["total"] = 93.2
        self.run_for(60)  # the wallet is read before the fill is booked
        self.book("-6.80")
        self.run_for(600)
        self.assertEqual(self.sent(), [])

    def test_an_unexplained_change_is_reported_once(self):
        self.run_for(30)
        self.account["account_data"]["balance"]["total"] = 96.0
        self.run_for(900)
        self.assertEqual([item[0] for item in self.sent()], ["balance_mismatch"])
        self.assertIn("−4,00 $", self.sent()[0][1])

    def test_withdrawals_are_part_of_the_books(self):
        from backend.app import withdrawal
        withdrawal.transfers(self.db)
        with self.db.connection() as conn:
            conn.execute("INSERT INTO withdrawal_transfers(created_at_utc,amount_usdc,wallet,recipient,bridge_address,"
                         "status,tx_hash) VALUES(?, '25', 'Exodus', 'r', 'b', 'sent', '0x1')", (NOW,))
        self.assertEqual(self.db.booked_cash_total(), Decimal("-25"))

    def test_a_silent_watchdog_is_reported_but_a_missing_one_is_not(self):
        self.run_for(300)
        self.monitor.watchdog_path.write_text(json.dumps({"checked_at": self.now, "ssl": "none"}))
        self.assertEqual(watchdog_status(self.monitor.watchdog_path, self.now)["status"], "active")
        self.run_for(600)
        self.assertEqual([item[0] for item in self.sent()], ["server_critical"])


class WatchdogTests(DatabaseCase):
    GOOD = {"backend": True, "database": "ok", "restarts": 0, "nginx": True, "dashboard_port": True, "ssl_days": None,
            "ssl_lifetime": None,
            "renewal_failed": False, "free_disk": 10 ** 11, "memory_share": 0.5, "boot_id": "a"}

    def minutes(self, state, count, start=0, **changes):
        out = []
        for index in range(count):
            out += watchdog.evaluate(state, {**self.GOOD, **changes}, start + index * 60)
        return out

    def test_service_down_then_restored(self):
        state = {}
        self.assertEqual(self.minutes(state, 5), [])
        down = self.minutes(state, 6, 300, backend=False, database="unknown")
        self.assertEqual([item[0] for item in down], ["backend_api"])
        self.assertIn("De 2 min", down[0][1])
        self.assertIn("journalctl", down[0][1])
        self.assertEqual([item[0] for item in self.minutes(state, 3, 660)], ["backend_api"])

    def test_a_restart_during_an_install_is_silent(self):
        state = {}
        self.assertEqual(self.minutes(state, 1, 0, backend=False) + self.minutes(state, 3, 60), [])

    def test_crash_loop_is_reported_once(self):
        state, out = {}, []
        for index in range(8):
            out += watchdog.evaluate(state, {**self.GOOD, "restarts": index * 4}, index * 60)
        self.assertEqual([item[0] for item in out], ["backend_api"])

    def test_nginx_uses_its_two_options_and_an_unknown_port_is_not_an_alarm(self):
        state = {}
        self.assertEqual(self.minutes(state, 5, nginx=None, dashboard_port=False), [])
        self.assertEqual([item[0] for item in self.minutes(state, 5, 300, nginx=False)], ["nginx_down"])
        self.assertEqual([item[0] for item in self.minutes(state, 3, 600)], ["https_restored"])

    def test_certificate_steps(self):
        state, out = {}, []
        for index, days in enumerate((30, 13.9, 13, 6, 2, 0.5, -1, -2, 89, 13)):
            out += [item[0] for item in watchdog.evaluate(state, {**self.GOOD, "ssl_days": days}, index)]
        self.assertEqual(out, ["ssl_expiring"] * 4 + ["ssl_expired", "ssl_expiring"])

    def test_a_six_day_certificate_warns_only_after_its_renewal_is_late(self):
        def run(values, state):
            return [item[0] for days in values for item in watchdog.evaluate(
                state, {**self.GOOD, "ssl_days": days, "ssl_lifetime": 6.67}, 0)]
        self.assertEqual(run((6.6, 5.9, 3.3, 2.8, 6.6), {"ssl_step": 7}), [])
        self.assertEqual(run((2.8, 1.9, 1.5, 0.9, -0.1), {}), ["ssl_expiring", "ssl_expiring", "ssl_expired"])

    def test_renewal_disk_memory_database_and_reboot(self):
        state = {}
        self.minutes(state, 1)
        out = self.minutes(state, 4, 60, renewal_failed=True, free_disk=10 ** 8, memory_share=0.01,
                           database="error", boot_id="b")
        self.assertEqual(sorted(item[0] for item in out), ["server_critical"] * 4 + ["ssl_renewal_failed"])

    def test_delivery_respects_switches_and_retries_in_order(self):
        self.db.update_notification_settings({"nginx_down": False}, NOW)
        state, sent = {}, []
        with patch.object(watchdog, "DB_PATH", self.db.path):
            with patch.object(watchdog, "send", return_value=False):
                watchdog.deliver(state, [("nginx_down", "n"), ("backend_api", "1"), ("server_critical", "2")], 0)
            self.assertEqual([item[1] for item in state["outbox"]], ["1", "2"])
            with patch.object(watchdog, "send", side_effect=lambda text: sent.append(text) or True):
                watchdog.deliver(state, [], 300)
        self.assertEqual([item[0] for item in sent], ["1", "2"])
        self.assertIn("întârziat cu 5 min", sent[0])
        self.assertEqual(state["outbox"], [])

    def test_the_last_known_switches_are_used_when_the_database_is_gone(self):
        state = {"switches": {"backend_api": False}}
        with patch.object(watchdog, "DB_PATH", Path(self.tmp.name) / "missing.sqlite3"), \
             patch.object(watchdog, "send") as send:
            watchdog.deliver(state, [("backend_api", "x")], 0)
        send.assert_not_called()

    def test_one_full_pass_writes_the_state_file(self):
        path = Path(self.tmp.name) / "watchdog.json"
        with patch.object(watchdog, "STATE_PATH", path), patch.object(watchdog, "DB_PATH", self.db.path), \
             patch.object(watchdog, "collect", return_value=dict(self.GOOD)):
            self.assertEqual(watchdog.main([]), 0)
        self.assertEqual(watchdog_status(path)["status"], "active")
        self.assertEqual(watchdog_status(path)["ssl"], "none")


if __name__ == "__main__":
    unittest.main()
