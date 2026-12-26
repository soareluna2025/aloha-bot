"""USDC to euro rate, only to show the balance in euro on the dashboard. Trading never reads it.

Read at most every 6 hours, on demand: Kraken first (the USDC/EUR pair, no key), Coinbase if it does not answer.
Without a rate from the last 24 hours the dashboard shows no euro amount at all.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

LOGGER = logging.getLogger(__name__)
REFRESH_SECONDS, RETRY_SECONDS, KEEP_SECONDS = 6 * 3600, 600, 24 * 3600
SOURCES: tuple[tuple[str, str, Callable[[Any], Any]], ...] = (
    ("Kraken", "https://api.kraken.com/0/public/Ticker?pair=USDCEUR", lambda data: next(iter(data["result"].values()))["c"][0]),
    ("Coinbase", "https://api.coinbase.com/v2/exchange-rates?currency=USDC", lambda data: data["data"]["rates"]["EUR"]),
)


async def fetch_json(url: str) -> Any:
    import httpx

    async with httpx.AsyncClient(timeout=6.0) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()


class EuroRate:
    def __init__(self, fetch: Callable[[str], Awaitable[Any]] = fetch_json, clock: Callable[[], float] = time.time):
        self.fetch, self.clock = fetch, clock
        self.rate: float | None = None
        self.read_at = self.tried_at = float("-inf")
        self.lock = asyncio.Lock()

    async def _read(self) -> None:
        for name, url, pick in SOURCES:
            try:
                rate = float(pick(await self.fetch(url)))
                if not 0.5 < rate < 1.5:  # a broken value must never reach the screen
                    raise ValueError("implausible rate")
                self.rate, self.read_at = round(rate, 4), self.clock()
                return
            except Exception as exc:
                LOGGER.warning("Euro rate from %s unavailable: %s", name, type(exc).__name__)

    async def current(self) -> dict[str, Any]:
        async with self.lock:
            now = self.clock()
            if now - self.read_at >= REFRESH_SECONDS and now - self.tried_at >= RETRY_SECONDS:
                self.tried_at = now
                await self._read()
        if self.rate is None or self.clock() - self.read_at >= KEEP_SECONDS:
            return {"rate": None, "read_at_utc": None}
        return {"rate": self.rate, "read_at_utc": datetime.fromtimestamp(self.read_at, timezone.utc).isoformat()}
