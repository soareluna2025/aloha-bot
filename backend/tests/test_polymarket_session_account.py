from __future__ import annotations

import unittest
from unittest.mock import patch

from eth_account import Account

from backend.app.polymarket_session_account import PolymarketSessionAccountSDK


class FakeSecureClient:
    def __init__(self, signer: str, wallet: str, wallet_type: str = "DEPOSIT_WALLET"):
        self.signer = signer
        self.wallet = wallet
        self.wallet_type = wallet_type
        self.closed = False
        self.calls = []

    async def close(self):
        self.closed = True

    async def get_balance_allowance(self, **kwargs):
        self.calls.append(("balance", kwargs))
        return {"balance": 0, "allowances": {}}

    def list_positions(self, **kwargs):
        self.calls.append(("positions", kwargs))
        return "positions-paginator"

    def list_wallet_open_orders(self, **kwargs):
        self.calls.append(("wallet-orders", kwargs))
        return "wallet-orders-paginator"

    def list_activity(self, **kwargs):
        self.calls.append(("activity", kwargs))
        return "activity-paginator"

    def list_trades(self, **kwargs):
        self.calls.append(("wallet-trades", kwargs))
        return "wallet-trades-paginator"

    def list_account_trades(self, **kwargs):
        self.calls.append(("trades", kwargs))
        return "trades-paginator"


class FakeFactory:
    def __init__(self, client):
        self.client = client
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.client


class PolymarketSessionAccountSDKTests(unittest.IsolatedAsyncioTestCase):
    async def test_connects_with_session_key_and_explicit_deposit_wallet(self):
        session_key = "0x" + "11" * 32
        signer = Account.from_key(session_key).address
        wallet = "0x" + "22" * 20
        client = FakeSecureClient(signer, wallet)
        factory = FakeFactory(client)

        account = await PolymarketSessionAccountSDK.connect(
            session_private_key=session_key,
            deposit_wallet=wallet,
            client_factory=factory,
        )

        self.assertEqual(factory.calls, [{
            "private_key": session_key,
            "wallet": wallet,
        }])
        self.assertEqual(account.signer_address, signer)
        self.assertEqual(account.wallet_address, wallet)
        self.assertEqual(account.wallet_type, "DEPOSIT_WALLET")
        self.assertFalse(client.closed)
        await account.close()
        self.assertTrue(client.closed)

    async def test_rejects_identity_mismatch_and_closes_client(self):
        session_key = "0x" + "11" * 32
        wallet = "0x" + "22" * 20
        client = FakeSecureClient("0x" + "33" * 20, wallet)
        with self.assertRaises(RuntimeError):
            await PolymarketSessionAccountSDK.connect(
                session_private_key=session_key,
                deposit_wallet=wallet,
                client_factory=FakeFactory(client),
            )
        self.assertTrue(client.closed)

    async def test_rejects_non_deposit_wallet_and_closes_client(self):
        session_key = "0x" + "11" * 32
        signer = Account.from_key(session_key).address
        wallet = "0x" + "22" * 20
        client = FakeSecureClient(signer, wallet, wallet_type="POLY_PROXY")
        with self.assertRaises(RuntimeError):
            await PolymarketSessionAccountSDK.connect(
                session_private_key=session_key,
                deposit_wallet=wallet,
                client_factory=FakeFactory(client),
            )
        self.assertTrue(client.closed)

    async def test_read_only_account_methods_delegate_to_sdk(self):
        client = FakeSecureClient("0x1", "0x2")
        account = PolymarketSessionAccountSDK(client)

        await account.get_collateral_balance_allowance()
        self.assertEqual(account.list_positions(status="OPEN"), "positions-paginator")
        self.assertEqual(account.list_wallet_open_orders(), "wallet-orders-paginator")
        self.assertEqual(account.list_activity(), "activity-paginator")
        self.assertEqual(account.list_wallet_trades(), "wallet-trades-paginator")
        self.assertEqual(account.list_account_trades(), "trades-paginator")

        self.assertEqual(
            [name for name, _ in client.calls],
            ["balance", "positions", "wallet-orders", "activity", "wallet-trades", "trades"],
        )
        self.assertEqual(client.calls[4][1]["user"], "0x2")
        self.assertEqual(client.calls[0][1]["asset_type"], "COLLATERAL")


if __name__ == "__main__":
    unittest.main()
