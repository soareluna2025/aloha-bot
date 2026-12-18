from __future__ import annotations

import unittest
from unittest.mock import AsyncMock

from backend.app.polymarket_session_account import PolymarketSessionAccountSDK


class PolymarketSessionAccountSDKTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_key_path_is_disabled_without_initializing_sdk(self):
        factory = type("Factory", (), {"create": AsyncMock()})()
        with self.assertRaisesRegex(RuntimeError, "Session Key authentication is disabled"):
            await PolymarketSessionAccountSDK.connect(
                session_private_key="not-a-real-key",
                deposit_wallet="0x" + "22" * 20,
                client_factory=factory,
            )
        factory.create.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
