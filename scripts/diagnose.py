#!/usr/bin/env python3
"""Read-only report of the LIVE state. Changes nothing and prints no secrets."""
import os
import sqlite3

DB_PATH = os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3")
QUERIES = (
    ("INTEGRITATE BAZA", "PRAGMA quick_check"),
    ("STARE BOT", "SELECT state,message,updated_at_utc FROM live_engine_control"),
    ("POZITII DESCHISE",
     """SELECT p.match_name,p.status,p.filled_shares,p.average_entry_price,m.redeem_status,p.updated_at_utc
        FROM positions p JOIN live_position_metadata m ON m.position_id=p.id
        WHERE p.status<>'closed'"""),
    ("ORDINE NEFINALIZATE",
     """SELECT o.id,o.side,o.status,o.requested_shares,o.exchange_order_id,m.reconcile_status,
               m.last_error,m.response_json,m.submitted_at_utc
        FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
        WHERE m.reconcile_status IN ('pending','reconciliation_required')"""),
    ("ULTIMELE ACTIUNI",
     "SELECT created_at_utc,event_type,detail FROM audit_log ORDER BY id DESC LIMIT 12"),
    ("TELEGRAM NETRIMISE",
     "SELECT event_id,status,last_error FROM telegram_outbox WHERE status<>'sent' ORDER BY id DESC LIMIT 5"),
)


def main() -> None:
    connection = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    for title, query in QUERIES:
        print(f"\n== {title} ==")
        try:
            rows = connection.execute(query).fetchall()
        except sqlite3.Error as exc:
            print("eroare:", exc)
            continue
        for row in rows:
            print(" | ".join(f"{key}={row[key]}" for key in row.keys())[:600])
        if not rows:
            print("(nimic)")
    connection.close()


if __name__ == "__main__":
    main()
