from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from polymarket.errors import TransportError

from backend.app import polymarket_deposit_wallet as wallet


class DroppingPages:
    """Paginator whose first ``drops`` reads lose the connection after one item."""

    def __init__(self, drops):
        self.drops, self.reads = drops, 0

    def __call__(self, **_filters):
        return self

    async def iter_items(self):
        self.reads += 1
        yield "a"
        if self.reads <= self.drops:
            raise TransportError("ConnectionTerminated")
        yield "b"


class ReadRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.object(wallet, "READ_RETRY_WAITS_SECONDS", (0.0,) * len(wallet.READ_RETRY_WAITS_SECONDS))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_dropped_list_is_read_again_from_the_first_page(self):
        pages = DroppingPages(1)
        sdk = wallet.PolymarketDepositWalletSDK(SimpleNamespace(list_wallet_open_orders=pages))
        self.assertEqual(await sdk.list_wallet_open_orders_all(), ["a", "b"])
        self.assertEqual(pages.reads, 2)

    async def test_a_lasting_fault_is_still_raised(self):
        pages = DroppingPages(9)
        sdk = wallet.PolymarketDepositWalletSDK(SimpleNamespace(list_wallet_open_orders=pages))
        with self.assertRaises(TransportError):
            await sdk.list_wallet_open_orders_all()
        self.assertEqual(pages.reads, 5)

    async def test_other_errors_are_not_repeated(self):
        client = SimpleNamespace(get_order_book=AsyncMock(side_effect=ValueError("bad")))
        with self.assertRaises(ValueError):
            await wallet.PolymarketDepositWalletSDK(client).get_order_book(asset_id="1")
        self.assertEqual(client.get_order_book.await_count, 1)

    async def test_orders_cancels_and_money_are_never_repeated(self):
        calls = {
            "post_order": ("post_order", ({},), {}),
            "cancel_wallet_orders": ("cancel_wallet_orders", (["1"],), {}),
            "redeem_positions": ("redeem_positions", (), {"condition_id": "0x1"}),
            "transfer_erc20": ("transfer_erc20", (), {
                "token_address": "0x1", "recipient_address": "0x2", "amount": 1}),
        }
        for name, (method, args, kwargs) in calls.items():
            with self.subTest(name):
                mock = AsyncMock(side_effect=TransportError("ConnectionTerminated"))
                sdk = wallet.PolymarketDepositWalletSDK(SimpleNamespace(**{name: mock}))
                with self.assertRaises(TransportError):
                    await getattr(sdk, method)(*args, **kwargs)
                self.assertEqual(mock.await_count, 1)


if __name__ == "__main__":
    unittest.main()
