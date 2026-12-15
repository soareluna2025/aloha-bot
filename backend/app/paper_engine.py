from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from .paper_trading import (
    DEFAULT_MAX_BUY_PRICE,
    DEFAULT_MAX_MATCH_MINUTE,
    DEFAULT_MIN_SELL_PRICE,
    DEFAULT_PAPER_CAPITAL,
    evaluate_entry,
    settle_yes_position,
    simulate_buy,
    simulate_sell,
)

LOGGER = logging.getLogger(__name__)
ACTIVE_POSITION_STATUSES = ("open", "partially_filled", "closing")
FINISHED_SHORTS = {"FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO"}
FINISHED_STATUSES = {"ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _amount(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def _config_decimal(name: str, default: Decimal) -> Decimal:
    try:
        value = Decimal(os.getenv(name, str(default)))
        return value if value.is_finite() and value > 0 else default
    except Exception:
        return default


def initialize_paper_account(db: Any) -> None:
    initial = _config_decimal("PAPER_INITIAL_CAPITAL_USDC", DEFAULT_PAPER_CAPITAL)
    now = _now()
    with db.connection() as conn:
        row = conn.execute(
            "SELECT available,locked,net_profit FROM capital_state WHERE id=1"
        ).fetchone()
        if row and row["available"] is None and row["locked"] is None and row["net_profit"] is None:
            conn.execute(
                """UPDATE capital_state SET available=?,locked='0',net_profit='0',
                   reconciled_at_utc=? WHERE id=1""",
                (str(initial), now),
            )


def paper_account(db: Any) -> dict[str, Decimal]:
    with db.connection() as conn:
        row = conn.execute(
            "SELECT available,locked,net_profit FROM capital_state WHERE id=1"
        ).fetchone()
    return {
        "available": _amount(row["available"] if row else None),
        "locked": _amount(row["locked"] if row else None),
        "net_profit": _amount(row["net_profit"] if row else None),
    }


def bot_state(db: Any) -> str:
    with db.connection() as conn:
        row = conn.execute("SELECT state FROM bot_state WHERE id=1").fetchone()
    return str(row["state"] if row else "stopped")


def set_bot_state(db: Any, state: str, message: str) -> None:
    if state not in {"stopped", "running"}:
        raise ValueError("Invalid paper bot state.")
    with db.connection() as conn:
        conn.execute(
            "UPDATE bot_state SET state=?,message=?,updated_at_utc=? WHERE id=1",
            (state, message, _now()),
        )


def active_position(db: Any) -> dict[str, Any] | None:
    with db.connection() as conn:
        row = conn.execute(
            """SELECT id,source_match_id,match_name,market,status,average_entry_price,
                      filled_shares,invested,entry_minute
               FROM positions WHERE status IN ('open','partially_filled','closing')
               ORDER BY created_at_utc ASC LIMIT 1"""
        ).fetchone()
    return dict(row) if row else None


def active_position_match_ids(db: Any) -> set[str]:
    with db.connection() as conn:
        rows = conn.execute(
            """SELECT DISTINCT source_match_id FROM positions
               WHERE status IN ('open','partially_filled','closing') AND source_match_id IS NOT NULL"""
        ).fetchall()
    return {str(row["source_match_id"]) for row in rows}


def open_paper_position(
    db: Any,
    match: dict[str, Any],
    buy: dict[str, Any],
) -> str | None:
    shares = _amount(buy.get("shares"))
    invested = _amount(buy.get("invested"))
    if shares <= 0 or invested <= 0:
        return None
    now = _now()
    position_id = uuid.uuid4().hex
    order_id = uuid.uuid4().hex
    source_id = str(match.get("source_match_id") or "")
    home = (match.get("home_team") or match.get("home") or {}).get("name", "")
    away = (match.get("away_team") or match.get("away") or {}).get("name", "")
    match_name = f"{home} – {away}".strip(" –") or source_id
    available_minute = match.get("minute", match.get("elapsed_minute"))
    with db.connection() as conn:
        active = conn.execute(
            "SELECT COUNT(*) FROM positions WHERE status IN ('open','partially_filled','closing')"
        ).fetchone()[0]
        capital = conn.execute(
            "SELECT available,locked,net_profit FROM capital_state WHERE id=1"
        ).fetchone()
        available = _amount(capital["available"] if capital else None)
        locked = _amount(capital["locked"] if capital else None)
        if active or invested > available:
            return None
        conn.execute(
            """INSERT INTO positions
               (id,source_match_id,match_name,market,status,average_entry_price,filled_shares,
                invested,entry_minute,created_at_utc,updated_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (position_id, source_id, match_name, "Over 0.5 Goals YES", "open",
             buy.get("average_entry_price"), str(shares), str(invested),
             int(available_minute) if available_minute is not None else None, now, now),
        )
        conn.execute(
            """INSERT INTO orders
               (id,idempotency_key,position_id,match_id,market,side,status,requested_shares,
                filled_shares,average_price,fees,created_at_utc,updated_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (order_id, f"paper-buy:{source_id}:{now}", position_id, source_id,
             "Over 0.5 Goals YES", "BUY", "filled", str(shares), str(shares),
             buy.get("average_entry_price"), buy.get("fees"), now, now),
        )
        for index, fill in enumerate(buy.get("fills") or []):
            conn.execute(
                """INSERT INTO order_fills
                   (id,order_id,exchange_fill_id,side,shares,price,fee,filled_at_utc)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, order_id, f"paper-buy:{order_id}:{index}", "BUY",
                 fill["shares"], fill["price"], fill.get("fee", "0"), now),
            )
        new_available = available - invested
        new_locked = locked + invested
        conn.execute(
            """UPDATE capital_state SET available=?,locked=?,reconciled_at_utc=? WHERE id=1""",
            (str(new_available), str(new_locked), now),
        )
        conn.execute(
            """INSERT INTO capital_ledger
               (event_type,amount,currency,balance_after,order_id,external_ref,created_at_utc)
               VALUES ('buy_fill',?,'USDC',?,?,?,?)""",
            (str(-_amount(buy.get("gross_cost"))), str(new_available), order_id,
             f"paper-buy:{order_id}", now),
        )
        if _amount(buy.get("fees")):
            conn.execute(
                """INSERT INTO capital_ledger
                   (event_type,amount,currency,balance_after,order_id,external_ref,created_at_utc)
                   VALUES ('fee',?,'USDC',?,?,?,?)""",
                (str(-_amount(buy.get("fees"))), str(new_available), order_id,
                 f"paper-buy-fee:{order_id}", now),
            )
        conn.execute(
            """INSERT INTO operations
               (match_name,description,type,status,amount,net_profit,timestamp_utc,external_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (match_name, "Paper BUY — Over 0.5 Goals YES", "BUY", "filled",
             str(invested), "0", now, f"paper-buy:{order_id}"),
        )
    return position_id


def apply_paper_sell(db: Any, position: dict[str, Any], sell: dict[str, Any]) -> bool:
    sold = _amount(sell.get("shares_sold"))
    if sold <= 0:
        return False
    now = _now()
    position_id = str(position["id"])
    order_id = uuid.uuid4().hex
    with db.connection() as conn:
        current = conn.execute(
            "SELECT * FROM positions WHERE id=? AND status IN ('open','partially_filled','closing')",
            (position_id,),
        ).fetchone()
        if current is None:
            return False
        old_shares = _amount(current["filled_shares"])
        old_invested = _amount(current["invested"])
        if sold > old_shares or old_shares <= 0:
            return False
        cost_basis_sold = old_invested * sold / old_shares
        remaining_shares = old_shares - sold
        remaining_invested = old_invested - cost_basis_sold
        gross = _amount(sell.get("gross_proceeds"))
        fees = _amount(sell.get("fees"))
        net = _amount(sell.get("net_proceeds"))
        capital = conn.execute("SELECT available,locked,net_profit FROM capital_state WHERE id=1").fetchone()
        available = _amount(capital["available"] if capital else None)
        locked = _amount(capital["locked"] if capital else None)
        profit = _amount(capital["net_profit"] if capital else None)
        pnl = net - cost_basis_sold
        new_available = available + net
        new_locked = max(Decimal(0), locked - cost_basis_sold)
        conn.execute(
            """UPDATE positions SET status=?,filled_shares=?,invested=?,updated_at_utc=?,
               closed_at_utc=? WHERE id=?""",
            ("closed" if remaining_shares <= Decimal("0.00000001") else "partially_filled",
             str(max(Decimal(0), remaining_shares)), str(max(Decimal(0), remaining_invested)),
             now, now if remaining_shares <= Decimal("0.00000001") else None, position_id),
        )
        conn.execute(
            """INSERT INTO orders
               (id,idempotency_key,position_id,match_id,market,side,status,requested_shares,
                filled_shares,average_price,fees,created_at_utc,updated_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (order_id, f"paper-sell:{position_id}:{now}", position_id, current["source_match_id"],
             current["market"], "SELL", "filled", str(sold), str(sold),
             str(gross / sold), str(fees), now, now),
        )
        for index, fill in enumerate(sell.get("fills") or []):
            conn.execute(
                """INSERT INTO order_fills
                   (id,order_id,exchange_fill_id,side,shares,price,fee,filled_at_utc)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, order_id, f"paper-sell:{order_id}:{index}", "SELL",
                 fill["shares"], fill["price"], fill.get("fee", "0"), now),
            )
        conn.execute(
            """UPDATE capital_state SET available=?,locked=?,net_profit=?,reconciled_at_utc=? WHERE id=1""",
            (str(new_available), str(new_locked), str(profit + pnl), now),
        )
        conn.execute(
            """INSERT INTO capital_ledger
               (event_type,amount,currency,balance_after,order_id,external_ref,created_at_utc)
               VALUES ('sell_proceeds',?,'USDC',?,?,?,?)""",
            (str(gross), str(new_available), order_id, f"paper-sell:{order_id}", now),
        )
        if fees:
            conn.execute(
                """INSERT INTO capital_ledger
                   (event_type,amount,currency,balance_after,order_id,external_ref,created_at_utc)
                   VALUES ('fee',?,'USDC',?,?,?,?)""",
                (str(-fees), str(new_available), order_id, f"paper-sell-fee:{order_id}", now),
            )
        conn.execute(
            """INSERT INTO operations
               (match_name,description,type,status,amount,net_profit,timestamp_utc,external_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (current["match_name"], "Paper SELL — Over 0.5 Goals YES", "SELL", "filled",
             str(net), str(pnl), now, f"paper-sell:{order_id}"),
        )
    return True


def settle_paper_position(db: Any, position: dict[str, Any], final_score: dict[str, Any]) -> bool:
    try:
        settlement = settle_yes_position(_amount(position.get("filled_shares")), final_score)
    except (ValueError, TypeError):
        return False
    now = _now()
    position_id = str(position["id"])
    payout = _amount(settlement["payout"])
    with db.connection() as conn:
        current = conn.execute(
            "SELECT * FROM positions WHERE id=? AND status IN ('open','partially_filled','closing')",
            (position_id,),
        ).fetchone()
        if current is None:
            return False
        invested = _amount(current["invested"])
        capital = conn.execute("SELECT available,locked,net_profit FROM capital_state WHERE id=1").fetchone()
        available = _amount(capital["available"] if capital else None)
        locked = _amount(capital["locked"] if capital else None)
        profit = _amount(capital["net_profit"] if capital else None)
        pnl = payout - invested
        new_available = available + payout
        new_locked = max(Decimal(0), locked - invested)
        conn.execute(
            "UPDATE positions SET status='closed',updated_at_utc=?,closed_at_utc=? WHERE id=?",
            (now, now, position_id),
        )
        conn.execute(
            """UPDATE capital_state SET available=?,locked=?,net_profit=?,reconciled_at_utc=? WHERE id=1""",
            (str(new_available), str(new_locked), str(profit + pnl), now),
        )
        conn.execute(
            """INSERT INTO capital_ledger
               (event_type,amount,currency,balance_after,external_ref,created_at_utc)
               VALUES ('settlement',?,'USDC',?,?,?)""",
            (str(payout), str(new_available), f"paper-settlement:{position_id}", now),
        )
        conn.execute(
            """INSERT INTO operations
               (match_name,description,type,status,amount,net_profit,timestamp_utc,external_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (current["match_name"], f"Paper settlement — {settlement['outcome']}", "SETTLEMENT",
             "settled", str(payout), str(pnl), now, f"paper-settlement:{position_id}"),
        )
    return True


async def run_paper_worker(db: Any, polymarket: Any, stop_event: asyncio.Event) -> None:
    """Paper manager. STOP blocks new entries but never abandons an open position."""
    initialize_paper_account(db)
    max_buy = _config_decimal("PAPER_MAX_BUY_PRICE", DEFAULT_MAX_BUY_PRICE)
    min_sell = _config_decimal("PAPER_MIN_SELL_PRICE", DEFAULT_MIN_SELL_PRICE)
    try:
        max_minute = max(1, int(os.getenv("PAPER_MAX_MATCH_MINUTE", str(DEFAULT_MAX_MATCH_MINUTE))))
    except ValueError:
        max_minute = DEFAULT_MAX_MATCH_MINUTE

    while not stop_event.is_set():
        try:
            position = active_position(db)
            selected = db.selected_matches()
            by_id = {str(item.get("source_match_id")): item for item in selected}
            if position:
                match = by_id.get(str(position.get("source_match_id")))
                status = str((match or {}).get("status") or "").casefold().replace("-", "_")
                status_short = str((match or {}).get("status_short") or "").upper()
                if match and (status in FINISHED_STATUSES or status_short in FINISHED_SHORTS):
                    if settle_paper_position(db, position, match.get("score") or {}):
                        db.remove_selected_match(str(position["source_match_id"]), _now())
                else:
                    # Even if the source fixture was removed from the queue, keep managing
                    # the persisted position against the last authorized YES market.
                    market = polymarket.get_match_state(str(position["source_match_id"]))
                    if market and market.get("status") == "matched" and market.get("quote_valid") is True:
                        sell = simulate_sell(
                            market.get("book") or {},
                            _amount(position.get("filled_shares")),
                            min_price=min_sell,
                        )
                        if _amount(sell.get("shares_sold")) > 0:
                            apply_paper_sell(db, position, sell)
            elif bot_state(db) == "running":
                account = paper_account(db)
                for match in selected:
                    market = polymarket.get_match_state(str(match.get("source_match_id")))
                    if not market:
                        continue
                    decision = evaluate_entry(
                        match, market, bot_running=True, active_position_exists=False,
                        available_capital=account["available"], max_buy_price=max_buy,
                        max_match_minute=max_minute,
                    )
                    if not decision["eligible"]:
                        continue
                    buy = simulate_buy(market.get("book") or {}, account["available"], max_price=max_buy)
                    if _amount(buy.get("shares")) > 0:
                        open_paper_position(db, match, buy)
                        break
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Paper trading cycle failed; no real orders were submitted.")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=2)
        except asyncio.TimeoutError:
            pass
