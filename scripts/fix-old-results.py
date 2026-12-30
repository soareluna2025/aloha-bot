#!/usr/bin/env python3
"""Corrects two things written wrongly before the results and fees repair:

1. Watford vs Wolves was lost, but it was closed without a result;
2. direct purchases (taken from the market at once) were saved with fee 0.

Without options it only SHOWS what it would change: the database is opened read-only.
With --aplica it first makes a backup, then writes everything in one transaction.
The bot must be stopped (STOP), without an open position or an order in progress.

    cd /home/alohabot/aloha-bot && sudo -u alohabot .venv/bin/python scripts/fix-old-results.py
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LOST_POSITION = "4939217f-03fe-4469-8e21-3893c799e39e"  # Watford vs Wolves, 29 December 2026
DUST = Decimal("0.01")


class Refused(RuntimeError):
    pass


def market_facts(market_id: str) -> dict[str, Any]:
    """Fee rule and result of one market, read from Polymarket's public data."""
    from polymarket import PublicClient

    from backend.app.private_market_data import parse_fee_schedule, to_plain
    with PublicClient() as client:
        market = to_plain(client.get_market(id=market_id))
    state, resolution = market.get("state") or market, market.get("resolution") or market
    resolved = (state.get("closed") is True
                and str(resolution.get("resolution_status") or "").casefold() == "resolved")
    return {"fee": parse_fee_schedule(market), "resolved": resolved,
            "yes": ((market.get("outcomes") or {}).get("yes") or {}).get("price")}


