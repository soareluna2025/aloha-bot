from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from backend.app.polymarket_sdk import PolymarketPublicSDK


class FakePublicClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

    def list_markets(self, **kwargs):
        self.calls.append(("list_markets", kwargs))
        return ("markets", kwargs)

    def list_events(self, **kwargs):
        self.calls.append(("list_events", kwargs))
        return ("events", kwargs)

    async def get_public_profile(self, **kwargs):
        self.calls.append(("get_public_profile", kwargs))
        return {"address": kwargs["address"]}

    async def get_market(self, **kwargs):
        self.calls.append(("get_market", kwargs))
        return {"id": kwargs.get("id"), "slug": kwargs.get("slug")}

    async def get_event(self, **kwargs):
        self.calls.append(("get_event", kwargs))
        return {"id": kwargs["id"]}

    async def get_order_book(self, **kwargs):
        self.calls.append(("get_order_book", kwargs))
        return SimpleNamespace(
            bids=(SimpleNamespace(price=Decimal("0.4"), size=Decimal("10")),),
            asks=(SimpleNamespace(price=Decimal("0.6"), size=Decimal("12")),),
            last_trade_price=Decimal("0.5"),
            hash="book-hash",
            timestamp=datetime(2026, 12, 16, tzinfo=timezone.utc),
            min_order_size=Decimal("5"),
            tick_size=Decimal("0.01"),
            neg_risk=False,
            asset_id=kwargs["asset_id"],
            condition_id="condition-1",
        )

    async def close(self):
        self.closed = True


class PolymarketSDKAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_sdk_facade_uses_official_public_methods(self):
        client = FakePublicClient()
        sdk = PolymarketPublicSDK(client=client)

        self.assertEqual(sdk.list_markets(closed=False, version="v1"), (
            "markets", {"closed": False, "version": "v1"}
        ))
        self.assertEqual(sdk.list_events(tag_slug="soccer"), (
            "events", {"tag_slug": "soccer"}
        ))
        self.assertEqual(await sdk.get_public_profile(address="0xabc"), {"address": "0xabc"})
        self.assertEqual(await sdk.get_market(market_id="market-1"),
                         {"id": "market-1", "slug": None})
        self.assertEqual(await sdk.get_market_by_slug(slug="market-slug"),
                         {"id": None, "slug": "market-slug"})
        self.assertEqual(await sdk.get_event(event_id="event-1"), {"id": "event-1"})
        raw = await sdk.get_order_book(asset_id="asset-1")

        self.assertEqual([call[0] for call in client.calls], [
            "list_markets", "list_events", "get_public_profile",
            "get_market", "get_market", "get_event", "get_order_book"
        ])
        self.assertEqual(raw["asset_id"], "asset-1")
        self.assertEqual(raw["condition_id"], "condition-1")
        self.assertEqual(raw["bids"], [{"price": "0.4", "size": "10"}])
        self.assertEqual(raw["asks"], [{"price": "0.6", "size": "12"}])
        self.assertEqual(raw["last_trade_price"], "0.5")
        self.assertEqual(raw["min_order_size"], "5")
        self.assertEqual(raw["tick_size"], "0.01")
        self.assertFalse(raw["neg_risk"])
        self.assertFalse(client.closed)
        await sdk.close()
        self.assertFalse(client.closed)

    async def test_public_sdk_facade_closes_only_client_it_owns(self):
        client = FakePublicClient()
        with patch("backend.app.polymarket_sdk.AsyncPublicClient", return_value=client):
            sdk = PolymarketPublicSDK()
            await sdk.close()
        self.assertTrue(client.closed)

    async def test_public_sdk_facade_rejects_empty_identifiers(self):
        sdk = PolymarketPublicSDK(client=FakePublicClient())
        for method, kwargs in (
            ("get_public_profile", {"address": ""}),
            ("get_market", {"market_id": ""}),
            ("get_market_by_slug", {"slug": ""}),
            ("get_event", {"event_id": ""}),
            ("get_order_book", {"asset_id": ""}),
        ):
            with self.subTest(method=method):
                with self.assertRaises(ValueError):
                    await getattr(sdk, method)(**kwargs)


if __name__ == "__main__":
    unittest.main()
