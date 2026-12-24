"""Notification routes: authentication, saving, test messages and the dashboard block."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.db import Database

TOKEN = "notifications-test-token"
HEADERS = {"Authorization": "Bearer " + TOKEN}


class NotificationApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "api.sqlite3")
        self.db.initialize()
        for item in (
            patch.object(main, "DB", self.db), patch.object(main.TELEGRAM, "database", self.db),
            patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}),
            patch("backend.app.api_auth.configured_api_token", return_value=TOKEN),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.client = TestClient(main.app)

    def events(self):
        with self.db.connection() as conn:
            return [row["event_id"] for row in conn.execute("SELECT event_id FROM telegram_outbox")]

    def test_both_routes_need_authentication(self):
        for method, path, body in (("put", "/api/v1/notifications", {"settings": {"master": False}}),
                                   ("post", "/api/v1/notifications/test", {"option": "websocket"})):
            self.assertEqual(getattr(self.client, method)(path, json=body).status_code, 401)
        self.assertTrue(self.db.get_notification_settings()["master"])
        self.assertEqual(self.events(), [])

    def test_a_change_is_saved_and_invalid_ones_are_refused(self):
        response = self.client.put("/api/v1/notifications", json={"settings": {"websocket": False}}, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["settings"]["websocket"])
        self.assertFalse(self.db.get_notification_settings()["websocket"])
        for body in ({"settings": {"other": True}}, {"settings": {"websocket": "no"}}, {}):
            self.assertEqual(self.client.put("/api/v1/notifications", json=body, headers=HEADERS).status_code, 422)

    def test_a_test_message_is_queued_for_a_known_option_only(self):
        self.assertEqual(self.client.post("/api/v1/notifications/test", json={"option": "x"}, headers=HEADERS).status_code, 422)
        response = self.client.post("/api/v1/notifications/test", json={"option": "buy_filled"}, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(self.events()), 1)
        self.assertTrue(self.events()[0].startswith("notify-test:v1:buy_filled:"))

    def test_the_dashboard_carries_the_settings_and_the_watchdog_state(self):
        with patch.object(main.HEALTH_MONITOR, "watchdog_path", Path(self.tmp.name) / "none.json"):
            block = main.dashboard_snapshot()["notifications"]
        self.assertEqual(len(block["settings"]), 22)
        self.assertEqual(block["watchdog"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
