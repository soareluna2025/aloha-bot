from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from fastapi.websockets import WebSocketDisconnect

TEST_HOME = tempfile.TemporaryDirectory()
os.environ.setdefault("ALOHABOT_DB_PATH", os.path.join(TEST_HOME.name, "api-security.sqlite3"))

from backend.app.main import app


API_TOKEN = "test-api-token-never-use-in-production"
AUTH_HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}


class DashboardApiSecurityTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.environment = patch.dict(os.environ, {"ALOHABOT_API_TOKEN": API_TOKEN})
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.client_context.__exit__(None, None, None)

    def test_missing_server_token_fails_closed_with_503(self):
        with patch.dict(os.environ, {"ALOHABOT_API_TOKEN": ""}):
            response = self.client.get("/api/v1/dashboard")
        self.assertEqual(response.status_code, 503)

    def test_dashboard_requires_bearer_token(self):
        response = self.client.get("/api/v1/dashboard")
        self.assertEqual(response.status_code, 401)

    def test_dashboard_accepts_valid_bearer_token(self):
        response = self.client.get("/api/v1/dashboard", headers=AUTH_HEADERS)
        self.assertEqual(response.status_code, 200, response.text)

    def test_all_requested_http_routes_reject_missing_authentication(self):
        requests = (
            ("put", "/api/v1/bot/settings", {"json": {"max_buy_price_cents": 85}}),
            ("post", "/api/v1/bot/start", {}),
            ("post", "/api/v1/bot/stop", {}),
            ("post", "/api/v1/polymarket/matches/security-test/refresh", {}),
            ("get", "/api/v1/polymarket/account/status", {}),
            ("post", "/api/v1/polymarket/account/auth-challenge", {}),
            ("post", "/api/v1/polymarket/account/authorize", {"json": {}}),
        )
        for method, path, kwargs in requests:
            with self.subTest(method=method, path=path):
                response = getattr(self.client, method)(path, **kwargs)
                self.assertEqual(response.status_code, 401, response.text)

    def test_authenticated_routes_pass_authentication_gate(self):
        response = self.client.put(
            "/api/v1/bot/settings",
            json={"max_buy_price_cents": 85},
            headers=AUTH_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)

        response = self.client.get("/api/v1/polymarket/account/status", headers=AUTH_HEADERS)
        self.assertEqual(response.status_code, 200, response.text)

        for method, path in (
            ("post", "/api/v1/bot/start"),
            ("post", "/api/v1/bot/stop"),
            ("post", "/api/v1/polymarket/matches/security-test/refresh"),
            ("post", "/api/v1/polymarket/account/auth-challenge"),
            ("post", "/api/v1/polymarket/account/authorize"),
        ):
            with self.subTest(method=method, path=path):
                kwargs = {"headers": AUTH_HEADERS}
                if path.endswith("/authorize"):
                    kwargs["json"] = {}
                response = getattr(self.client, method)(path, **kwargs)
                self.assertNotEqual(response.status_code, 401, response.text)

    def test_websocket_requires_first_message_authentication(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws/dashboard") as websocket:
                websocket.send_json({"type": "authenticate", "token": "wrong-token"})
                websocket.receive_json()

    def test_websocket_sends_no_snapshot_until_valid_token_is_supplied(self):
        with self.client.websocket_connect("/ws/dashboard") as websocket:
            websocket.send_json({"type": "authenticate", "token": API_TOKEN})
            payload = websocket.receive_json()
            self.assertEqual(payload["type"], "dashboard")
            self.assertIn("data", payload)

    def test_websocket_fails_closed_when_server_token_is_missing(self):
        with patch.dict(os.environ, {"ALOHABOT_API_TOKEN": ""}):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect("/ws/dashboard") as websocket:
                    websocket.receive_json()


if __name__ == "__main__":
    unittest.main()
