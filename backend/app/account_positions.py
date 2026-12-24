"""Read-only sync of the private account's positions and recent activity.

The CLOB REST sync in ``polymarket_private_auth`` only reads the balance, open orders and trades,
so the dashboard could never show positions as synchronized and START stayed blocked. This module
fills that gap through the authenticated Deposit Wallet SDK. It never places, cancels or signs
orders and never moves funds; it only lists positions and activity and keeps the latest result in
memory for the account status.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .private_market_data import to_plain

LOGGER = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 10
# Data older than this many intervals is treated as not synchronized, never shown as current.
STALE_AFTER_INTERVALS = 4
ACTIVITY_LIMIT = 50

ACCOUNT_POSITIONS_SNAPSHOT: dict[str, Any] = {
    "positions": None,
    "activity": None,
    "pnl_points": None,
    "checked_at_utc": None,
    "interval_seconds": DEFAULT_INTERVAL_SECONDS,
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fresh_positions_and_activity(
    now: datetime | None = None, snapshot: dict[str, Any] | None = None,
) -> tuple[list[Any] | None, list[Any] | None]:
    """Latest positions and activity, or ``(None, None)`` when missing or too old."""
    source = ACCOUNT_POSITIONS_SNAPSHOT if snapshot is None else snapshot
    checked = _parse(source.get("checked_at_utc"))
    if checked is None:
        return None, None
    limit = int(source.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS) * STALE_AFTER_INTERVALS
    if ((now or _utc_now()) - checked).total_seconds() > limit:
        return None, None
    positions = source.get("positions")
    activity = source.get("activity")
    return (
        positions if isinstance(positions, list) else None,
        activity if isinstance(activity, list) else None,
    )


def fresh_pnl_points(
    now: datetime | None = None, snapshot: dict[str, Any] | None = None,
) -> list[Any] | None:
    """Latest wallet PnL series, or None when missing or too old."""
    source = ACCOUNT_POSITIONS_SNAPSHOT if snapshot is None else snapshot
    if fresh_positions_and_activity(now, source) == (None, None):
        return None
    points = source.get("pnl_points")
    return points if isinstance(points, list) else None


async def refresh_once(
    sdk: Any,
    *,
    clock: Callable[[], datetime] = _utc_now,
    snapshot: dict[str, Any] | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> None:
    """One read-only cycle. Both lists must load, otherwise the old snapshot is left unchanged."""
    target = ACCOUNT_POSITIONS_SNAPSHOT if snapshot is None else snapshot
    positions = to_plain(await sdk.list_positions_all())
    activity = to_plain(await sdk.list_recent_activity(ACTIVITY_LIMIT))
    if not isinstance(positions, list) or not isinstance(activity, list):
        raise RuntimeError("Polymarket returned an unexpected positions or activity shape.")
    # The PnL series is display only: its failure must not hide positions or block START.
    pnl_points = None
    try:
        series = to_plain(await sdk.get_user_pnl())
        pnl_points = list(series["points"])[-30:]
    except Exception as exc:
        LOGGER.warning("Polymarket PnL sync failed: %s", type(exc).__name__)
    target.update(
        positions=positions, activity=activity, pnl_points=pnl_points,
        checked_at_utc=_iso(clock()), interval_seconds=interval_seconds,
    )


async def run_account_positions_monitor(
    *,
    sdk_factory: Callable[[], Awaitable[Any]] | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    clock: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    snapshot: dict[str, Any] | None = None,
    max_cycles: int | None = None,
) -> None:
    """Background loop; a failing cycle is logged and retried, never raised."""
    if sdk_factory is None:
        from .polymarket_deposit_wallet import PolymarketDepositWalletSDK
        sdk_factory = PolymarketDepositWalletSDK.connect_from_server_credentials
    sdk: Any = None
    cycles = 0
    try:
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            try:
                if sdk is None:
                    sdk = await sdk_factory()
                await refresh_once(
                    sdk, clock=clock, snapshot=snapshot, interval_seconds=interval_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Polymarket positions sync cycle failed: %s", type(exc).__name__)
                stale, sdk = sdk, None
                if stale is not None:
                    try:
                        await stale.close()
                    except Exception:
                        LOGGER.debug("Could not close the positions SDK", exc_info=True)
            if max_cycles is None or cycles < max_cycles:
                await sleep(interval_seconds)
    finally:
        if sdk is not None:
            try:
                await sdk.close()
            except Exception:
                LOGGER.debug("Could not close the positions SDK", exc_info=True)
