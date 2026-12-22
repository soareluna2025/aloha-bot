"""Automatic withdrawal, SIMULATION ONLY.

Saves the card settings, and at each interval computes what would be withdrawn and notes it.
This module has no transfer, order, approval or bridge call: no money can move from here.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any, Awaitable, Callable

from .live_trading import collateral_usdc_from_base_units
from .private_market_data import to_plain

LOGGER = logging.getLogger(__name__)

INTERVAL_HOURS = (1, 2, 3, 4, 5, 6, 12, 24)
WALLETS = ("Exodus", "Wirex")
MINIMUM_AMOUNT = Decimal("1")
POLL_SECONDS = 30

_SCHEMA = """CREATE TABLE IF NOT EXISTS withdrawal_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), reserve_usdc TEXT NOT NULL, interval_hours INTEGER NOT NULL,
    wallet TEXT, enabled INTEGER NOT NULL DEFAULT 0, next_run_at_utc TEXT,
    last_run_at_utc TEXT, last_result TEXT
)"""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _row(database: Any) -> dict[str, Any]:
    with database.connection() as conn:
        conn.execute(_SCHEMA)
        conn.execute("INSERT OR IGNORE INTO withdrawal_settings (id, reserve_usdc, interval_hours) VALUES (1, '1000', 2)")
        return dict(conn.execute("SELECT * FROM withdrawal_settings WHERE id=1").fetchone())


def _update(database: Any, **values: Any) -> None:
    _row(database)
    columns = ", ".join(f"{name}=?" for name in values)
    with database.connection() as conn:
        conn.execute(f"UPDATE withdrawal_settings SET {columns} WHERE id=1", tuple(values.values()))


def _address(wallet: str | None) -> str | None:
    """Destination addresses come only from the server environment, never from the browser."""
    if wallet not in WALLETS:
        return None
    return os.getenv(f"ALOHABOT_WITHDRAW_ADDRESS_{wallet.upper()}", "").strip() or None


def status(database: Any) -> dict[str, Any]:
    row = _row(database)
    address = _address(row["wallet"])
    return {
        "mode": "simulation",
        "reserve_usdc": row["reserve_usdc"], "interval_hours": row["interval_hours"],
        "wallet": row["wallet"], "enabled": bool(row["enabled"]),
        "network": "Polygon", "token": "USDC",
        "address_masked": f"{address[:6]}…{address[-4:]}" if address else None,
        "next_run_at_utc": row["next_run_at_utc"], "last_run_at_utc": row["last_run_at_utc"],
        "last_result": row["last_result"],
    }


def save(database: Any, payload: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Validate and activate. Raises ValueError with a message for the dashboard."""
    try:
        reserve = Decimal(str(payload.get("reserve_usdc")))
    except InvalidOperation:
        raise ValueError("Soldul de păstrat nu este un număr.") from None
    if not reserve.is_finite() or not 0 <= reserve <= 10_000_000 or reserve != reserve.quantize(Decimal("0.01")):
        raise ValueError("Sold de păstrat invalid (0 sau mai mult, cel mult două zecimale).")
    interval = payload.get("interval_hours")
    if type(interval) is not int or interval not in INTERVAL_HOURS:
        raise ValueError("Frecvență invalidă.")
    wallet = payload.get("wallet")
    if wallet not in WALLETS:
        raise ValueError("Alege portofelul destinație.")
    stake = database.get_bot_settings()
    if stake.get("stake_mode") == "fixed" and reserve < Decimal(str(stake.get("stake_amount_usdc"))):
        raise ValueError(f"Soldul păstrat trebuie să fie cel puțin cât miza ({stake.get('stake_amount_usdc')} USDC).")
    current = now or _utc_now()
    _update(database, reserve_usdc=str(reserve), interval_hours=interval, wallet=wallet, enabled=1,
            next_run_at_utc=_iso(current + timedelta(hours=interval)))
    return status(database)


def stop(database: Any) -> dict[str, Any]:
    _update(database, enabled=0, next_run_at_utc=None)
    return status(database)


async def run_once(database: Any, sdk: Any, now: datetime, notify: Callable[[str, str], Any]) -> str | None:
    """One due simulation; returns the text noted, or None when nothing is due."""
    row = _row(database)
    if not row["enabled"] or not row["next_run_at_utc"]:
        return None
    if now < datetime.fromisoformat(row["next_run_at_utc"].replace("Z", "+00:00")):
        return None
    amount = Decimal("0")
    if (database.live_open_positions() or database.live_orders_requiring_reconciliation()
            or await sdk.list_wallet_open_orders_all()):
        result = "Amânat: există o poziție sau un ordin deschis."
    else:
        balance = to_plain(await sdk.get_collateral_balance_allowance())
        available = collateral_usdc_from_base_units(balance.get("balance"))
        amount = (available - Decimal(row["reserve_usdc"])).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if amount < MINIMUM_AMOUNT:
            amount = Decimal("0")
            result = f"Nimic de retras: sold liber {available:.2f} USDC."
        else:
            result = f"Ar fi retras {amount} USDC în {row['wallet']} (simulare)."
    _update(database, last_run_at_utc=_iso(now), last_result=result,
            next_run_at_utc=_iso(now + timedelta(hours=row["interval_hours"])))
    if amount > 0:
        notify(f"withdraw-sim:v1:{_iso(now)}", "ALOHA-BOT — SIMULARE retragere. " + result + " Nu s-a mutat niciun ban.")
    return result


async def run_withdrawal_monitor(
    database: Any, *, notify: Callable[[str, str], Any],
    on_change: Callable[[], Awaitable[Any]],
    sdk_factory: Callable[[], Awaitable[Any]] | None = None,
) -> None:
    """Independent of bot START/STOP; it is stopped only from the withdrawal card."""
    if sdk_factory is None:
        from .polymarket_deposit_wallet import PolymarketDepositWalletSDK
        sdk_factory = PolymarketDepositWalletSDK.connect_from_server_credentials
    while True:
        try:
            row = _row(database)
            if row["enabled"] and row["next_run_at_utc"] and row["next_run_at_utc"] <= _iso(_utc_now()):
                sdk = await sdk_factory()
                try:
                    if await run_once(database, sdk, _utc_now(), notify) is not None:
                        await on_change()
                finally:
                    await sdk.close()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.warning("Withdrawal simulation failed: %s", type(exc).__name__)
        await asyncio.sleep(POLL_SECONDS)
