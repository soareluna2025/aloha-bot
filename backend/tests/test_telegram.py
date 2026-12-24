import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.app.db import Database
from backend.app.telegram import TelegramRequestError, TelegramService


class TelegramOutboxTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tmp.name) / "telegram.sqlite3")
        self.database.initialize()
        self.service = TelegramService(self.database)
        self.env = patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-bot-token",
            "TELEGRAM_CHAT_ID": "123456",
        })
        self.env.start()

    async def asyncTearDown(self):
        await self.service.close()
        self.env.stop()
        self.tmp.cleanup()

    def use_transport(self, handler):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def test_outbox_deduplicates_and_tracks_retry_delivery(self):
        now = datetime.now(timezone.utc)
        now_text = now.isoformat().replace("+00:00", "Z")
        self.assertTrue(self.database.enqueue_telegram_notification("paper-buy:v2:event-1", "hello", now_text))
        self.assertFalse(self.database.enqueue_telegram_notification("paper-buy:v2:event-1", "hello again", now_text))

        claimed = self.database.claim_telegram_notifications(now_text, limit=10)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["attempts"], 1)

        retry_at = (now + timedelta(seconds=30)).isoformat().replace("+00:00", "Z")
        self.database.retry_telegram_notification(claimed[0]["id"], retry_at, "temporary failure")
        self.assertEqual(self.database.telegram_outbox_counts()["pending"], 1)
        self.assertEqual(self.database.claim_telegram_notifications(now_text, limit=10), [])

        claimed_again = self.database.claim_telegram_notifications(retry_at, limit=10)
        self.assertEqual(claimed_again[0]["attempts"], 2)
        self.database.mark_telegram_notification_sent(claimed_again[0]["id"], retry_at, "42")
        self.assertEqual(self.database.telegram_outbox_counts()["sent"], 1)
        self.assertEqual(self.database.telegram_outbox_counts()["pending"], 0)

    def test_synthetic_paper_notifications_are_unique_per_session_and_deduplicated_within_session(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        first_buy = "synthetic-paper-buy:session-a:90001"
        first_sell = "synthetic-paper-sell:session-a:90001"
        second_buy = "synthetic-paper-buy:session-b:90001"
        second_sell = "synthetic-paper-sell:session-b:90001"
        for event_id in (first_buy, first_sell, second_buy, second_sell):
            self.assertTrue(self.database.enqueue_telegram_notification(event_id, event_id, now))
        self.assertFalse(self.database.enqueue_telegram_notification(first_buy, "duplicate", now))
        self.assertFalse(self.database.enqueue_telegram_notification("synthetic-paper-admin:session-a:90001", "not allowed", now))

        claimed = self.database.claim_telegram_notifications(now, limit=10)
        self.assertEqual([item["event_id"] for item in claimed], [first_buy, first_sell, second_buy, second_sell])
        self.assertEqual([item["message"] for item in claimed], [first_buy, first_sell, second_buy, second_sell])

    def test_live_transaction_and_safety_notifications_are_allowlisted(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        allowed = [
            "live-buy:v1:order-1",
            "live-sell:v1:order-2",
            "live-redeem:v1:condition-3",
            "live-error:v1:reconcile-4",
            "live-stop:v1:stop-5",
        ]
        for event_id in allowed:
            self.assertTrue(self.database.enqueue_telegram_notification(event_id, event_id, now))
        self.assertFalse(self.database.enqueue_telegram_notification(
            "live-admin:v1:unsafe", "must not be queued", now,
        ))
        claimed = self.database.claim_telegram_notifications(now, limit=10)
        self.assertEqual([item["event_id"] for item in claimed], allowed)

    def test_restart_recovers_notifications_left_in_sending_state(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.database.enqueue_telegram_notification("paper-buy:v2:event-restart", "resume me", now)
        claimed = self.database.claim_telegram_notifications(now)
        self.assertEqual(claimed[0]["attempts"], 1)
        self.assertEqual(self.database.recover_telegram_outbox(), 1)
        recovered = self.database.claim_telegram_notifications(now)
        self.assertEqual(recovered[0]["attempts"], 2)

    async def test_send_message_uses_configured_chat_and_returns_message_id(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={
                "ok": True,
                "result": {"message_id": 42},
            }, request=request)

        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        message_id = await self.service.send_message("Aloha-Bot test notification")
        self.assertEqual(message_id, "42")
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].url.path.endswith("/sendMessage"))
        self.assertEqual(requests[0].read(), b'{"chat_id":"123456","text":"Aloha-Bot test notification","disable_web_page_preview":true}')

    async def test_send_message_enables_html_parse_mode_for_styled_notifications(self):
        payloads = []

        def handler(request):
            payloads.append(json.loads(request.read()))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 43}}, request=request)

        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        await self.service.send_message("🟢 <b>POZIȚIE DESCHISĂ</b>")
        self.assertEqual(payloads[0]["parse_mode"], "HTML")
        self.assertIn("<b>POZIȚIE DESCHISĂ</b>", payloads[0]["text"])

    async def test_verify_checks_bot_token_and_destination_chat(self):
        methods = []

        def handler(request):
            methods.append(request.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"ok": True, "result": {"id": 1}}, request=request)

        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        await self.service.verify()
        self.assertEqual(methods, ["getMe", "getChat"])

    async def test_rate_limit_retry_after_is_preserved(self):
        def handler(request):
            return httpx.Response(429, json={
                "ok": False,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 17},
            }, request=request)

        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        with self.assertRaises(TelegramRequestError) as raised:
            await self.service.send_message("rate limited")
        self.assertEqual(raised.exception.status_code, 429)
        self.assertEqual(raised.exception.retry_after, 17)


    async def test_worker_verifies_and_delivers_persisted_notification(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.database.enqueue_telegram_notification("paper-sell:v2:worker-event-1", "worker delivery", now)
        calls = []
        sent_payloads = []

        def handler(request):
            method = request.url.path.rsplit("/", 1)[-1]
            calls.append(method)
            if method == "sendMessage":
                sent_payloads.append(json.loads(request.read()))
            result = {"message_id": 88} if method == "sendMessage" else {"id": 1}
            return httpx.Response(200, json={"ok": True, "result": result}, request=request)

        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        worker = asyncio.create_task(self.service.run())
        try:
            deadline = asyncio.get_running_loop().time() + 3
            while asyncio.get_running_loop().time() < deadline:
                if self.database.telegram_outbox_counts()["sent"] == 1:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(self.database.telegram_outbox_counts()["sent"], 1)
            self.assertEqual(calls, ["getMe", "getChat", "sendMessage"])
            self.assertNotIn("Ref:", sent_payloads[0]["text"])
            with self.database.connection() as conn:
                row = conn.execute(
                    "SELECT status FROM service_checks WHERE service='telegram'"
                ).fetchone()
            self.assertEqual(row["status"], "connected")
        finally:
            self.service._stop.set()
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass


    async def test_a_queued_message_leaves_at_once_even_while_commands_are_slow(self):
        sent = asyncio.Event()

        async def request(method, payload=None):
            if method == "getUpdates":
                await asyncio.sleep(30)
            if method == "sendMessage":
                sent.set()
            return {"ok": True, "result": {"message_id": 1}}

        async def command(*_):
            return None

        self.service.command_handler = command
        with patch.object(self.service, "_request", request), \
             patch("backend.app.telegram.IDLE_SECONDS", 30), \
             patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": "123456"}):
            worker = asyncio.create_task(self.service.run())
            try:
                await asyncio.sleep(0.4)  # idle, with a command poll that hangs
                await asyncio.to_thread(self.service.enqueue, "notify-test:v1:websocket:1", "x")
                await asyncio.wait_for(sent.wait(), timeout=1)
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker

    async def test_messages_keep_their_attempts_while_telegram_is_unreachable(self):
        async def request(method, payload=None):
            raise TelegramRequestError("Telegram transport error: ConnectError")

        self.service.enqueue("notify-test:v1:websocket:1", "x")
        with patch.object(self.service, "_request", request):
            worker = asyncio.create_task(self.service.run())
            await asyncio.sleep(0.5)
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker
        self.assertEqual(self.database.telegram_outbox_counts()["pending"], 1)
        with self.database.connection() as conn:
            self.assertEqual(conn.execute("SELECT attempts FROM telegram_outbox").fetchone()[0], 0)

    async def test_poll_commands_dispatches_only_the_authorized_user(self):
        from unittest.mock import AsyncMock
        requests = []
        updates = [
            {"update_id": 100, "message": {"from": {"id": 123456}, "chat": {"id": 123456}, "text": "/paper_status"}},
            {"update_id": 101, "message": {"from": {"id": 999999}, "chat": {"id": 999999}, "text": "/paper_stop"}},
        ]
        def handler(request):
            method = request.url.path.rsplit("/", 1)[-1]
            requests.append(method)
            if method == "getUpdates":
                return httpx.Response(200, json={"ok": True, "result": updates}, request=request)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}}, request=request)
        await self.service.client.aclose()
        self.service.client = self.use_transport(handler)
        command_handler = AsyncMock(return_value="PAPER status: stopped")
        self.service.command_handler = command_handler
        with patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": "123456"}):
            processed = await self.service.poll_commands()
            self.assertTrue(self.service.command_control_ready)
        self.assertEqual(processed, 2)
        command_handler.assert_awaited_once_with("/paper_status", "123456", "123456", 100)
        self.assertEqual(self.database.get_telegram_update_offset(), 102)
        self.assertEqual(requests, ["getUpdates", "sendMessage"])
        with self.database.connection() as conn:
            refused = conn.execute(
                "SELECT detail FROM audit_log WHERE event_type='telegram_command_refused'"
            ).fetchone()
        self.assertIn("unauthorized_user", refused["detail"])

    async def test_poll_commands_is_disabled_without_authorized_user_id(self):
        from unittest.mock import AsyncMock
        command_handler = AsyncMock(return_value="must not run")
        self.service.command_handler = command_handler
        with patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": ""}):
            self.assertEqual(await self.service.poll_commands(), 0)
        self.assertFalse(self.service.command_control_ready)
        command_handler.assert_not_awaited()


    async def test_poll_commands_ignores_non_numeric_authorized_id(self):
        from unittest.mock import AsyncMock
        command_handler = AsyncMock(return_value="must not run")
        self.service.command_handler = command_handler
        with patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": "not-a-number"}):
            self.assertEqual(await self.service.poll_commands(), 0)
        command_handler.assert_not_awaited()


    async def test_paper_command_control_readiness_expires_without_recent_poll(self):
        from unittest.mock import patch
        self.service.command_handler = lambda *args: "unused"
        self.service._command_polling_healthy = True
        with patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": "123456"}), \
             patch("backend.app.telegram.time.monotonic", return_value=100.0):
            self.service._last_command_poll_monotonic = 100.0
            self.assertTrue(self.service.command_control_ready)
        with patch.dict(os.environ, {"TELEGRAM_AUTHORIZED_USER_ID": "123456"}), \
             patch("backend.app.telegram.time.monotonic", return_value=116.0):
            self.assertFalse(self.service.command_control_ready)

    async def test_missing_credentials_do_not_send(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
            self.assertFalse(self.service.configured)
            with self.assertRaisesRegex(TelegramRequestError, "not configured"):
                await self.service.verify()


if __name__ == "__main__":
    unittest.main()
