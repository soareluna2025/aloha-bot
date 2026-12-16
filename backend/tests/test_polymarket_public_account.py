from __future__ import annotations

import unittest

from backend.app.polymarket_public_account import PolymarketPublicAccountSync


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    payloads = {}

    def __init__(self, timeout=None):
        self.timeout = timeout
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, params=None):
        self.calls.append((url, params))
        route = url.rsplit("/", 1)[-1]
        return FakeResponse(self.payloads[route])


class PolymarketPublicAccountSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_syncs_public_wallet_data_without_authentication(self):
        FakeClient.payloads = {
            "positions": {"data": [{"asset": "token-a"}], "pagination": {}},
            "activity": {"data": [{"type": "TRADE"}], "pagination": {}},
            "trades": {"data": [{"side": "BUY", "price": 0.5}], "pagination": {}},
            "user-pnl": {"data": {"interval": "max", "fidelity": "1d", "points": [{"timestamp": 1, "realized_pnl": 2.5}]}},
            "value": {"data": {"value": 12.5}},
            "user-stats": {"data": {"trades": 1}},
        }
        sync = PolymarketPublicAccountSync(client_factory=FakeClient)
        result = await sync.sync_once()

        self.assertEqual(result["status"], "connected")
        self.assertEqual(len(result["positions"]), 1)
        self.assertEqual(len(result["activity"]), 1)
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["portfolio_value"]["value"], 12.5)
        self.assertEqual(result["pnl"]["points"][0]["realized_pnl"], 2.5)
        self.assertEqual(result["profile_stats"]["trades"], 1)
        self.assertEqual(result["errors"], [])

    async def test_partial_failure_keeps_successful_public_data(self):
        class PartialClient(FakeClient):
            async def get(self, url, params=None):
                route = url.rsplit("/", 1)[-1]
                if route == "trades":
                    raise RuntimeError("offline")
                return await super().get(url, params)

        FakeClient.payloads = {
            "positions": {"data": []},
            "activity": {"data": []},
            "user-pnl": {"data": {"points": []}},
            "value": {"data": {"value": 0}},
            "user-stats": {"data": None},
        }
        sync = PolymarketPublicAccountSync(client_factory=PartialClient)
        result = await sync.sync_once()

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["positions"], [])
        self.assertEqual(result["errors"], ["trades"])
        self.assertIsNotNone(result["checked_at_utc"])

    async def test_snapshot_is_detached_from_internal_cache(self):
        FakeClient.payloads = {
            "positions": {"data": [{"id": "p1"}]},
            "activity": {"data": []},
            "trades": {"data": []},
            "user-pnl": {"data": {"points": []}},
            "value": {"data": {"value": 0}},
            "user-stats": {"data": {}},
        }
        sync = PolymarketPublicAccountSync(client_factory=FakeClient)
        first = await sync.sync_once()
        first["positions"].clear()
        self.assertEqual(len(sync.snapshot()["positions"]), 1)


if __name__ == "__main__":
    unittest.main()