def plan(conn: sqlite3.Connection, facts: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """Everything that would change, without writing. ``skipped`` lists what cannot be proved."""
    known: dict[str, dict[str, Any]] = {}

    def market(market_id: str) -> dict[str, Any]:
        if market_id not in known:
            known[market_id] = facts(market_id)
        return known[market_id]

    result: dict[str, Any] = {"lost": None, "fees": [], "skipped": []}
    row = conn.execute(
        """SELECT p.id,p.match_name,p.status,p.closed_at_utc,m.redeem_status,m.sold_shares,m.market_id FROM positions p
           JOIN live_position_metadata m ON m.position_id=p.id WHERE p.id=?""", (LOST_POSITION,)).fetchone()
    if row is None:
        result["skipped"].append("Watford vs Wolves: poziția nu există în această bază")
    elif row["redeem_status"] != "lost":
        bought = sum((Decimal(item["shares"]) for item in conn.execute(
            """SELECT f.shares FROM order_fills f JOIN orders o ON o.id=f.order_id
               WHERE o.position_id=? AND f.side='BUY'""", (LOST_POSITION,))), Decimal("0"))
        left = bought - Decimal(row["sold_shares"])
        try:
            info = market(row["market_id"])
            lost = info["resolved"] and info["yes"] is not None and Decimal(str(info["yes"])) <= Decimal("0.001")
        except Exception as exc:
            lost, info = False, {"error": type(exc).__name__}
        if row["status"] != "closed" or row["redeem_status"] != "not_started" or left <= DUST:
            result["skipped"].append(f"{row['match_name']}: nu mai este în starea așteptată")
        elif not lost:
            result["skipped"].append(f"{row['match_name']}: Polymarket nu confirmă pierderea ({info.get('error') or 'rezultat neclar'})")
        else:
            result["lost"] = {"position_id": row["id"], "match": row["match_name"], "shares": left,
                              "at_utc": row["closed_at_utc"]}

    from backend.app.live_trading import trade_fee
    for fill in conn.execute(
            """SELECT f.id,f.exchange_fill_id,f.shares,f.price,f.fee,f.filled_at_utc,o.id AS order_id,o.position_id,
                      p.match_name,m.market_id,json_extract(om.request_json,'$.post_only') AS post_only
               FROM order_fills f JOIN orders o ON o.id=f.order_id JOIN positions p ON p.id=o.position_id
               JOIN live_position_metadata m ON m.position_id=p.id
               JOIN live_order_metadata om ON om.order_id=o.id
               WHERE f.side='BUY' ORDER BY f.filled_at_utc,f.id"""):
        # The bot wrote "0" for a resting order and "0.00000" for one taken at once.
        if Decimal(fill["fee"]) != 0 or "." not in fill["fee"] or fill["post_only"] == 1:
            continue
        shares, price = Decimal(fill["shares"]), Decimal(fill["price"])
        try:
            fee = trade_fee(market(fill["market_id"])["fee"], shares, price, maker=False)
        except Exception as exc:
            result["skipped"].append(f"{fill['match_name']}: regula de comision nu a putut fi citită ({type(exc).__name__})")
            continue
        if fee is None:
            result["skipped"].append(f"{fill['match_name']}: Polymarket nu spune regula de comision")
        elif fee > 0:
            result["fees"].append({**{key: fill[key] for key in (
                "id", "exchange_fill_id", "order_id", "position_id", "match_name", "filled_at_utc")},
                "shares": shares, "price": price, "fee": fee})
    return result


def show(changes: dict[str, Any]) -> str:
    lines = []
    lost = changes["lost"]
    if lost:
        lines.append(f"PIERDUT  {lost['match']}: {lost['shares']} shares, trece din „închis fără rezultat” în „pierdut”")
    for item in changes["fees"]:
        lines.append(f"COMISION {item['match_name']}: {item['shares']} shares la {item['price']} = {item['fee']} $ (era 0)")
    if changes["fees"]:
        total = sum((item["fee"] for item in changes["fees"]), Decimal("0"))
        lines.append(f"Total comisioane: {total.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} $")
    lines += [f"NEATINS  {text}" for text in changes["skipped"]]
    if not lost and not changes["fees"]:
        lines.append("Nimic de corectat.")
    return "\n".join(lines)


def check_quiet(conn: sqlite3.Connection) -> None:
    state = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
    if state is None or state["state"] != "stopped":
        raise Refused("botul nu este oprit: apasă STOP întâi")
    if conn.execute("SELECT 1 FROM positions WHERE status IN ('pending_entry','open','partially_filled','closing')").fetchone():
        raise Refused("există o poziție deschisă")
    if conn.execute("SELECT 1 FROM live_order_metadata WHERE reconcile_status IN ('pending','reconciliation_required')").fetchone():
        raise Refused("există un ordin neterminat")


def apply(conn: sqlite3.Connection, changes: dict[str, Any], now: str) -> None:
    """One transaction: all of it or nothing."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        check_quiet(conn)
        lost = changes["lost"]
        if lost:
            changed = conn.execute(
                """UPDATE live_position_metadata SET redeem_status='lost',adjusted_shares='0',updated_at_utc=?
                   WHERE position_id=? AND redeem_status='not_started'""", (now, lost["position_id"])).rowcount
            if changed != 1:
                raise Refused("poziția s-a schimbat între timp")
            conn.execute("UPDATE positions SET filled_shares=?,updated_at_utc=? WHERE id=?",
                         (format(lost["shares"], "f"), now, lost["position_id"]))
            conn.execute(
                """INSERT OR IGNORE INTO operations(match_name,description,type,status,amount,timestamp_utc,external_id)
                   VALUES(?,'LOST','LOST','confirmed','0',?,?)""",
                (lost["match"], lost["at_utc"], "live-lost:" + lost["position_id"]))
        for item in changes["fees"]:
            changed = conn.execute("UPDATE order_fills SET fee=? WHERE id=? AND CAST(fee AS REAL)=0",
                                   (str(item["fee"]), item["id"])).rowcount
            if changed != 1:
                raise Refused("o tranzacție s-a schimbat între timp")
            conn.execute(
                """INSERT INTO capital_ledger(event_type,amount,currency,order_id,external_ref,created_at_utc)
                   VALUES('fee',?,'USDC',?,?,?)""",
                (str(-item["fee"]), item["order_id"], "live-fill-fee:" + item["exchange_fill_id"], item["filled_at_utc"]))
        for order_id in {item["order_id"] for item in changes["fees"]}:
            fees = sum((Decimal(row["fee"]) for row in conn.execute(
                "SELECT fee FROM order_fills WHERE order_id=?", (order_id,))), Decimal("0"))
            conn.execute("UPDATE orders SET fees=? WHERE id=?", (str(fees), order_id))
        for position_id in {item["position_id"] for item in changes["fees"]}:
            invested = sum((Decimal(row["shares"]) * Decimal(row["price"]) + Decimal(row["fee"]) for row in conn.execute(
                """SELECT f.shares,f.price,f.fee FROM order_fills f JOIN orders o ON o.id=f.order_id
                   WHERE o.position_id=? AND f.side='BUY'""", (position_id,))), Decimal("0"))
            conn.execute("UPDATE positions SET invested=? WHERE id=?", (str(invested), position_id))
            conn.execute("UPDATE live_position_metadata SET original_invested=? WHERE position_id=?", (str(invested), position_id))
        # The wallet paid these fees long ago. The balance check compares the wallet with the books
        # from a fixed point on: move that point too, or it reports a difference that is not real.
        total = sum((item["fee"] for item in changes["fees"]), Decimal("0"))
        row = conn.execute("SELECT state_json FROM monitor_state WHERE name='health_monitor'").fetchone()
        state = json.loads(row["state_json"]) if row else {}
        if total and isinstance(state.get("balance"), dict):
            state["balance"]["booked"] = str(Decimal(state["balance"]["booked"]) - total)
            conn.execute("UPDATE monitor_state SET state_json=? WHERE name='health_monitor'",
                         (json.dumps(state, separators=(",", ":")),))
        conn.execute("INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES(?,?,?)", (
            "old_results_corrected", json.dumps({
                "lost": lost["position_id"] if lost else None, "fees_total": str(total),
                "fills": [item["exchange_fill_id"] for item in changes["fees"]]}, separators=(",", ":")), now))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def backup(path: Path, folder: Path, stamp: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"aloha-bot-inainte-de-corectie-{stamp}.sqlite3"
    if target.exists():
        raise Refused(f"backup-ul există deja: {target}")
    source, copy = sqlite3.connect(f"file:{path}?mode=ro", uri=True), sqlite3.connect(target)
    try:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Refused("backup-ul nu este bun; nu am schimbat nimic")
    finally:
        source.close()
        copy.close()
    os.chmod(target, 0o600)
    return target


def main(argv: list[str] | None = None, facts: Callable[[str], dict[str, Any]] = market_facts) -> int:
    parser = argparse.ArgumentParser(description="Corectează Watford vs Wolves și comisioanele vechi. Implicit doar arată.")
    parser.add_argument("--aplica", action="store_true", help="scrie în bază, după backup")
    parser.add_argument("--baza", type=Path, default=Path(os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3")))
    parser.add_argument("--backup", type=Path, help="folderul pentru backup (implicit: lângă bază)")
    options = parser.parse_args(argv)
    if not options.baza.is_file():
        print(f"Nu găsesc baza {options.baza}")
        return 2
    try:
        reader = sqlite3.connect(f"file:{options.baza}?mode=ro", uri=True, timeout=10)
        reader.row_factory = sqlite3.Row
        try:
            changes = plan(reader, facts)
            print(show(changes))
            if not options.aplica:
                print("\nDoar am arătat. Nu am scris nimic. Pentru a scrie: --aplica")
                return 0
            if not changes["lost"] and not changes["fees"]:
                return 0
            check_quiet(reader)
        finally:
            reader.close()
        now = datetime.now(timezone.utc)
        saved = backup(options.baza, options.backup or options.baza.parent, now.strftime("%Y%m%dT%H%M%SZ"))
        print(f"\nBackup: {saved}")
        writer = sqlite3.connect(options.baza, timeout=10, isolation_level=None)
        writer.row_factory = sqlite3.Row
        try:
            apply(writer, changes, now.isoformat().replace("+00:00", "Z"))
        finally:
            writer.close()
    except Refused as exc:
        print(f"Oprit, nu am schimbat nimic: {exc}")
        return 1
    print("Gata, am scris corecțiile.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
