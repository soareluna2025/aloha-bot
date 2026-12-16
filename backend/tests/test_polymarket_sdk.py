from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.polymarket_sdk import PolymarketPublicSDK, order_book_to_raw


class FakePublicClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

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


@pytest.mark.asyncio
async def test_public_sdk_facade_uses_official_public_methods():
    client = FakePublicClient()
    sdk = PolymarketPublicSDK(client=client)

    assert await sdk.get_market(market_id="market-1") == {"id": "market-1", "slug": None}
    assert await sdk.get_market_by_slug(slug="market-slug") == {
        "id": None,
        "slug": "market-slug",
    }
    assert await sdk.get_event(event_id="event-1") == {"id": "event-1"}
    raw = await sdk.get_order_book(asset_id="asset-1")

    assert [call[0] for call in client.calls] == [
        "get_market",
        "get_market",
        "get_event",
        "get_order_book",
    ]
    assert raw["asset_id"] == "asset-1"
    assert raw["condition_id"] == "condition-1"
    assert raw["bids"] == [{"price": "0.4", "size": "10"}]
    assert raw["asks"] == [{"price": "0.6", "size": "12"}]
    assert raw["last_trade_price"] == "0.5"
    assert raw["min_order_size"] == "5"
    assert raw["tick_size"] == "0.01"
    assert raw["neg_risk"] is False
    assert client.closed is False
    await sdk.close()
    assert client.closed is False


@pytest.mark.asyncio
async def test_public_sdk_facade_closes_only_client_it_owns(monkeypatch):
    client = FakePublicClient()
    monkeypatch.setattr("backend.app.polymarket_sdk.AsyncPublicClient", lambda: client)

    sdk = PolymarketPublicSDK()
    await sdk.close()

    assert client.closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        ("get_market", {"market_id": ""}),
        ("get_market_by_slug", {"slug": ""}),
        ("get_event", {"event_id": ""}),
        ("get_order_book", {"asset_id": ""}),
    ],
)
async def test_public_sdk_facade_rejects_empty_identifiers(method, kwargs):
    sdk = PolymarketPublicSDK(client=FakePublicClient())
    with pytest.raises(ValueError):
        await getattr(sdk, method)(**kwargs)
