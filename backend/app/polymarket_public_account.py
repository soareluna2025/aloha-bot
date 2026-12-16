from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

LOGGER = logging.getLogger(__name__)

DEFAULT_WALLET = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
DATA_API_BASE = "https://data-api.polymarket.com/v2"
SYNC_INTERVAL_SECONDS = 60
PAGE_LIMIT = 100


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _payload_data(payload: Any) -> Any:
    return payload.get("data") if isinstance(payload, dict) else None


class PolymarketPublicAccountSync:
    """Public, unauthenticated wallet data sync. Never reads or stores credentials."""

    def __init__(
        self,
        wallet_address: str = DEFAULT_WALLET,
        *,
        client_factory: Any = httpx.AsyncClient,
        interval_seconds: int = SYNC_INTERVAL_SECONDS,
    ) -> None:
        self.wallet_address = wallet_address
        self._client_factory = client_factory
        self._interval_seconds = interval_seconds
        self._snapshot: dict[str, Any] = {
            "status": "not_synced",
            "checked_at_utc": None,
            "message": "Așteaptă prima sincronizare publică Polymarket.",
            "positions": [],
            "activity": [],
            "trades": [],
            "pnl": {"points": []},
            "portfolio_value": None,
            "profile_stats": None,
        }

    def snapshot(self) -> dict[str, Any]:
        # Return a detached JSON-compatible snapshot so API callers cannot mutate cache.
        import copy
        return copy.deepcopy(self._snapshot)

    async def _get(self, client: Any, route: str, **params: Any) -> Any:
        response = await client.get(f"{DATA_API_BASE}/{route}", params=params)
        response.raise_for_status()
        return response.json()

    async def sync_once(self) -> dict[str, Any]:
        async with self._client_factory(timeout=15.0) as client:
            results = await asyncio.gather(
                self._get(client, "positions", user=self.wallet_address, limit=PAGE_LIMIT),
                self._get(client, "activity", user=self.wallet_address, limit=PAGE_LIMIT),
                self._get(client, "trades", user=self.wallet_address, limit=PAGE_LIMIT),
                self._get(client, "user-pnl", user=self.wallet_address, interval="max", fidelity="1d"),
                self._get(client, "value", user=self.wallet_address),
                self._get(client, "user-stats", user=self.wallet_address),
                return_exceptions=True,
            )

        names = ("positions", "activity", "trades", "pnl", "portfolio_value", "profile_stats")
        data: dict[str, Any] = {}
        errors: list[str] = []
        for name, result in zip(names, results):
            if isinstance(result, BaseException):
                LOGGER.warning("Polymarket public %s sync failed: %s", name, type(result).__name__)
                errors.append(name)
                continue
            data[name] = _payload_data(result)

        previous = self._snapshot
        merged = dict(previous)
        for name in ("positions", "activity", "trades"):
            value = data.get(name)
            if isinstance(value, list):
                merged[name] = value
        pnl = data.get("pnl")
        if isinstance(pnl, dict):
            merged["pnl"] = pnl
        value = data.get("portfolio_value")
        if isinstance(value, dict):
            merged["portfolio_value"] = value
        elif isinstance(value, (int, float, str)):
            merged["portfolio_value"] = {"value": value}
        stats = data.get("profile_stats")
        if isinstance(stats, dict):
            merged["profile_stats"] = stats

        successful = len(names) - len(errors)
        merged.update({
            "status": "connected" if successful == len(names) else ("partial" if successful else "error"),
            "checked_at_utc": _utc_now(),
            "message": (
                "Date publice Polymarket sincronizate. Soldul cash și ordinele private nu sunt încă autentificate."
                if not errors else
                "Sincronizare publică parțială; endpoint-uri indisponibile: " + ", ".join(errors) + "."
            ),
            "errors": errors,
        })
        self._snapshot = merged
        return self.snapshot()

    async def run(self) -> None:
        while True:
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Polymarket public account sync cycle failed")
                self._snapshot = {
                    **self._snapshot,
                    "status": "error",
                    "checked_at_utc": _utc_now(),
                    "message": "API-ul public Polymarket nu a putut fi contactat; se va reîncerca automat.",
                }
            await asyncio.sleep(self._interval_seconds)
