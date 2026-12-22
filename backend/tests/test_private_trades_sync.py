from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.app import polymarket_private_auth as auth


class _Response:
    def raise_for_status(self):
        pass

    def json(self):
        return {"balance": "5000000"}


class _Client:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        return _Response()


class TradesSyncTests(unittest.IsolatedAsyncioTestCase):
    async def sync(self, pages, previous=None):
        credentials = {"apiKey": "k", "secret": "c2VjcmV0", "passphrase": "p"}
        with patch.object(auth, "load_credentials", return_value=credentials), \
                patch.object(auth.httpx, "AsyncClient", lambda **kwargs: _Client()), \
                patch.object(auth, "_fetch_private_pages", AsyncMock(side_effect=pages)), \
                patch.object(auth, "TRADES_RETRY_SECONDS", 0), \
                patch.object(auth, "PRIVATE_ACCOUNT_SNAPSHOT", {"trades": previous}):
            return await auth.sync_private_account()

    async def test_trades_are_retried(self):
        snapshot = await self.sync([[], RuntimeError("500"), [{"id": "t"}]])
        self.assertEqual((snapshot["status"], snapshot["trades"]), ("connected", [{"id": "t"}]))

    async def test_failing_trades_keep_last_list_and_account_connected(self):
        snapshot = await self.sync([[]] + [RuntimeError("500")] * 3, previous=[{"id": "old"}])
        self.assertEqual((snapshot["status"], snapshot["trades"]), ("connected", [{"id": "old"}]))

    async def test_failing_orders_still_block(self):
        snapshot = await self.sync([RuntimeError("500"), []])
        self.assertEqual(snapshot["status"], "partial")
