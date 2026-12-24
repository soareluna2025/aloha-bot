from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from polymarket import ApiKeyCreds

from backend.app.polymarket_deposit_wallet import (
    EXPECTED_WALLET_TYPE,
    PROFILE_WALLET_ADDRESS,
    SIGNER_ADDRESS,
    PolymarketDepositWalletSDK,
    fetch_geoblock_state,
)


CLOB_CREDENTIALS = {
    "apiKey": "test-clob-api-key",
    "secret": "test-clob-secret",
    "passphrase": "test-clob-passphrase",
}


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP request failed")

    def json(self):
        return self.payload


class FakeHttpClient:
    def __init__(self, *, deployed=True, api_keys=None, deployment_error=False, credentials_error=False):
        self.deployed = deployed
        self.api_keys = [CLOB_CREDENTIALS["apiKey"]] if api_keys is None else api_keys
        self.deployment_error = deployment_error
        self.credentials_error = credentials_error
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        if url == "https://polymarket.com/api/geoblock":
            return FakeResponse({"blocked": False, "ip": "198.51.100.10",
                                 "country": "SE", "region": "Stockholm"})
        if url.endswith("/deployed"):
            if self.deployment_error:
                return FakeResponse({}, status_code=503)
            return FakeResponse({"deployed": self.deployed})
        if url.endswith("/auth/api-keys"):
            if self.credentials_error:
                return FakeResponse({}, status_code=503)
            return FakeResponse({"apiKeys": self.api_keys})
        raise AssertionError(f"Unexpected URL: {url}")


class FakeSecureClient:
    def __init__(self, signer=SIGNER_ADDRESS, wallet=PROFILE_WALLET_ADDRESS, wallet_type=EXPECTED_WALLET_TYPE):
        self.signer = signer
        self.wallet = wallet
        self.wallet_type = wallet_type
        self.close = AsyncMock()
        self.get_balance_allowance = AsyncMock(return_value={"balance": "1000000", "allowances": {}})


class FakeSecureClientFactory:
    def __init__(self, client=None):
        self.client = client or FakeSecureClient()
        self.create = AsyncMock(return_value=self.client)


class PolymarketDepositWalletSDKTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.signer_patch = patch(
            "backend.app.polymarket_deposit_wallet.Account.from_key",
            return_value=SimpleNamespace(address=SIGNER_ADDRESS),
        )
        self.signer_patch.start()
        self.deployment_http = FakeHttpClient(deployed=True)
        self.credentials_http = FakeHttpClient()
        self.factory = FakeSecureClientFactory()

    def tearDown(self):
        self.signer_patch.stop()

    async def test_trading_approvals_uses_sdk_onchain_checker(self):
        sdk = object.__new__(PolymarketDepositWalletSDK)
        rpc = SimpleNamespace(eth_call=AsyncMock(return_value="0x01"))
        config = object()
        sdk._client = SimpleNamespace(_ctx=SimpleNamespace(rpc=rpc, environment_config=config), wallet=PROFILE_WALLET_ADDRESS)
        state = SimpleNamespace(model_dump=lambda mode: {"is_fully_approved": True})
        with patch("backend.app.polymarket_deposit_wallet.get_onchain_trading_approvals_state", new=AsyncMock(return_value=state)) as checker:
            result = await sdk.get_trading_approvals_state()
        checker.assert_awaited_once()
        adapter = checker.await_args.args[0]
        self.assertEqual(await adapter.eth_call_batch([("0xabc", "0x123")]), ["0x01"])
        rpc.eth_call.assert_awaited_once_with(to="0xabc", data="0x123", block="latest")
        self.assertEqual(checker.await_args.kwargs, {"wallet": PROFILE_WALLET_ADDRESS, "config": config})
        self.assertEqual(result, {"is_fully_approved": True})

    async def test_trading_approvals_fails_closed_without_rpc_context(self):
        sdk = object.__new__(PolymarketDepositWalletSDK)
        sdk._client = SimpleNamespace(_ctx=SimpleNamespace(rpc=None, environment_config=object()))
        with self.assertRaisesRegex(RuntimeError, "RPC context is unavailable"):
            await sdk.get_trading_approvals_state()

    async def test_closed_only_unknown_response_is_not_coerced_to_false(self):
        sdk = object.__new__(PolymarketDepositWalletSDK)
        sdk._client = SimpleNamespace(
            get_closed_only_mode=AsyncMock(return_value=None),
        )
        with self.assertRaisesRegex(RuntimeError, "not a confirmed boolean"):
            await sdk.get_closed_only_mode()

    async def test_geoblock_uses_server_detected_ip_and_country(self):
        client = FakeHttpClient()
        result = await fetch_geoblock_state(http_client_factory=lambda **kwargs: client)
        self.assertEqual(result, {
            "blocked": False, "ip": "198.51.100.10",
            "country": "SE", "region": "Stockholm",
        })
        self.assertEqual(client.calls[0]["url"], "https://polymarket.com/api/geoblock")

    async def test_geoblock_blocked_status_is_returned_without_overriding(self):
        class BlockedClient(FakeHttpClient):
            async def get(self, url, params=None, headers=None):
                self.calls.append({"url": url, "params": params, "headers": headers})
                return FakeResponse({"blocked": True, "ip": "198.51.100.11",
                                     "country": "DE", "region": ""})
        result = await fetch_geoblock_state(http_client_factory=lambda **kwargs: BlockedClient())
        self.assertTrue(result["blocked"])
        self.assertEqual(result["country"], "DE")

    async def test_geoblock_malformed_response_fails_closed(self):
        class InvalidClient(FakeHttpClient):
            async def get(self, url, params=None, headers=None):
                return FakeResponse({"blocked": "false", "ip": "", "country": "S"})
        with self.assertRaisesRegex(RuntimeError, "boolean blocked"):
            await fetch_geoblock_state(http_client_factory=lambda **kwargs: InvalidClient())

    async def test_deployed_false_blocks_create(self):
        deployment = FakeHttpClient(deployed=False)
        with self.assertRaisesRegex(RuntimeError, "deployment is not confirmed"):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                credentials=CLOB_CREDENTIALS,
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: deployment,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        self.factory.create.assert_not_awaited()
        self.assertEqual(len(deployment.calls), 1)
        self.assertEqual(deployment.calls[0]["params"], {
            "address": PROFILE_WALLET_ADDRESS,
            "type": "WALLET",
        })
        self.assertEqual(self.credentials_http.calls, [])

    async def test_unclear_deployment_response_blocks_create(self):
        deployment = FakeHttpClient()
        deployment.deployed = None
        deployment.get = AsyncMock(return_value=FakeResponse({"status": "unknown"}))
        with self.assertRaisesRegex(RuntimeError, "deployment is not confirmed"):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                credentials=CLOB_CREDENTIALS,
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: deployment,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        self.factory.create.assert_not_awaited()

    async def test_deployment_http_error_blocks_create(self):
        deployment = FakeHttpClient(deployment_error=True)
        with self.assertRaises(RuntimeError):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                credentials=CLOB_CREDENTIALS,
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: deployment,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        self.factory.create.assert_not_awaited()
        self.assertEqual(self.credentials_http.calls, [])

    async def test_inactive_saved_clob_credentials_block_create(self):
        self.credentials_http = FakeHttpClient(api_keys=[])
        with self.assertRaisesRegex(RuntimeError, "not confirmed active"):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                credentials=CLOB_CREDENTIALS,
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: self.deployment_http,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        self.factory.create.assert_not_awaited()

    async def test_sdk_receives_existing_credentials_and_identity_is_verified(self):
        account = await PolymarketDepositWalletSDK.connect(
            owner_private_key="fake-owner-private-key",
            credentials=CLOB_CREDENTIALS,
            client_factory=self.factory,
            deployment_http_client_factory=lambda **kwargs: self.deployment_http,
            credentials_http_client_factory=lambda **kwargs: self.credentials_http,
        )
        self.factory.create.assert_awaited_once()
        kwargs = self.factory.create.await_args.kwargs
        self.assertEqual(kwargs["private_key"], "fake-owner-private-key")
        self.assertEqual(kwargs["wallet"], PROFILE_WALLET_ADDRESS)
        self.assertIsInstance(kwargs["credentials"], ApiKeyCreds)
        self.assertEqual(kwargs["credentials"].key, CLOB_CREDENTIALS["apiKey"])
        self.assertEqual(account.signer_address, SIGNER_ADDRESS)
        self.assertEqual(account.wallet_address, PROFILE_WALLET_ADDRESS)
        self.assertEqual(account.wallet_type, "DEPOSIT_WALLET")
        self.assertFalse(self.factory.client.close.await_count)
        await account.close()
        self.factory.client.close.assert_awaited_once()

    async def test_signer_mismatch_blocks_preflight_and_create(self):
        with patch(
            "backend.app.polymarket_deposit_wallet.Account.from_key",
            return_value=SimpleNamespace(address="0x" + "33" * 20),
        ):
            with self.assertRaisesRegex(RuntimeError, "does not match the configured signer"):
                await PolymarketDepositWalletSDK.connect(
                    owner_private_key="fake-owner-private-key",
                    credentials=CLOB_CREDENTIALS,
                    client_factory=self.factory,
                    deployment_http_client_factory=lambda **kwargs: self.deployment_http,
                    credentials_http_client_factory=lambda **kwargs: self.credentials_http,
                )
        self.factory.create.assert_not_awaited()
        self.assertEqual(self.deployment_http.calls, [])

    async def test_wrong_wallet_address_blocks_preflight_and_create(self):
        with self.assertRaisesRegex(RuntimeError, "does not match the configured Deposit Wallet"):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                wallet_address="0x" + "44" * 20,
                credentials=CLOB_CREDENTIALS,
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: self.deployment_http,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        self.factory.create.assert_not_awaited()
        self.assertEqual(self.deployment_http.calls, [])

    async def test_wallet_type_mismatch_closes_sdk_client(self):
        client = FakeSecureClient(wallet_type="POLY_PROXY")
        factory = FakeSecureClientFactory(client)
        with self.assertRaisesRegex(RuntimeError, "SDK identity does not match"):
            await PolymarketDepositWalletSDK.connect(
                owner_private_key="fake-owner-private-key",
                credentials=CLOB_CREDENTIALS,
                client_factory=factory,
                deployment_http_client_factory=lambda **kwargs: self.deployment_http,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        client.close.assert_awaited_once()

    async def test_server_factory_reads_only_systemd_owner_credential(self):
        with (
            patch("backend.app.polymarket_deposit_wallet.read_credential", return_value="fake-owner-private-key") as read_key,
            patch("backend.app.polymarket_deposit_wallet.load_credentials", return_value=CLOB_CREDENTIALS),
        ):
            account = await PolymarketDepositWalletSDK.connect_from_server_credentials(
                client_factory=self.factory,
                deployment_http_client_factory=lambda **kwargs: self.deployment_http,
                credentials_http_client_factory=lambda **kwargs: self.credentials_http,
            )
        read_key.assert_called_once_with("polymarket-owner-private-key")
        self.assertEqual(account.wallet_type, "DEPOSIT_WALLET")


if __name__ == "__main__":
    unittest.main()
