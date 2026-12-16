"""Isolated, read-only adapter for the official Polymarket Python SDK.

This adapter is intentionally not wired into the live market-data service yet.
It provides a tested boundary for comparing SDK public data with the current
Aloha implementation before any production traffic is switched over.
"""

from __future__ import annotations

from typing import Any

from polymarket import AsyncPublicClient

SDK_PACKAGE_VERSION = "0.24.0"


def order_book_to_raw(book: Any) -> dict[str, Any]:
    """Convert the SDK's typed OrderBook model to the legacy raw-book shape.

    The existing normalise_book() remains the single canonical validator and
    sorter for the strategy's book representation.
    """
    return {
        "bids": [
            {"price": str(level.price), "size": str(level.size)}
            for level in book.bids
        ],
        "asks": [
            {"price": str(level.price), "size": str(level.size)}
            for level in book.asks
        ],
        "last_trade_price": (
            str(book.last_trade_price) if book.last_trade_price is not None else None
        ),
        "last_trade_side": None,
        "hash": book.hash,
        "timestamp": book.timestamp.isoformat() if book.timestamp is not None else None,
        "min_order_size": str(book.min_order_size),
        "tick_size": str(book.tick_size),
        "neg_risk": book.neg_risk,
        "asset_id": str(book.asset_id),
        "condition_id": str(book.condition_id),
    }


class PolymarketPublicSDK:
    """Small async facade over official SDK public endpoints only."""

    def __init__(self, client: Any | None = None) -> None:
        self._client = client if client is not None else AsyncPublicClient()
        self._owns_client = client is None

    def list_markets(self, **filters: Any) -> Any:
        """Return the SDK paginator for public market discovery."""
        return self._client.list_markets(**filters)

    def list_events(self, **filters: Any) -> Any:
        """Return the SDK paginator for public event discovery."""
        return self._client.list_events(**filters)

    async def get_public_profile(self, *, address: str) -> Any:
        """Read the public profile associated with an EVM address."""
        if not address:
            raise ValueError("address is required")
        return await self._client.get_public_profile(address=address)

    async def get_market(self, *, market_id: str) -> Any:
        if not market_id:
            raise ValueError("market_id is required")
        return await self._client.get_market(id=market_id)

    async def get_market_by_slug(self, *, slug: str) -> Any:
        if not slug:
            raise ValueError("slug is required")
        return await self._client.get_market(slug=slug)

    async def get_event(self, *, event_id: str) -> Any:
        if not event_id:
            raise ValueError("event_id is required")
        return await self._client.get_event(id=event_id)

    async def get_order_book(self, *, asset_id: str) -> dict[str, Any]:
        if not asset_id:
            raise ValueError("asset_id is required")
        book = await self._client.get_order_book(asset_id=asset_id)
        return order_book_to_raw(book)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.close()
