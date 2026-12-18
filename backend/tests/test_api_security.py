from __future__ import annotations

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

    def test_all_requested_http_routes_reject_missing_authentication(self):
        requests = (
            ("put", "/api/v1/bot/settings", {"json": {"max_buy_price_cents": 85}}),
            ("post", "/api/v1/bot/start", {}),
            ("post", "/api/v1/bot/stop", {}),
            ("post", "/api/v1/polymarket/matches/security-test/refresh", {}),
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
                "max_buy_price_cents_exact": "85.12",
                "min_sell_price_cents_exact": "99.12",
            },
            headers=AUTH_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["max_buy_price_cents_exact"], "85.12")
        self.assertEqual(response.json()["min_sell_price_cents_exact"], "99.12")
        saved = self.client.get("/api/v1/bot/settings", headers=AUTH_HEADERS)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["max_buy_price_cents_x100"], 8512)
        self.assertEqual(saved.json()["min_sell_price_cents_x100"], 9912)

    def test_precise_price_endpoint_rejects_out_of_range_or_more_than_two_decimals(self):
        for payload in (
            {"max_buy_price_cents_exact": "95.01"},
            {"max_buy_price_cents_exact": "85.123"},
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

        base = {"connectivity": {"aloha_api": {}}}
        bot = {"state": "stopped", "can_start": True, "can_stop": False}
        account = {"safety": {"real_order_execution_enabled": False}}
        with (
            patch.object(main_module.DB, "dashboard", return_value=base),
            patch.object(main_module.POLYMARKET_ACCOUNT_SYNC, "snapshot", return_value={}),
            patch.object(main_module, "polymarket_account_status", return_value=account),
            patch.object(main_module, "bot_dashboard_status", return_value=bot),
            patch.object(main_module.PAPER, "status", return_value={}),
            patch.object(main_module.POLYMARKET.store, "all", return_value={}),
            patch.object(main_module, "SYNTHETIC_PAPER_ENABLED", False),
            patch.object(main_module, "LIVE_START_IN_PROGRESS", True),
        ):
            snapshot = main_module.dashboard_snapshot()

        self.assertEqual(snapshot["bot"]["state"], "starting")
        self.assertFalse(snapshot["bot"]["can_start"])
        self.assertTrue(snapshot["bot"]["can_stop"])
        self.assertTrue(snapshot["bot"]["start_in_progress"])

    def test_dashboard_snapshot_reuses_preloaded_market_rows(self):
        from backend.app import main as main_module

        cached = {"status": "ambiguous", "source_match_id": "cached-match"}
        base = {"connectivity": {"aloha_api": {}}}
        account = {"safety": {"real_order_execution_enabled": False}}
        with (
            patch.object(main_module.DB, "dashboard", return_value=base),
            patch.object(main_module.POLYMARKET_ACCOUNT_SYNC, "snapshot", return_value={}),
            patch.object(main_module, "polymarket_account_status", return_value=account),
            patch.object(main_module, "bot_dashboard_status", return_value={}),
            patch.object(main_module.PAPER, "status", return_value={}),
            patch.object(main_module.POLYMARKET.store, "all", return_value={"cached-match": cached}),
            patch.object(main_module.POLYMARKET, "get_match_state", return_value={"source_match_id": "cached-match"}) as get_state,
            patch.object(main_module, "SYNTHETIC_PAPER_ENABLED", False),
        ):
            snapshot = main_module.dashboard_snapshot()

        self.assertEqual(snapshot["polymarket"]["markets"], [{"source_match_id": "cached-match"}])
        get_state.assert_called_once_with("cached-match", cached_state=cached)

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

    async def test_stop_cancels_start_while_read_only_preflight_is_in_progress(self):
        from backend.app import main as main_module

        main_module.DB.initialize()
        with main_module.DB.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='stopped' WHERE id=1")

        preflight_started = asyncio.Event()
        release_preflight = asyncio.Event()

        async def delayed_preflight():
            preflight_started.set()
            await release_preflight.wait()
            return {"server_ip": "192.0.2.10", "available_usdc": "1"}

        with (
            patch.object(main_module.POLYMARKET_ACCOUNT_SYNC, "snapshot", return_value={}),
            patch.object(main_module, "polymarket_account_status", return_value={}),
            patch.object(main_module, "polymarket_account_readiness", return_value=(True, [])),
            patch.object(main_module.LIVE_ENGINE, "sync_before_start", new=AsyncMock(return_value={"orders_reconciled": 0, "manual_positions_adopted": 0, "open_orders": 0})),
            patch.object(main_module.LIVE_ENGINE, "preflight", new=delayed_preflight),
            patch.object(main_module.LIVE_ENGINE, "notify_start") as notify_start,
            patch.object(main_module, "dashboard_snapshot", return_value={}),
            patch.object(main_module.sockets, "broadcast", new_callable=AsyncMock),
            patch.object(main_module.DB, "maybe_enqueue_live_queue_low_notification"),
        ):
            start_task = asyncio.create_task(main_module.start_bot())
            await asyncio.wait_for(preflight_started.wait(), timeout=1.0)

            stop_result = await main_module.stop_bot()
            self.assertEqual(stop_result["state"], "stopped")
            self.assertIn("anulat", stop_result["message"].casefold())

            release_preflight.set()
            with self.assertRaises(HTTPException) as raised:
                await asyncio.wait_for(start_task, timeout=1.0)

            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(raised.exception.detail["code"], "start_cancelled_by_stop")
            notify_start.assert_not_called()

        with main_module.DB.connection() as conn:
            row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        self.assertEqual(row["state"], "stopped")


if __name__ == "__main__":
    unittest.main()
