from __future__ import annotations

import copy
import asyncio
import hashlib
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from fastapi.websockets import WebSocketDisconnect
from fastapi import HTTPException

TEST_HOME = tempfile.TemporaryDirectory()
os.environ.setdefault("ALOHABOT_DB_PATH", os.path.join(TEST_HOME.name, "api-security.sqlite3"))

from backend.app.login_guard import CLIENT_ATTEMPTS, LoginGuard
from backend.app.main import app


API_TOKEN = "test-api-token-never-use-in-production"
AUTH_HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}


class DashboardApiSecurityTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app, base_url="https://testserver")
        self.client = self.client_context.__enter__()
        self.environment = patch.dict(os.environ, {"ALOHABOT_API_TOKEN": API_TOKEN})
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.client_context.__exit__(None, None, None)

    def test_dashboard_password_login_sets_http_compatible_persistent_cookie(self):
        password = "test-dashboard-password"
        salt = b"dashboard-http-cookie-test"
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        encoded_hash = "pbkdf2_sha256$200000$" + salt.hex() + "$" + digest.hex()
        with patch.dict(os.environ, {
            "ALOHABOT_DASHBOARD_PASSWORD_HASH": encoded_hash,
            "ALOHABOT_API_TOKEN": API_TOKEN,
        }):
            response = self.client.post("/api/v1/auth/login", json={"password": password})
        self.assertEqual(response.status_code, 200, response.text)
        cookie = response.headers.get("set-cookie", "")
        self.assertIn("aloha_dashboard_session=", cookie)
        self.assertNotIn("__Host-", cookie)
        self.assertNotIn("secure", cookie.casefold())
        self.assertIn("httponly", cookie.casefold())
        self.assertIn("samesite=strict", cookie.casefold())
        self.assertIn("max-age=2592000", cookie.casefold())

    def test_repeated_wrong_passwords_are_refused_before_the_hash(self):
        with (
            patch("backend.app.main.LOGIN_GUARD", LoginGuard()),
            patch("backend.app.main.dashboard_password_is_valid", return_value=False) as check,
        ):
            codes = [self.client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code
                     for _ in range(CLIENT_ATTEMPTS)]
            refused = self.client.post("/api/v1/auth/login", json={"password": "wrong"})
        self.assertEqual(codes, [401] * CLIENT_ATTEMPTS)
        self.assertEqual(refused.status_code, 429, refused.text)
        self.assertGreater(int(refused.headers["retry-after"]), 0)
        self.assertEqual(check.call_count, CLIENT_ATTEMPTS)

    def test_dashboard_cookie_authenticates_dashboard_settings_and_websocket(self):
        password = "test-dashboard-cookie-flow"
        salt = b"dashboard-cookie-flow"
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        encoded_hash = "pbkdf2_sha256$200000$" + salt.hex() + "$" + digest.hex()
        with patch.dict(os.environ, {
            "ALOHABOT_DASHBOARD_PASSWORD_HASH": encoded_hash,
            "ALOHABOT_API_TOKEN": "",
        }):
            login = self.client.post("/api/v1/auth/login", json={"password": password})
            self.assertEqual(login.status_code, 200, login.text)
            dashboard = self.client.get("/api/v1/dashboard")
            self.assertEqual(dashboard.status_code, 200, dashboard.text)
            settings = self.client.get("/api/v1/bot/settings")
            self.assertEqual(settings.status_code, 200, settings.text)
            with self.client.websocket_connect("/ws/dashboard") as websocket:
                snapshot = websocket.receive_json()
                self.assertEqual(snapshot["type"], "dashboard")
                self.assertIn("data", snapshot)

    def test_dashboard_session_database_errors_return_503_not_401(self):
        self.client.cookies.set("aloha_dashboard_session", "s" * 48)
        with (
            patch.dict(os.environ, {"ALOHABOT_API_TOKEN": API_TOKEN}),
            patch("backend.app.api_auth._connect_session_db", side_effect=sqlite3.OperationalError("database is locked")),
        ):
            response = self.client.get("/api/v1/dashboard")
        self.assertEqual(response.status_code, 503, response.text)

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

    def test_dashboard_page_script_and_data_are_compressed(self):
        for path in ("/", "/assets/js/app.js", "/api/v1/dashboard"):
            with self.subTest(path=path):
                plain = self.client.get(path, headers={**AUTH_HEADERS, "Accept-Encoding": "identity"})
                packed = self.client.get(path, headers={**AUTH_HEADERS, "Accept-Encoding": "gzip"})
                self.assertEqual((plain.status_code, packed.status_code), (200, 200))
                self.assertNotIn("content-encoding", plain.headers)
                self.assertEqual(packed.headers.get("content-encoding"), "gzip")
                if path != "/api/v1/dashboard":
                    self.assertEqual(packed.content, plain.content)

    def test_all_requested_http_routes_reject_missing_authentication(self):
        requests = (
            ("put", "/api/v1/bot/settings", {"json": {"buy_steps": [80, 84, 88, 92, 94, 96]}}),
            ("post", "/api/v1/bot/start", {}),
            ("post", "/api/v1/bot/stop", {}),
            ("get", "/api/v1/polymarket/account/status", {}),
            ("get", "/api/v1/polymarket/account/sdk-identity", {}),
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
            json={"buy_steps": [80, 84, 88, 92, 94, 96]},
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
            ("get", "/api/v1/polymarket/account/sdk-identity"),
            ("post", "/api/v1/polymarket/account/authorize"),
        ):
            with self.subTest(method=method, path=path):
                kwargs = {"headers": AUTH_HEADERS}
                if path.endswith("/authorize"):
                    kwargs["json"] = {}
                response = getattr(self.client, method)(path, **kwargs)
                self.assertNotEqual(response.status_code, 401, response.text)

    def test_precise_buy_and_sell_prices_are_validated_and_persisted(self):
        response = self.client.put(
            "/api/v1/bot/settings",
            json={
                "buy_steps": ["80", "84", "85.12", "92", "94", "96"],
                "min_sell_price_cents_exact": "99.12",
            },
            headers=AUTH_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["buy_steps_x100"][2], 8512)
        self.assertEqual(response.json()["min_sell_price_cents_exact"], "99.12")
        saved = self.client.get("/api/v1/bot/settings", headers=AUTH_HEADERS)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["buy_steps_x100"], [8000, 8400, 8512, 9200, 9400, 9600])
        self.assertEqual(saved.json()["min_sell_price_cents_x100"], 9912)

    def test_precise_price_endpoint_rejects_out_of_range_or_more_than_two_decimals(self):
        for payload in (
            {"buy_steps": [80, 84, 88, 92, 94, "98.01"]},
            {"buy_steps": [80, 84, "85.123", 92, 94, 96]},
            {"min_sell_price_cents_exact": "79.99"},
            {"min_sell_price_cents_exact": "99.999"},
        ):
            with self.subTest(payload=payload):
                response = self.client.put(
                    "/api/v1/bot/settings", json=payload, headers=AUTH_HEADERS,
                )
                self.assertEqual(response.status_code, 422, response.text)

    def test_sdk_identity_route_returns_only_verified_read_only_identity(self):
        fake_sdk = SimpleNamespace(
            signer_address="0xC9a322421D9107986A6Da226214D4e541ED9741C",
            wallet_address="0xe3de7d713fac453f61ff4cd6a82292d17ff33aca",
            wallet_type="DEPOSIT_WALLET",
            get_collateral_balance_allowance=AsyncMock(return_value={"balance": "123"}),
            close=AsyncMock(),
        )
        with patch(
            "backend.app.polymarket_deposit_wallet.PolymarketDepositWalletSDK.connect_from_server_credentials",
            new_callable=AsyncMock,
            return_value=fake_sdk,
        ) as connect:
            response = self.client.get("/api/v1/polymarket/account/sdk-identity", headers=AUTH_HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["signer_address"], fake_sdk.signer_address)
        self.assertEqual(response.json()["wallet_address"], fake_sdk.wallet_address)
        self.assertEqual(response.json()["wallet_type"], "DEPOSIT_WALLET")
        self.assertTrue(response.json()["read_only"])
        connect.assert_awaited_once()
        fake_sdk.get_collateral_balance_allowance.assert_awaited_once()
        fake_sdk.close.assert_awaited_once()

    def test_dashboard_exposes_stop_while_live_start_preflight_is_running(self):
        from backend.app import main as main_module

        # Fresh objects per call, like the real ones: the app also builds snapshots in the background.
        base = {"connectivity": {"aloha_api": {}}, "bot_settings": {"min_sell_price_cents_x100": 9900}}
        bot = {"state": "stopped", "can_start": True, "can_stop": False}
        account = {"safety": {"real_order_execution_enabled": False}}
        with (
            patch.object(main_module.DB, "dashboard", side_effect=lambda: copy.deepcopy(base)),
            patch.object(main_module, "polymarket_account_status", return_value=account),
            patch.object(main_module, "bot_dashboard_status", side_effect=lambda *_, **__: dict(bot)),
            patch.object(main_module.PAPER, "status", return_value={}),
            patch.object(main_module, "SYNTHETIC_PAPER_ENABLED", False),
            patch.object(main_module, "LIVE_START_IN_PROGRESS", True),
        ):
            snapshot = main_module.dashboard_snapshot()

        self.assertEqual(snapshot["bot"]["state"], "starting")
        self.assertFalse(snapshot["bot"]["can_start"])
        self.assertTrue(snapshot["bot"]["can_stop"])
        self.assertTrue(snapshot["bot"]["start_in_progress"])

    def test_dashboard_snapshot_excludes_public_market_projection(self):
        from backend.app import main as main_module

        base = {"connectivity": {"aloha_api": {}}, "bot_settings": {"min_sell_price_cents_x100": 9900}}
        account = {"safety": {"real_order_execution_enabled": False}}
        with (
            patch.object(main_module.DB, "dashboard", side_effect=lambda: copy.deepcopy(base)),
            patch.object(main_module, "polymarket_account_status", return_value=account),
            patch.object(main_module, "bot_dashboard_status", return_value={}),
            patch.object(main_module.PAPER, "status", return_value={}),
            patch.object(main_module, "SYNTHETIC_PAPER_ENABLED", False),
        ):
            snapshot = main_module.dashboard_snapshot()

        self.assertIn("polymarket_account", snapshot)
        self.assertNotIn("polymarket", snapshot)


    def test_public_market_data_routes_are_not_registered(self):
        requests = (
            ("get", "/api/v1/polymarket/status"),
            ("get", "/api/v1/polymarket/matches/fixture-1"),
            ("get", "/api/v1/polymarket/matches/fixture-1/history"),
            ("post", "/api/v1/polymarket/matches/fixture-1/refresh"),
        )
        for method, path in requests:
            with self.subTest(method=method, path=path):
                response = getattr(self.client, method)(path)
                self.assertEqual(response.status_code, 404, response.text)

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


class LiveStartStopRaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_broadcast_coalesces_bursts_and_rate_limits_snapshots(self):
        from backend.app import main as main_module

        sockets = main_module.DashboardSockets()
        sockets.BROADCAST_INTERVAL_SECONDS = 0.05
        with (
            patch.object(main_module, "dashboard_snapshot", return_value={"ok": True}) as snapshot,
            patch.object(sockets, "broadcast", new_callable=AsyncMock) as broadcast,
        ):
            await sockets.start()
            for _ in range(20):
                await sockets.request_dashboard_update()
            for _ in range(100):
                if broadcast.await_count:
                    break
                await asyncio.sleep(0.001)
            self.assertEqual(broadcast.await_count, 1)
            for _ in range(20):
                await sockets.request_dashboard_update()
            await asyncio.sleep(0.12)
            await sockets.stop()

        self.assertEqual(snapshot.call_count, 2)
        self.assertEqual(broadcast.await_count, 2)

    async def test_live_start_runs_the_checked_start_and_clears_the_in_progress_flag(self):
        from unittest.mock import AsyncMock

        from backend.app import main as main_module

        impl = AsyncMock(return_value={"state": "running"})
        with (
            patch.object(main_module, "_start_bot_impl", impl),
            patch.object(main_module.sockets, "request_dashboard_update", AsyncMock()),
        ):
            result = await main_module.start_bot()

        self.assertEqual(result, {"state": "running"})
        impl.assert_awaited_once()
        self.assertFalse(main_module.LIVE_START_IN_PROGRESS)
        self.assertFalse(main_module.LIVE_START_CANCEL_REQUESTED)

    async def test_live_start_refusal_is_returned_and_clears_the_in_progress_flag(self):
        from unittest.mock import AsyncMock

        from backend.app import main as main_module

        refusal = HTTPException(status_code=409, detail={"code": "polymarket_account_not_ready"})
        with (
            patch.object(main_module, "_start_bot_impl", AsyncMock(side_effect=refusal)),
            patch.object(main_module.sockets, "request_dashboard_update", AsyncMock()),
        ):
            with self.assertRaises(HTTPException) as raised:
                await main_module.start_bot()

        self.assertEqual(raised.exception.status_code, 409)
        self.assertFalse(main_module.LIVE_START_IN_PROGRESS)

    async def test_second_live_start_while_one_is_in_progress_is_refused(self):
        from backend.app import main as main_module

        with patch.object(main_module, "LIVE_START_IN_PROGRESS", True):
            with self.assertRaises(HTTPException) as raised:
                await main_module.start_bot()

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "live_start_in_progress")

    def test_live_engine_execution_follows_the_environment_switch(self):
        from backend.app import main as main_module
        from backend.app.polymarket_account import _real_order_execution_configured

        # Turned on with the owner's approval; ALOHABOT_REAL_ORDER_EXECUTION_ENABLED=0 turns it off.
        self.assertEqual(
            main_module.LIVE_ENGINE.execution_enabled, _real_order_execution_configured())


if __name__ == "__main__":
    unittest.main()
