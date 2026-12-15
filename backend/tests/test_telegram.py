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

    def test_restart_recovers_notifications_left_in_sending_state(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.database.enqueue_telegram_notification("paper-sell:v2:event-restart", "resume me", now)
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


class TelegramTransactionOnlyPolicyTests(unittest.TestCase):
    def test_only_versioned_paper_buy_and_sell_events_can_be_enqueued(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "policy.sqlite3")
            database.initialize()
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            self.assertTrue(database.enqueue_telegram_notification("paper-buy:v2:fixture", "BUY", now))
            self.assertTrue(database.enqueue_telegram_notification("paper-sell:v2:fixture", "SELL", now))
            self.assertFalse(database.enqueue_telegram_notification("paper-start:1", "START", now))
            self.assertFalse(database.enqueue_telegram_notification("service:telegram:offline", "OFFLINE", now))
            self.assertFalse(database.enqueue_telegram_notification("market:associated:1", "MARKET", now))
            claimed = database.claim_telegram_notifications(now)
            self.assertEqual(
                [item["event_id"] for item in claimed],
                ["paper-buy:v2:fixture", "paper-sell:v2:fixture"],
            )

    def test_legacy_pending_messages_are_suppressed_before_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "legacy.sqlite3")
            database.initialize()
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            with database.connection() as conn:
                conn.execute(
                    """INSERT INTO telegram_outbox
                       (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                       VALUES('old-network-alert','offline','pending',0,?,?)""",
                    (now, now),
                )
            self.assertEqual(database.claim_telegram_notifications(now), [])
            with database.connection() as conn:
                row = conn.execute(
                    "SELECT status,last_error FROM telegram_outbox WHERE event_id='old-network-alert'"
                ).fetchone()
            self.assertEqual(row["status"], "failed")
            self.assertIn("suppressed_by_transaction_only", row["last_error"])


if __name__ == "__main__":
    unittest.main()
