from __future__ import annotations

import base64
import hashlib
import hmac
import unittest
from unittest.mock import patch

from backend.app import polymarket_private_auth as auth


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            request = httpx.Request("GET", "https://clob.polymarket.com/test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError("request failed", request=request, response=response)


class PrivateSyncClient:
    instances = []

    def __init__(self, timeout=None):
        self.calls = []
        self.__class__.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append((url, params, headers))
        if url.endswith("/balance-allowance"):
            return FakeResponse({"balance": "25000000", "allowances": {"exchange": "100000000"}})
        if url.endswith("/data/orders") and params["next_cursor"] == "MA==":
            return FakeResponse({
                "data": [
                    {"side": "BUY", "price": "0.5", "original_size": "10", "size_matched": "4"},
                    {"side": "SELL", "price": "0.7", "original_size": "9", "size_matched": "0"},
                ],
                "next_cursor": "page-2",
            })
        if url.endswith("/data/orders"):
            return FakeResponse({
                "data": [{"side": "BUY", "price": "0.8", "original_size": "2", "size_matched": "0"}],
                "next_cursor": "LTE=",
            })
        if url.endswith("/data/trades"):
            return FakeResponse({"data": [{"side": "BUY", "price": "0.5"}], "next_cursor": "LTE="})
        raise AssertionError(url)


class PolymarketPrivateAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        PrivateSyncClient.instances.clear()
        auth.PRIVATE_ACCOUNT_SNAPSHOT.clear()
        auth.PRIVATE_ACCOUNT_SNAPSHOT.update({
            "status": "not_synced", "balance": None, "open_orders": None,
            "trades": None, "checked_at_utc": None,
        })

    def tearDown(self):
        auth._challenges.clear()
        auth.PRIVATE_ACCOUNT_SNAPSHOT.clear()
        auth.PRIVATE_ACCOUNT_SNAPSHOT.update({
            "status": "not_synced", "balance": None, "open_orders": None,
            "trades": None, "checked_at_utc": None,
        })

    def test_l2_signature_matches_hmac_sha256_contract(self):
        secret_bytes = b"polymarket-test-secret"
        secret = base64.urlsafe_b64encode(secret_bytes).decode().rstrip("=")
        timestamp, method, path = "1700000000", "GET", "/data/orders"
        expected = base64.urlsafe_b64encode(
            hmac.new(secret_bytes, f"{timestamp}{method}{path}".encode(), hashlib.sha256).digest()
        ).decode()
        self.assertEqual(auth._l2_signature(secret, timestamp, method, path), expected)

    def test_challenge_is_eip712_and_one_time(self):
        with patch.object(auth, "encryption_ready", return_value=True), patch.object(auth.time, "time", return_value=1700000000):
            challenge = auth.create_challenge()
        typed = challenge["typed_data"]
        self.assertEqual(typed["domain"]["chainId"], 137)
        self.assertEqual(typed["primaryType"], "ClobAuth")
        self.assertEqual(typed["message"]["address"], auth.SIGNER_ADDRESS)
        self.assertEqual(typed["message"]["timestamp"], "1700000000")
        self.assertEqual(challenge["expires_in_seconds"], 300)
        self.assertIn(challenge["challenge_id"], auth._challenges)

    async def test_private_sync_paginates_and_reconciles_remaining_buy_collateral(self):
        with patch.object(auth, "load_credentials", return_value={
            "apiKey": "api-key", "secret": "c2VjcmV0", "passphrase": "pass"
        }), patch.object(auth.httpx, "AsyncClient", PrivateSyncClient):
            snapshot = await auth.sync_private_account()

        self.assertEqual(snapshot["status"], "connected")
        self.assertEqual(len(snapshot["open_orders"]), 3)
        self.assertEqual(len(snapshot["trades"]), 1)
        self.assertEqual(snapshot["reserved_usdc"], "4.6")
        self.assertEqual(snapshot["available_usdc"], "20.4")
        self.assertEqual(snapshot["balance"]["balance"], "25000000")
        balance_calls = [call for call in PrivateSyncClient.instances[-1].calls if call[0].endswith("/balance-allowance")]
        self.assertEqual(balance_calls[0][1], {"asset_type": "COLLATERAL", "signature_type": 3})

    def test_reserved_collateral_refuses_incomplete_or_invalid_order_data(self):
        self.assertIsNone(auth._reserved_buy_collateral([
            {"side": "BUY", "price": "0.5"}
        ]))
        self.assertIsNone(auth._reserved_buy_collateral([
            {"side": "BUY", "price": "not-a-price", "original_size": "10", "size_matched": "0"}
        ]))
        self.assertEqual(auth._reserved_buy_collateral([
            {"side": "SELL", "price": "0.5", "original_size": "10", "size_matched": "0"}
        ]), 0)

    async def test_l1_authorization_verifies_signer_then_stores_only_api_credentials(self):
        challenge_id = "single-use-challenge"
        typed_data = {
            "domain": {"name": "ClobAuthDomain", "version": "1", "chainId": 137},
            "types": {"ClobAuth": []},
            "primaryType": "ClobAuth",
            "message": {"address": auth.SIGNER_ADDRESS, "timestamp": "1700000000", "nonce": 0},
        }
        auth._challenges[challenge_id] = {"typed_data": typed_data, "created_at": 1700000000}

        class AuthClient:
            def __init__(self, timeout=None):
                self.posts = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def post(self, url, headers=None):
                self.posts += 1
                return FakeResponse({}, status_code=400)

            async def get(self, url, headers=None):
                return FakeResponse({
                    "apiKey": "key-id", "secret": "encoded-secret", "passphrase": "phrase"
                })

        with patch.object(auth, "encode_typed_data", return_value="signable"), \
             patch.object(auth.Account, "recover_message", return_value=auth.SIGNER_ADDRESS), \
             patch.object(auth.httpx, "AsyncClient", AuthClient), \
             patch.object(auth.time, "time", return_value=1700000000), \
             patch.object(auth, "save_credentials") as save:
            result = await auth.authorize("0xsignature", challenge_id)

        self.assertTrue(result["authenticated"])
        self.assertEqual(result["signer_address"], auth.SIGNER_ADDRESS)
        save.assert_called_once_with({
            "apiKey": "key-id", "secret": "encoded-secret", "passphrase": "phrase"
        })
        self.assertNotIn(challenge_id, auth._challenges)


if __name__ == "__main__":
    unittest.main()
