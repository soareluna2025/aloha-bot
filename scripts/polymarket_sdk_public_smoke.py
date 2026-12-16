"""Read-only live parity probe for the pinned Polymarket SDK public endpoints."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
from polymarket import AsyncPublicClient


async def main() -> None:
    async with AsyncPublicClient() as sdk, httpx.AsyncClient(timeout=20.0) as raw:
        selected = None
        async for market in sdk.list_markets(closed=False, version="v1", page_size=50).iter_items():
            token_id = market.outcomes.yes.token_id
            if market.state.active is True and token_id:
                selected = (market, str(token_id))
                break

        if selected is None:
            raise RuntimeError("No active V1 market with a YES token was returned by the SDK.")

        listed_market, token_id = selected
        sdk_market = await sdk.get_market(id=str(listed_market.id))
        response = await raw.get(
            "https://gamma-api.polymarket.com/markets/" + str(listed_market.id)
        )
        response.raise_for_status()
        raw_market = response.json()

        if str(sdk_market.id) != str(raw_market.get("id")):
            raise AssertionError("SDK and raw Gamma market IDs differ.")
        if (sdk_market.question or "") != (raw_market.get("question") or ""):
            raise AssertionError("SDK and raw Gamma market questions differ.")

        sdk_book = await sdk.get_order_book(asset_id=token_id)
        book_response = await raw.get(
            "https://clob.polymarket.com/book", params={"token_id": token_id}
        )
        book_response.raise_for_status()
        raw_book = book_response.json()

        def best(levels, *, reverse: bool):
            values = [Decimal(str(level["price"])) for level in levels or []]
            return (max(values) if reverse else min(values)) if values else None

        sdk_bid = max((x.price for x in sdk_book.bids), default=None)
        sdk_ask = min((x.price for x in sdk_book.asks), default=None)
        raw_bid = best(raw_book.get("bids"), reverse=True)
        raw_ask = best(raw_book.get("asks"), reverse=False)

        if sdk_bid != raw_bid or sdk_ask != raw_ask:
            raise AssertionError(
                "SDK/raw CLOB best-price mismatch: "
                f"SDK bid/ask={sdk_bid}/{sdk_ask}; raw={raw_bid}/{raw_ask}"
            )

        print(
            "POLYMARKET SDK PUBLIC PARITY PASS "
            f"market_id={sdk_market.id} token_id={token_id} "
            f"best_bid={sdk_bid} best_ask={sdk_ask}"
        )


if __name__ == "__main__":
    asyncio.run(main())
