"""Automatic withdrawal of the unallocated money above the reserve: REAL transfers.

Money given to a bot is never touched: only what no bot has (bots.py) and only above the reserve.

pUSD is sent from the Deposit Wallet to a Polymarket Bridge address, which delivers native USDC
on Polygon to an address configured on the server.

Safety rules:
- nothing is sent until the card is activated with this version (old simulation settings do not count);
- one transfer at a time: a new one waits until the previous one is finished;
- the intent is stored before sending, and an uncertain transfer is never retried by itself;
- any doubtful outcome switches the automation off and says so on Telegram.

CLI: python -m backend.app.withdrawal list | resolve ID
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any, Awaitable, Callable

from . import bots, polymarket_bridge as bridge
from .live_trading import collateral_usdc_from_base_units
from .private_market_data import to_plain
from .telegram_texts import alert, safe, withdrawal_message

LOGGER = logging.getLogger(__name__)

INTERVAL_HOURS = (1, 2, 3, 4, 5, 6, 12, 24)
WALLETS = ("Exodus", "Wirex", "MetaMask", "Phantom", "Ledger", "MEXC")
MINIMUM_AMOUNT = Decimal("2")  # below the Bridge minimum the money would stay stuck
MAXIMUM_AMOUNT = Decimal("5000")  # per transfer; the rest goes at the next interval
POLL_SECONDS = 30
LATE_AFTER = timedelta(hours=1)
OPEN_STATUSES = ("sending", "sent", "unknown")
NOT_SENT_ERRORS = ("RequestRejectedError", "UserInputError", "SigningError")

_SCHEMA = """CREATE TABLE IF NOT EXISTS withdrawal_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), reserve_usdc TEXT NOT NULL, interval_hours INTEGER NOT NULL,
    wallet TEXT, enabled INTEGER NOT NULL DEFAULT 0, next_run_at_utc TEXT,
    last_run_at_utc TEXT, last_result TEXT, armed_mode TEXT
)"""
_TRANSFERS = """CREATE TABLE IF NOT EXISTS withdrawal_transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at_utc TEXT NOT NULL, amount_usdc TEXT NOT NULL,
    wallet TEXT NOT NULL, recipient TEXT NOT NULL, bridge_address TEXT NOT NULL,
    status TEXT NOT NULL, transaction_id TEXT, tx_hash TEXT, late_notified INTEGER NOT NULL DEFAULT 0
)"""

Notify = Callable[[str, str], Any]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _row(database: Any) -> dict[str, Any]:
    with database.connection() as conn:
        conn.execute(_SCHEMA)
        conn.execute(_TRANSFERS)
        if "armed_mode" not in {item[1] for item in conn.execute("PRAGMA table_info(withdrawal_settings)")}:
            conn.execute("ALTER TABLE withdrawal_settings ADD COLUMN armed_mode TEXT")
        conn.execute("INSERT OR IGNORE INTO withdrawal_settings (id, reserve_usdc, interval_hours) VALUES (1, '1000', 2)")
        return dict(conn.execute("SELECT * FROM withdrawal_settings WHERE id=1").fetchone())


def _armed(row: dict[str, Any]) -> bool:
    return bool(row["enabled"]) and row["armed_mode"] == "real"


def _update(database: Any, **values: Any) -> None:
    _row(database)
    columns = ", ".join(f"{name}=?" for name in values)
    with database.connection() as conn:
        conn.execute(f"UPDATE withdrawal_settings SET {columns} WHERE id=1", tuple(values.values()))


def transfers(database: Any, *, only_open: bool = False, limit: int = 20) -> list[dict[str, Any]]:
    _row(database)
    where = f"WHERE status IN ({','.join('?' * len(OPEN_STATUSES))})" if only_open else ""
    with database.connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM withdrawal_transfers {where} ORDER BY id DESC LIMIT ?",
            (*(OPEN_STATUSES if only_open else ()), limit),
        ).fetchall()
    return [dict(row) for row in rows]


def _set_transfer(database: Any, transfer_id: int, **values: Any) -> None:
    columns = ", ".join(f"{name}=?" for name in values)
    with database.connection() as conn:
        conn.execute(f"UPDATE withdrawal_transfers SET {columns} WHERE id=?", (*values.values(), transfer_id))


def _address(wallet: str | None) -> str | None:
    """Destination addresses come only from the server environment, never from the browser."""
    if wallet not in WALLETS:
        return None
    value = os.getenv(f"ALOHABOT_WITHDRAW_ADDRESS_{wallet.upper()}", "").strip()
    return value if bridge.is_address(value) else None


def _masked(wallet: str | None) -> str | None:
    address = _address(wallet)
    return f"{address[:6]}…{address[-4:]}" if address else None


def status(database: Any) -> dict[str, Any]:
    row = _row(database)
    pending = transfers(database, only_open=True, limit=1)
    return {
        "mode": "real",
        "reserve_usdc": row["reserve_usdc"], "interval_hours": row["interval_hours"],
        "wallet": row["wallet"], "enabled": _armed(row),
        "network": "Polygon", "token": "USDC",
        "address_masked": _masked(row["wallet"]),
        "wallets": {wallet: _masked(wallet) for wallet in WALLETS},  # None: no address on the server yet
        "next_run_at_utc": row["next_run_at_utc"], "last_run_at_utc": row["last_run_at_utc"],
        "last_result": row["last_result"] if row["armed_mode"] == "real" else None,
        "pending_amount_usdc": pending[0]["amount_usdc"] if pending else None,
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
    if _address(wallet) is None:
        raise ValueError(f"Adresa {wallet} nu este configurată corect pe server.")
    current = now or _utc_now()
    _update(database, reserve_usdc=str(reserve), interval_hours=interval, wallet=wallet, enabled=1,
            armed_mode="real", last_result=None,
            next_run_at_utc=_iso(current + timedelta(hours=interval)))
    return status(database)


def stop(database: Any) -> dict[str, Any]:
    """Stops future transfers; one already sent is still followed to its end."""
    _update(database, enabled=0, next_run_at_utc=None)
    return status(database)


def resolve(database: Any, transfer_id: int) -> bool:
    """Manual closing of an uncertain transfer, after it was checked by hand."""
    _row(database)
    with database.connection() as conn:
        cursor = conn.execute(
            "UPDATE withdrawal_transfers SET status='resolved' WHERE id=? AND status IN ('sending','sent','unknown')",
            (transfer_id,))
    return cursor.rowcount == 1


def _halt(database: Any, transfer_id: int, state: str, text: str, notify: Notify) -> str:
    _set_transfer(database, transfer_id, status=state)
    _update(database, enabled=0, next_run_at_utc=None, last_result=text)
    notify(f"withdraw:v1:{transfer_id}:{state}", alert("🛑", "RETRAGERE OPRITĂ", safe(text, 600)))
    return text


def _money_moving(database: Any, open_orders: list[Any]) -> bool:
    """True while the wallet may hold or miss money that the books do not know about yet."""
    ours = database.live_exchange_order_ids()
    ids = [str(item.get("id") if isinstance(item, dict) else getattr(item, "id", "")) for item in open_orders]
    return (any(order_id not in ours for order_id in ids)  # an order placed by hand needs its money too
            or bool(bots.possibly_filled(database.live_orders_requiring_reconciliation(), open_orders))
            or any(str(item.get("redeem_status")) not in ("None", "not_started") for item in database.live_open_positions()))


MOVED = "Amânat: un pariu s-a înregistrat chiar în timpul pregătirii."


def _booked(conn: Any) -> int:
    """Changes with every trade, fee or redemption written in the books."""
    return int(conn.execute("SELECT COUNT(*) FROM capital_ledger").fetchone()[0])


def in_progress(conn: Any, now: datetime) -> bool:
    """A transfer the wallet reading may not show yet. Asked in the transaction that gives the money."""
    conn.execute(_TRANSFERS)
    return any(now - _parse(row[0]) < bots.WITHDRAWAL_SHOWS for row in conn.execute(
        f"SELECT created_at_utc FROM withdrawal_transfers WHERE status IN ({','.join('?' * len(OPEN_STATUSES))})",
        OPEN_STATUSES).fetchall())


async def _reading(database: Any, sdk: Any, cash: Decimal, open_orders: list[Any], now: datetime) -> bots.Reading:
    """The account as it is now. The list of positions is asked only when a bet is open."""
    shares = None
    if database.live_open_positions():
        try:
            shares = bots.shares_of(to_plain(await sdk.list_positions_all()))
        except Exception as exc:  # without it, the open bets are simply not confirmed
            LOGGER.warning("Withdrawal without the list of positions: %s", type(exc).__name__)
    return bots.Reading(cash=cash, at=now, orders=open_orders, shares=shares)


async def run_once(database: Any, sdk: Any, now: datetime, notify: Notify, *,
                   bridge_api: Any = bridge, money: bots.Account | None = None) -> str | None:
    """One due withdrawal; returns the text noted, or None when nothing is due."""
    money = money or bots.Account()
    row = _row(database)
    if not _armed(row) or not row["next_run_at_utc"] or now < _parse(row["next_run_at_utc"]):
        return None
    # Scheduled first: whatever happens below, the next attempt is one interval away.
    _update(database, last_run_at_utc=_iso(now),
            next_run_at_utc=_iso(now + timedelta(hours=row["interval_hours"])))

    def note(text: str) -> str:
        _update(database, last_result=text)
        return text

    if transfers(database, only_open=True, limit=1):
        return note("Amânat: retragerea anterioară nu este încă încheiată.")
    try:
        reserve = Decimal(row["reserve_usdc"])
        with database.connection() as conn:
            booked = _booked(conn)
        # The balance first: an order that still waits whole afterwards had moved nothing in it.
        balance = to_plain(await sdk.get_collateral_balance_allowance())
        cash = collateral_usdc_from_base_units(balance.get("balance"))
        open_orders = list(await sdk.list_wallet_open_orders_all())
        if _money_moving(database, open_orders):
            return note("Amânat: un ordin sau o încasare nu este încă în evidență.")
        seen = await _reading(database, sdk, cash, open_orders, now)
        with database.connection() as conn:
            if _booked(conn) != booked:  # the balance may be from before a trade that the books already have
                return note(MOVED)
            split = money.split(conn, seen, now)
        amount = min(split.spare - reserve, MAXIMUM_AMOUNT).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if amount < MINIMUM_AMOUNT:
            held = f" Reținuți {split.held:.2f}: {split.why}." if split.held else ""
            return note(f"Nimic de retras: neîmpărțit {max(split.spare, Decimal('0')):.2f} USDC.{held}")
        if not sdk.can_redeem:
            raise RuntimeError("Cheia Relayer nu este configurată.")
        recipient = _address(row["wallet"])
        if recipient is None:
            raise RuntimeError(f"Adresa {row['wallet']} nu este configurată corect.")
        minimum = await bridge_api.usdc_minimum_usd()
        if minimum is not None and amount < Decimal(str(minimum)):
            return note(f"Nimic de retras: {amount} USDC este sub minimul Bridge ({minimum}).")
        target = await bridge_api.withdrawal_address(sdk.wallet_address, recipient)
    except Exception as exc:
        LOGGER.warning("Withdrawal preparation failed: %s", type(exc).__name__)
        text = f"Retragere nereușită înainte de trimitere ({type(exc).__name__}: {str(exc)[:150]}). Nu s-a mutat niciun ban."
        notify(f"withdraw:v1:prepare:{_iso(now)}", alert("❌", "RETRAGERE NEREUȘITĂ", safe(text, 600)))
        return note(text)

    current = _row(database)
    if not _armed(current) or current["wallet"] != row["wallet"] or current["reserve_usdc"] != row["reserve_usdc"]:
        return note("Anulat: setările s-au schimbat în timpul pregătirii.")
    with database.connection() as conn:
        # One transaction with the insert: money given to a bot meanwhile is no longer free to leave.
        conn.execute("BEGIN IMMEDIATE")
        if _booked(conn) != booked:
            moved, given_away = True, False
        else:
            moved, given_away = False, money.split(conn, seen, now).spare - reserve < amount
        transfer_id = None if moved or given_away else conn.execute(
            """INSERT INTO withdrawal_transfers
               (created_at_utc,amount_usdc,wallet,recipient,bridge_address,status)
               VALUES (?,?,?,?,?,'sending')""",
            (_iso(now), str(amount), row["wallet"], recipient, target),
        ).lastrowid
    if moved:
        return note(MOVED)
    if transfer_id is None:
        return note("Anulat: banii au fost dați unui bot în timpul pregătirii.")
    label = f"{amount} USDC către {row['wallet']} (#{transfer_id})"
    try:
        handle = await sdk.transfer_erc20(
            token_address=bridge.PUSD_TOKEN, recipient_address=target,
            amount=int(amount * 1_000_000),
        )
        _set_transfer(database, transfer_id, transaction_id=handle.transaction_id)
        outcome = await handle.wait()
    except Exception as exc:
        name = type(exc).__name__
        LOGGER.warning("Withdrawal transfer %s failed: %s", transfer_id, name)
        if name in NOT_SENT_ERRORS or name == "TransactionFailedError":
            return _halt(database, transfer_id, "failed",
                         f"{label}: transfer respins ({name}: {str(exc)[:150]}).", notify)
        return _halt(database, transfer_id, "unknown",
                     f"{label}: rezultat nesigur ({name}). Verifică soldul înainte de orice altceva.", notify)
    _set_transfer(database, transfer_id, status="sent", tx_hash=str(outcome.transaction_hash))
    notify(f"withdraw:v1:{transfer_id}:sent",
           withdrawal_message(row["wallet"], amount, arrived=False))
    return note(f"Trimis {label}. Aștept confirmarea Bridge.")


async def follow_transfers(database: Any, now: datetime, notify: Notify, *, bridge_api: Any = bridge) -> bool:
    """Ask the Bridge about unfinished transfers. Returns True when something changed."""
    changed = False
    for item in transfers(database, only_open=True):
        transfer_id, state = item["id"], item["status"]
        label = f"{item['amount_usdc']} USDC către {item['wallet']} (#{transfer_id})"
        if state == "sending":  # left over from a restart in the middle of a send
            _halt(database, transfer_id, "unknown",
                  f"{label}: serviciul s-a oprit în timpul trimiterii. Verifică soldul.", notify)
            changed, state = True, "unknown"
        created = _parse(item["created_at_utc"])
        try:
            found = await bridge_api.transactions(item["bridge_address"])
        except Exception as exc:
            LOGGER.warning("Bridge status failed: %s", type(exc).__name__)
            found = []
        # The Bridge may reuse an address, so only this amount sent after this intent counts.
        units = str(int(Decimal(item["amount_usdc"]) * 1_000_000))
        states = {
            str(entry.get("status")) for entry in found
            if str(entry.get("fromAmountBaseUnit")) == units
            and (entry.get("createdTimeMs") or 0) >= (created.timestamp() - 60) * 1000
        }
        if "COMPLETED" in states:
            _set_transfer(database, transfer_id, status="completed")
            _update(database, last_result=f"Finalizat: {label}.")
            notify(f"withdraw:v1:{transfer_id}:completed",
                   withdrawal_message(item["wallet"], Decimal(item["amount_usdc"]), arrived=True))
            changed = True
        elif "FAILED" in states:
            _halt(database, transfer_id, "failed", f"{label}: Bridge raportează eșec. Verifică manual.", notify)
            changed = True
        elif not item["late_notified"] and now - created > LATE_AFTER:
            _set_transfer(database, transfer_id, late_notified=1)
            notify(f"withdraw:v1:{transfer_id}:late",
                   alert("⏳", "RETRAGERE ÎNTÂRZIATĂ", safe(label), "Neconfirmată de peste o oră. "
                         "Nu se trimite altceva până nu se rezolvă."))
    return changed


async def run_withdrawal_monitor(
    database: Any, *, notify: Notify,
    on_change: Callable[[], Awaitable[Any]],
    sdk_factory: Callable[[], Awaitable[Any]] | None = None, money: bots.Account | None = None,
) -> None:
    """Independent of bot START/STOP; it is stopped only from the withdrawal card."""
    if sdk_factory is None:
        from .polymarket_deposit_wallet import PolymarketDepositWalletSDK
        sdk_factory = PolymarketDepositWalletSDK.connect_from_server_credentials
    while True:
        try:
            if await follow_transfers(database, _utc_now(), notify):
                await on_change()
            row = _row(database)
            if _armed(row) and row["next_run_at_utc"] and _parse(row["next_run_at_utc"]) <= _utc_now():
                try:
                    sdk = await sdk_factory()
                except Exception as exc:
                    _update(database, last_result=f"Conectare Polymarket nereușită ({type(exc).__name__}).",
                            next_run_at_utc=_iso(_utc_now() + timedelta(hours=row["interval_hours"])))
                    raise
                try:
                    if await run_once(database, sdk, _utc_now(), notify, money=money) is not None:
                        await on_change()
                finally:
                    await sdk.close()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.warning("Withdrawal monitor failed: %s", type(exc).__name__)
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    from .db import DEFAULT_DB_PATH as path, Database

    command = sys.argv[1:]
    if command == ["list"]:
        for item in transfers(Database(path)):
            print(item["id"], item["created_at_utc"], item["amount_usdc"], item["wallet"], item["status"], item["tx_hash"] or "")
    elif len(command) == 2 and command[0] == "resolve" and command[1].isdigit():
        print("resolved" if resolve(Database(path), int(command[1])) else "nothing to resolve")
    else:
        raise SystemExit("usage: python -m backend.app.withdrawal list | resolve ID")
